"""Public API models (request and response bodies). They are the frontend's contract:
TypeScript types are generated from the OpenAPI schema built from them."""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from triage.domain.taxonomy import Language
from triage.domain.tickets import Channel, TicketStatus
from triage.tickets.metrics import DailyPoint, MetricsSummary
from triage.tickets.repository import TicketView
from triage.tickets.service import TicketDetail

Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: Channel = Channel.EMAIL
    sender_email: Email
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)]
    language: Language | None = Field(default=None, description="Detected when omitted.")


class TicketOut(BaseModel):
    ticket_ref: str
    status: TicketStatus
    channel: Channel
    language: Language
    customer_ref: str | None
    sender_email: str
    created_at: datetime
    drafted_at: datetime | None
    closed_at: datetime | None
    intent: str | None
    category: str | None
    urgency: str | None
    team: str | None
    priority: str | None
    guardrail_decision: str | None
    classifier_source: str | None
    auto_resolved: bool | None
    review_action: str | None
    reviewed_by: str | None
    csat_score: int | None
    attempts: int
    last_error: str | None

    @classmethod
    def from_view(cls, view: TicketView) -> "TicketOut":
        r = view.row
        return cls(
            ticket_ref=r.ticket_ref,
            status=r.status,
            channel=r.channel,
            language=r.language,
            customer_ref=view.customer_ref,
            sender_email=r.sender_email,
            created_at=r.created_at,
            drafted_at=r.drafted_at,
            closed_at=r.closed_at,
            intent=r.intent,
            category=r.category,
            urgency=r.urgency,
            team=r.team,
            priority=r.priority,
            guardrail_decision=r.guardrail_decision,
            classifier_source=r.classifier_source,
            auto_resolved=r.auto_resolved,
            review_action=r.review_action,
            reviewed_by=r.reviewed_by,
            csat_score=r.csat_score,
            attempts=r.attempts,
            last_error=r.last_error,
        )


class TicketDetailOut(TicketOut):
    body: str
    final_reply: str | None
    csat_comment: str | None
    review: dict[str, Any] | None = Field(
        description="Draft, sources, orders and checks for the reviewer (awaiting review only)."
    )

    @classmethod
    def from_detail(cls, detail: TicketDetail) -> "TicketDetailOut":
        base = TicketOut.from_view(detail.ticket).model_dump()
        r = detail.ticket.row
        return cls(
            **base,
            body=r.body,
            final_reply=r.final_reply,
            csat_comment=r.csat_comment,
            review=detail.review_payload,
        )


class TicketList(BaseModel):
    items: list[TicketOut]
    next_cursor: str | None = Field(description="Pass as `cursor` to get the next page.")


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "edit", "reject"]
    reviewer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    reply: Annotated[str, StringConstraints(max_length=10_000)] | None = Field(
        default=None, description="Required for `edit`: the final text, exactly as sent."
    )


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: int = Field(ge=1, le=5)
    comment: Annotated[str, StringConstraints(max_length=1000)] | None = None


class MetricsSummaryOut(BaseModel):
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

    @classmethod
    def from_summary(cls, s: MetricsSummary) -> "MetricsSummaryOut":
        return cls(**{name: getattr(s, name) for name in cls.model_fields})


class DailyPointOut(BaseModel):
    day: date
    received: int
    sent: int
    auto_resolved: int
    auto_resolution_rate: float | None
    response_time_p50_s: float | None
    cost_usd: Decimal
    csat_avg: float | None

    @classmethod
    def from_point(cls, p: DailyPoint) -> "DailyPointOut":
        return cls(**{name: getattr(p, name) for name in cls.model_fields})
