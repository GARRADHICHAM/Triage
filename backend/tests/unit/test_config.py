import pytest
from pydantic import SecretStr, ValidationError

from triage.config import LOCAL_DEFAULT_DB_PASSWORD, Environment, LogFormat, Settings


def test_defaults_target_local_development() -> None:
    settings = Settings(_env_file=None)

    assert settings.environment is Environment.LOCAL
    assert settings.log_format is LogFormat.CONSOLE
    assert not settings.is_deployed


def test_reads_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRIAGE_DB_HOST", "db.internal")
    monkeypatch.setenv("TRIAGE_DB_PORT", "6543")
    monkeypatch.setenv("TRIAGE_LOG_FORMAT", "json")

    settings = Settings(_env_file=None)

    assert settings.db_host == "db.internal"
    assert settings.db_port == 6543
    assert settings.log_format is LogFormat.JSON


def test_database_url_uses_asyncpg_and_masks_password() -> None:
    settings = Settings(_env_file=None, db_password=SecretStr("s3cr3t-value"))

    url = settings.database_url

    assert url.drivername == "postgresql+asyncpg"
    assert url.password == "s3cr3t-value"
    assert "s3cr3t-value" not in str(url)
    assert "s3cr3t-value" not in repr(settings)


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_deployed_environments_reject_the_dev_password(environment: Environment) -> None:
    with pytest.raises(ValidationError, match="TRIAGE_DB_PASSWORD"):
        Settings(
            _env_file=None,
            environment=environment,
            db_password=SecretStr(LOCAL_DEFAULT_DB_PASSWORD),
        )


def test_deployed_environment_accepts_explicit_password() -> None:
    settings = Settings(
        _env_file=None,
        environment=Environment.PRODUCTION,
        db_password=SecretStr("from-secret-manager"),
    )

    assert settings.is_deployed


@pytest.mark.parametrize(
    ("field", "value"), [("db_pool_size", 0), ("db_port", 70000), ("readiness_timeout_s", 0)]
)
def test_rejects_out_of_range_values(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({field: value})
