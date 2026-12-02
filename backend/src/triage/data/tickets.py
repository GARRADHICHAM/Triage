"""Turn Bitext rows into realistic, fully labelled support tickets.

For each source row the builder:
1. links the ticket to a customer and, when relevant, to an order whose state fits the
   intent (e.g. ``track_order`` -> a shipped or late order, ``track_refund`` -> an order
   with a refund in progress);
2. optionally appends controlled cues: late-order context, escalation or calm phrases,
   and personal data (phone, email, name, address);
3. fills every ``{{Placeholder}}`` with the linked synthetic data;
4. records ground-truth labels: category, intent, urgency (+ the signals behind it),
   the exact personal data present in the text, and the order the ticket is about.

The template (text *with* placeholders) is kept so the French subset can be produced
later by translating the template and filling it with French customers' data.
"""

import random
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from triage.data.bitext import BitextRow
from triage.data.commerce import CommerceData, CustomerRecord, OrderRecord
from triage.data.company import COMPANY_NAME, COUNTRY_NAME, CURRENCY_SYMBOL, SUPPORT
from triage.data.urgency import UrgencySignal, compute_urgency
from triage.domain.commerce import OrderStatus
from triage.domain.taxonomy import INTENT_CATEGORY, Category, Intent, Language, PiiType, Urgency
from triage.errors import DatasetError

_PLACEHOLDER: Final = re.compile(r"\{\{([^{}]+)\}\}")

# Placeholders whose value only makes sense with a linked order.
ORDER_PLACEHOLDERS: Final = frozenset({"Order Number", "Invoice Number", "Refund Amount"})

PII_PLACEHOLDERS: Final[Mapping[str, PiiType]] = {
    "Person Name": PiiType.PERSON,  # Bitext uses it for "the invoice from <name>"
    "Customer Name": PiiType.PERSON,
    "Customer Email": PiiType.EMAIL,
    "Customer Phone": PiiType.PHONE,
    "Customer Address": PiiType.ADDRESS,
}

# Intents that are about a specific order, and the order states that fit them (in order
# of preference). Picking a consistent order is what makes agent answers verifiable.
ORDER_STATUS_PREFERENCE: Final[Mapping[Intent, tuple[OrderStatus, ...]]] = {
    Intent.TRACK_ORDER: (OrderStatus.SHIPPED, OrderStatus.DELIVERED, OrderStatus.PAID),
    Intent.CANCEL_ORDER: (OrderStatus.PAID, OrderStatus.PENDING_PAYMENT, OrderStatus.SHIPPED),
    Intent.CHANGE_ORDER: (OrderStatus.PAID, OrderStatus.PENDING_PAYMENT),
    Intent.CHANGE_SHIPPING_ADDRESS: (
        OrderStatus.PAID,
        OrderStatus.PENDING_PAYMENT,
        OrderStatus.SHIPPED,
    ),
    Intent.GET_REFUND: (OrderStatus.DELIVERED, OrderStatus.RETURN_REQUESTED),
    Intent.TRACK_REFUND: (OrderStatus.RETURN_REQUESTED, OrderStatus.REFUNDED),
    Intent.GET_INVOICE: (OrderStatus.DELIVERED, OrderStatus.SHIPPED, OrderStatus.PAID),
    Intent.CHECK_INVOICE: (OrderStatus.DELIVERED, OrderStatus.SHIPPED, OrderStatus.PAID),
    Intent.PAYMENT_ISSUE: (OrderStatus.PENDING_PAYMENT, OrderStatus.PAID),
    Intent.COMPLAINT: (OrderStatus.DELIVERED, OrderStatus.SHIPPED),
    Intent.DELIVERY_PERIOD: (OrderStatus.PAID, OrderStatus.SHIPPED),
    Intent.CHECK_CANCELLATION_FEE: (OrderStatus.PAID,),
}
_LATE_CONTEXT_INTENTS: Final = frozenset(
    {Intent.TRACK_ORDER, Intent.COMPLAINT, Intent.DELIVERY_PERIOD, Intent.CANCEL_ORDER}
)

