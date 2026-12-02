"""Deterministic generator for the simulated back office: customers, products, orders.

Order lifecycles are simulated against a fixed ``reference_time`` ("now" for the
dataset), so statuses and dates are always mutually consistent: e.g. a ``shipped``
order has ``paid_at < shipped_at <= reference_time`` and no ``delivered_at``.
A share of shipments is late (past their estimated delivery date), which gives the
agent realistic "where is my order?" situations.
"""

import random
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from faker import Faker
from pydantic import BaseModel, ConfigDict

from triage.data.company import (
    CARRIERS_BY_COUNTRY,
    CATALOG,
    CITIES_BY_COUNTRY,
    COUNTRY_BY_LANGUAGE,
    CURRENCY,
)
from triage.domain.commerce import OrderStatus, ProductCategory, RefundStatus, ShippingMethod
from triage.domain.taxonomy import Language

DEFAULT_SEED = 20261130
DEFAULT_REFERENCE_TIME = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)

_FAKER_LOCALE = {Language.EN: "en_IE", Language.FR: "fr_FR"}
_EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "mail.example")
_TRANSIT_DAYS = {ShippingMethod.STANDARD: 4, ShippingMethod.EXPRESS: 1}
_REFUND_REASONS = (
    "Item arrived damaged",
    "Wrong size",
    "Changed my mind",
    "Item not as described",
    "Received the wrong item",
)


@dataclass(frozen=True, slots=True)
class CommerceConfig:
    seed: int = DEFAULT_SEED
    reference_time: datetime = DEFAULT_REFERENCE_TIME
    n_customers: int = 2000
    fr_share: float = 0.4
    n_orders: int = 6000
    history_days: int = 180
    # Share of orders placed in the last `recent_days`: keeps enough in-flight orders
    # (paid / shipped / late / refund pending) for realistic support tickets.
    recent_share: float = 0.4
    recent_days: int = 14
    late_shipment_rate: float = 0.12
    cancellation_rate: float = 0.05
    return_rate: float = 0.08


class _Record(BaseModel):
    model_config = ConfigDict(frozen=True)


class CustomerRecord(_Record):
    id: int
    customer_ref: str
    full_name: str
    email: str
    phone: str
    language: Language
    address_line: str
    city: str
    postal_code: str
    country_code: str
    created_at: datetime


class ProductRecord(_Record):
    id: int
    sku: str
    name: str
    category: ProductCategory
    unit_price: Decimal
    currency: str


class OrderItemRecord(_Record):
    id: int
    order_id: int
    product_id: int
    quantity: int
    unit_price: Decimal


class RefundRecord(_Record):
    id: int
    refund_ref: str
    order_id: int
    status: RefundStatus
    amount: Decimal
    currency: str
    reason: str
    requested_at: datetime
    processed_at: datetime | None


class OrderRecord(_Record):
    id: int
    order_number: str
    customer_id: int
    status: OrderStatus
    currency: str
    total_amount: Decimal
    shipping_method: ShippingMethod
    shipping_address_line: str
    shipping_city: str
    shipping_postal_code: str
    shipping_country_code: str
    carrier: str | None
    tracking_number: str | None
    invoice_number: str | None
    created_at: datetime
    paid_at: datetime | None
    shipped_at: datetime | None
    estimated_delivery_date: date | None
    delivered_at: datetime | None
    cancelled_at: datetime | None

    def is_late(self, now: datetime) -> bool:
        """Shipped, not delivered, and past its estimated delivery date."""
        return (
            self.status is OrderStatus.SHIPPED
            and self.estimated_delivery_date is not None
            and self.estimated_delivery_date < now.date()
        )


@dataclass(frozen=True, slots=True)
class CommerceData:
    config: CommerceConfig
    customers: Sequence[CustomerRecord]
    products: Sequence[ProductRecord]
    orders: Sequence[OrderRecord]
    order_items: Sequence[OrderItemRecord]
    refunds: Sequence[RefundRecord]

    def customer_by_id(self) -> dict[int, CustomerRecord]:
        return {c.id: c for c in self.customers}


# --------------------------------------------------------------------------- customers


def _generate_customers(config: CommerceConfig, rng: random.Random) -> list[CustomerRecord]:
    fakers: dict[Language, Faker] = {}
    for language, locale in _FAKER_LOCALE.items():
        faker = Faker(locale)
        faker.seed_instance(config.seed + len(fakers))
        fakers[language] = faker

    customers: list[CustomerRecord] = []
    used_emails: set[str] = set()
    for idx in range(1, config.n_customers + 1):
        language = Language.FR if rng.random() < config.fr_share else Language.EN
        faker = fakers[language]
        first, last = faker.first_name(), faker.last_name()
        email = _unique_email(first, last, rng, used_emails)
        country = COUNTRY_BY_LANGUAGE[language]
        customers.append(
            CustomerRecord(
                id=idx,
                customer_ref=f"CUS-{idx:05d}",
                full_name=f"{first} {last}",
                email=email,
                phone=_phone(language, faker, rng),
                language=language,
                address_line=faker.street_address().replace("\n", ", "),
                city=rng.choice(CITIES_BY_COUNTRY[country]),
                postal_code=faker.postcode(),
                country_code=country,
                created_at=config.reference_time
                - timedelta(days=rng.uniform(config.history_days + 10, 900)),
            )
        )
    return customers


