from collections.abc import Sequence

import pytest

from triage.data.bitext import BitextRow
from triage.data.commerce import CommerceData
from triage.data.tickets import (
    ORDER_STATUS_PREFERENCE,
    TicketBuildConfig,
    TicketBuilder,
    TicketRecord,
    fill_placeholders,
    fill_response,
)
from triage.data.urgency import compute_urgency
from triage.domain.taxonomy import INTENT_CATEGORY, Intent, Language
from triage.errors import DatasetError

SOURCE = [
    ("where is order {{Order Number}}", "track_order", "BL"),
    ("i need my invoice{{Invoice Number}}", "get_invoice", "BL"),
    ("see bill from {{Person Name}}", "check_invoice", "BL"),
    ("I expect a refund of {{Currency Symbol}}{{Refund Amount}}", "get_refund", "BL"),
    ("can I get it shipped to {{Delivery City}}, {{Delivery Country}}?", "delivery_options", "BL"),
    ("cancel my {{Account Type}} account", "delete_account", "BL"),
    ("this damn payment keeps failing", "payment_issue", "BLW"),
    ("how do I sign up for the newsletter", "newsletter_subscription", "B"),
]


def _rows(n_copies: int = 40) -> list[BitextRow]:
    rows = []
    for copy in range(n_copies):
        for i, (text, intent, flags) in enumerate(SOURCE):
            rows.append(
                BitextRow(
                    row_index=copy * len(SOURCE) + i,
                    flags=flags,
                    instruction=text,
                    category=INTENT_CATEGORY[Intent(intent)],
                    intent=Intent(intent),
                    response="Hi {{Client First Name}}, see {{Website URL}} or {{Rare Thing}}.",
                )
            )
    return rows


@pytest.fixture(scope="module")
def tickets(commerce: CommerceData) -> list[TicketRecord]:
    return TicketBuilder(commerce, TicketBuildConfig(seed=3)).build(_rows())


def _by_intent(tickets: Sequence[TicketRecord], intent: Intent) -> list[TicketRecord]:
    return [t for t in tickets if t.labels.intent is intent]


# ---------------------------------------------------------------- placeholder filling


def test_fill_placeholders_reports_used_keys_and_spaces_glued_words() -> None:
    text, used = fill_placeholders(
        "invoice{{Invoice Number}} for {{Name}}", {"Invoice Number": "INV-1", "Name": "Ann"}
    )

    assert text == "invoice INV-1 for Ann"
    assert used == ["Invoice Number", "Name"]


def test_fill_placeholders_refuses_unknown_keys() -> None:
    with pytest.raises(DatasetError, match="Mystery"):
        fill_placeholders("hello {{Mystery}}", {})


def test_fill_response_degrades_unknown_and_nested_placeholders() -> None:
    text = fill_response(
        "Go to {{Settings}} then {{Upgrade to {{Account Type}}}}.", {"Account Type": "Gold"}
    )

    assert text == "Go to Settings then Upgrade to Gold."


# ---------------------------------------------------------------- builder


def test_build_is_deterministic(commerce: CommerceData, tickets: list[TicketRecord]) -> None:
    again = TicketBuilder(commerce, TicketBuildConfig(seed=3)).build(_rows())

    assert again == tickets


def test_no_placeholder_survives(tickets: list[TicketRecord]) -> None:
    for t in tickets:
        assert "{{" not in t.body
        assert "}}" not in t.body
        assert t.reference_response is not None
        assert "{{" not in t.reference_response


def test_labels_are_consistent(tickets: list[TicketRecord]) -> None:
    for t in tickets:
        assert t.labels.category is INTENT_CATEGORY[t.labels.intent]
        assert t.labels.urgency is compute_urgency(
            t.labels.intent, frozenset(t.labels.urgency_signals)
        )
        assert t.language is Language.EN


def test_recorded_pii_appears_verbatim_in_body(tickets: list[TicketRecord]) -> None:
    with_pii = [t for t in tickets if t.labels.pii]

    assert with_pii, "expected some tickets with injected personal data"
    for t in with_pii:
        for span in t.labels.pii:
            assert span.value in t.body


def test_tickets_belong_to_the_order_owner(
    commerce: CommerceData, tickets: list[TicketRecord]
) -> None:
    orders = {o.order_number: o for o in commerce.orders}
    customers = commerce.customer_by_id()
    for t in tickets:
        if t.order_number:
            owner = customers[orders[t.order_number].customer_id]
            assert t.customer_ref == owner.customer_ref
            assert t.customer_email == owner.email
            assert owner.language is Language.EN


def test_quoted_order_and_invoice_numbers_are_real(
    commerce: CommerceData, tickets: list[TicketRecord]
) -> None:
    orders = {o.order_number: o for o in commerce.orders}
    for t in _by_intent(tickets, Intent.TRACK_ORDER):
        assert t.order_number
        assert t.order_number in t.body
    for t in _by_intent(tickets, Intent.GET_INVOICE):
        assert t.order_number
        invoice = orders[t.order_number].invoice_number
        assert invoice
        assert f"invoice {invoice}" in t.body


def test_orders_fit_the_intent_when_possible(
    commerce: CommerceData, tickets: list[TicketRecord]
) -> None:
    orders = {o.order_number: o for o in commerce.orders}
    track = _by_intent(tickets, Intent.TRACK_ORDER)
    fitting = [
        t
        for t in track
        if t.order_number
        and orders[t.order_number].status in ORDER_STATUS_PREFERENCE[Intent.TRACK_ORDER]
    ]

    assert len(fitting) == len(track)


def test_offensive_flag_raises_urgency(tickets: list[TicketRecord]) -> None:
    for t in _by_intent(tickets, Intent.PAYMENT_ISSUE):
        assert "offensive_language" in t.labels.urgency_signals


def test_tickets_have_no_order_when_not_about_one(tickets: list[TicketRecord]) -> None:
    for t in _by_intent(tickets, Intent.NEWSLETTER_SUBSCRIPTION):
        assert t.order_number is None


def test_created_at_is_within_the_window(
    commerce: CommerceData, tickets: list[TicketRecord]
) -> None:
    now = commerce.config.reference_time
    for t in tickets:
        assert t.created_at <= now
