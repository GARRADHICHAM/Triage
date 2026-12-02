"""End-to-end agent smoke evaluation (step 7). The LLM-as-judge answer evaluation is step 11.

Runs the agent up to the human review on a stratified sample and checks, per ticket:
- the guardrails let it through and it is routed to the right team;
- the draft is grounded (first attempt / after the revision loop);
- a cited policy is relevant (declares the ticket's intent);
- an order number quoted by the customer is used in the draft;
- the draft is in the customer's language;
- cost and latency.
"""

import asyncio
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from triage.agent.service import AgentService, TicketInput
from triage.classification.routing import TEAM_BY_CATEGORY
from triage.data.tickets import TicketRecord
from triage.domain.taxonomy import INTENT_CATEGORY, Intent, Language
from triage.llm.usage import InMemoryUsageRecorder

_FR = {
    "le",
    "la",
    "les",
    "de",
    "des",
    "et",
    "est",
    "vous",
    "votre",
    "vos",
    "nous",
    "pour",
    "une",
    "que",
}
_EN = {"the", "and", "is", "you", "your", "we", "for", "to", "of", "our", "please", "with", "an"}


def detect_language(text: str) -> Language:
    words = re.findall(r"[a-zà-ÿ]+", text.lower())
    fr = sum(w in _FR for w in words)
    en = sum(w in _EN for w in words)
    return Language.FR if fr > en else Language.EN


@dataclass(frozen=True, slots=True)
class AgentCaseResult:
    ticket_id: str
    language: Language
    intent: Intent
    decision: str
    team_ok: bool
    drafted: bool
    grounded_first: bool
    grounded_final: bool
    attempts: int
    cited_relevant: bool
    quoted_order_used: bool | None  # None when the customer quoted no order number
    language_ok: bool
    needs_human_action: bool
    cost: Decimal
    latency_s: float
    draft: str | None
    error: str | None = None


async def evaluate_agent(
    make_service: Callable[[], AgentService],
    recorder: InMemoryUsageRecorder,
    tickets: Sequence[TicketRecord],
    relevant: Mapping[Intent, set[str]],
    *,
    concurrency: int = 4,
) -> list[AgentCaseResult]:
    service = make_service()
    semaphore = asyncio.Semaphore(concurrency)

    async def run(ticket: TicketRecord) -> AgentCaseResult:
        async with semaphore:
            started = time.perf_counter()
            language = Language(ticket.language)
            try:
                snapshot = await service.start(
                    TicketInput(ticket.ticket_id, ticket.body, language, ticket.customer_ref)
                )
                error = None
            except Exception as exc:  # report, don't abort the whole evaluation
                return AgentCaseResult(
                    ticket.ticket_id, language, ticket.labels.intent, "error", False, False,
                    False, False, 0, False, None, False, False, Decimal(0),
                    time.perf_counter() - started, None, repr(exc),
                )  # fmt: skip
            latency = time.perf_counter() - started
        state = snapshot.state
        payload = snapshot.review_payload or {}
        draft = state.get("draft") or {}
        grounding = state.get("grounding") or {}
        attempts = int(state.get("draft_attempts", 0))
        sources = set(draft.get("sources", [])) | {
            p["doc_id"] for p in state.get("policies", [])[:1]
        }
        quoted = re.findall(r"\bORD-\d{6}\b", ticket.body)
        expected_team = TEAM_BY_CATEGORY[INTENT_CATEGORY[ticket.labels.intent]].value
        reply = payload.get("draft")
        return AgentCaseResult(
            ticket_id=ticket.ticket_id,
            language=language,
            intent=ticket.labels.intent,
            decision=state["guardrail"]["decision"],
            team_ok=(state.get("routing") or {}).get("team") == expected_team,
            drafted=bool(draft),
            grounded_first=attempts == 1 and bool(grounding.get("grounded")),
            grounded_final=bool(grounding.get("grounded")),
            attempts=attempts,
            cited_relevant=bool(sources & relevant.get(ticket.labels.intent, set())),
            quoted_order_used=(
                all(n in (reply or "") or n in draft.get("order_numbers", []) for n in quoted)
                if quoted
                else None
            ),
            language_ok=reply is not None and detect_language(reply) is language,
            needs_human_action=bool(draft.get("needs_human_action")),
            cost=sum(
                (
                    u.cost_usd or Decimal(0)
                    for u in recorder.records
                    if u.ticket_ref == ticket.ticket_id
                ),
                Decimal(0),
            ),
            latency_s=latency,
            draft=reply,
            error=error,
        )

    return list(await asyncio.gather(*(run(t) for t in tickets)))


