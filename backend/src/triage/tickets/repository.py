"""Ticket persistence and the Postgres-backed work queue.

Queue semantics (no Redis, no broker):
- a worker *claims* the next ticket with one atomic ``UPDATE ... WHERE id = (SELECT ... FOR
  UPDATE SKIP LOCKED)``: concurrent workers never get the same ticket and never block;
- claimable = ``queued`` and due (``available_at <= now``), or ``processing`` with a lock
  older than the visibility timeout (its worker died): at-least-once processing, made safe
  by the agent being idempotent per ticket (one LangGraph thread per ticket);
- failures are retried with exponential backoff, then marked ``failed`` for a human.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from triage.db.models import Customer, TicketRow
from triage.domain.taxonomy import Language
from triage.domain.tickets import Channel, TicketStatus
from triage.errors import NotFoundError


@dataclass(frozen=True, slots=True)
class TicketView:
    """A ticket row plus the customer reference (joined)."""

    row: TicketRow
    customer_ref: str | None


def new_ticket_ref() -> str:
    return f"TKT-{uuid.uuid4().hex[:10].upper()}"


_CLAIM_SQL = text(
    """
    UPDATE tickets
    SET status = 'processing', locked_at = :now, locked_by = :worker,
        attempts = attempts + 1, updated_at = :now
    WHERE id = (
        SELECT id FROM tickets
        WHERE (status = 'queued' AND available_at <= :now)
           OR (status = 'processing' AND locked_at < :stale_before)
        ORDER BY available_at, id
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    RETURNING ticket_ref
    """
)


class TicketRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = session_factory

    @staticmethod
    def _with_customer() -> Select[TicketRow, str]:  # customer_ref is NULL for unknown senders
        return select(TicketRow, Customer.customer_ref).outerjoin(
            Customer, Customer.id == TicketRow.customer_id
        )

    async def create(
        self,
        *,
        channel: Channel,
        language: Language,
        sender_email: str,
        body: str,
        now: datetime,
        idempotency_key: str | None = None,
        ticket_ref: str | None = None,
    ) -> tuple[TicketView, bool]:
        """Insert a queued ticket. Returns (ticket, created); an idempotent retry returns the
        existing ticket with ``created=False``."""
        if idempotency_key and (existing := await self._by_idempotency_key(idempotency_key)):
            return existing, False
        async with self._sessions.begin() as session:
            customer_id = await session.scalar(
                select(Customer.id).where(func.lower(Customer.email) == sender_email.lower())
            )
            row = TicketRow(
                ticket_ref=ticket_ref or new_ticket_ref(),
                idempotency_key=idempotency_key,
                channel=channel,
                language=language,
                sender_email=sender_email,
                customer_id=customer_id,
                body=body,
                status=TicketStatus.QUEUED,
                attempts=0,
                available_at=now,
                created_at=now,
            )
            session.add(row)
            try:
                await session.flush()
            except IntegrityError:
                await session.rollback()
                if idempotency_key and (
                    existing := await self._by_idempotency_key(idempotency_key)
                ):
                    return existing, False  # concurrent duplicate submission
                raise
        view = await self.get(row.ticket_ref)
        return view, True

    async def _by_idempotency_key(self, key: str) -> TicketView | None:
        async with self._sessions() as session:
            found = (
                await session.execute(self._with_customer().where(TicketRow.idempotency_key == key))
            ).first()
        return TicketView(found[0], found[1]) if found else None

    async def get(self, ticket_ref: str) -> TicketView:
        async with self._sessions() as session:
            found = (
                await session.execute(
                    self._with_customer().where(TicketRow.ticket_ref == ticket_ref)
                )
            ).first()
        if found is None:
            msg = f"Ticket {ticket_ref} not found"
            raise NotFoundError(msg)
        return TicketView(found[0], found[1])

    async def list(
        self,
        *,
        statuses: Sequence[TicketStatus] = (),
        team: str | None = None,
        limit: int = 50,
        before_id: int | None = None,
    ) -> list[TicketView]:
        """Newest first, keyset-paginated on the internal id."""
        stmt = self._with_customer().order_by(TicketRow.id.desc()).limit(limit)
        if statuses:
            stmt = stmt.where(TicketRow.status.in_(statuses))
        if team:
            stmt = stmt.where(TicketRow.team == team)
        if before_id is not None:
            stmt = stmt.where(TicketRow.id < before_id)
        async with self._sessions() as session:
            return [TicketView(r, c) for r, c in (await session.execute(stmt)).all()]

    async def claim_next(
        self, worker_id: str, *, now: datetime, visibility_timeout: timedelta
    ) -> TicketView | None:
        async with self._sessions.begin() as session:
            ref = await session.scalar(
                _CLAIM_SQL,
                {"now": now, "worker": worker_id, "stale_before": now - visibility_timeout},
            )
        return await self.get(ref) if ref else None

    async def update(self, ticket_ref: str, **values: Any) -> TicketView:
        async with self._sessions.begin() as session:
            result = await session.execute(
                update(TicketRow).where(TicketRow.ticket_ref == ticket_ref).values(**values)
            )
            if result.rowcount == 0:  # type: ignore[attr-defined]
                msg = f"Ticket {ticket_ref} not found"
                raise NotFoundError(msg)
        return await self.get(ticket_ref)
