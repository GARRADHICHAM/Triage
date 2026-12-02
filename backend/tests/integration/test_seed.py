"""Seeding the synthetic back office into a real, migrated database."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from triage.data.commerce import CommerceConfig, CommerceData, generate_commerce
from triage.data.seed import seed_commerce
from triage.db.models import Customer, Order, OrderItem, Product, Refund
from triage.db.session import create_session_factory

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def small_commerce() -> CommerceData:
    return generate_commerce(
        CommerceConfig(
            seed=7,
            reference_time=datetime(2026, 11, 30, 12, tzinfo=UTC),
            n_customers=60,
            n_orders=300,
        )
    )


async def _count(engine: AsyncEngine, model: type[object]) -> int:
    async with engine.connect() as conn:
        return int(await conn.scalar(select(func.count()).select_from(model)) or 0)


async def test_seed_loads_every_record(
    migrated_engine: AsyncEngine, small_commerce: CommerceData
) -> None:
    report = await seed_commerce(migrated_engine, small_commerce)

    assert await _count(migrated_engine, Customer) == report.customers == 60
    assert await _count(migrated_engine, Product) == report.products
    assert await _count(migrated_engine, Order) == report.orders == 300
    assert await _count(migrated_engine, OrderItem) == report.order_items
    assert await _count(migrated_engine, Refund) == report.refunds


async def test_seed_is_idempotent(
    migrated_engine: AsyncEngine, small_commerce: CommerceData
) -> None:
    await seed_commerce(migrated_engine, small_commerce)
    await seed_commerce(migrated_engine, small_commerce)

    assert await _count(migrated_engine, Order) == len(small_commerce.orders)


async def test_identity_sequences_continue_after_seed(
    migrated_engine: AsyncEngine, small_commerce: CommerceData
) -> None:
    await seed_commerce(migrated_engine, small_commerce)
    session_factory = create_session_factory(migrated_engine)

    async with session_factory() as session:
        product = Product(
            sku="TEST-001", name="Test", category="books", unit_price=1, currency="EUR"
        )
        session.add(product)
        await session.flush()

        assert product.id == len(small_commerce.products) + 1
        await session.rollback()


async def test_seeded_orders_are_queryable_with_relations(
    migrated_engine: AsyncEngine, small_commerce: CommerceData
) -> None:
    await seed_commerce(migrated_engine, small_commerce)
    expected = small_commerce.orders[0]

    async with migrated_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT o.status, o.total_amount, c.email, "
                    "(SELECT SUM(quantity * unit_price) FROM order_items WHERE order_id = o.id) "
                    "FROM orders o JOIN customers c ON c.id = o.customer_id "
                    "WHERE o.order_number = :number"
                ),
                {"number": expected.order_number},
            )
        ).one()

    status, total, email, items_total = row
    assert status == expected.status.value
    assert total == expected.total_amount == items_total
    assert email == small_commerce.customer_by_id()[expected.customer_id].email


async def test_reseeding_keeps_tickets(
    migrated_engine: AsyncEngine, small_commerce: CommerceData
) -> None:
    """Regression: TRUNCATE ... CASCADE used to wipe the tickets table on reseed."""
    from datetime import UTC, datetime

    from triage.data.seed import back_office_is_empty
    from triage.domain.taxonomy import Language
    from triage.domain.tickets import Channel
    from triage.tickets.repository import TicketRepository

    await seed_commerce(migrated_engine, small_commerce)
    repo = TicketRepository(create_session_factory(migrated_engine))
    customer = small_commerce.customers[0]
    ticket, _ = await repo.create(
        channel=Channel.EMAIL,
        language=Language.EN,
        sender_email=customer.email,
        body="where is my order",
        now=datetime(2026, 11, 30, tzinfo=UTC),
    )

    await seed_commerce(migrated_engine, small_commerce)

    kept = await repo.get(ticket.row.ticket_ref)
    assert kept.row.body == "where is my order"
    assert not await back_office_is_empty(migrated_engine)
