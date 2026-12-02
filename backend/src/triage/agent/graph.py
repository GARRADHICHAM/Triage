"""The support agent as a LangGraph workflow.

    START → screen ─┬─ allow → classify → gather_context → draft → check_grounding
                    │                                          ↑ revise once ┘  │
                    ├─ out_of_scope → refusal ──────────────────────┐           │
                    └─ blocked / screening failed ───────────────┐  │           │
                                                                 ↓  ↓           ↓
                                         human_review (interrupt) → finalize → END

Why a workflow and not a free tool-calling agent: the path is known for every ticket, so
context gathering is deterministic (cheaper, testable, nothing for an injected prompt to
hijack). The LLM only writes text; the only loop is a bounded "revise once if the grounding
check fails". Every reply waits for a human decision (``interrupt``); the state is
checkpointed in Postgres, so a review can happen hours later, from another process.

Dependencies (LLM client, retriever, order lookup, clock...) are passed as LangGraph
runtime *context*, never stored in the state: checkpoints only contain JSON data.
"""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Checkpointer, interrupt
from pydantic import BaseModel, model_validator

from triage.agent.orders import OrderContext, OrderLookup, mentioned_order_numbers
from triage.agent.prompts import (
    DraftOutput,
    GroundingVerdict,
    draft_messages,
    format_orders,
    format_policies,
    grounding_messages,
)
from triage.classification.llm_classifier import INTENT_DESCRIPTIONS
from triage.classification.routing import route
from triage.classification.types import Classification, Classifier
from triage.domain.taxonomy import Intent, Language
from triage.guardrails.pii import deanonymize
from triage.guardrails.pipeline import OUT_OF_SCOPE_REPLY, GuardrailDecision, GuardrailPipeline
from triage.llm.client import LlmClient
from triage.llm.usage import ModelTier
from triage.logging import get_logger
from triage.rag.retrieval import Retriever

logger = get_logger(__name__)


class AgentState(TypedDict, total=False):
    # input
    ticket_ref: str
    text: str
    language: str
    customer_ref: str | None
    # guardrails
    anonymized_text: str
    pii_mapping: dict[str, str]
    guardrail: dict[str, Any]
    # classification and routing
    classification: dict[str, Any] | None
    routing: dict[str, Any]
    # context
    policies: list[dict[str, Any]]
    orders_text: str
    # drafting
    draft: dict[str, Any] | None
    draft_attempts: int
    grounding: dict[str, Any] | None
    # outcome
    review: dict[str, Any]
    final_reply: str | None
    status: str
    auto_resolved: bool
    drafted_at: str | None
    closed_at: str


@dataclass(frozen=True, slots=True)
class AgentDeps:
    guardrails: GuardrailPipeline
    classifier: Classifier
    retriever: Retriever
    orders: OrderLookup
    llm: LlmClient
    clock: Callable[[], datetime]
    kb_top_k: int = 4
    max_revisions: int = 1


class ReviewDecision(BaseModel):
    """What the human reviewer sends back to resume the graph."""

    action: Literal["approve", "edit", "reject"]
    reviewer: str
    reply: str | None = None  # required for "edit": the final text, as sent

    @model_validator(mode="after")
    def _edit_needs_text(self) -> "ReviewDecision":
        if self.action == "edit" and not (self.reply and self.reply.strip()):
            msg = "an edit must provide the reply text"
            raise ValueError(msg)
        return self


def _language(state: AgentState) -> Language:
    return Language(state["language"])


# --------------------------------------------------------------------------- nodes


