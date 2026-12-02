from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from triage.api.errors import PROBLEM_MEDIA_TYPE
from triage.api.middleware import REQUEST_ID_HEADER
from triage.errors import ConflictError, ExternalServiceError, NotFoundError, TriageError


class _Contact(BaseModel):
    email: str
    age: int


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    @app.get("/test/not-found")
    async def not_found() -> None:
        raise NotFoundError("Ticket 42 not found", details={"ticket_id": 42})

    @app.get("/test/conflict")
    async def conflict() -> None:
        raise ConflictError("Draft already sent")

    @app.get("/test/dependency-down")
    async def dependency_down() -> None:
        raise ExternalServiceError("LLM provider timeout after 30s (api key sk-123)")

    @app.get("/test/generic-domain-error")
    async def generic_domain_error() -> None:
        raise TriageError("invariant broken: internal detail")

    @app.get("/test/crash")
    async def crash() -> None:
        raise RuntimeError("database password is hunter2")

    @app.post("/test/validate")
    async def validate(contact: _Contact) -> _Contact:
        return contact

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def test_domain_error_becomes_problem_details(client: TestClient) -> None:
    response = client.get("/test/not-found")

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    body = response.json()
    assert body["title"] == "Not Found"
    assert body["status"] == 404
    assert body["code"] == "not_found"
    assert body["detail"] == "Ticket 42 not found"
    assert body["instance"] == "/test/not-found"
    assert body["request_id"] == response.headers[REQUEST_ID_HEADER]


def test_conflict_maps_to_409(client: TestClient) -> None:
    response = client.get("/test/conflict")

    assert response.status_code == 409
    assert response.json()["code"] == "conflict"


@pytest.mark.parametrize(
    ("path", "status", "leaked"),
    [
        ("/test/dependency-down", 503, "sk-123"),
        ("/test/generic-domain-error", 500, "internal detail"),
        ("/test/crash", 500, "hunter2"),
    ],
)
def test_server_errors_never_leak_internal_details(
    client: TestClient, path: str, status: int, leaked: str
) -> None:
    response = client.get(path)

    assert response.status_code == status
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert leaked not in response.text
    assert response.json()["request_id"] == response.headers[REQUEST_ID_HEADER]


def test_validation_errors_do_not_echo_input(client: TestClient) -> None:
    response = client.post(
        "/test/validate", json={"email": "jane.doe@example.com", "age": "not-a-number"}
    )

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "request_validation_error"
    assert body["errors"][0]["loc"] == ["body", "age"]
    assert "not-a-number" not in response.text
    assert "jane.doe" not in response.text


def test_unknown_route_is_a_problem_too(client: TestClient) -> None:
    response = client.get("/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    assert response.json()["code"] == "not_found"


def test_well_formed_incoming_request_id_is_propagated(client: TestClient) -> None:
    response = client.get("/test/not-found", headers={REQUEST_ID_HEADER: "frontend-abc.123"})

    assert response.headers[REQUEST_ID_HEADER] == "frontend-abc.123"
    assert response.json()["request_id"] == "frontend-abc.123"


def test_malformed_incoming_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/health/live", headers={REQUEST_ID_HEADER: "bad id\nwith newline"})

    request_id = response.headers[REQUEST_ID_HEADER]
    assert request_id != "bad id\nwith newline"
    assert len(request_id) == 32


def test_request_id_header_is_not_duplicated(client: TestClient) -> None:
    response = client.get("/test/not-found")

    assert len(response.headers.get_list(REQUEST_ID_HEADER)) == 1
