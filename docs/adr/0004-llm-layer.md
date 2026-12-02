# ADR 0004 — LLM layer: tiered routing, structured outputs, cost tracking

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Several components call an LLM with very different needs: guardrails and classification
(every ticket, must be cheap and fast), answer drafting (quality matters), evaluation
judging (strongest model, offline). Costs must be known per ticket, provider incidents
or model deprecations must not take the service down, and outputs that drive code
(classification, guardrail verdicts) must be machine-readable.

## Decision

1. **Tiers, not model names.** Code asks for `fast`, `smart` or `strong`. Each tier is an
   ordered chain of models in configuration; LiteLLM's Router retries transient errors
   and falls back along the chain. Defaults (Gemini, pinned versions):

   | Tier | Primary | Fallback | Used for |
   |---|---|---|---|
   | fast | gemini-3.5-flash-lite | gemini-3.1-flash-lite | guardrails, classification |
   | smart | gemini-3.8-flash | gemini-3.7-flash | drafting, translation |
   | strong | gemini-pro-latest | gemini-3.8-flash | evaluation judge |

   Pinned versions avoid silent behaviour changes; `gemini-pro-latest` is the one
   exception because no non-deprecated pinned Pro model is available (2.5 was deprecated
   on 2026-12-01).
2. **Structured outputs.** `complete_structured(tier, messages, PydanticModel)` requests a
   JSON schema, validates the answer with Pydantic, and on failure retries once with the
   validation errors; a second failure raises `LlmOutputError` (never a half-parsed value).
3. **Usage tracking.** Every call, successful or not, is recorded in `llm_calls`: ticket
   reference, purpose, tier, model that actually answered (after fallback), tokens, cost
   (LiteLLM price table; `NULL` when unknown, never a fake 0), latency, error type. Cost
   per ticket is a `GROUP BY ticket_ref`. A recording failure is logged, never raised.
4. **Tracing.** Langfuse is optional (enabled when both keys are set): credentials are
   passed per call, each call is a generation named after its purpose and grouped by
   ticket (`session_id`).
5. **Secrets.** The Gemini key is read from settings and passed explicitly to LiteLLM; it
   is never exported to the process environment or logged.

## Consequences

- Swapping a model, a provider or adding a fallback is a configuration change.
- **Findings from the first live run** (`make llm-check`):
  - recent Gemini models reject `temperature`: one unsupported parameter failed a whole
    chain. Sampling parameters are now sent only when a caller asks, and deployments use
    `drop_params` so a fallback with fewer capabilities ignores them instead of failing;
  - the fallback worked as designed (`3.5-flash-lite` → `3.1-flash-lite` during that bug);
  - `gemini-3.8-flash` is a reasoning model: ~270 reasoning tokens for a one-word answer.
    `reasoning_effort="low"` (configurable per tier) removes them with the same answer;
  - `gemini-pro-latest` currently resolves to `gemini-3.1-pro-preview` (recorded per call).
- **Correction (found later, while debugging CI):** importing LiteLLM in its default
  `DEV` mode calls `dotenv.load_dotenv()`, which walked up from the virtualenv, found the
  repository `.env` and copied every variable, the Gemini key included, into
  `os.environ`, contradicting decision 5 on developer machines, and making local test runs
  differ from CI (tests passed locally only because of the leaked variables). Fixed by
  setting `LITELLM_MODE=PRODUCTION` when the `triage` package is imported, before LiteLLM;
  a regression test checks no key reaches the environment, and tests never read `.env`.
- Every ticket's cost is auditable call by call; the dashboard aggregates `llm_calls`.
- Tests use a scripted router: the whole layer is tested without network or key.
- The Langfuse integration is wired through LiteLLM's callback but has not been exercised
  against a live Langfuse project yet; it is optional and off by default.
- The French evaluation tickets (`data/eval/golden_fr.jsonl`) are produced with this layer
  (`triage data translate`): templates are translated with placeholders preserved and
  verified, then re-linked to French customers and orders.
