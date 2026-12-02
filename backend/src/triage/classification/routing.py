"""Routing: which team handles a ticket, with which priority, and whether to auto-draft.

A pure function of the classification and the guardrail decision, so it is trivially
testable and auditable (the reason is stored with the ticket).
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from triage.classification.types import Classification
from triage.domain.taxonomy import Category, Urgency
from triage.guardrails.pipeline import GuardrailDecision


class Team(StrEnum):
    ORDERS_DELIVERY = "orders_delivery"
    RETURNS_REFUNDS = "returns_refunds"
    BILLING = "billing"
    ACCOUNTS = "accounts"
    CUSTOMER_CARE = "customer_care"
    TRUST_SAFETY = "trust_safety"  # suspected manipulation, screening failures


class Priority(StrEnum):
    P1 = "p1"  # first response target: 2 business hours
    P2 = "p2"  # 8 business hours
    P3 = "p3"  # 1 business day


TEAM_BY_CATEGORY: Final[dict[Category, Team]] = {
    Category.ORDER: Team.ORDERS_DELIVERY,
    Category.DELIVERY: Team.ORDERS_DELIVERY,
    Category.SHIPPING: Team.ORDERS_DELIVERY,
    Category.REFUND: Team.RETURNS_REFUNDS,
    Category.CANCEL: Team.RETURNS_REFUNDS,
    Category.INVOICE: Team.BILLING,
    Category.PAYMENT: Team.BILLING,
    Category.ACCOUNT: Team.ACCOUNTS,
    Category.SUBSCRIPTION: Team.ACCOUNTS,
    Category.CONTACT: Team.CUSTOMER_CARE,
    Category.FEEDBACK: Team.CUSTOMER_CARE,
}

PRIORITY_BY_URGENCY: Final = {
    Urgency.HIGH: Priority.P1,
    Urgency.MEDIUM: Priority.P2,
    Urgency.LOW: Priority.P3,
}


@dataclass(frozen=True, slots=True)
class RoutingDecision:
    team: Team
    priority: Priority
    auto_draft: bool  # may the agent prepare a draft? (a human always reviews it)
    reason: str


def route(classification: Classification | None, guardrail: GuardrailDecision) -> RoutingDecision:
    if guardrail is GuardrailDecision.BLOCK_INJECTION:
        return RoutingDecision(Team.TRUST_SAFETY, Priority.P2, False, "suspected prompt injection")
    if guardrail is GuardrailDecision.OUT_OF_SCOPE:
        # The templated refusal is sent by the pipeline; a human can still take it over.
        return RoutingDecision(Team.CUSTOMER_CARE, Priority.P3, False, "out of scope")
    if guardrail is GuardrailDecision.NEEDS_REVIEW or classification is None:
        return RoutingDecision(Team.TRUST_SAFETY, Priority.P2, False, "screening unavailable")

    team = TEAM_BY_CATEGORY[classification.category]
    priority = PRIORITY_BY_URGENCY[classification.urgency]
    return RoutingDecision(
        team,
        priority,
        True,
        f"{classification.category.value} → {team.value}, urgency {classification.urgency.value}",
    )
