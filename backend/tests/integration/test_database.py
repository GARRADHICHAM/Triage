"""Integration tests against a real Postgres + pgvector (same image as docker-compose).

Run with ``make test-integration``. Requires Docker. Locally, the tests are skipped
when Docker is unavailable; in CI (``CI`` env var set) they fail instead.
"""

import os
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from triage.api.app import create_app
from triage.config import Environment, Settings
from triage.db.engine import create_db_engine, ping

pytestmark = pytest.mark.integration

POSTGRES_IMAGE = "pgvector/pgvector:pg16"


@pytest.fixture(scope="module")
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


async def test_ping_succeeds_against_real_postgres(engine: AsyncEngine) -> None:
    await ping(engine)


async def test_pgvector_extension_is_available(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        distance = await conn.scalar(text("SELECT '[1,0]'::vector <-> '[0,0]'::vector"))

    assert distance == pytest.approx(1.0)


def test_readiness_endpoint_against_real_postgres(db_settings: Settings) -> None:
    with TestClient(create_app(db_settings)) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["checks"]["database"] == "ok"
