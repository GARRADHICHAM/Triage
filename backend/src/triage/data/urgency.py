"""Rule-based urgency labels ("silver" labels).

The Bitext dataset has no urgency annotation and its texts contain no urgency cues.
Urgency is therefore derived from explicit, documented rules:

1. a base level per intent (e.g. a payment problem matters more than a newsletter question);
2. adjusted by signals: offensive language (Bitext flag ``W``), escalation phrases,
   a late order (+1 each), or a calm phrase (-1); clamped to [low, high].

Escalation/calm phrases and late-order context are injected by the ticket builder, so
every label can be traced back to a concrete cue in the ticket text.
"""

from enum import StrEnum
from typing import Final

from triage.domain.taxonomy import Intent, Urgency


class UrgencySignal(StrEnum):
    OFFENSIVE_LANGUAGE = "offensive_language"
    ESCALATION = "escalation"
    LATE_ORDER = "late_order"
    CALM = "calm"


_HIGH: Final = frozenset({Intent.PAYMENT_ISSUE, Intent.COMPLAINT})
_MEDIUM: Final = frozenset(
    {
        Intent.CANCEL_ORDER,
        Intent.CHANGE_ORDER,
        Intent.TRACK_ORDER,
        Intent.GET_REFUND,
        Intent.TRACK_REFUND,
        Intent.CHANGE_SHIPPING_ADDRESS,
        Intent.RECOVER_PASSWORD,
        Intent.REGISTRATION_PROBLEMS,
        Intent.GET_INVOICE,
        Intent.CONTACT_HUMAN_AGENT,
        Intent.DELETE_ACCOUNT,
    }
)

BASE_URGENCY: Final[dict[Intent, Urgency]] = {
    intent: Urgency.HIGH
    if intent in _HIGH
    else Urgency.MEDIUM
    if intent in _MEDIUM
    else Urgency.LOW
    for intent in Intent
}

_SIGNAL_DELTA: Final = {
    UrgencySignal.OFFENSIVE_LANGUAGE: 1,
    UrgencySignal.ESCALATION: 1,
    UrgencySignal.LATE_ORDER: 1,
    UrgencySignal.CALM: -1,
}


def compute_urgency(intent: Intent, signals: frozenset[UrgencySignal]) -> Urgency:
    rank = BASE_URGENCY[intent].rank + sum(_SIGNAL_DELTA[s] for s in signals)
    return Urgency.from_rank(rank)
