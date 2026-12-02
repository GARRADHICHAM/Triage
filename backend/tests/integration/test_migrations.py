"""Migrations apply cleanly, match the ORM models exactly, and are reversible."""

from collections.abc import Awaitable, Callable

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from triage.db.external import include_name
from triage.db.models import Base

pytestmark = pytest.mark.integration

APP_TABLES = {"customers", "products", "orders", "order_items", "refunds"}


def _schema_drift(connection: Connection) -> list[object]:
    context = MigrationContext.configure(
        connection,
        opts={"compare_type": True, "compare_server_default": True, "include_name": include_name},
    )
    diff: list[object] = compare_metadata(context, Base.metadata)
    return diff


def _tables(connection: Connection) -> set[str]:
    return set(inspect(connection).get_table_names())


async def test_models_and_migrations_are_in_sync(migrated_engine: AsyncEngine) -> None:
    async with migrated_engine.connect() as conn:
        drift = await conn.run_sync(_schema_drift)

    assert drift == [], (
        f"Models differ from migrations; run `alembic revision --autogenerate`: {drift}"
    )


async def test_downgrade_then_upgrade_round_trip(
    migrated_engine: AsyncEngine,
    alembic_runner: Callable[[AsyncEngine, str, str], Awaitable[None]],
) -> None:
    await alembic_runner(migrated_engine, "downgrade", "base")
    async with migrated_engine.connect() as conn:
        assert not (APP_TABLES & await conn.run_sync(_tables))

    await alembic_runner(migrated_engine, "upgrade", "head")
    async with migrated_engine.connect() as conn:
        assert await conn.run_sync(_tables) >= APP_TABLES