LATE_ORDER_PHRASES: Final = (
    "It was supposed to arrive on {{Estimated Delivery Date}} and it still hasn't.",
    "The estimated delivery date was {{Estimated Delivery Date}}, so it's late.",
    "I was told it would be delivered by {{Estimated Delivery Date}}.",
)
ESCALATION_PHRASES: Final = (
    "This is the third time I'm contacting you about this.",
    "I need an answer today, please.",
    "Please treat this as urgent.",
    "I've been waiting for days and nobody has replied.",
    "If this isn't sorted out quickly I'll have to dispute the charge with my bank.",
)
CALM_PHRASES: Final = (
    "No rush, whenever you get a chance.",
    "Just asking out of curiosity, it's not urgent.",
    "Thanks in advance, take your time.",
)
PII_PHRASES: Final = (
    "You can reach me at {{Customer Phone}}.",
    "My email address is {{Customer Email}}.",
    "My name is {{Customer Name}}.",
    "My address is {{Customer Address}}.",
    "Please call me back on {{Customer Phone}}, thanks.",
)

_ACCOUNT_TYPES: Final = ("Premium", "Standard", "Business", "Gold", "Free")
_ACCOUNT_CATEGORIES: Final = ("Pro", "Basic", "Family", "Student")


class Channel(StrEnum):
    EMAIL = "email"
    WEB_FORM = "web_form"
    CHAT = "chat"


class PiiSpan(BaseModel):
    model_config = ConfigDict(frozen=True)

    type: PiiType
    value: str


class TicketLabels(BaseModel):
    model_config = ConfigDict(frozen=True)

    category: Category
    intent: Intent
    urgency: Urgency
    urgency_signals: list[UrgencySignal]
    pii: list[PiiSpan]


class TicketSource(BaseModel):
    model_config = ConfigDict(frozen=True)

    dataset: Literal["bitext"] = "bitext"
    row_index: int
    flags: str


class TicketRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    ticket_id: str
    created_at: datetime
    channel: Channel
    language: Language
    customer_ref: str
    customer_email: str
    order_number: str | None  # the order the ticket is about (may not be quoted in the body)
    template: str
    body: str
    labels: TicketLabels
    source: TicketSource
    # Bitext's generic answer, filled; a style reference only (None for translated tickets)
    reference_response: str | None = None


@dataclass(frozen=True, slots=True)
class TicketBuildConfig:
    seed: int
    escalation_rate: float = 0.12
    calm_rate: float = 0.06
    pii_rate: float = 0.25
    late_context_rate: float = 0.7
    ticket_window_days: int = 14


def fill_placeholders(template: str, values: Mapping[str, str]) -> tuple[str, list[str]]:
    """Replace ``{{Key}}`` with ``values[Key]``. Returns the text and the keys used, in order.

    Adds a space when a placeholder is glued to a preceding word ("invoice{{Invoice Number}}").
    Raises ``DatasetError`` on an unknown key: a ticket must never keep a raw placeholder.
    """
    used: list[str] = []

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            msg = f"No value for placeholder {{{{{key}}}}} in: {template!r}"
            raise DatasetError(msg)
        used.append(key)
        start = match.start()
        glue = " " if start > 0 and template[start - 1].isalnum() else ""
        return glue + values[key]

    return _PLACEHOLDER.sub(replace, template), used


def fill_response(template: str, values: Mapping[str, str]) -> str:
    """Best-effort fill for Bitext reference answers (hundreds of rare placeholders).

    Known keys get real values; unknown ones degrade to their label ("{{Settings}}" ->
    "Settings"). Nested placeholders are resolved innermost-first.
    """
    text = template
    for _ in range(3):
        text, count = _PLACEHOLDER.subn(lambda m: values.get(m.group(1), m.group(1)), text)
        if count == 0:
            break
    text = text.replace("{{", "").replace("}}", "")
    return re.sub(r"[ \t]{2,}", " ", text)


_FR_MONTHS: Final = (
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)


def _format_date(value: date, language: Language = Language.EN) -> str:
    if language is Language.FR:
        return f"{value.day} {_FR_MONTHS[value.month - 1]}"
    return f"{value:%B} {value.day}"


def _join(parts: Sequence[str]) -> str:
    text = parts[0].rstrip()
    for part in parts[1:]:
        if text and (text[-1].isalnum() or text.endswith("}}")):
            text += "."
        text += " " + part
    return text


