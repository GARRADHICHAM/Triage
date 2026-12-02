"""Dashboard metrics."""

from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from triage.api.dependencies import get_app_settings, get_session_factory
from triage.api.schemas import DailyPointOut, MetricsSummaryOut
from triage.config import Settings
from triage.errors import InvalidInputError
from triage.tickets import metrics

router = APIRouter(prefix="/v1/metrics", tags=["metrics"])
Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
MAX_WINDOW = timedelta(days=366)


def _window(
    settings: Settings, start: datetime | None, end: datetime | None, days: int | None
) -> tuple[datetime, datetime]:
    """Explicit [start, end), or the last `days` days ending now (the server's clock)."""
    end = end or settings.now()
    start = start or end - timedelta(days=days or 30)
    if start.tzinfo is None or end.tzinfo is None:
        msg = "start and end must include a timezone (e.g. 2026-11-01T00:00:00Z)"
        raise InvalidInputError(msg)
    if not start < end or end - start > MAX_WINDOW:
        msg = "start must be before end, within one year"
        raise InvalidInputError(msg)
    return start, end


@router.get("/summary")
async def get_summary(
    sessions: Sessions,
    settings: AppSettings,
    start: Annotated[datetime | None, Query(description="Default: end - days")] = None,
    end: Annotated[datetime | None, Query(description="Default: now")] = None,
    days: Annotated[int | None, Query(ge=1, le=366, description="Window if no start")] = None,
) -> MetricsSummaryOut:
    """KPIs over tickets created in [start, end)."""
    window = _window(settings, start, end, days)
    async with sessions() as session:
        return MetricsSummaryOut.from_summary(await metrics.summary(session, *window))


@router.get("/daily")
async def get_daily(
    sessions: Sessions,
    settings: AppSettings,
    start: datetime | None = None,
    end: datetime | None = None,
    days: Annotated[int | None, Query(ge=1, le=366)] = None,
) -> list[DailyPointOut]:
    window = _window(settings, start, end, days)
    async with sessions() as session:
        return [DailyPointOut.from_point(p) for p in await metrics.daily(session, *window)]
