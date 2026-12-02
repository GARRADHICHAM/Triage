"""FastAPI dependencies. Overridable in tests via ``app.dependency_overrides``."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import cast

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine

from triage.config import Settings
from triage.db.engine import ping

DatabaseProbe = Callable[[], Awaitable[None]]


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


def get_database_probe(request: Request) -> DatabaseProbe:
    return partial(ping, get_engine(request))