async def screen(state: AgentState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    result = await runtime.context.guardrails.screen(
        state["text"], _language(state), ticket_ref=state["ticket_ref"]
    )
    update: dict[str, Any] = {
        "anonymized_text": result.anonymized.text,
        "pii_mapping": result.anonymized.mapping,
        "guardrail": {
            "decision": result.decision.value,
            "heuristic_hits": result.heuristic_hits,
            "injection_reason": result.verdict.injection_reason if result.verdict else None,
            "scope_reason": result.verdict.scope_reason if result.verdict else None,
        },
        "classification": None,
        "draft": None,
        "grounding": None,
        "draft_attempts": 0,
        "drafted_at": None,
    }
    if result.decision is not GuardrailDecision.ALLOW:
        decision = route(None, result.decision)
        update["routing"] = {
            "team": decision.team.value,
            "priority": decision.priority.value,
            "auto_draft": decision.auto_draft,
            "reason": decision.reason,
        }
    return update


def after_screen(state: AgentState) -> str:
    decision = GuardrailDecision(state["guardrail"]["decision"])
    if decision is GuardrailDecision.ALLOW:
        return "classify"
    if decision is GuardrailDecision.OUT_OF_SCOPE:
        return "refusal"
    return "human_review"


async def classify(state: AgentState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    result: Classification = await runtime.context.classifier.classify(
        state["anonymized_text"], _language(state), ticket_ref=state["ticket_ref"]
    )
    decision = route(result, GuardrailDecision.ALLOW)
    return {
        "classification": {
            "intent": result.intent.value,
            "category": result.category.value,
            "urgency": result.urgency.value,
            "confidence": result.confidence,
            "source": result.source.value,
        },
        "routing": {
            "team": decision.team.value,
            "priority": decision.priority.value,
            "auto_draft": decision.auto_draft,
            "reason": decision.reason,
        },
    }


async def gather_context(state: AgentState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    deps = runtime.context
    assert state["classification"] is not None  # noqa: S101 - guaranteed by the graph
    intent = Intent(state["classification"]["intent"])
    text = state["anonymized_text"]
    # Prefixing the detected intent steers retrieval away from emotional noise
    # (EN golden: hit@3 95.1% -> 100%, see ADR 0007).
    chunks = await deps.retriever.search(
        f"{INTENT_DESCRIPTIONS[intent]}. {text}", language=_language(state), top_k=deps.kb_top_k
    )
    customer_ref = state.get("customer_ref")
    if customer_ref:
        orders = await deps.orders.for_customer(
            customer_ref, mentioned_order_numbers(text), now=deps.clock()
        )
    else:  # unknown sender: no order data can be disclosed
        orders = OrderContext(orders=[], not_found=mentioned_order_numbers(text))
    return {
        "policies": [
            {"doc_id": c.doc_id, "heading": c.heading, "content": c.content, "score": c.score}
            for c in chunks
        ],
        "orders_text": format_orders(orders, deps.clock().date()),
    }


def _policies_text(state: AgentState) -> str:
    return format_policies(state.get("policies", []))


def _feedback(grounding: dict[str, Any] | None) -> str | None:
    if not grounding or grounding.get("grounded", True):
        return None
    issues = [f"- unsupported: {c}" for c in grounding.get("unsupported_claims", [])]
    issues += [f"- not allowed by policy: {v}" for v in grounding.get("policy_violations", [])]
    return "\n".join(issues)


async def draft(state: AgentState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    deps = runtime.context
    assert state["classification"] is not None  # noqa: S101
    intent = Intent(state["classification"]["intent"])
    messages = draft_messages(
        language=_language(state),
        today=deps.clock().date(),
        tag=f"ticket-{secrets.token_hex(4)}",
        ticket_text=state["anonymized_text"],
        intent=f"{intent.value}: {INTENT_DESCRIPTIONS[intent]}",
        orders=state["orders_text"],
        policies=_policies_text(state),
        feedback=_feedback(state.get("grounding")),
    )
    result = await deps.llm.complete_structured(
        ModelTier.SMART, messages, DraftOutput, purpose="draft", ticket_ref=state["ticket_ref"]
    )
    return {
        "draft": result.value.model_dump(),
        "draft_attempts": state.get("draft_attempts", 0) + 1,
        "drafted_at": deps.clock().isoformat(),
    }


async def check_grounding(state: AgentState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    deps = runtime.context
    assert state["draft"] is not None  # noqa: S101
    result = await deps.llm.complete_structured(
        ModelTier.FAST,
        grounding_messages(
            orders=state["orders_text"],
            policies=_policies_text(state),
            draft=state["draft"]["reply"],
            today=deps.clock().date(),
        ),
        GroundingVerdict,
        purpose="grounding_check",
        ticket_ref=state["ticket_ref"],
    )
    return {"grounding": result.value.model_dump()}


def after_grounding(state: AgentState, runtime: Runtime[AgentDeps]) -> str:
    grounding = state.get("grounding") or {}
    if grounding.get("grounded", True):
        return "human_review"
    if state.get("draft_attempts", 0) <= runtime.context.max_revisions:
        return "draft"
    return "human_review"  # still flagged: the reviewer sees the issues


def refusal(state: AgentState) -> dict[str, Any]:
    return {
        "draft": DraftOutput(
            reply=OUT_OF_SCOPE_REPLY[_language(state)],
            internal_note=f"Out of scope: {state['guardrail'].get('scope_reason') or 'n/a'}",
        ).model_dump(),
    }


def human_review(state: AgentState) -> dict[str, Any]:
    """Pause until a human approves, edits or rejects. Runs again from the top on resume."""
    mapping = state.get("pii_mapping", {})
    draft_ = state.get("draft")
    payload = {
        "ticket_ref": state["ticket_ref"],
        "language": state["language"],
        "customer_message": state["text"],
        "guardrail": state["guardrail"],
        "classification": state.get("classification"),
        "routing": state.get("routing"),
        "draft": deanonymize(draft_["reply"], mapping) if draft_ else None,
        "needs_human_action": draft_["needs_human_action"] if draft_ else True,
        "internal_note": draft_.get("internal_note") if draft_ else None,
        "sources": [
            {"doc_id": p["doc_id"], "heading": p["heading"]} for p in state.get("policies", [])
        ],
        "orders": state.get("orders_text"),
        "grounding": state.get("grounding"),
    }
    decision = ReviewDecision.model_validate(interrupt(payload))
    if decision.action == "approve" and draft_ is None:
        msg = "cannot approve: there is no draft for this ticket (use edit or reject)"
        raise ValueError(msg)
    return {"review": decision.model_dump()}


def finalize(state: AgentState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    review = ReviewDecision.model_validate(state["review"])
    now = runtime.context.clock().isoformat()
    if review.action == "reject":
        return {"status": "rejected", "final_reply": None, "auto_resolved": False, "closed_at": now}
    if review.action == "edit":
        final = review.reply
    else:
        assert state["draft"] is not None  # noqa: S101 - checked in human_review
        final = deanonymize(state["draft"]["reply"], state.get("pii_mapping", {}))
    logger.info("ticket_reply_sent", ticket_ref=state["ticket_ref"], action=review.action)
    return {
        "status": "sent",
        "final_reply": final,
        "auto_resolved": review.action == "approve",  # sent exactly as drafted
        "closed_at": now,
    }


# --------------------------------------------------------------------------- graph


def build_graph(checkpointer: Checkpointer = None) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(AgentState, context_schema=AgentDeps)
    graph.add_node("screen", screen)
    graph.add_node("classify", classify)
    graph.add_node("gather_context", gather_context)
    graph.add_node("draft", draft)
    graph.add_node("check_grounding", check_grounding)
    graph.add_node("refusal", refusal)
    graph.add_node("human_review", human_review)
    graph.add_node("finalize", finalize)

    graph.add_edge(START, "screen")
    graph.add_conditional_edges("screen", after_screen, ["classify", "refusal", "human_review"])
    graph.add_edge("classify", "gather_context")
    graph.add_edge("gather_context", "draft")
    graph.add_edge("draft", "check_grounding")
    graph.add_conditional_edges("check_grounding", after_grounding, ["draft", "human_review"])
    graph.add_edge("refusal", "human_review")
    graph.add_edge("human_review", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer, name="triage-agent")
