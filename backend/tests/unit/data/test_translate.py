import json
import re
from collections import Counter

import pytest

from tests.unit.llm.fakes import FakeRouter
from triage.data.bitext import BitextRow
from triage.data.commerce import CommerceData
from triage.data.tickets import TicketBuildConfig, TicketBuilder, TicketRecord
from triage.data.translate import build_french_tickets, placeholders, select_sources
from triage.data.urgency import UrgencySignal
from triage.domain.taxonomy import INTENT_CATEGORY, Intent, Language
from triage.llm.client import LlmClient
from triage.llm.usage import InMemoryUsageRecorder

SOURCE = [
    ("where is order {{Order Number}}", Intent.TRACK_ORDER),
    ("I need the invoice{{Invoice Number}}", Intent.GET_INVOICE),
    ("subscribe me to the newsletter", Intent.NEWSLETTER_SUBSCRIPTION),
]


@pytest.fixture(scope="module")
def english(commerce: CommerceData) -> list[TicketRecord]:
    rows = [
        BitextRow(
            row_index=i,
            flags="B",
            instruction=text,
            category=INTENT_CATEGORY[intent],
            intent=intent,
            response="ok",
        )
        for i, (text, intent) in enumerate(SOURCE * 30)
    ]
    config = TicketBuildConfig(seed=5, pii_rate=0.6, escalation_rate=0.3)
    return TicketBuilder(commerce, config).build(rows)


def _fake_translator(messages: list[dict[str, str]]) -> str:
    """'Translates' by prefixing, keeping every placeholder: what a compliant model does."""
    template = messages[1]["content"]
    return json.dumps({"translation": f"[fr] {template}"})


def _french_builder(commerce: CommerceData) -> TicketBuilder:
    return TicketBuilder(commerce, TicketBuildConfig(seed=9), language=Language.FR)


def test_placeholders_counts_occurrences() -> None:
    assert placeholders("{{A}} and {{B}} and {{A}}") == Counter({"{{A}}": 2, "{{B}}": 1})


def test_select_sources_is_stratified_and_deterministic(english: list[TicketRecord]) -> None:
    chosen = select_sources(english, per_intent=4, seed=1)

    assert Counter(t.labels.intent for t in chosen) == {i: 4 for _, i in SOURCE}
    assert chosen == select_sources(english, per_intent=4, seed=1)


async def test_french_tickets_keep_labels_and_link_to_french_customers(
    commerce: CommerceData, english: list[TicketRecord]
) -> None:
    sources = select_sources(english, per_intent=10, seed=1)
    client = LlmClient(FakeRouter([_fake_translator]), InMemoryUsageRecorder())

    tickets, report = await build_french_tickets(client, sources, _french_builder(commerce))

    customers = {c.customer_ref: c for c in commerce.customers}
    orders = {o.order_number: o for o in commerce.orders}
    by_source = {s.source.row_index: s for s in sources}
    assert report.translated == len(tickets) > 0
    for ticket in tickets:
        original = by_source[ticket.source.row_index]
        assert ticket.ticket_id.startswith("TCK-FR-")
        assert ticket.language is Language.FR
        assert ticket.body.startswith("[fr] ")
        assert "{{" not in ticket.body
        assert customers[ticket.customer_ref].language is Language.FR
        assert ticket.labels.intent is original.labels.intent
        assert ticket.labels.urgency_signals == original.labels.urgency_signals
        assert [p.type for p in ticket.labels.pii] == [p.type for p in original.labels.pii]
        for span in ticket.labels.pii:
            assert span.value in ticket.body
        assert (ticket.order_number is None) == (original.order_number is None)
        if ticket.order_number:
            assert customers[ticket.customer_ref].id == orders[ticket.order_number].customer_id
        assert ticket.reference_response is None


async def test_translation_that_drops_placeholders_is_rejected(
    commerce: CommerceData, english: list[TicketRecord]
) -> None:
    source = next(t for t in english if "{{Order Number}}" in t.template)

    def drop_placeholders(messages: list[dict[str, str]]) -> str:
        return json.dumps({"translation": re.sub(r"\{\{[^}]+\}\}", "XXX", messages[1]["content"])})

    router = FakeRouter([drop_placeholders])
    client = LlmClient(router, InMemoryUsageRecorder())

    tickets, report = await build_french_tickets(client, [source], _french_builder(commerce))

    assert tickets == []
    assert report.rejected_placeholders == [source.ticket_id]
    assert len(router.calls) == 2  # one corrective retry
    assert "{{Order Number}}" in router.calls[1]["messages"][-1]["content"]


async def test_late_order_cue_links_to_a_late_french_order(commerce: CommerceData) -> None:
    builder = _french_builder(commerce)
    english_builder = TicketBuilder(commerce, TicketBuildConfig(seed=5, late_context_rate=1.0))
    rows = [
        BitextRow(
            row_index=i,
            flags="B",
            instruction="where is order {{Order Number}}",
            category=INTENT_CATEGORY[Intent.TRACK_ORDER],
            intent=Intent.TRACK_ORDER,
            response="ok",
        )
        for i in range(200)
    ]
    late_source = next(
        t
        for t in english_builder.build(rows)
        if UrgencySignal.LATE_ORDER in t.labels.urgency_signals
    )

    ticket = builder.build_translation(
        late_source,
        "ma commande {{Order Number}} devait arriver le {{Estimated Delivery Date}}",
        "TCK-FR-000001",
    )

    assert ticket is not None
    assert ticket.order_number is not None
    order = next(o for o in commerce.orders if o.order_number == ticket.order_number)
    assert order.is_late(commerce.config.reference_time)
    assert re.search(
        r"le \d{1,2} (janvier|février|mars|avril|mai|juin|juillet|août|septembre|"
        r"octobre|novembre|décembre)",
        ticket.body,
    )
