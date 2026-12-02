"""Simulated ticket history, so the dashboard has weeks of data to show.

What is *measured* vs. *assumed*:
- measured in this project's evaluations and live runs: classification accuracy (~98%),
  classifier source (baseline for English, LLM for French), guardrail outcome rates,
  per-call LLM costs (screening, classification, draft, grounding check), draft latency,
  revision rate;
- assumed (no real reviewers or customers): approve / edit / reject shares, review delays,
  CSAT response rate and scores. They are parameters of ``SimulationConfig``.

Simulated tickets are prefixed ``SIM-`` and fully closed (sent, rejected or failed): they
never appear in the review queue, which only holds tickets with a real agent run.
"""

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import delete, insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from triage.classification.routing import route
from triage.classification.types import Classification, ClassifierSource
from triage.data.tickets import TicketRecord
from triage.db.models import LlmCallRow, TicketRow
from triage.domain.taxonomy import Intent, Language, Urgency
from triage.domain.tickets import TicketStatus
from triage.guardrails.pipeline import GuardrailDecision

PREFIX: Final = "SIM-"

# Per-call costs (USD) and models, from llm_calls of the live runs (rounded).
_CALLS: Final = {
    "guardrail_screening": ("fast", "gemini-3.5-flash-lite", Decimal("0.00026"), 370, 50),
    "classification": ("fast", "gemini-3.5-flash-lite", Decimal("0.00020"), 760, 24),
    "draft": ("smart", "gemini-3.8-flash", Decimal("0.00210"), 1300, 280),
    "grounding_check": ("fast", "gemini-3.5-flash-lite", Decimal("0.00038"), 1150, 28),
}


@dataclass(frozen=True, slots=True)
class SimulationConfig:
    now: datetime
    days: int = 30
    tickets_per_day: int = 40
    seed: int = 99
    french_share: float = 0.3
    classification_accuracy: float = 0.98  # cascade, measured on the golden sets
    revision_rate: float = 0.07  # drafts needing the grounding revision loop (measured)
    # Guardrail outcomes (share of all tickets)
    injection_rate: float = 0.006
    out_of_scope_rate: float = 0.012
    screening_failure_rate: float = 0.003
    agent_failure_rate: float = 0.003
    # Assumptions about humans
    approve_rate: float = 0.66
    edit_rate: float = 0.26  # the rest is rejected
    csat_response_rate: float = 0.35


def _hour(rng: random.Random) -> float:
    """Customer messages peak in the evening, few at night (UTC, Ireland / France)."""
    hours = list(range(24))
    weights = [
        1,
        0.5,
        0.3,
        0.3,
        0.3,
        0.5,
        1,
        2,
        3,
        4,
        4.5,
        4.5,
        4,
        4,
        4,
        4,
        4,
        4.5,
        5,
        5.5,
        5,
        4,
        3,
        2,
    ]
    return rng.choices(hours, weights=weights)[0] + rng.random()


def _review_delay(rng: random.Random, created: datetime) -> timedelta:
    """Fast during opening hours (9-18 Irish time, Mon-Fri), otherwise next morning."""
    minutes = rng.lognormvariate(3.6, 0.9)  # median ~37 min
    if created.weekday() >= 5 or not 9 <= created.hour < 18:
        next_open = (created + timedelta(days=1)).replace(hour=9, minute=0, second=0)
        while next_open.weekday() >= 5:
            next_open += timedelta(days=1)
        return (next_open - created) + timedelta(minutes=minutes)
    return timedelta(minutes=minutes)


def _csat(rng: random.Random, action: str, decision: GuardrailDecision) -> int:
    if decision is GuardrailDecision.OUT_OF_SCOPE:
        weights = [20, 20, 30, 20, 10]
    elif action == "approve":
        weights = [3, 5, 12, 35, 45]
    else:
        weights = [4, 6, 14, 36, 40]
    return rng.choices([1, 2, 3, 4, 5], weights=weights)[0]


def _calls(
    rng: random.Random, ref: str, start: datetime, purposes: Sequence[str]
) -> list[dict[str, Any]]:
    rows = []
    at = start
    for purpose in purposes:
        tier, model, cost, tokens_in, tokens_out = _CALLS[purpose]
        jitter = Decimal(str(round(rng.uniform(0.75, 1.25), 3)))
        # medians from the live runs: ~5 s per draft (smart tier), ~0.7 s per fast call
        latency = int(rng.lognormvariate(8.5 if purpose == "draft" else 6.55, 0.35))
        rows.append(
            {
                "created_at": at,
                "ticket_ref": ref,
                "purpose": purpose,
                "tier": tier,
                "model": model,
                "input_tokens": int(tokens_in * float(jitter)),
                "output_tokens": int(tokens_out * float(jitter)),
                "cost_usd": (cost * jitter).quantize(Decimal("0.000001")),
                "latency_ms": latency,
                "success": True,
                "error_type": None,
            }
        )
        at += timedelta(milliseconds=latency)
    return rows


