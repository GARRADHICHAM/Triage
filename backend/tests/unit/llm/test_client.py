from decimal import Decimal
from typing import Any

import litellm
import pytest
from pydantic import BaseModel, SecretStr

from tests.unit.llm.fakes import FakeRouter
from triage.config import Environment, Settings
from triage.llm.client import (
    LangfuseConfig,
    LlmClient,
    LlmError,
    LlmOutputError,
    create_llm_client,
    create_router,
    tier_deployments,
)
from triage.llm.usage import InMemoryUsageRecorder, ModelTier

USER = [{"role": "user", "content": "hello"}]


class Verdict(BaseModel):
    label: str
    confidence: float


def _client(
    router: FakeRouter, *, langfuse: LangfuseConfig | None = None
) -> tuple[LlmClient, InMemoryUsageRecorder]:
    recorder = InMemoryUsageRecorder()
    return LlmClient(router, recorder, langfuse=langfuse), recorder


@pytest.fixture(autouse=True)
def _known_price(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("triage.llm.client.litellm.completion_cost", lambda **_: 0.000123456789)


async def test_complete_routes_by_tier_and_records_usage() -> None:
    router = FakeRouter(["Hi!"])
    client, recorder = _client(router)

    completion = await client.complete(ModelTier.FAST, USER, purpose="classify", ticket_ref="TCK-1")

    assert completion.text == "Hi!"
    assert router.calls[0]["model"] == "fast"
    assert "temperature" not in router.calls[0]  # only sent when explicitly requested
    assert router.calls[0]["metadata"] == {"purpose": "classify"}  # no Langfuse credentials
    usage = recorder.records[0]
    assert (usage.tier, usage.purpose, usage.ticket_ref) == (ModelTier.FAST, "classify", "TCK-1")
    assert (usage.model, usage.input_tokens, usage.output_tokens) == ("gemini-test", 12, 5)
    assert usage.cost_usd == Decimal("0.00012346")
    assert usage.success


async def test_unknown_price_is_recorded_as_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_price(**_: Any) -> float:
        raise ValueError("model not in price map")

    monkeypatch.setattr("triage.llm.client.litellm.completion_cost", no_price)
    client, recorder = _client(FakeRouter(["ok"]))

    await client.complete(ModelTier.SMART, USER, purpose="draft")

    assert recorder.records[0].cost_usd is None


async def test_provider_failure_is_recorded_and_wrapped() -> None:
    client, recorder = _client(FakeRouter([TimeoutError("all deployments failed")]))

    with pytest.raises(LlmError, match="TimeoutError"):
        await client.complete(ModelTier.SMART, USER, purpose="draft", ticket_ref="TCK-2")

    failed = recorder.records[0]
    assert not failed.success
    assert failed.error_type == "TimeoutError"
    assert failed.cost_usd == Decimal(0)
    assert failed.ticket_ref == "TCK-2"


async def test_structured_output_parses_json_even_in_fences() -> None:
    client, _ = _client(FakeRouter(['```json\n{"label": "refund", "confidence": 0.9}\n```']))

    result = await client.complete_structured(ModelTier.FAST, USER, Verdict, purpose="classify")

    assert result.value == Verdict(label="refund", confidence=0.9)
    assert len(result.usages) == 1


async def test_structured_output_retries_once_with_the_validation_errors() -> None:
    router = FakeRouter(['{"label": "refund"}', '{"label": "refund", "confidence": 0.7}'])
    client, recorder = _client(router)

    result = await client.complete_structured(ModelTier.FAST, USER, Verdict, purpose="classify")

    assert result.value.confidence == 0.7
    assert len(result.usages) == len(recorder.records) == 2
    correction = router.calls[1]["messages"][-1]["content"]
    assert "confidence" in correction
    assert router.calls[1]["response_format"] is Verdict


async def test_structured_output_gives_up_after_max_attempts() -> None:
    client, recorder = _client(FakeRouter(["not json at all"]))

    with pytest.raises(LlmOutputError, match="classify"):
        await client.complete_structured(ModelTier.FAST, USER, Verdict, purpose="classify")

    assert len(recorder.records) == 2  # both attempts are paid for, so both are recorded


async def test_langfuse_tracing_kwargs_when_configured() -> None:
    router = FakeRouter(["ok"])
    client, _ = _client(
        router, langfuse=LangfuseConfig("pk-1", SecretStr("sk-1"), "https://lf.example")
    )

    await client.complete(ModelTier.FAST, USER, purpose="classify", ticket_ref="TCK-9")

    call = router.calls[0]
    assert call["metadata"] == {
        "purpose": "classify",
        "generation_name": "classify",
        "tags": ["fast", "classify"],
        "session_id": "TCK-9",
    }
    assert (call["langfuse_public_key"], call["langfuse_secret_key"]) == ("pk-1", "sk-1")
    assert call["langfuse_host"] == "https://lf.example"


def _settings(**overrides: Any) -> Settings:
    return Settings.model_validate(
        {
            "environment": Environment.TEST,
            "gemini_api_key": "k-123",
            "llm_fast_models": ["gemini/a", "gemini/b"],
            "llm_smart_models": ["gemini/c"],
            "llm_strong_models": ["gemini/d", "gemini/e", "gemini/f"],
            **overrides,
        }
    )


def test_tier_deployments_build_fallback_chains() -> None:
    model_list, fallbacks = tier_deployments(_settings())

    assert [(d["model_name"], d["litellm_params"]["model"]) for d in model_list] == [
        ("fast", "gemini/a"),
        ("fast-fallback-1", "gemini/b"),
        ("smart", "gemini/c"),
        ("strong", "gemini/d"),
        ("strong-fallback-1", "gemini/e"),
        ("strong-fallback-2", "gemini/f"),
    ]
    assert fallbacks == [
        {"fast": ["fast-fallback-1"]},
        {"strong": ["strong-fallback-1", "strong-fallback-2"]},
    ]
    assert {d["litellm_params"]["api_key"] for d in model_list} == {"k-123"}
    assert all(d["litellm_params"]["drop_params"] for d in model_list)
    efforts = {d["model_name"]: d["litellm_params"].get("reasoning_effort") for d in model_list}
    assert efforts["smart"] == "low"  # default: smart tier thinks briefly
    assert efforts["fast"] is None
    assert efforts["strong-fallback-2"] is None


def test_router_requires_an_api_key() -> None:
    with pytest.raises(LlmError, match="GEMINI_API_KEY"):
        create_router(_settings(gemini_api_key=""))


def test_langfuse_is_enabled_only_with_both_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(litellm, "success_callback", [])
    monkeypatch.setattr(litellm, "failure_callback", [])

    create_llm_client(_settings(langfuse_public_key="pk"), InMemoryUsageRecorder())
    assert litellm.success_callback == []

    create_llm_client(
        _settings(langfuse_public_key="pk", langfuse_secret_key="sk"), InMemoryUsageRecorder()
    )
    assert litellm.success_callback == ["langfuse"]
    assert litellm.failure_callback == ["langfuse"]


async def test_native_schema_can_be_disabled_per_tier() -> None:
    router = FakeRouter(['{"label": "x", "confidence": 1}'])
    client = LlmClient(router, InMemoryUsageRecorder(), native_schema={"smart": False})

    await client.complete_structured(ModelTier.SMART, USER, Verdict, purpose="draft")
    await client.complete_structured(ModelTier.FAST, USER, Verdict, purpose="classify")

    assert "response_format" not in router.calls[0]  # validated with Pydantic only
    assert router.calls[1]["response_format"] is Verdict
