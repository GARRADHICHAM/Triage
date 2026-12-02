import pytest

from triage.data.urgency import BASE_URGENCY, UrgencySignal, compute_urgency
from triage.domain.taxonomy import Intent, Urgency

S = UrgencySignal


def test_every_intent_has_a_base_urgency() -> None:
    assert set(BASE_URGENCY) == set(Intent)


@pytest.mark.parametrize(
    ("intent", "signals", "expected"),
    [
        (Intent.NEWSLETTER_SUBSCRIPTION, set(), Urgency.LOW),
        (Intent.TRACK_ORDER, set(), Urgency.MEDIUM),
        (Intent.PAYMENT_ISSUE, set(), Urgency.HIGH),
        (Intent.TRACK_ORDER, {S.LATE_ORDER}, Urgency.HIGH),
        (Intent.REVIEW, {S.ESCALATION}, Urgency.MEDIUM),
        (Intent.REVIEW, {S.ESCALATION, S.OFFENSIVE_LANGUAGE}, Urgency.HIGH),
        (Intent.TRACK_ORDER, {S.CALM}, Urgency.LOW),
        # clamped at both ends
        (Intent.PAYMENT_ISSUE, {S.ESCALATION, S.LATE_ORDER}, Urgency.HIGH),
        (Intent.NEWSLETTER_SUBSCRIPTION, {S.CALM}, Urgency.LOW),
    ],
)
def test_compute_urgency(intent: Intent, signals: set[UrgencySignal], expected: Urgency) -> None:
    assert compute_urgency(intent, frozenset(signals)) is expected