def generate_history(
    english: Sequence[TicketRecord],
    french: Sequence[TicketRecord],
    customer_ids: Mapping[str, int],
    config: SimulationConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Ticket rows and their llm_calls rows. Pure and deterministic for a given config."""
    rng = random.Random(config.seed)
    tickets: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    start_day = (config.now - timedelta(days=config.days)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    intents = list(Intent)

    for day in range(config.days + 1):
        date = start_day + timedelta(days=day)
        volume = config.tickets_per_day * (0.6 if date.weekday() >= 5 else 1.1)
        for _ in range(max(0, round(rng.gauss(volume, volume * 0.15)))):
            created = date + timedelta(hours=_hour(rng))
            if created >= config.now - timedelta(hours=1):
                continue
            source = rng.choice(
                french if rng.random() < config.french_share and french else english
            )
            language = Language(source.language)
            ref = f"{PREFIX}{len(tickets) + 1:06d}"

            draw = rng.random()
            if draw < config.injection_rate:
                decision = GuardrailDecision.BLOCK_INJECTION
            elif draw < config.injection_rate + config.out_of_scope_rate:
                decision = GuardrailDecision.OUT_OF_SCOPE
            elif (
                draw
                < config.injection_rate + config.out_of_scope_rate + config.screening_failure_rate
            ):
                decision = GuardrailDecision.NEEDS_REVIEW
            else:
                decision = GuardrailDecision.ALLOW

            classification = None
            purposes = ["guardrail_screening"]
            if decision is GuardrailDecision.ALLOW:
                intent = source.labels.intent
                if rng.random() > config.classification_accuracy:
                    intent = rng.choice([i for i in intents if i is not intent])
                by_llm = language is Language.FR or rng.random() < 0.01
                classification = Classification(
                    intent,
                    Urgency(source.labels.urgency),
                    rng.uniform(0.8, 0.99),
                    ClassifierSource.LLM if by_llm else ClassifierSource.BASELINE,
                )
                if by_llm:
                    purposes.append("classification")
                purposes += ["draft", "grounding_check"]
                if rng.random() < config.revision_rate:
                    purposes += ["draft", "grounding_check"]
            routing = route(classification, decision)
            call_rows = _calls(rng, ref, created + timedelta(milliseconds=200), purposes)
            drafted = call_rows[-1]["created_at"] if "draft" in purposes else None

            row: dict[str, Any] = {
                "ticket_ref": ref,
                "idempotency_key": None,
                "channel": source.channel,
                "language": language,
                "sender_email": source.customer_email,
                "customer_id": customer_ids.get(source.customer_email.lower()),
                "body": source.body,
                "attempts": 1,
                "available_at": created,
                "locked_at": None,
                "locked_by": None,
                "last_error": None,
                "guardrail_decision": decision.value,
                "intent": classification.intent.value if classification else None,
                "category": classification.category.value if classification else None,
                "urgency": classification.urgency.value if classification else None,
                "classifier_source": classification.source.value if classification else None,
                "team": routing.team.value,
                "priority": routing.priority.value,
                "created_at": created,
                "drafted_at": drafted,
                "csat_score": None,
                "csat_comment": None,
                "csat_at": None,
            }

            if rng.random() < config.agent_failure_rate:
                tickets.append(
                    row
                    | {
                        "status": TicketStatus.FAILED,
                        "attempts": 3,
                        "last_error": "LlmError: simulated provider outage",
                        "review_action": None,
                        "reviewed_by": None,
                        "final_reply": None,
                        "auto_resolved": None,
                        "closed_at": None,
                    }
                )
                calls += call_rows
                continue

            closed = (drafted or created) + _review_delay(rng, created)
            if closed >= config.now:
                continue  # would still be awaiting review: those come from real agent runs
            action_draw = rng.random()
            if decision is GuardrailDecision.OUT_OF_SCOPE:
                action = "approve" if action_draw < 0.85 else "edit"
            elif decision is not GuardrailDecision.ALLOW:
                action = "edit" if action_draw < 0.6 else "reject"  # no draft to approve
            elif action_draw < config.approve_rate:
                action = "approve"
            elif action_draw < config.approve_rate + config.edit_rate:
                action = "edit"
            else:
                action = "reject"
            sent = action != "reject"
            row |= {
                "status": TicketStatus.SENT if sent else TicketStatus.REJECTED,
                "review_action": action,
                "reviewed_by": rng.choice(["ana", "liam", "chloe", "niamh", "hugo"]),
                "final_reply": "(simulated reply)" if sent else None,
                "auto_resolved": action == "approve" if sent else False,
                "closed_at": closed,
            }
            if sent and rng.random() < config.csat_response_rate:
                rated_at = closed + timedelta(hours=rng.uniform(1, 48))
                if rated_at < config.now:
                    row |= {"csat_score": _csat(rng, action, decision), "csat_at": rated_at}
            tickets.append(row)
            calls += call_rows  # only for kept tickets: no orphan llm_calls rows
    return tickets, calls


async def replace_simulated_history(
    session_factory: async_sessionmaker[AsyncSession],
    tickets: Sequence[dict[str, Any]],
    calls: Sequence[dict[str, Any]],
) -> None:
    """Remove previous simulated data, then insert the new history (one transaction)."""
    async with session_factory.begin() as session:
        await session.execute(delete(LlmCallRow).where(LlmCallRow.ticket_ref.like(f"{PREFIX}%")))
        await session.execute(delete(TicketRow).where(TicketRow.ticket_ref.like(f"{PREFIX}%")))
        for start in range(0, len(tickets), 1000):
            await session.execute(insert(TicketRow), list(tickets[start : start + 1000]))
        for start in range(0, len(calls), 2000):
            await session.execute(insert(LlmCallRow), list(calls[start : start + 2000]))


async def clear_simulated_history(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await replace_simulated_history(session_factory, [], [])
