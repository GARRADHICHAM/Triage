"""LLM usage persistence and cost-per-ticket aggregation against real Postgres."""

from decimal import Decimal

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine

from triage.db.models import LlmCallRow
from triage.db.session import create_session_factory
from triage.llm.usage import DbUsageRecorder, LlmUsage, ModelTier, cost_per_ticket

pytestmark = pytest.mark.integration


def _usage(
    ticket: str | None, cost: str | None, *, tokens: int = 10, success: bool = True
) -> LlmUsage:
    return LlmUsage(
        purpose="classify",
        tier=ModelTier.FAST,
        model="gemini-test",
        input_tokens=tokens,
        output_tokens=tokens // 2,
        cost_usd=Decimal(cost) if cost is not None else None,
        latency_ms=120,
        success=success,
        ticket_ref=ticket,
        error_type=None if success else "TimeoutError",
    )


async def test_cost_per_ticket_sums_every_call(migrated_engine: AsyncEngine) -> None:
    sessions = create_session_factory(migrated_engine)
    async with sessions.begin() as session:
        await session.execute(delete(LlmCallRow))
    recorder = DbUsageRecorder(sessions)

    for usage in (
        _usage("TCK-1", "0.000100"),
        _usage("TCK-1", "0.000250", tokens=40),
        _usage("TCK-1", "0", success=False),
        _usage("TCK-2", None),  # unknown price
        _usage(None, "0.5"),  # not linked to a ticket (e.g. health check)
    ):
        await recorder.record(usage)

    async with sessions() as session:
        costs = {c.ticket_ref: c for c in await cost_per_ticket(session)}
        only_two = await cost_per_ticket(session, ["TCK-2"])

    assert set(costs) == {"TCK-1", "TCK-2"}
    assert costs["TCK-1"].calls == 3
    assert costs["TCK-1"].cost_usd == Decimal("0.000350")
    assert costs["TCK-1"].input_tokens == 60
    assert costs["TCK-2"].cost_usd == Decimal(0)
    assert [c.ticket_ref for c in only_two] == ["TCK-2"]


async def test_recording_failure_never_raises(migrated_engine: AsyncEngine) -> None:
    recorder = DbUsageRecorder(create_session_factory(migrated_engine))

    # 10^13 overflows NUMERIC(12, 6): the insert fails, the LLM call must not.
    await recorder.record(_usage("TCK-3", "10000000000000"))
