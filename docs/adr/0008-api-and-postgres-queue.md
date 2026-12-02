# ADR 0008 — HTTP API, Postgres work queue and worker

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Tickets arrive over HTTP (e-mail ingestion, web form, chat), the agent takes seconds per
ticket and may fail transiently (LLM provider), and reviewers work from a web UI. The
dashboard needs aggregate KPIs. One database (Postgres) is already required.

## Decision

1. **API (FastAPI)**: `POST /v1/tickets` only *queues* the ticket (202) and returns
   immediately; `GET /v1/tickets` (keyset pagination, filters), `GET /v1/tickets/{ref}` (with
   the review payload while awaiting review), `POST .../review` (approve / edit / reject),
   `POST .../feedback` (CSAT 1–5), `GET /v1/metrics/summary|daily`.
   - `Idempotency-Key` header: a retried submission returns the existing ticket (200).
   - API keys (`X-API-Key`, `TRIAGE_API_KEYS` as `{"client": "key"}`), constant-time
     comparison, client name in logs; required (≥ 24 chars) outside local/test.
   - Errors are RFC 9457 problem details; unknown senders are accepted (no order data).
2. **Queue in Postgres**: a worker claims one ticket with an atomic
   `UPDATE … WHERE id = (SELECT … FOR UPDATE SKIP LOCKED LIMIT 1)`. Claimable: queued and
   due, or processing with a lock older than the visibility timeout (dead worker).
   Failures are retried with exponential backoff (10 s, 20 s…), then `failed` and routed to
   `trust_safety` for a human.
3. **Worker**: N concurrent loops per process, graceful shutdown on SIGTERM (in-flight
   tickets finish), `--exit-when-idle` for batch runs. Processing is at-least-once and made
   idempotent by the agent: one LangGraph thread per ticket; a re-delivered ticket resumes
   from its checkpoint instead of starting over.
4. **Ticket row mirrors the agent's decisions** (guardrail, intent, urgency, team, priority,
   classifier source, timestamps, review outcome, CSAT) so lists and KPIs are plain SQL; the
   full agent state stays in the checkpoint.
5. **KPIs** (SQL over a time window): auto-resolution rate (sent exactly as drafted / sent),
   first-response time p50/p90 (`closed_at − created_at`), draft time p50, cost per ticket
   (avg / p90, from `llm_calls`), CSAT average and distribution, share classified by the LLM,
   breakdowns by status, team, guardrail decision and urgency.

## Consequences

- No broker to operate. Postgres `SKIP LOCKED` comfortably handles this volume (thousands
  of tickets a day); if throughput ever required it, the claim step could move to Pub/Sub
  behind the same `process_next` interface.
- Verified: 10 concurrent claims on 5 tickets never share one; a dead worker's ticket is
  reclaimed after the timeout; retries then failure; idempotent submission; full
  API path with the real graph (scripted LLM). Coverage threshold (85%) is enforced on
  unit + integration tests together, since DB code is tested against Postgres.
- Live run: 6 golden tickets queued, processed by 3 concurrent loops with Gemini, reviewed
  and rated through the API; KPIs consistent (cost ≈ $0.003 per ticket).
- With `TRIAGE_FROZEN_NOW` (local demo), timestamps use the frozen clock, so response times
  in the demo are synthetic; production uses the real clock.
- Reviewers and customers share the API-key model for now; per-user authentication (OIDC)
  for reviewers would be the next step for a real deployment.
