"""Connectivity, pgvector availability and readiness against a real Postgres."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import _no_ticket_service
from triage.api.app import create_app
from triage.config import Settings
from triage.db.engine import ping

pytestmark = pytest.mark.integration


async def test_ping_succeeds_against_real_postgres(engine: AsyncEngine) -> None:
    await ping(engine)


async def test_pgvector_extension_is_available(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        distance = await conn.scalar(text("SELECT '[1,0]'::vector <-> '[0,0]'::vector"))

    assert distance == pytest.approx(1.0)


def test_readiness_endpoint_against_real_postgres(db_settings: Settings) -> None:
    # Only the database matters here: no agent (it would need models and an API key).
    with TestClient(create_app(db_settings, ticket_service_factory=_no_ticket_service)) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["checks"]["database"] == "ok"