def _rate(values: Sequence[bool]) -> str:
    return f"{sum(values)}/{len(values)} ({sum(values) / len(values):.0%})" if values else "n/a"


def render_markdown(results: Sequence[AgentCaseResult], *, models: str, samples: int = 4) -> str:
    lines = [
        "# Agent evaluation (end-to-end, up to human review)",
        "",
        f"- Generated: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        f"- Models: {models}",
        "- Sample: one golden ticket per intent and language. Answer quality is judged in step 11.",
        "",
        "| Metric | All | EN | FR |",
        "|---|---:|---:|---:|",
    ]
    groups = {
        "All": list(results),
        "EN": [r for r in results if r.language is Language.EN],
        "FR": [r for r in results if r.language is Language.FR],
    }

    def row(name: str, pick: Callable[[Sequence[AgentCaseResult]], str]) -> str:
        return f"| {name} | " + " | ".join(pick(g) for g in groups.values()) + " |"

    def drafted(group: Sequence[AgentCaseResult]) -> list[AgentCaseResult]:
        return [r for r in group if r.drafted]

    lines += [
        row("Errors", lambda g: str(sum(r.error is not None for r in g))),
        row("Allowed by guardrails", lambda g: _rate([r.decision == "allow" for r in g])),
        row("Routed to the right team", lambda g: _rate([r.team_ok for r in g])),
        row("Grounded at first draft", lambda g: _rate([r.grounded_first for r in drafted(g)])),
        row(
            "Grounded after revision loop", lambda g: _rate([r.grounded_final for r in drafted(g)])
        ),
        row(
            "Relevant policy cited/retrieved",
            lambda g: _rate([r.cited_relevant for r in drafted(g)]),
        ),
        row(
            "Quoted order number used",
            lambda g: _rate(
                [bool(r.quoted_order_used) for r in g if r.quoted_order_used is not None]
            ),
        ),
        row(
            "Reply in the customer's language", lambda g: _rate([r.language_ok for r in drafted(g)])
        ),
        row(
            "Flagged for a human action",
            lambda g: _rate([r.needs_human_action for r in drafted(g)]),
        ),
        row(
            "Cost per ticket (mean)",
            lambda g: f"${sum((r.cost for r in g), Decimal(0)) / max(len(g), 1):.5f}",
        ),
        row(
            "Latency p50 / max (s)",
            lambda g: (
                f"{sorted(r.latency_s for r in g)[len(g) // 2]:.1f} / "
                f"{max(r.latency_s for r in g):.1f}"
                if g
                else "n/a"
            ),
        ),
    ]
    problems = [
        r
        for r in results
        if r.error or not r.grounded_final or not r.cited_relevant or not r.language_ok
    ]
    lines += ["", f"## Tickets to look at ({len(problems)})", ""]
    lines += [
        f"- `{r.ticket_id}` {r.intent.value}: decision={r.decision}, grounded={r.grounded_final}, "
        f"relevant source={r.cited_relevant}, language ok={r.language_ok}"
        + (f", error={r.error}" if r.error else "")
        for r in problems
    ]
    lines += ["", "## Sample drafts (as shown to the reviewer)", ""]
    for r in [r for r in results if r.draft][:samples]:
        lines += [
            f"### `{r.ticket_id}` ({r.language.value}, {r.intent.value})",
            "",
            "```text",
            r.draft or "",
            "```",
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"  # exactly one final newline
