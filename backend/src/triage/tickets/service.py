"""Ticket use cases: submit, process (worker), review, feedback.

The ticket row mirrors what the agent decided (classification, routing, timestamps) so
that lists and dashboards never need to read LangGraph checkpoints.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from triage.agent.graph import ReviewDecision
from triage.agent.service import AgentSnapshot, TicketInput
from triage.domain.language import detect_language
from triage.domain.taxonomy import Language
from triage.domain.tickets import Channel, TicketStatus
from triage.errors import ConflictError, InvalidInputError
from triage.logging import get_logger
from triage.tickets.repository import TicketRepository, TicketView

logger = get_logger(__name__)


class AgentRunner(Protocol):
    async def run(self, ticket: TicketInput) -> AgentSnapshot: ...

    async def snapshot(self, ticket_ref: str) -> AgentSnapshot: ...

    async def review(self, ticket_ref: str, decision: ReviewDecision) -> AgentSnapshot: ...


@dataclass(frozen=True, slots=True)
class NewTicket:
    channel: Channel
    sender_email: str
    body: str
    language: Language | None = None
    idempotency_key: str | None = None
    ticket_ref: str | None = None  # imports keep their reference


@dataclass(frozen=True, slots=True)
class TicketDetail:
    ticket: TicketView
    review_payload: dict[str, Any] | None


def _iso(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class TicketService:
    def __init__(
        self,
        repository: TicketRepository,
        agent: AgentRunner,
        clock: Callable[[], datetime],
        *,
        max_attempts: int = 3,
        retry_base: timedelta = timedelta(seconds=10),
        visibility_timeout: timedelta = timedelta(minutes=10),
    ) -> None:
        self._repo = repository
        self._agent = agent
        self._clock = clock
        self._max_attempts = max_attempts
        self._retry_base = retry_base
        self._visibility_timeout = visibility_timeout

    async def submit(self, new: NewTicket) -> tuple[TicketView, bool]:
        body = new.body.strip()
        if not body:
            msg = "The ticket body is empty"
            raise InvalidInputError(msg)
        ticket, created = await self._repo.create(
            channel=new.channel,
            language=new.language or detect_language(body),
            sender_email=new.sender_email,
            body=body,
            now=self._clock(),
            idempotency_key=new.idempotency_key,
            ticket_ref=new.ticket_ref,
        )
        if created:
            logger.info(
                "ticket_queued",
                ticket_ref=ticket.row.ticket_ref,
                known_customer=bool(ticket.customer_ref),
            )
        return ticket, created

    async def list(
        self,
        *,
        statuses: Sequence[TicketStatus] = (),
        team: str | None = None,
        limit: int = 50,
        before_id: int | None = None,
    ) -> list[TicketView]:
        return await self._repo.list(statuses=statuses, team=team, limit=limit, before_id=before_id)

    async def get(self, ticket_ref: str) -> TicketDetail:
        ticket = await self._repo.get(ticket_ref)
        payload = None
        if ticket.row.status is TicketStatus.AWAITING_REVIEW:
            payload = (await self._agent.snapshot(ticket_ref)).review_payload
        return TicketDetail(ticket, payload)

    async def process_next(self, worker_id: str) -> TicketView | None:
        """Claim one ticket and run the agent up to the human review."""
        ticket = await self._repo.claim_next(
            worker_id, now=self._clock(), visibility_timeout=self._visibility_timeout
        )
        if ticket is None:
            return None
        row = ticket.row
        try:
            snapshot = await self._agent.run(
                TicketInput(row.ticket_ref, row.body, row.language, ticket.customer_ref)
            )
        except Exception as exc:
            return await self._handle_failure(ticket, exc)
        return await self._repo.update(row.ticket_ref, **self._fields_from_agent(snapshot))

    async def _handle_failure(self, ticket: TicketView, exc: Exception) -> TicketView:
        row = ticket.row
        error = f"{type(exc).__name__}: {exc}"[:500]
        if row.attempts >= self._max_attempts:
            logger.error(
                "ticket_failed", ticket_ref=row.ticket_ref, attempts=row.attempts, error=error
            )
            return await self._repo.update(
                row.ticket_ref,
                status=TicketStatus.FAILED,
                last_error=error,
                locked_at=None,
                locked_by=None,
                team="trust_safety",
            )
        delay = self._retry_base * (2 ** (row.attempts - 1))
        logger.warning(
            "ticket_retry",
            ticket_ref=row.ticket_ref,
            attempts=row.attempts,
            delay_s=delay.total_seconds(),
        )
        return await self._repo.update(
            row.ticket_ref,
            status=TicketStatus.QUEUED,
            available_at=self._clock() + delay,
            last_error=error,
            locked_at=None,
            locked_by=None,
        )

    @staticmethod
    def _fields_from_agent(snapshot: AgentSnapshot) -> dict[str, Any]:
        state = snapshot.state
        classification = state.get("classification") or {}
        routing = state.get("routing") or {}
        fields: dict[str, Any] = {
            "guardrail_decision": (state.get("guardrail") or {}).get("decision"),
            "intent": classification.get("intent"),
            "category": classification.get("category"),
            "urgency": classification.get("urgency"),
            "classifier_source": classification.get("source"),
            "team": routing.get("team"),
            "priority": routing.get("priority"),
            "drafted_at": _iso(state.get("drafted_at")),
            "locked_at": None,
            "locked_by": None,
            "last_error": None,
        }
        if snapshot.awaiting_review:
            fields["status"] = TicketStatus.AWAITING_REVIEW
        elif state.get("status") in (TicketStatus.SENT, TicketStatus.REJECTED):
            fields |= _outcome_fields(state)
        return fields

    async def review(self, ticket_ref: str, decision: ReviewDecision) -> TicketView:
        ticket = await self._repo.get(ticket_ref)
        if ticket.row.status is not TicketStatus.AWAITING_REVIEW:
            msg = f"Ticket {ticket_ref} is {ticket.row.status.value}, not awaiting review"
            raise ConflictError(msg)
        snapshot = await self._agent.review(ticket_ref, decision)
        return await self._repo.update(ticket_ref, **_outcome_fields(snapshot.state))

    async def feedback(self, ticket_ref: str, score: int, comment: str | None) -> TicketView:
        ticket = await self._repo.get(ticket_ref)
        if ticket.row.status is not TicketStatus.SENT:
            msg = "Feedback can only be given on a ticket that received a reply"
            raise ConflictError(msg)
        if ticket.row.csat_score is not None:
            msg = "Feedback was already given for this ticket"
            raise ConflictError(msg)
        return await self._repo.update(
            ticket_ref, csat_score=score, csat_comment=comment, csat_at=self._clock()
        )


def _outcome_fields(state: dict[str, Any]) -> dict[str, Any]:
    review = state.get("review") or {}
    return {
        "status": TicketStatus(state["status"]),
        "final_reply": state.get("final_reply"),
        "auto_resolved": state.get("auto_resolved"),
        "review_action": review.get("action"),
        "reviewed_by": review.get("reviewer"),
        "closed_at": _iso(state.get("closed_at")),
    }
