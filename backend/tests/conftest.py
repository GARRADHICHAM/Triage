from collections.abc import Iterator
from contextlib import AsyncExitStack
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from triage.api.app import create_app
from triage.config import Environment, Settings


def pytest_configure(config: pytest.Config) -> None:
    """Hermetic tests: never read the developer's .env (CI has none).

    Settings built through ``get_settings()`` (e.g. by CLI commands) would otherwise pick
    up local keys and flags, and tests could pass locally but fail in CI.
    """
    Settings.model_config["env_file"] = None


@pytest.fixture
def settings() -> Settings:
    # _env_file=None: never let a developer's local .env leak into tests.
    return Settings(
        _env_file=None,
        environment=Environment.TEST,
        readiness_timeout_s=0.2,
        api_keys={"tests": SecretStr(TEST_API_KEY)},
    )


TEST_API_KEY = "fake-api-key-used-by-tests-only"  # gitleaks:allow (not a secret)


async def _no_ticket_service(settings: Settings, engine: AsyncEngine, stack: AsyncExitStack) -> Any:
    return None  # API tests that need it override `get_ticket_service`


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings, ticket_service_factory=_no_ticket_service)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    # raise_server_exceptions=False: assert on the 500 response a real client would get.
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
