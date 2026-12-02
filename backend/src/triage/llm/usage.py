"""Per-call usage records: tokens, cost, latency, outcome.

Every LLM call is recorded, successful or not, with the ticket it was made for. The cost
of a ticket is the sum of its calls (classification, guardrails, drafting...), which is
what the dashboard reports.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from triage.db.models import LlmCallRow
from triage.logging import get_logger

logger = get_logger(__name__)


class ModelTier(StrEnum):
    FAST = "fast"  # guardrails, classification: cheap and quick
    SMART = "smart"  # drafting answers, translation
    STRONG = "strong"  # evaluation judge


@dataclass(frozen=True, slots=True)
class LlmUsage:
    purpose: str
    tier: ModelTier
    model: str  # the model that actually answered (after any fallback)
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal | None  # None when the provider price is unknown
    latency_ms: int
    success: bool
    ticket_ref: str | None = None
    error_type: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class UsageRecorder(Protocol):
    async def record(self, usage: LlmUsage) -> None: ...


class InMemoryUsageRecorder:
    def __init__(self) -> None:
        self.records: list[LlmUsage] = []

    async def record(self, usage: LlmUsage) -> None:
        self.records.append(usage)

    def total_cost(self) -> Decimal:
        return sum((u.cost_usd or Decimal(0) for u in self.records), Decimal(0))


class DbUsageRecorder:
    """Writes each call to ``llm_calls``. A recording failure never fails the LLM call."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def record(self, usage: LlmUsage) -> None:
        try:
            async with self._session_factory.begin() as session:
                session.add(
                    LlmCallRow(
                        created_at=usage.created_at,
                        ticket_ref=usage.ticket_ref,
                        purpose=usage.purpose,
                        tier=usage.tier.value,
                        model=usage.model,
                        input_tokens=usage.input_tokens,
                        output_tokens=usage.output_tokens,
                        cost_usd=usage.cost_usd,
                        latency_ms=usage.latency_ms,
                        success=usage.success,
                        error_type=usage.error_type,
                    )
                )
        except Exception as exc:  # observability must not break the product
            logger.error("llm_usage_record_failed", error=repr(exc), purpose=usage.purpose)


@dataclass(frozen=True, slots=True)
class TicketCost:
    ticket_ref: str
    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal


async def cost_per_ticket(
    session: AsyncSession, ticket_refs: Sequence[str] | None = None
) -> list[TicketCost]:
    stmt = (
        select(
            LlmCallRow.ticket_ref,
            func.count(),
            func.sum(LlmCallRow.input_tokens),
            func.sum(LlmCallRow.output_tokens),
            func.coalesce(func.sum(LlmCallRow.cost_usd), 0),
        )
        .where(LlmCallRow.ticket_ref.is_not(None))
        .group_by(LlmCallRow.ticket_ref)
        .order_by(LlmCallRow.ticket_ref)
    )
    if ticket_refs is not None:
        stmt = stmt.where(LlmCallRow.ticket_ref.in_(ticket_refs))
    return [
        TicketCost(str(ref), int(calls), int(inp or 0), int(out or 0), Decimal(cost or 0))
        for ref, calls, inp, out, cost in (await session.execute(stmt)).all()
    ]
