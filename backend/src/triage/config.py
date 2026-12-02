"""Application settings, loaded from environment variables prefixed with ``TRIAGE_``.

In local development the repository-root ``.env`` file is read as well. In deployed
environments the variables come from Kubernetes (ConfigMap + Secret Manager).
"""

from datetime import UTC, datetime
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

# backend/src/triage/config.py -> repository root is three levels above `triage/`.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_REPO_ROOT_ENV_FILE = _REPO_ROOT / ".env"

LOCAL_DEFAULT_DB_PASSWORD = "triage-local-only"  # noqa: S105 - documented dev-only default


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class LogFormat(StrEnum):
    CONSOLE = "console"
    JSON = "json"


LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TRIAGE_",
        env_file=_REPO_ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    environment: Environment = Environment.LOCAL
    log_level: LogLevel = "INFO"
    log_format: LogFormat = LogFormat.CONSOLE

    db_host: str = "localhost"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_user: str = "triage"
    db_password: SecretStr = SecretStr(LOCAL_DEFAULT_DB_PASSWORD)
    db_name: str = "triage"
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    db_pool_timeout_s: float = Field(default=10.0, gt=0)

    readiness_timeout_s: float = Field(default=2.0, gt=0)

    # API clients: {"name": "key"} as JSON in TRIAGE_API_KEYS (e.g. the frontend, the
    # e-mail ingestion job). The name is logged with every request, never the key.
    api_keys: dict[str, SecretStr] = Field(default_factory=dict)

    # raw/ (downloads) and generated/ are git-ignored; eval/ and kb/ are committed.
    data_dir: Path = _REPO_ROOT / "data"

    # Gemini (via LiteLLM). The key is passed explicitly to each call, never exported to
    # the process environment. `GEMINI_API_KEY` is accepted as the conventional name.
    gemini_api_key: SecretStr | None = Field(  # type: ignore[pydantic-alias]  # optional field
        default=None, validation_alias=AliasChoices("TRIAGE_GEMINI_API_KEY", "GEMINI_API_KEY")
    )
    embedding_model: str = "gemini/gemini-embedding-2"
    llm_timeout_s: float = Field(default=30.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0, le=5)

    # Model chain per tier: first = primary, the rest = fallbacks in order (JSON list in env).
    # Pinned versions on purpose: a "-latest" alias can change behaviour silently.
    llm_fast_models: list[str] = Field(
        default=["gemini/gemini-3.5-flash-lite", "gemini/gemini-3.1-flash-lite"], min_length=1
    )
    llm_smart_models: list[str] = Field(
        default=["gemini/gemini-3.8-flash", "gemini/gemini-3.7-flash"], min_length=1
    )
    # No pinned Pro model is available besides the deprecated 2.5: documented exception.
    llm_strong_models: list[str] = Field(
        default=["gemini/gemini-pro-latest", "gemini/gemini-3.8-flash"], min_length=1
    )

    # Freeze "now" (ISO datetime). The synthetic back office is anchored at the dataset's
    # reference time, so local demos and evaluations set it; production leaves it empty.
    frozen_now: datetime | None = None

    # Weight of the full-text ranking in hybrid search (vector = 1.0). Tuned on the dev split
    # (docs/evaluation/retrieval.md): any positive weight lowered MRR on these noisy tickets,
    # so full-text only breaks ties by default.
    rag_keyword_weight: float = Field(default=0.0, ge=0.0, le=2.0)

    # Keyless deterministic LLM + hashing embeddings (CI end-to-end tests, demos).
    # Refused outside local/test environments.
    llm_offline: bool = False

    # Reasoning ("thinking") budget per tier. Measured on gemini-3.8-flash: "low" removes
    # ~270 reasoning tokens per short task with the same answer; the judge keeps the default.
    llm_reasoning_effort: dict[str, str] = Field(default={"smart": "low"})

    # Send the JSON schema to the provider (constrained decoding) per tier. Measured on the
    # drafting prompt: gemini-3.8-flash took 66 s with the schema vs 6 s without, for the same
    # valid JSON; flash-lite is fast either way. Output is always validated with Pydantic.
    llm_native_schema: dict[str, bool] = Field(
        default={"fast": True, "smart": False, "strong": False}
    )

    # Langfuse tracing is enabled only when both keys are set.
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    @property
    def is_deployed(self) -> bool:
        return self.environment in {Environment.STAGING, Environment.PRODUCTION}

    @property
    def database_url(self) -> URL:
        """Async SQLAlchemy URL. Its ``repr``/``str`` mask the password."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )

    @field_validator("gemini_api_key", "langfuse_secret_key", "langfuse_public_key", mode="before")
    @classmethod
    def _empty_key_means_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    def now(self) -> datetime:
        return self.frozen_now or datetime.now(UTC)

    @property
    def psycopg_dsn(self) -> str:
        """libpq URL for psycopg (used by the LangGraph checkpointer). Contains the password."""
        return URL.create(
            drivername="postgresql",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        ).render_as_string(hide_password=False)

    @model_validator(mode="after")
    def _reject_dev_secrets_when_deployed(self) -> Self:
        if self.is_deployed and self.db_password.get_secret_value() == LOCAL_DEFAULT_DB_PASSWORD:
            msg = "TRIAGE_DB_PASSWORD must be set explicitly outside local/test environments"
            raise ValueError(msg)
        if self.is_deployed and self.llm_offline:
            msg = "TRIAGE_LLM_OFFLINE is for local runs and tests only"
            raise ValueError(msg)
        if self.is_deployed and not self.api_keys:
            msg = "TRIAGE_API_KEYS must define at least one client outside local/test"
            raise ValueError(msg)
        weak = [name for name, key in self.api_keys.items() if len(key.get_secret_value()) < 24]
        if weak:
            msg = f"API keys must be at least 24 characters: {', '.join(sorted(weak))}"
            raise ValueError(msg)
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings. Tests should build ``Settings(...)`` directly instead."""
    return Settings()
