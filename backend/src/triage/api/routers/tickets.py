"""Ticket endpoints: intake, listing, review, customer feedback."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Response, status
from pydantic import ValidationError

from triage.agent.graph import ReviewDecision
from triage.api.dependencies import get_ticket_service
from triage.api.schemas import (
    FeedbackIn,
    ReviewIn,
    TicketCreate,
    TicketDetailOut,
    TicketList,
    TicketOut,
)
from triage.domain.tickets import TicketStatus
from triage.errors import InvalidInputError
from triage.tickets.service import NewTicket, TicketService

router = APIRouter(prefix="/v1/tickets", tags=["tickets"])
Service = Annotated[TicketService, Depends(get_ticket_service)]


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"description": "Idempotent retry: the ticket already exists."}},
)
async def create_ticket(
    payload: TicketCreate,
    service: Service,
    response: Response,
    idempotency_key: Annotated[
        str | None, Header(max_length=128, description="Retry-safe submission key.")
    ] = None,
) -> TicketOut:
    """Queue a customer message. A worker processes it; poll the ticket for its status."""
    ticket, created = await service.submit(
        NewTicket(
            channel=payload.channel,
            sender_email=payload.sender_email,
            body=payload.body,
            language=payload.language,
            idempotency_key=idempotency_key,
        )
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return TicketOut.from_view(ticket)


@router.get("")
async def list_tickets(
    service: Service,
    status_: Annotated[list[TicketStatus] | None, Query(alias="status")] = None,
    team: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(pattern=r"^\d+$")] = None,
) -> TicketList:
    """Newest first. Filter e.g. `?status=awaiting_review&team=billing`."""
    views = await service.list(
        statuses=status_ or [], team=team, limit=limit, before_id=int(cursor) if cursor else None
    )
    next_cursor = str(views[-1].row.id) if len(views) == limit else None
    return TicketList(items=[TicketOut.from_view(v) for v in views], next_cursor=next_cursor)


@router.get("/{ticket_ref}")
async def get_ticket(ticket_ref: str, service: Service) -> TicketDetailOut:
    return TicketDetailOut.from_detail(await service.get(ticket_ref))


@router.post("/{ticket_ref}/review")
async def review_ticket(ticket_ref: str, payload: ReviewIn, service: Service) -> TicketDetailOut:
    """Approve the draft as is, send an edited reply, or close without reply."""
    try:
        decision = ReviewDecision(
            action=payload.action, reviewer=payload.reviewer, reply=payload.reply
        )
    except ValidationError as exc:
        raise InvalidInputError(exc.errors()[0]["msg"]) from exc
    await service.review(ticket_ref, decision)
    return TicketDetailOut.from_detail(await service.get(ticket_ref))


@router.post("/{ticket_ref}/feedback")
async def give_feedback(ticket_ref: str, payload: FeedbackIn, service: Service) -> TicketOut:
    """Customer satisfaction (1-5) after a reply was sent."""
    return TicketOut.from_view(await service.feedback(ticket_ref, payload.score, payload.comment))
