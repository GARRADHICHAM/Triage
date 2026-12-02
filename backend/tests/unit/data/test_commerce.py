from dataclasses import replace
from decimal import Decimal

from triage.data.commerce import CommerceConfig, CommerceData, generate_commerce
from triage.domain.commerce import OrderStatus, RefundStatus


def test_generation_is_deterministic(
    commerce_config: CommerceConfig, commerce: CommerceData
) -> None:
    again = generate_commerce(commerce_config)

    assert again.customers == commerce.customers
    assert again.orders == commerce.orders
    assert again.refunds == commerce.refunds


def test_different_seed_gives_different_data(
    commerce_config: CommerceConfig, commerce: CommerceData
) -> None:
    other = generate_commerce(replace(commerce_config, seed=commerce_config.seed + 1))

    assert other.customers != commerce.customers


def test_references_are_unique(commerce: CommerceData) -> None:
    for values in (
        [c.email for c in commerce.customers],
        [c.customer_ref for c in commerce.customers],
        [o.order_number for o in commerce.orders],
        [o.invoice_number for o in commerce.orders if o.invoice_number],
    ):
        assert len(values) == len(set(values))


def test_emails_are_ascii_with_reserved_domains(commerce: CommerceData) -> None:
    for customer in commerce.customers:
        local, domain = customer.email.split("@")
        assert customer.email.isascii()
        assert local
        assert "example" in domain


def test_order_totals_match_their_items(commerce: CommerceData) -> None:
    totals: dict[int, Decimal] = {}
    for item in commerce.order_items:
        totals[item.order_id] = (
            totals.get(item.order_id, Decimal(0)) + item.unit_price * item.quantity
        )

    for order in commerce.orders:
        assert order.total_amount == totals[order.id]


def test_order_lifecycles_are_consistent(commerce: CommerceData) -> None:
    now = commerce.config.reference_time
    for o in commerce.orders:
        timestamps = [t for t in (o.created_at, o.paid_at, o.shipped_at, o.delivered_at) if t]
        assert timestamps == sorted(timestamps), o.order_number
        assert all(t <= now for t in timestamps)

        match o.status:
            case OrderStatus.PENDING_PAYMENT:
                assert o.paid_at is None
                assert o.invoice_number is None
            case OrderStatus.PAID:
                assert o.paid_at
                assert o.shipped_at is None
            case OrderStatus.SHIPPED:
                assert o.shipped_at
                assert o.tracking_number
                assert o.delivered_at is None
            case OrderStatus.DELIVERED | OrderStatus.RETURN_REQUESTED | OrderStatus.REFUNDED:
                assert o.delivered_at
                assert o.tracking_number
            case OrderStatus.CANCELLED:
                assert o.cancelled_at
                assert o.shipped_at is None
        assert (o.invoice_number is None) == (o.paid_at is None)


def test_refunds_match_order_status(commerce: CommerceData) -> None:
    orders = {o.id: o for o in commerce.orders}
    for refund in commerce.refunds:
        order = orders[refund.order_id]
        assert Decimal(0) < refund.amount <= order.total_amount
        assert order.delivered_at
        assert refund.requested_at > order.delivered_at
        expected = {
            RefundStatus.REQUESTED: OrderStatus.RETURN_REQUESTED,
            RefundStatus.PAID: OrderStatus.REFUNDED,
            RefundStatus.REJECTED: OrderStatus.DELIVERED,
        }[refund.status]
        assert order.status is expected
        assert (refund.processed_at is None) == (refund.status is RefundStatus.REQUESTED)


def test_produces_in_flight_and_late_orders(commerce: CommerceData) -> None:
    now = commerce.config.reference_time
    statuses = {o.status for o in commerce.orders}

    assert {OrderStatus.PAID, OrderStatus.SHIPPED, OrderStatus.DELIVERED} <= statuses
    assert any(o.is_late(now) for o in commerce.orders)
