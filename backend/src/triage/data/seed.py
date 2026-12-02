"""Load the synthetic back office into Postgres (replace semantics: idempotent).

Rows are inserted with their generated ids so foreign keys line up and the database
matches the committed evaluation set exactly. Identity sequences are then moved past
the highest id so application inserts keep working.
"""

from dataclasses import asdict, dataclass
from typing import Final

from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine

from triage.data.commerce import CommerceData
from triage.db.models import Customer, Order, OrderItem, Product, Refund
from triage.db.session import create_session_factory
from triage.logging import get_logger

# Children first. DELETE (not TRUNCATE ... CASCADE): tables outside the back office that
# reference it (tickets.customer_id, ON DELETE SET NULL) must be kept, not wiped.
_TABLES: Final = ("refunds", "order_items", "orders", "products", "customers")
_BATCH: Final = 2000

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class SeedReport:
    customers: int
    products: int
    orders: int
    order_items: int
    refunds: int


async def seed_commerce(engine: AsyncEngine, data: CommerceData) -> SeedReport:
    session_factory = create_session_factory(engine)
    async with session_factory.begin() as session:
        for table in _TABLES:
            await session.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - constant names
        for model, records in (
            (Customer, data.customers),
            (Product, data.products),
            (Order, data.orders),
            (OrderItem, data.order_items),
            (Refund, data.refunds),
        ):
            rows = [r.model_dump() for r in records]
            for start in range(0, len(rows), _BATCH):
                await session.execute(insert(model), rows[start : start + _BATCH])
        for table in _TABLES:
            await session.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "  # noqa: S608 - constant table names
                    f"(SELECT COALESCE(MAX(id), 0) + 1 FROM {table}), false)"
                )
            )
    report = SeedReport(
        customers=len(data.customers),
        products=len(data.products),
        orders=len(data.orders),
        order_items=len(data.order_items),
        refunds=len(data.refunds),
    )
    logger.info("commerce_seeded", **asdict(report))
    return report


async def back_office_is_empty(engine: AsyncEngine) -> bool:
    async with engine.connect() as conn:
        return not await conn.scalar(text("SELECT EXISTS (SELECT 1 FROM customers)"))
