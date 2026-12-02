"""Read-only order lookup, scoped to the customer who wrote the ticket.

Security properties (enforced here, not left to the LLM):
- only orders belonging to the ticket's customer are ever returned: an order number
  quoted in the ticket that belongs to someone else is reported as "not found";
- the view contains no personal data (no name, e-mail, phone or street address): the LLM
  needs statuses, dates and amounts, not identities;
- there is no write operation: refunds, cancellations and address changes are done by
  the human team.
"""

import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Final, Protocol

from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from triage.db.models import Customer, Order, OrderItem, Refund
from triage.domain.commerce import OrderStatus, RefundStatus

ORDER_NUMBER: Final = re.compile(r"\bORD-\d{6}\b")
RECENT_ORDERS: Final = 3
MAX_ORDERS: Final = 6
REFUND_LOOKBACK: Final = timedelta(days=60)
# Orders a customer is likely to write about even if they are not the latest ones.
_OPEN_STATUSES: Final = (
    OrderStatus.PENDING_PAYMENT,
    OrderStatus.PAID,
    OrderStatus.SHIPPED,
    OrderStatus.RETURN_REQUESTED,
)


class OrderItemView(BaseModel):
    name: str
    quantity: int
    unit_price: Decimal


class RefundView(BaseModel):
    status: RefundStatus
    amount: Decimal
    requested_at: datetime
    processed_at: datetime | None


class OrderView(BaseModel):
    order_number: str
    status: OrderStatus
    created_at: datetime
    paid_at: datetime | None
    shipped_at: datetime | None
    carrier: str | None
    tracking_number: str | None
    shipping_method: str
    estimated_delivery_date: date | None
    delivered_at: datetime | None
    cancelled_at: datetime | None
    total_amount: Decimal
    currency: str
    invoice_number: str | None
    items: list[OrderItemView]
    refunds: list[RefundView]

    def days_late(self, today: date) -> int:
        if (
            self.status is OrderStatus.SHIPPED
            and self.estimated_delivery_date
            and self.estimated_delivery_date < today
        ):
            return (today - self.estimated_delivery_date).days
        return 0


class OrderContext(BaseModel):
    orders: list[OrderView]
    not_found: list[str]  # quoted numbers that do not belong to this customer (or don't exist)


class OrderLookup(Protocol):
    async def for_customer(
        self, customer_ref: str, mentioned: Sequence[str], *, now: datetime
    ) -> OrderContext: ...


def mentioned_order_numbers(text: str) -> list[str]:
    return list(dict.fromkeys(ORDER_NUMBER.findall(text)))


def _view(order: Order) -> OrderView:
    return OrderView(
        order_number=order.order_number,
        status=order.status,
        created_at=order.created_at,
        paid_at=order.paid_at,
        shipped_at=order.shipped_at,
        carrier=order.carrier,
        tracking_number=order.tracking_number,
        shipping_method=order.shipping_method.value,
        estimated_delivery_date=order.estimated_delivery_date,
        delivered_at=order.delivered_at,
        cancelled_at=order.cancelled_at,
        total_amount=order.total_amount,
        currency=order.currency,
        invoice_number=order.invoice_number,
        items=[
            OrderItemView(name=i.product.name, quantity=i.quantity, unit_price=i.unit_price)
            for i in order.items
        ],
        refunds=[
            RefundView(
                status=r.status,
                amount=r.amount,
                requested_at=r.requested_at,
                processed_at=r.processed_at,
            )
            for r in order.refunds
        ],
    )


class SqlOrderLookup:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def for_customer(
        self, customer_ref: str, mentioned: Sequence[str], *, now: datetime
    ) -> OrderContext:
        """Quoted orders (if theirs), the latest ones, and open orders or recent refunds."""
        base = (
            select(Order)
            .join(Customer, Customer.id == Order.customer_id)
            .where(Customer.customer_ref == customer_ref)
            .options(
                selectinload(Order.items).selectinload(OrderItem.product),
                selectinload(Order.refunds),
            )
        )
        async with self._session_factory() as session:
            quoted = (
                list((await session.scalars(base.where(Order.order_number.in_(mentioned)))).all())
                if mentioned
                else []
            )
            recent = list(
                (
                    await session.scalars(
                        base.order_by(Order.created_at.desc()).limit(RECENT_ORDERS)
                    )
                ).all()
            )
            recent_refund = select(Refund.order_id).where(
                Refund.requested_at >= now - REFUND_LOOKBACK
            )
            relevant = list(
                (
                    await session.scalars(
                        base.where(
                            or_(Order.status.in_(_OPEN_STATUSES), Order.id.in_(recent_refund))
                        )
                        .order_by(Order.created_at.desc())
                        .limit(MAX_ORDERS)
                    )
                ).all()
            )
        found = {o.order_number for o in quoted}
        # quoted first, then latest, then other relevant ones; deduplicated and capped
        orders = {o.order_number: o for o in [*quoted, *recent, *relevant]}
        return OrderContext(
            orders=[_view(o) for o in list(orders.values())[:MAX_ORDERS]],
            not_found=[n for n in mentioned if n not in found],
        )
