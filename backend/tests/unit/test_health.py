import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient

from triage import __version__
from triage.api.dependencies import DatabaseProbe, get_database_probe


def _probe_ok() -> DatabaseProbe:
    async def probe() -> None:
        return None

    return probe


def _probe_failing() -> DatabaseProbe:
    async def probe() -> None:
        raise ConnectionRefusedError("connection refused")

    return probe


def _probe_hanging() -> DatabaseProbe:
    async def probe() -> None:
        await asyncio.sleep(10)

    return probe


def test_liveness_never_depends_on_the_database(app: FastAPI, client: TestClient) -> None:
    app.dependency_overrides[get_database_probe] = _probe_failing

    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_ready_when_database_answers(app: FastAPI, client: TestClient) -> None:
    app.dependency_overrides[get_database_probe] = _probe_ok

    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": "ok"}}


def test_not_ready_when_database_fails(app: FastAPI, client: TestClient) -> None:
    app.dependency_overrides[get_database_probe] = _probe_failing

    response = client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body == {"status": "unavailable", "checks": {"database": "fail"}}
    assert "refused" not in response.text  # internal error details stay in the logs


def test_not_ready_when_database_hangs(app: FastAPI, client: TestClient) -> None:
    app.dependency_overrides[get_database_probe] = _probe_hanging

    response = client.get("/health/ready")

    assert response.status_code == 503