def _phone(language: Language, faker: Faker, rng: random.Random) -> str:
    if language is Language.FR:
        return str(faker.phone_number())
    # Faker's en_IE provider produces US-style numbers; build Irish mobile numbers instead.
    digits = "".join(rng.choice("0123456789") for _ in range(7))
    prefix = rng.choice(("083", "085", "086", "087", "089"))
    return f"{prefix} {digits[:3]} {digits[3:]}"


def _ascii_slug(text: str) -> str:
    """'Stéphanie O'Brien' -> 'stephanie.obrien' (accents folded, not dropped)."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return "".join(ch for ch in folded.lower() if ch.isalnum() or ch == ".")


def _unique_email(first: str, last: str, rng: random.Random, used: set[str]) -> str:
    local = _ascii_slug(f"{first}.{last}")
    domain = rng.choice(_EMAIL_DOMAINS)
    email = f"{local}@{domain}"
    suffix = 1
    while email in used:
        suffix += 1
        email = f"{local}{suffix}@{domain}"
    used.add(email)
    return email


# --------------------------------------------------------------------------- products


def _build_products() -> list[ProductRecord]:
    return [
        ProductRecord(
            id=idx,
            sku=item.sku,
            name=item.name,
            category=item.category,
            unit_price=item.unit_price,
            currency=CURRENCY,
        )
        for idx, item in enumerate(CATALOG, start=1)
    ]


# --------------------------------------------------------------------------- orders


@dataclass(slots=True)
class _Lifecycle:
    status: OrderStatus
    paid_at: datetime | None = None
    shipped_at: datetime | None = None
    estimated_delivery_date: date | None = None
    delivered_at: datetime | None = None
    cancelled_at: datetime | None = None


def _simulate_lifecycle(
    config: CommerceConfig, rng: random.Random, created_at: datetime, method: ShippingMethod
) -> _Lifecycle:
    now = config.reference_time
    paid_at = created_at + timedelta(minutes=rng.uniform(1, 30))
    if paid_at > now or (now - created_at < timedelta(days=2) and rng.random() < 0.1):
        return _Lifecycle(OrderStatus.PENDING_PAYMENT)

    if rng.random() < config.cancellation_rate:
        cancelled_at = paid_at + timedelta(hours=rng.uniform(1, 24))
        if cancelled_at <= now:
            return _Lifecycle(OrderStatus.CANCELLED, paid_at=paid_at, cancelled_at=cancelled_at)

    shipped_at = paid_at + timedelta(hours=rng.uniform(12, 48))
    if shipped_at > now:
        return _Lifecycle(OrderStatus.PAID, paid_at=paid_at)

    transit = _TRANSIT_DAYS[method]
    estimated = (shipped_at + timedelta(days=transit)).date()
    if rng.random() < config.late_shipment_rate:
        delivered_at = shipped_at + timedelta(days=transit + rng.uniform(3, 10))
    else:
        delivered_at = shipped_at + timedelta(days=transit * rng.uniform(0.6, 1.0))

    if delivered_at > now:
        return _Lifecycle(
            OrderStatus.SHIPPED,
            paid_at=paid_at,
            shipped_at=shipped_at,
            estimated_delivery_date=estimated,
        )
    return _Lifecycle(
        OrderStatus.DELIVERED,
        paid_at=paid_at,
        shipped_at=shipped_at,
        estimated_delivery_date=estimated,
        delivered_at=delivered_at,
    )


def _digits(rng: random.Random, n: int) -> str:
    return "".join(rng.choice("0123456789") for _ in range(n))


def _tracking_number(carrier: str, rng: random.Random) -> str:
    match carrier:
        case "An Post":
            return f"CE{_digits(rng, 9)}IE"
        case "Colissimo":
            return f"6A{_digits(rng, 11)}"
        case "Chronopost":
            return f"XY{_digits(rng, 9)}FR"
        case _:
            return _digits(rng, 14)


def _generate_orders(
    config: CommerceConfig,
    rng: random.Random,
    customers: Sequence[CustomerRecord],
    products: Sequence[ProductRecord],
) -> tuple[list[OrderRecord], list[OrderItemRecord], list[RefundRecord]]:
    now = config.reference_time
    # Heavy-tailed activity: a few customers order a lot, most order rarely.
    weights = [rng.paretovariate(1.5) for _ in customers]
    buyers = rng.choices(customers, weights=weights, k=config.n_orders)

    def order_age_seconds() -> float:
        horizon = config.recent_days if rng.random() < config.recent_share else config.history_days
        return rng.uniform(3600, horizon * 86400)

    created = sorted(now - timedelta(seconds=order_age_seconds()) for _ in buyers)

    orders: list[OrderRecord] = []
    items: list[OrderItemRecord] = []
    refunds: list[RefundRecord] = []
    invoice_seq = 0
    for order_id, (customer, created_at) in enumerate(zip(buyers, created, strict=True), start=1):
        method = ShippingMethod.EXPRESS if rng.random() < 0.2 else ShippingMethod.STANDARD
        life = _simulate_lifecycle(config, rng, created_at, method)

        lines: list[OrderItemRecord] = []
        for product in rng.sample(list(products), k=rng.choice((1, 1, 1, 2, 2, 3, 4))):
            quantity = rng.choice((1, 1, 1, 1, 2, 3))
            lines.append(
                OrderItemRecord(
                    id=len(items) + len(lines) + 1,
                    order_id=order_id,
                    product_id=product.id,
                    quantity=quantity,
                    unit_price=product.unit_price,
                )
            )
        total = sum((line.unit_price * line.quantity for line in lines), Decimal("0.00"))

        invoice_number = None
        if life.paid_at is not None:
            invoice_seq += 1
            invoice_number = f"INV-{life.paid_at.year}-{invoice_seq:06d}"

        carrier = tracking = None
        if life.shipped_at is not None:
            carrier = rng.choice(CARRIERS_BY_COUNTRY[customer.country_code])
            tracking = _tracking_number(carrier, rng)

        status = life.status
        if status is OrderStatus.DELIVERED and rng.random() < config.return_rate:
            refund, status = _simulate_return(config, rng, order_id, len(refunds) + 1, life, lines)
            if refund is not None:
                refunds.append(refund)

        orders.append(
            OrderRecord(
                id=order_id,
                order_number=f"ORD-{100000 + order_id}",
                customer_id=customer.id,
                status=status,
                currency=CURRENCY,
                total_amount=total,
                shipping_method=method,
                shipping_address_line=customer.address_line,
                shipping_city=customer.city,
                shipping_postal_code=customer.postal_code,
                shipping_country_code=customer.country_code,
                carrier=carrier,
                tracking_number=tracking,
                invoice_number=invoice_number,
                created_at=created_at,
                paid_at=life.paid_at,
                shipped_at=life.shipped_at,
                estimated_delivery_date=life.estimated_delivery_date,
                delivered_at=life.delivered_at,
                cancelled_at=life.cancelled_at,
            )
        )
        items.extend(lines)
    return orders, items, refunds


def _simulate_return(
    config: CommerceConfig,
    rng: random.Random,
    order_id: int,
    refund_id: int,
    life: _Lifecycle,
    lines: Sequence[OrderItemRecord],
) -> tuple[RefundRecord | None, OrderStatus]:
    """Return request after delivery -> refund requested / paid / rejected."""
    assert life.delivered_at is not None  # noqa: S101 - only called for delivered orders
    now = config.reference_time
    requested_at = life.delivered_at + timedelta(days=rng.uniform(1, 14))
    if requested_at > now:
        return None, OrderStatus.DELIVERED

    line = rng.choice(list(lines))
    amount = line.unit_price * line.quantity
    processed_at: datetime | None = requested_at + timedelta(days=rng.uniform(2, 7))
    if processed_at is None or processed_at > now:  # still being processed
        status, order_status, processed_at = (
            RefundStatus.REQUESTED,
            OrderStatus.RETURN_REQUESTED,
            None,
        )
    elif rng.random() < 0.15:
        status, order_status = RefundStatus.REJECTED, OrderStatus.DELIVERED
    else:
        status, order_status = RefundStatus.PAID, OrderStatus.REFUNDED

    refund = RefundRecord(
        id=refund_id,
        refund_ref=f"RFD-{refund_id:06d}",
        order_id=order_id,
        status=status,
        amount=amount,
        currency=CURRENCY,
        reason=rng.choice(_REFUND_REASONS),
        requested_at=requested_at,
        processed_at=processed_at,
    )
    return refund, order_status


# --------------------------------------------------------------------------- entry point


def generate_commerce(config: CommerceConfig | None = None) -> CommerceData:
    config = config or CommerceConfig()
    rng = random.Random(config.seed)
    customers = _generate_customers(config, rng)
    products = _build_products()
    orders, items, refunds = _generate_orders(config, rng, customers, products)
    return CommerceData(
        config=config,
        customers=customers,
        products=products,
        orders=orders,
        order_items=items,
        refunds=refunds,
    )
