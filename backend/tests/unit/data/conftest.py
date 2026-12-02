from datetime import UTC, datetime

import pytest

from triage.data.commerce import CommerceConfig, CommerceData, generate_commerce

REFERENCE_TIME = datetime(2026, 11, 30, 12, tzinfo=UTC)


@pytest.fixture(scope="session")
def commerce_config() -> CommerceConfig:
    return CommerceConfig(seed=11, reference_time=REFERENCE_TIME, n_customers=150, n_orders=1500)


@pytest.fixture(scope="session")
def commerce(commerce_config: CommerceConfig) -> CommerceData:
    return generate_commerce(commerce_config)
