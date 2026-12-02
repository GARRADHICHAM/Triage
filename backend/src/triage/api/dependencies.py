"""FastAPI dependencies. Overridable in tests via ``app.dependency_overrides``."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import cast

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from triage.config import Settings
from triage.db.engine import ping
from triage.db.session import create_session_factory
from triage.tickets.service import TicketService

DatabaseProbe = Callable[[], Awaitable[None]]


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_engine(request: Request) -> AsyncEngine:
    return cast(AsyncEngine, request.app.state.engine)


def get_database_probe(request: Request) -> DatabaseProbe:
    return partial(ping, get_engine(request))


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(get_engine(request))


def get_ticket_service(request: Request) -> TicketService:
    return cast(TicketService, request.app.state.ticket_service)
