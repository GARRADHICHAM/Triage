"""Thin service around the compiled graph: start a ticket, read its state, submit a review.

One LangGraph thread per ticket (``thread_id = ticket_ref``). The API (step 8) and the
CLI both go through this class.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from triage.agent.graph import AgentDeps, ReviewDecision, build_graph
from triage.config import Settings
from triage.domain.taxonomy import Language
from triage.errors import ConflictError, InvalidInputError, NotFoundError


@dataclass(frozen=True, slots=True)
class TicketInput:
    ticket_ref: str
    text: str
    language: Language
    customer_ref: str | None  # None when the sender is not a known customer


@dataclass(frozen=True, slots=True)
class AgentSnapshot:
    ticket_ref: str
    awaiting_review: bool
    review_payload: dict[str, Any] | None
    state: dict[str, Any]


@asynccontextmanager
async def postgres_checkpointer(settings: Settings) -> AsyncIterator[AsyncPostgresSaver]:
    """Checkpointer on the application database. ``setup()`` is idempotent (own tables)."""
    async with AsyncPostgresSaver.from_conn_string(settings.psycopg_dsn) as saver:
        await saver.setup()
        yield saver


class AgentService:
    def __init__(self, graph: CompiledStateGraph[Any, Any, Any, Any], deps: AgentDeps) -> None:
        self._graph = graph
        self._deps = deps

    @classmethod
    def create(cls, deps: AgentDeps, checkpointer: Any) -> "AgentService":
        return cls(build_graph(checkpointer), deps)

    @staticmethod
    def _config(ticket_ref: str) -> RunnableConfig:
        return RunnableConfig(configurable={"thread_id": ticket_ref})

    async def snapshot(self, ticket_ref: str) -> AgentSnapshot:
        state = await self._graph.aget_state(self._config(ticket_ref))
        if not state.values:
            msg = f"No agent run for ticket {ticket_ref}"
            raise NotFoundError(msg)
        interrupts = list(state.interrupts)
        return AgentSnapshot(
            ticket_ref=ticket_ref,
            awaiting_review=bool(interrupts),
            review_payload=interrupts[0].value if interrupts else None,
            state=dict(state.values),
        )

    async def start(self, ticket: TicketInput) -> AgentSnapshot:
        existing = await self._graph.aget_state(self._config(ticket.ticket_ref))
        if existing.values:
            msg = f"Ticket {ticket.ticket_ref} was already processed"
            raise ConflictError(msg)
        await self._graph.ainvoke(
            {
                "ticket_ref": ticket.ticket_ref,
                "text": ticket.text,
                "language": ticket.language.value,
                "customer_ref": ticket.customer_ref,
            },
            self._config(ticket.ticket_ref),
            context=self._deps,
        )
        return await self.snapshot(ticket.ticket_ref)

    async def run(self, ticket: TicketInput) -> AgentSnapshot:
        """Idempotent entry point for workers (at-least-once delivery).

        - never seen: start the graph;
        - paused for review (or finished): return the state, do nothing;
        - interrupted by a crash or an error mid-way: resume from the last checkpoint.
        """
        config = self._config(ticket.ticket_ref)
        existing = await self._graph.aget_state(config)
        if not existing.values:
            return await self.start(ticket)
        if existing.next and not existing.interrupts:
            await self._graph.ainvoke(None, config, context=self._deps)
        return await self.snapshot(ticket.ticket_ref)

    async def review(self, ticket_ref: str, decision: ReviewDecision) -> AgentSnapshot:
        current = await self.snapshot(ticket_ref)
        if not current.awaiting_review:
            msg = f"Ticket {ticket_ref} is not awaiting review"
            raise ConflictError(msg)
        # Validate *before* resuming: if the graph failed after a resume, LangGraph would
        # keep replaying the rejected decision on the next attempt.
        if decision.action == "approve" and not (current.review_payload or {}).get("draft"):
            msg = "Cannot approve: there is no draft for this ticket (edit or reject it)"
            raise InvalidInputError(msg)
        await self._graph.ainvoke(
            Command(resume=decision.model_dump()), self._config(ticket_ref), context=self._deps
        )
        return await self.snapshot(ticket_ref)
