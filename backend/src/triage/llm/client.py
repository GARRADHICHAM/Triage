"""LLM client: tiered multi-model routing with fallbacks, structured outputs, usage tracking.

Callers ask for a *tier* (fast / smart / strong), never a model name. Each tier maps to
an ordered chain of models (settings): LiteLLM's Router retries transient errors and falls
back to the next model of the chain, so a provider incident or a deprecated model degrades
quality/cost instead of failing the ticket.

Every call is recorded (tokens, cost, latency, model that actually answered, success)
with the ticket it was made for; that is the source of the cost-per-ticket metric.
"""

import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import litellm
from litellm.router import Router
from pydantic import BaseModel, SecretStr, ValidationError

from triage.config import Settings
from triage.errors import ExternalServiceError, TriageError
from triage.llm.usage import LlmUsage, ModelTier, UsageRecorder
from triage.logging import get_logger

logger = get_logger(__name__)

Message = Mapping[str, str]
_JSON_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


class LlmError(ExternalServiceError):
    """The provider failed for every model of the tier, after retries."""

    code = "llm_unavailable"


class LlmOutputError(TriageError):
    """The model answered, but not in the required structure, even after a correction."""

    code = "llm_invalid_output"


class CompletionRouter(Protocol):
    async def acompletion(self, model: str, messages: list[Any], **kwargs: Any) -> Any: ...


@dataclass(frozen=True, slots=True)
class LangfuseConfig:
    public_key: str
    secret_key: SecretStr
    host: str


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    usage: LlmUsage


@dataclass(frozen=True, slots=True)
class StructuredCompletion[T: BaseModel]:
    value: T
    usages: list[LlmUsage]  # one per attempt


def tier_deployments(settings: Settings) -> tuple[list[dict[str, Any]], list[dict[str, list[str]]]]:
    """Router model list + fallbacks: deployment ``fast`` falls back to ``fast-fallback-1``...

    ``drop_params``: a parameter one model of the chain does not support is dropped for
    that model instead of failing the call (models of a chain differ in capabilities).
    """
    chains = {
        ModelTier.FAST: settings.llm_fast_models,
        ModelTier.SMART: settings.llm_smart_models,
        ModelTier.STRONG: settings.llm_strong_models,
    }
    api_key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    model_list: list[dict[str, Any]] = []
    fallbacks: list[dict[str, list[str]]] = []
    for tier, models in chains.items():
        names = [tier.value] + [f"{tier.value}-fallback-{i}" for i in range(1, len(models))]
        params: dict[str, Any] = {"api_key": api_key, "drop_params": True}
        if effort := settings.llm_reasoning_effort.get(tier.value):
            params["reasoning_effort"] = effort
        for name, model in zip(names, models, strict=True):
            model_list.append({"model_name": name, "litellm_params": {"model": model, **params}})
        if len(names) > 1:
            fallbacks.append({names[0]: names[1:]})
    return model_list, fallbacks


litellm.suppress_debug_info = True  # no "Give Feedback / Get Help" banners in our logs


def create_router(settings: Settings) -> CompletionRouter:
    if settings.llm_offline:
        from triage.demo.offline import OfflineRouter

        return OfflineRouter()
    if settings.gemini_api_key is None:
        msg = "GEMINI_API_KEY is not set; add it to .env (see .env.example)"
        raise LlmError(msg)
    model_list, fallbacks = tier_deployments(settings)
    router: CompletionRouter = Router(
        model_list=model_list,
        fallbacks=fallbacks,
        num_retries=settings.llm_max_retries,
        timeout=settings.llm_timeout_s,
    )
    return router


def create_llm_client(settings: Settings, recorder: UsageRecorder) -> "LlmClient":
    langfuse = None
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        langfuse = LangfuseConfig(
            settings.langfuse_public_key, settings.langfuse_secret_key, settings.langfuse_host
        )
        # LiteLLM callbacks are process-global; credentials are passed per call below.
        litellm.success_callback = ["langfuse"]
        litellm.failure_callback = ["langfuse"]
    return LlmClient(
        create_router(settings),
        recorder,
        langfuse=langfuse,
        native_schema=settings.llm_native_schema,
    )


def _strip_json_fences(text: str) -> str:
    return _JSON_FENCE.sub("", text.strip())


def _cost(response: Any) -> Decimal | None:
    try:
        cost = litellm.completion_cost(completion_response=response)
    except Exception:  # unknown price for this model: tracked as "unknown", not 0
        return None
    return Decimal(str(round(float(cost), 8)))


