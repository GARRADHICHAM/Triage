"""Dashboard metrics, computed in SQL over a time window (tickets created in [start, end)).

- auto-resolution rate: replies sent exactly as drafted / replies sent;
- first response time: ``closed_at - created_at`` for sent tickets (includes review wait);
- draft time: ``drafted_at - created_at`` (machine time until a draft is ready);
- cost per ticket: sum of its LLM calls (``llm_calls.ticket_ref``);
- CSAT: 1-5 scores given after the reply.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_SUMMARY_SQL = text(
    """
    WITH t AS (
        SELECT * FROM tickets WHERE created_at >= :start AND created_at < :end
    ),
    costs AS (
        SELECT c.ticket_ref, SUM(COALESCE(c.cost_usd, 0)) AS cost
        FROM llm_calls c JOIN t ON t.ticket_ref = c.ticket_ref
        GROUP BY c.ticket_ref
    )
    SELECT
        (SELECT COUNT(*) FROM t) AS tickets,
        (SELECT COUNT(*) FROM t WHERE status = 'sent') AS sent,
        (SELECT COUNT(*) FROM t WHERE status = 'sent' AND auto_resolved) AS auto_resolved,
        (SELECT percentile_cont(0.5) WITHIN GROUP (
            ORDER BY EXTRACT(EPOCH FROM closed_at - created_at))
            FROM t WHERE status = 'sent') AS response_p50,
        (SELECT percentile_cont(0.9) WITHIN GROUP (
            ORDER BY EXTRACT(EPOCH FROM closed_at - created_at))
            FROM t WHERE status = 'sent') AS response_p90,
        (SELECT percentile_cont(0.5) WITHIN GROUP (
            ORDER BY EXTRACT(EPOCH FROM drafted_at - created_at))
            FROM t WHERE drafted_at IS NOT NULL) AS draft_p50,
        (SELECT COALESCE(SUM(cost), 0) FROM costs) AS cost_total,
        (SELECT AVG(cost) FROM costs) AS cost_avg,
        (SELECT percentile_cont(0.9) WITHIN GROUP (ORDER BY cost) FROM costs) AS cost_p90,
        (SELECT AVG(csat_score) FROM t WHERE csat_score IS NOT NULL) AS csat_avg,
        (SELECT COUNT(*) FROM t WHERE csat_score IS NOT NULL) AS csat_count,
        (SELECT COUNT(*) FROM t WHERE classifier_source = 'llm') AS classified_by_llm,
        (SELECT COUNT(*) FROM t WHERE classifier_source IS NOT NULL) AS classified
    """
)

_BREAKDOWN_SQL = {
    name: text(
        f"SELECT {column}, COUNT(*) FROM tickets "  # noqa: S608 - constant column names
        f"WHERE created_at >= :start AND created_at < :end AND {column} IS NOT NULL "
        f"GROUP BY {column} ORDER BY 2 DESC"
    )
    for name, column in {
        "status": "status",
        "team": "team",
        "guardrail": "guardrail_decision",
        "urgency": "urgency",
        "csat": "csat_score",
    }.items()
}

_DAILY_SQL = text(
    """
    WITH t AS (
        SELECT * FROM tickets WHERE created_at >= :start AND created_at < :end
    ),
    costs AS (
        SELECT c.ticket_ref, SUM(COALESCE(c.cost_usd, 0)) AS cost
        FROM llm_calls c JOIN t ON t.ticket_ref = c.ticket_ref GROUP BY c.ticket_ref
    )
    SELECT
        (t.created_at AT TIME ZONE 'UTC')::date AS day,
        COUNT(*) AS received,
        COUNT(*) FILTER (WHERE status = 'sent') AS sent,
        COUNT(*) FILTER (WHERE status = 'sent' AND auto_resolved) AS auto_resolved,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM closed_at - created_at))
            FILTER (WHERE status = 'sent') AS response_p50,
        COALESCE(SUM(costs.cost), 0) AS cost,
        AVG(csat_score) AS csat_avg
    FROM t LEFT JOIN costs ON costs.ticket_ref = t.ticket_ref
    GROUP BY 1 ORDER BY 1
    """
)


@dataclass(frozen=True, slots=True)
class MetricsSummary:
    start: datetime
    end: datetime
    tickets: int
    sent: int
    auto_resolved: int
    auto_resolution_rate: float | None
    response_time_p50_s: float | None
    response_time_p90_s: float | None
    draft_time_p50_s: float | None
    cost_total_usd: Decimal
    cost_per_ticket_avg_usd: Decimal | None
    cost_per_ticket_p90_usd: Decimal | None
    csat_avg: float | None
    csat_count: int
    llm_classification_share: float | None
    by_status: dict[str, int]
    by_team: dict[str, int]
    by_guardrail: dict[str, int]
    by_urgency: dict[str, int]
    csat_distribution: dict[str, int]


@dataclass(frozen=True, slots=True)
class DailyPoint:
    day: date
    received: int
    sent: int
    auto_resolved: int
    auto_resolution_rate: float | None
    response_time_p50_s: float | None
    cost_usd: Decimal
    csat_avg: float | None


def _float(value: object) -> float | None:
    return None if value is None else float(value)  # type: ignore[arg-type]


def _decimal(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value)).quantize(Decimal("0.000001"))


async def summary(session: AsyncSession, start: datetime, end: datetime) -> MetricsSummary:
    params = {"start": start, "end": end}
    row = (await session.execute(_SUMMARY_SQL, params)).one()
    breakdowns = {
        name: {str(key): int(count) for key, count in (await session.execute(sql, params)).all()}
        for name, sql in _BREAKDOWN_SQL.items()
    }
    return MetricsSummary(
        start=start,
        end=end,
        tickets=row.tickets,
        sent=row.sent,
        auto_resolved=row.auto_resolved,
        auto_resolution_rate=row.auto_resolved / row.sent if row.sent else None,
        response_time_p50_s=_float(row.response_p50),
        response_time_p90_s=_float(row.response_p90),
        draft_time_p50_s=_float(row.draft_p50),
        cost_total_usd=_decimal(row.cost_total) or Decimal(0),
        cost_per_ticket_avg_usd=_decimal(row.cost_avg),
        cost_per_ticket_p90_usd=_decimal(row.cost_p90),
        csat_avg=_float(row.csat_avg),
        csat_count=row.csat_count,
        llm_classification_share=row.classified_by_llm / row.classified if row.classified else None,
        by_status=breakdowns["status"],
        by_team=breakdowns["team"],
        by_guardrail=breakdowns["guardrail"],
        by_urgency=breakdowns["urgency"],
        csat_distribution=breakdowns["csat"],
    )


async def daily(session: AsyncSession, start: datetime, end: datetime) -> list[DailyPoint]:
    rows = (await session.execute(_DAILY_SQL, {"start": start, "end": end})).all()
    return [
        DailyPoint(
            day=r.day,
            received=r.received,
            sent=r.sent,
            auto_resolved=r.auto_resolved,
            auto_resolution_rate=r.auto_resolved / r.sent if r.sent else None,
            response_time_p50_s=_float(r.response_p50),
            cost_usd=_decimal(r.cost) or Decimal(0),
            csat_avg=_float(r.csat_avg),
        )
        for r in rows
    ]
