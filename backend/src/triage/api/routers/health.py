"""Kubernetes probes.

- ``/health/live``: the process is up. Never checks dependencies, so a database
  outage does not cause restart loops.
- ``/health/ready``: the pod can serve traffic (database reachable within a timeout).
"""

import asyncio
from enum import StrEnum
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from triage import __version__
from triage.api.dependencies import DatabaseProbe, get_app_settings, get_database_probe
from triage.config import Settings
from triage.logging import get_logger

router = APIRouter(prefix="/health", tags=["health"])
logger = get_logger(__name__)


class CheckStatus(StrEnum):
    OK = "ok"
    FAIL = "fail"


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"
    version: str


class ReadinessResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, CheckStatus]


@router.get("/live")
async def live() -> LivenessResponse:
    return LivenessResponse(version=__version__)


@router.get(
    "/ready",
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def ready(
    response: Response,
    settings: Annotated[Settings, Depends(get_app_settings)],
    probe_database: Annotated[DatabaseProbe, Depends(get_database_probe)],
) -> ReadinessResponse:
    try:
        async with asyncio.timeout(settings.readiness_timeout_s):
            await probe_database()
        database = CheckStatus.OK
    except Exception as exc:  # any failure means "not ready"; details go to logs only
        logger.warning("readiness_check_failed", check="database", error=repr(exc))
        database = CheckStatus.FAIL

    if database is CheckStatus.OK:
        return ReadinessResponse(status="ok", checks={"database": database})
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="unavailable", checks={"database": database})