class TicketBuilder:
    def __init__(
        self, commerce: CommerceData, config: TicketBuildConfig, language: Language = Language.EN
    ) -> None:
        self._config = config
        self._language = language
        self._now = commerce.config.reference_time
        self._rng = random.Random(config.seed)
        self._customers = commerce.customer_by_id()
        self._refund_amount = {r.order_id: r.amount for r in commerce.refunds}

        # Tickets are linked to customers (and their orders) who speak the ticket's language.
        ids = {c.id for c in commerce.customers if c.language is language}
        self._pool_customers = [c for c in commerce.customers if c.id in ids]
        self._pool_orders = [o for o in commerce.orders if o.customer_id in ids]
        self._by_status: dict[OrderStatus, list[OrderRecord]] = defaultdict(list)
        for order in self._pool_orders:
            self._by_status[order.status].append(order)
        self._late = [o for o in self._pool_orders if o.is_late(self._now)]
        self._invoiced = [o for o in self._pool_orders if o.invoice_number]
        if not self._pool_customers or not self._pool_orders:
            msg = f"Commerce data has no {language.value} customers with orders"
            raise DatasetError(msg)

    def build(self, rows: Sequence[BitextRow]) -> list[TicketRecord]:
        return [self._build_one(f"TCK-{i:06d}", row) for i, row in enumerate(rows, start=1)]

    # ------------------------------------------------------------------ internals

    def _pick_order(self, intent: Intent, *, needs_invoice: bool) -> OrderRecord:
        order = self._pick_order_for_intent(intent)
        if needs_invoice and order.invoice_number is None:
            order = self._rng.choice(self._invoiced)
        return order

    def _pick_order_for_intent(self, intent: Intent) -> OrderRecord:
        rng = self._rng
        if intent is Intent.TRACK_ORDER and self._late and rng.random() < 0.35:
            return rng.choice(self._late)
        preferences = ORDER_STATUS_PREFERENCE.get(intent, ())
        for status in rng.sample(preferences, len(preferences)):
            if pool := self._by_status.get(status):
                return rng.choice(pool)
        return rng.choice(self._pool_orders)

    def _values(self, customer: CustomerRecord, order: OrderRecord | None) -> dict[str, str]:
        rng = self._rng
        values = {
            "Customer Name": customer.full_name,
            "Person Name": customer.full_name,
            "Customer Email": customer.email,
            "Customer Phone": customer.phone,
            "Customer Address": f"{customer.address_line}, {customer.postal_code} {customer.city}",
            "Delivery City": customer.city,
            "Delivery Country": COUNTRY_NAME[customer.country_code],
            "Account Type": rng.choice(_ACCOUNT_TYPES),
            "Account Category": rng.choice(_ACCOUNT_CATEGORIES),
            "Currency Symbol": CURRENCY_SYMBOL,
        }
        if order is not None:
            values["Order Number"] = order.order_number
            values["Refund Amount"] = f"{self._refund_amount.get(order.id, order.total_amount):.2f}"
            if order.invoice_number:
                values["Invoice Number"] = order.invoice_number
            if order.estimated_delivery_date:
                values["Estimated Delivery Date"] = _format_date(
                    order.estimated_delivery_date, self._language
                )
        return values

    def _response_values(
        self, values: Mapping[str, str], customer: CustomerRecord, order: OrderRecord | None
    ) -> dict[str, str]:
        first, _, last = customer.full_name.partition(" ")
        return {
            **values,
            "Client First Name": first,
            "Client Last Name": last or first,
            "Client Name": customer.full_name,
            "Client Full Name": customer.full_name,
            "Salutation": "",
            "Company Name": COMPANY_NAME,
            "Website URL": SUPPORT["website"],
            "Customer Support Email": SUPPORT["email"],
            "Customer Support Phone Number": SUPPORT["phone"],
            "Customer Support Hours": SUPPORT["hours"],
            "Tracking Number": (order.tracking_number if order else None) or "your tracking number",
            "Order Status": order.status.value.replace("_", " ") if order else "current status",
        }

    def _created_at(self, order: OrderRecord | None, after: date | None) -> datetime:
        lower = self._now - timedelta(days=self._config.ticket_window_days)
        if order is not None:
            lower = max(lower, order.created_at + timedelta(hours=1))
        if after is not None:
            lower = max(
                lower, datetime.combine(after + timedelta(days=1), time(9), self._now.tzinfo)
            )
        if lower >= self._now:
            lower = self._now - timedelta(hours=1)
        span = (self._now - lower).total_seconds()
        return lower + timedelta(seconds=self._rng.uniform(0, span))

    def _build_one(self, ticket_id: str, row: BitextRow) -> TicketRecord:
        rng, cfg = self._rng, self._config
        needs_order = row.intent in ORDER_STATUS_PREFERENCE or any(
            f"{{{{{key}}}}}" in row.instruction for key in ORDER_PLACEHOLDERS
        )
        needs_invoice = "{{Invoice Number}}" in row.instruction
        order = self._pick_order(row.intent, needs_invoice=needs_invoice) if needs_order else None
        customer = self._customers[order.customer_id] if order else rng.choice(self._pool_customers)

        signals: set[UrgencySignal] = set()
        if row.is_offensive:
            signals.add(UrgencySignal.OFFENSIVE_LANGUAGE)
        parts = [row.instruction]
        late_after: date | None = None
        if (
            order is not None
            and row.intent in _LATE_CONTEXT_INTENTS
            and order.is_late(self._now)
            and rng.random() < cfg.late_context_rate
        ):
            parts.append(rng.choice(LATE_ORDER_PHRASES))
            signals.add(UrgencySignal.LATE_ORDER)
            late_after = order.estimated_delivery_date
        draw = rng.random()
        if draw < cfg.escalation_rate:
            parts.append(rng.choice(ESCALATION_PHRASES))
            signals.add(UrgencySignal.ESCALATION)
        elif not signals and draw < cfg.escalation_rate + cfg.calm_rate:
            # Calm phrases only on otherwise neutral tickets: "no rush" next to an insult
            # or a late-delivery complaint would make the label contradictory.
            parts.append(rng.choice(CALM_PHRASES))
            signals.add(UrgencySignal.CALM)
        if rng.random() < cfg.pii_rate:
            parts.append(rng.choice(PII_PHRASES))

        template = _join(parts)
        values = self._values(customer, order)
        channel = rng.choices(list(Channel), weights=(5, 3, 2))[0]
        return self._materialize(
            ticket_id=ticket_id,
            template=template,
            values=values,
            intent=row.intent,
            signals=signals,
            customer=customer,
            order=order,
            created_at=self._created_at(order, late_after),
            channel=channel,
            source=TicketSource(row_index=row.row_index, flags=row.flags),
            reference_response=fill_response(
                row.response, self._response_values(values, customer, order)
            ),
        )

    def _materialize(
        self,
        *,
        ticket_id: str,
        template: str,
        values: Mapping[str, str],
        intent: Intent,
        signals: set[UrgencySignal],
        customer: CustomerRecord,
        order: OrderRecord | None,
        created_at: datetime,
        channel: Channel,
        source: TicketSource,
        reference_response: str | None,
    ) -> TicketRecord:
        body, used = fill_placeholders(template, values)
        pii: list[PiiSpan] = []
        for key in used:
            if key in PII_PLACEHOLDERS:
                span = PiiSpan(type=PII_PLACEHOLDERS[key], value=values[key])
                if span not in pii:
                    pii.append(span)
        return TicketRecord(
            ticket_id=ticket_id,
            created_at=created_at,
            channel=channel,
            language=self._language,
            customer_ref=customer.customer_ref,
            customer_email=customer.email,
            order_number=order.order_number if order else None,
            template=template,
            body=body,
            labels=TicketLabels(
                category=INTENT_CATEGORY[intent],
                intent=intent,
                urgency=compute_urgency(intent, frozenset(signals)),
                urgency_signals=sorted(signals),
                pii=pii,
            ),
            source=source,
            reference_response=reference_response,
        )

    def build_translation(
        self, original: TicketRecord, template: str, ticket_id: str
    ) -> TicketRecord | None:
        """Re-materialise a translated template for this builder's language.

        The ticket keeps the original's intent, signals and cues (they are in the template),
        but is linked to a customer and order of the target language whose state fits it.
        Returns None when no fitting order exists (e.g. a late-order cue with no late order).
        """
        intent = original.labels.intent
        signals = set(original.labels.urgency_signals)
        late = UrgencySignal.LATE_ORDER in signals
        order: OrderRecord | None = None
        if late:
            if not self._late:
                return None
            order = self._rng.choice(self._late)
        elif original.order_number is not None:
            order = self._pick_order(intent, needs_invoice="{{Invoice Number}}" in template)
        customer = (
            self._customers[order.customer_id] if order else self._rng.choice(self._pool_customers)
        )
        return self._materialize(
            ticket_id=ticket_id,
            template=template,
            values=self._values(customer, order),
            intent=intent,
            signals=signals,
            customer=customer,
            order=order,
            created_at=self._created_at(
                order, order.estimated_delivery_date if late and order else None
            ),
            channel=original.channel,
            source=original.source,
            reference_response=None,
        )
