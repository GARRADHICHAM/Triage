"""Build the production TicketService (used by the API and the worker)."""

from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack

from sqlalchemy.ext.asyncio import AsyncEngine

from triage.agent.factory import build_agent_deps
from triage.agent.service import AgentService, postgres_checkpointer
from triage.config import Settings
from triage.db.session import create_session_factory
from triage.llm.usage import DbUsageRecorder
from triage.tickets.repository import TicketRepository
from triage.tickets.service import TicketService

TicketServiceFactory = Callable[[Settings, AsyncEngine, AsyncExitStack], Awaitable[TicketService]]


async def build_ticket_service(
    settings: Settings, engine: AsyncEngine, stack: AsyncExitStack
) -> TicketService:
    """The checkpointer connection stays open until ``stack`` closes (process shutdown)."""
    sessions = create_session_factory(engine)
    saver = await stack.enter_async_context(postgres_checkpointer(settings))
    deps = build_agent_deps(settings, engine, DbUsageRecorder(sessions))
    return TicketService(TicketRepository(sessions), AgentService.create(deps, saver), settings.now)
