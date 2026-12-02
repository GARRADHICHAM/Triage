from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from triage.api.app import create_app
from triage.config import Environment, Settings


@pytest.fixture
def settings() -> Settings:
    # _env_file=None: never let a developer's local .env leak into tests.
    return Settings(_env_file=None, environment=Environment.TEST, readiness_timeout_s=0.2)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    # raise_server_exceptions=False: assert on the 500 response a real client would get.
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
