"""Shared fixtures: one real Postgres + pgvector container for the whole integration run.

Locally the tests are skipped when Docker is unavailable; in CI (``CI`` env var set)
they fail instead, so a broken Docker setup can never silently pass.
"""

import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from triage.config import Environment, Settings
from triage.db.engine import create_db_engine

POSTGRES_IMAGE = "pgvector/pgvector:pg16"
ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


@pytest.fixture(scope="session")
def postgres() -> Iterator[Any]:
    from testcontainers.community.postgres import PostgresContainer

    container = PostgresContainer(POSTGRES_IMAGE, driver="asyncpg")
    try:
        container.start()
    except Exception as exc:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Docker unavailable: {exc}")
    try:
        yield container
    finally:
        container.stop()


@pytest.fixture
def db_settings(postgres: Any) -> Settings:
    return Settings(
        _env_file=None,
        environment=Environment.TEST,
        db_host=postgres.get_container_host_ip(),
        db_port=int(postgres.get_exposed_port(5432)),
        db_user=postgres.username,
        db_password=SecretStr(postgres.password),
        db_name=postgres.dbname,
    )


@pytest.fixture
async def engine(db_settings: Settings) -> AsyncIterator[AsyncEngine]:
    engine = create_db_engine(db_settings)
    try:
        yield engine
    finally:
        await engine.dispose()


def alembic_config(connection: Connection) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.attributes["connection"] = connection
    config.attributes["configure_logger"] = False  # keep the app's logging setup intact
    return config


async def run_alembic(engine: AsyncEngine, action: str, revision: str) -> None:
    """Run ``alembic upgrade|downgrade <revision>`` on the test database."""

    def _run(connection: Connection) -> None:
        getattr(command, action)(alembic_config(connection), revision)

    async with engine.begin() as conn:
        await conn.run_sync(_run)


AlembicRunner = Callable[[AsyncEngine, str, str], Awaitable[None]]


@pytest.fixture
def alembic_runner() -> AlembicRunner:
    return run_alembic


@pytest.fixture
async def migrated_engine(engine: AsyncEngine) -> AsyncEngine:
    await run_alembic(engine, "upgrade", "head")
    return engine