class LlmClient:
    def __init__(
        self,
        router: CompletionRouter,
        recorder: UsageRecorder,
        *,
        langfuse: LangfuseConfig | None = None,
        native_schema: Mapping[str, bool] | None = None,
    ) -> None:
        self._router = router
        self._recorder = recorder
        self._langfuse = langfuse
        # tier -> send the JSON schema to the provider (default: yes)
        self._native_schema = dict(native_schema or {})

    def _tracing_kwargs(
        self, tier: ModelTier, purpose: str, ticket_ref: str | None
    ) -> dict[str, Any]:
        # `metadata` is never sent to the model: LiteLLM hands it to callbacks (Langfuse),
        # and the offline router uses `purpose` to answer the right pipeline step.
        if self._langfuse is None:
            return {"metadata": {"purpose": purpose}}
        metadata: dict[str, Any] = {
            "purpose": purpose,
            "generation_name": purpose,
            "tags": [tier.value, purpose],
        }
        if ticket_ref:
            metadata["session_id"] = ticket_ref  # groups every call of a ticket in Langfuse
        return {
            "metadata": metadata,
            "langfuse_public_key": self._langfuse.public_key,
            "langfuse_secret_key": self._langfuse.secret_key.get_secret_value(),
            "langfuse_host": self._langfuse.host,
        }

    async def complete(
        self,
        tier: ModelTier,
        messages: Sequence[Message],
        *,
        purpose: str,
        ticket_ref: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: type[BaseModel] | None = None,
    ) -> Completion:
        # Sampling parameters are only sent when asked for: recent Gemini models reject
        # `temperature`, and one unsupported parameter would fail the whole fallback chain.
        kwargs: dict[str, Any] = {}
        if temperature is not None:
            kwargs["temperature"] = temperature
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if response_format is not None:
            kwargs["response_format"] = response_format
        kwargs.update(self._tracing_kwargs(tier, purpose, ticket_ref))

        started = time.perf_counter()
        try:
            response = await self._router.acompletion(
                model=tier.value, messages=[dict(m) for m in messages], **kwargs
            )
        except Exception as exc:
            await self._recorder.record(
                LlmUsage(
                    purpose=purpose,
                    tier=tier,
                    model=tier.value,
                    input_tokens=0,
                    output_tokens=0,
                    cost_usd=Decimal(0),
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    success=False,
                    ticket_ref=ticket_ref,
                    error_type=type(exc).__name__,
                )
            )
            logger.error("llm_call_failed", tier=tier, purpose=purpose, error=type(exc).__name__)
            msg = f"LLM call failed for tier {tier} ({type(exc).__name__})"
            raise LlmError(msg, details={"tier": tier.value, "purpose": purpose}) from exc

        usage = LlmUsage(
            purpose=purpose,
            tier=tier,
            model=str(getattr(response, "model", None) or tier.value),
            input_tokens=int(getattr(response.usage, "prompt_tokens", 0) or 0),
            output_tokens=int(getattr(response.usage, "completion_tokens", 0) or 0),
            cost_usd=_cost(response),
            latency_ms=int((time.perf_counter() - started) * 1000),
            success=True,
            ticket_ref=ticket_ref,
        )
        await self._recorder.record(usage)
        logger.info(
            "llm_call",
            tier=tier,
            purpose=purpose,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            latency_ms=usage.latency_ms,
        )
        return Completion(text=response.choices[0].message.content or "", usage=usage)

    async def complete_structured[T: BaseModel](
        self,
        tier: ModelTier,
        messages: Sequence[Message],
        schema: type[T],
        *,
        purpose: str,
        ticket_ref: str | None = None,
        max_attempts: int = 2,
    ) -> StructuredCompletion[T]:
        """Ask for JSON matching ``schema``; on invalid output, retry once with the errors."""
        conversation = list(messages)
        usages: list[LlmUsage] = []
        last_error = ""
        for attempt in range(1, max_attempts + 1):
            native = self._native_schema.get(tier.value, True)
            completion = await self.complete(
                tier,
                conversation,
                purpose=purpose,
                ticket_ref=ticket_ref,
                response_format=schema if native else None,
            )
            usages.append(completion.usage)
            try:
                value = schema.model_validate_json(_strip_json_fences(completion.text))
            except ValidationError as exc:
                last_error = "; ".join(
                    f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['msg']}"
                    for e in exc.errors()[:5]
                )
                logger.warning(
                    "llm_invalid_output", purpose=purpose, attempt=attempt, errors=last_error
                )
                conversation = [
                    *messages,
                    {"role": "assistant", "content": completion.text},
                    {
                        "role": "user",
                        "content": f"Your answer is not valid: {last_error}. "
                        "Reply again with JSON only, matching the requested schema.",
                    },
                ]
                continue
            return StructuredCompletion(value=value, usages=usages)
        msg = f"Invalid structured output for {purpose} after {max_attempts} attempts: {last_error}"
        raise LlmOutputError(msg, details={"purpose": purpose})
