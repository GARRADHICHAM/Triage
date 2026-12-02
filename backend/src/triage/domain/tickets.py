"""Ticket lifecycle."""

from enum import StrEnum


class TicketStatus(StrEnum):
    QUEUED = "queued"  # waiting for a worker
    PROCESSING = "processing"  # a worker is running the agent
    AWAITING_REVIEW = "awaiting_review"  # draft (or no draft) waiting for a human
    SENT = "sent"  # reply sent (approved or edited)
    REJECTED = "rejected"  # closed without reply
    FAILED = "failed"  # the agent failed after every retry: a human must handle it


class Channel(StrEnum):
    EMAIL = "email"
    WEB_FORM = "web_form"
    CHAT = "chat"


OPEN_STATUSES = frozenset(
    {TicketStatus.QUEUED, TicketStatus.PROCESSING, TicketStatus.AWAITING_REVIEW}
)
