# ADR 0007 — Support agent: a LangGraph workflow with human review

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

The agent must answer from Lumen's policies and the customer's orders, in the customer's
language, and nothing may be sent without a human decision. Tickets are untrusted input.
Reviews can happen hours after drafting, from another process.

## Decision

1. **Workflow, not a free tool-calling agent.** The path is known for every ticket:

   `screen → classify → gather_context → draft → check_grounding (→ revise once) →
   human_review (interrupt) → finalize`; out-of-scope tickets get the templated refusal,
   blocked ones go to review without a draft.

   Context gathering is deterministic, so there is no tool for an injected prompt to
   hijack, cost and latency are predictable, and every step is unit-testable. The LLM
   writes text only.
2. **Retrieval query = detected intent description + anonymized text.** Measured on the
   golden sets: EN hit@3 95.1% → 100%, hit@1 85.2% → 93.8%; FR hit@1 86.4% → 97.5% with a
   correct intent (FR intents come from the LLM in the cascade, ~95% accurate).
3. **Order lookup is read-only and scoped** to the ticket's customer: a quoted order of
   someone else is reported as "not found", never shown. The view has no personal data.
   Context = quoted orders, 3 most recent, open orders and recent refunds (max 6).
   Lateness is computed in code ("LATE by 8 days"), not by the LLM.
4. **Grounding check** (fast tier) lists unsupported claims and policy violations; one
   revision with that feedback, then the reviewer sees any remaining issue.
5. **Human review** with `interrupt()`; resume with `approve | edit | reject`. The decision
   is validated *before* resuming (a failed resume would be replayed by LangGraph).
   `auto_resolved` = approved without edit (the KPI for the dashboard).
6. **Durable state**: `AsyncPostgresSaver` on the application database, one thread per
   ticket. Dependencies (LLM, retriever, order lookup, clock) are passed as runtime
   context, never checkpointed. An integration test starts a ticket in one service
   instance and approves it from another.
7. **Injectable clock**: the synthetic data is anchored at 2026-11-30 12:00 UTC
   (`TRIAGE_FROZEN_NOW`); production uses the real time.
8. **Structured output without native schema on the smart tier.** Measured on the drafting
   prompt: `gemini-3.8-flash` took 66 s with constrained decoding vs 6 s without, for the
   same valid JSON. JSON is requested in the prompt and validated with Pydantic (one
   corrective retry); the fast tier keeps the native schema (sub-second either way).

## Results ([report](../evaluation/agent.md), 54 tickets: one per intent, EN and FR)

| Routed right | Grounded (1st / after loop) | Relevant policy | Quoted order used | Right language | Cost / ticket | Latency p50 / max |
|---:|---:|---:|---:|---:|---:|---:|
| 54/54 | 93% / 100% | 53/54 | 6/6 | 54/54 | $0.0027 | 7.3 s / 17.6 s |

## Consequences and limits

- These are automatic checks, not a judgement of answer quality: the LLM-as-judge
  evaluation (faithfulness, helpfulness, tone, policy compliance) is step 11.
- The grounding checker is itself an LLM (fast tier): it can miss subtle errors; the
  human review is the real safety net.
- Escalation phrases can still pull retrieval off-topic (`TCK-FR-000031`).
- PII lives in the checkpoints (raw text, token mapping) in our own database: retention
  and access must be handled like the tickets table (step 8).
- The first drafting run took 107 s per ticket: without measuring per model and per
  setting, the cause (constrained decoding) would have been invisible.
