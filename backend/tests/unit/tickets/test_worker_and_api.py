import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import TEST_API_KEY
from triage.api.dependencies import get_ticket_service
from triage.domain.language import detect_language
from triage.domain.taxonomy import Language
from triage.domain.tickets import TicketStatus
from triage.worker.runner import Worker


class _Processor:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = outcomes
        self.calls = 0

    async def process_next(self, worker_id: str) -> Any:
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _ticket(ref: str) -> Any:
    return SimpleNamespace(row=SimpleNamespace(ticket_ref=ref, status=TicketStatus.AWAITING_REVIEW))


async def test_worker_processes_until_idle_and_survives_errors() -> None:
    processor = _Processor([_ticket("T1"), RuntimeError("db blip"), _ticket("T2")])
    worker = Worker(processor, worker_id="w", concurrency=1, error_sleep_s=0, stop_when_idle=True)

    await asyncio.wait_for(worker.run(asyncio.Event()), timeout=5)

    assert worker.processed == 2
    assert processor.calls == 4  # T1, error, T2, empty -> stop


async def test_worker_stops_on_signal_event() -> None:
    stop = asyncio.Event()
    worker = Worker(_Processor([]), worker_id="w", concurrency=3, idle_sleep_s=10)

    task = asyncio.create_task(worker.run(stop))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, timeout=1)  # idle sleeps are interrupted immediately

    assert worker.processed == 0


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Bonjour, je n'ai pas reçu ma commande, merci de vérifier", Language.FR),
        ("Hello, I did not receive my order, please check", Language.EN),
        ("ORD-104512 ???", Language.EN),
    ],
)
def test_detect_language(text: str, language: Language) -> None:
    assert detect_language(text) is language


class _Service:
    """Only what the validation tests reach: nothing, requests fail before."""


@pytest.fixture
def api(app: FastAPI) -> TestClient:
    app.dependency_overrides[get_ticket_service] = _Service
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "nope"}, {"X-API-Key": TEST_API_KEY[:-1]}])
def test_ticket_endpoints_require_a_valid_api_key(api: TestClient, headers: dict[str, str]) -> None:
    response = api.get("/v1/tickets", headers=headers)

    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["www-authenticate"] == "APIKey"


def test_health_needs_no_key(api: TestClient) -> None:
    assert api.get("/health/live").status_code == 200


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/v1/tickets", {"sender_email": "not-an-email", "body": "hi"}),
        ("/v1/tickets", {"sender_email": "a@b.co", "body": "   "}),
        ("/v1/tickets", {"sender_email": "a@b.co", "body": "hi", "unexpected": 1}),
        ("/v1/tickets/TKT-1/review", {"action": "send", "reviewer": "a"}),
        ("/v1/tickets/TKT-1/feedback", {"score": 6}),
    ],
)
def test_invalid_payloads_are_rejected(api: TestClient, path: str, payload: dict[str, Any]) -> None:
    response = api.post(path, json=payload, headers={"X-API-Key": TEST_API_KEY})

    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_error"


def test_openapi_documents_the_ticket_contract(api: TestClient) -> None:
    schema = api.get("/openapi.json").json()

    assert {"/v1/tickets", "/v1/tickets/{ticket_ref}/review", "/v1/metrics/summary"} <= set(
        schema["paths"]
    )
    assert "APIKeyHeader" in schema["components"]["securitySchemes"]
