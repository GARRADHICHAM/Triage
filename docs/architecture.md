# Architecture

How a ticket flows through the system, then each component in detail. Decisions and the
alternatives that were rejected are in the [ADRs](adr/README.md); measured results in
[evaluation](evaluation/).

## Overview

```mermaid
flowchart LR
    C[Customer message<br/>email / form / chat] -->|POST /v1/tickets| API[FastAPI API]
    API -->|queued| Q[(Postgres<br/>tickets queue)]
    Q -->|FOR UPDATE SKIP LOCKED| W[Worker]
    subgraph Agent [LangGraph agent, checkpointed in Postgres]
      direction TB
      S[Screen<br/>PII masking · injection · scope] --> K[Classify<br/>TF-IDF → LLM cascade]
      K --> G[Gather context<br/>RAG policies + customer orders]
      G --> D[Draft<br/>customer's language]
      D --> F[Grounding check<br/>≤ 1 revision]
      F --> H{Human review<br/>interrupt}
    end
    W --> S
    H -->|awaiting_review| UI[Next.js review UI<br/>BFF, EN/FR]
    UI -->|approve / edit / reject| API
    API -->|resume| H
    H --> E[Final reply<br/>PII restored]
    W -. every LLM call .-> L[(llm_calls<br/>tokens · cost · latency)]
    L --> DB[Dashboard<br/>auto-resolution · response time · cost · CSAT]
```

| Layer | Technology |
|---|---|
| Agent | LangGraph (StateGraph, `interrupt`, `AsyncPostgresSaver`) |
| LLM access | LiteLLM Router over Gemini: `fast` / `smart` / `strong` tiers with fallbacks |
| Retrieval | Postgres 16 + pgvector (HNSW) + full-text, Reciprocal Rank Fusion |
| Guardrails | Presidio + spaCy (EN/FR), heuristics, nonce-delimited LLM screening |
| API / worker | FastAPI, SQLAlchemy 2 async, Alembic, Postgres as the queue |
| Frontend | Next.js 16 (App Router, BFF, next-intl, typed OpenAPI client) |
| Observability | structlog JSON, request ids, per-call cost ledger, optional Langfuse |
| Delivery | Docker, Kubernetes (Kustomize), Terraform on GCP, GitHub Actions |

## Ticket lifecycle

```
queued ──worker──▶ processing ──agent──▶ awaiting_review ──human──▶ sent | rejected
   ▲                   │
   └── retry (10 s, 20 s, ...) ── error; after 3 attempts ──▶ failed (team trust_safety)
```

- A worker killed mid-ticket leaves it `processing`; another worker reclaims it after the
  10-minute visibility timeout and the agent resumes from its last checkpoint.
- Tickets the guardrails block (or whose screening fails) skip drafting and wait for a human
  with the reason; out-of-scope requests get a polite refusal draft, still reviewed.
- "Auto-resolved" on the dashboard = approved without edits.

## Data model

| Table | Content |
|---|---|
| `customers`, `products`, `orders`, `order_items`, `refunds` | synthetic back office (read-only for the agent) |
| `kb_documents`, `kb_chunks` | policy documents, chunks with embedding + `tsvector` |
| `tickets` | queue + lifecycle + classification + review outcome + CSAT |
| `llm_calls` | one row per LLM call: ticket, purpose, model, tokens, cost, latency |
| `checkpoint*` | LangGraph state, so a review can resume days later |

Personal data: the LLM only ever sees anonymised text; originals stay in `tickets.body`
and are restored in the final reply after review.

## Data

Support tickets come from the public [Bitext dataset](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)
(CDLA-Sharing-1.0), linked to a deterministic synthetic back office: 2,000 customers,
6,000 orders with realistic lifecycles (late shipments, returns, refunds). Each ticket
carries ground truth for every stage: category, intent, urgency, the order it is about,
and the exact personal data it contains. See [data/eval/README.md](../data/eval/README.md).

## Retrieval (RAG)

28 policy documents (14 per language) are chunked by section and indexed in Postgres with
both a pgvector embedding (Gemini, 768-d, HNSW) and a language-aware full-text vector.
Search fuses the two rankings with Reciprocal Rank Fusion and stays in the ticket's
language. Results: [docs/evaluation](evaluation/).

Without an API key, every command accepts `--embedder hashing` (offline, not semantic).

## LLM layer

Code asks for a tier (`fast`, `smart`, `strong`), never a model: each tier is a chain of
Gemini models with automatic fallback (LiteLLM Router). Structured outputs are validated
with Pydantic (one corrective retry). Every call is recorded in `llm_calls` with its
ticket, model, tokens, cost and latency, which gives the cost per ticket. Langfuse
tracing is optional (`TRIAGE_LANGFUSE_*` in `.env`).

## Guardrails

Before any LLM sees a ticket: personal data is anonymized **locally** (Presidio + spaCy,
EN/FR: names, e-mails, phones, addresses, cards, IBANs) into reversible tokens such as
`<PERSON_1>`; known injection phrasings are blocked by local heuristics; one cheap LLM call
then screens the anonymized text for paraphrased injections and out-of-scope requests.
If screening fails, the ticket goes to a human (fail closed). Results:
[docs/evaluation/guardrails.md](evaluation/guardrails.md).

## Classification and routing

A local TF-IDF + logistic-regression model classifies the ticket (intent, urgency) when it
is confident and knows the language; otherwise a fast-tier LLM does. Intent → category →
team, urgency → priority. On the golden sets the cascade reaches 98.4% intent and 100% team
accuracy at $0.10 per 1,000 tickets, 3× cheaper than the LLM alone:
[docs/evaluation/classification.md](evaluation/classification.md).

## Agent

A LangGraph workflow: guardrails → classification → context (policies retrieved with an
intent-prefixed query, the customer's own orders, read-only) → draft in the customer's
language → grounding check (one revision) → **pause for human review** (`interrupt`,
state checkpointed in Postgres) → send. Try it:

```bash
uv run --directory backend triage agent run TCK-012338        # drafts, then waits
uv run --directory backend triage agent review TCK-012338 --action approve
```

On 54 golden tickets: 100% routed right, 100% grounded after the revision loop, 100% in the
customer's language, $0.0027 and 7 s (p50) per ticket: [docs/evaluation/agent.md](evaluation/agent.md).

## API

| Endpoint | Purpose |
|---|---|
| `POST /v1/tickets` | queue a customer message (202; `Idempotency-Key` supported) |
| `GET /v1/tickets?status=awaiting_review&team=billing` | review queue (keyset pagination) |
| `GET /v1/tickets/{ref}` | ticket + what the reviewer needs (draft, sources, orders, checks) |
| `POST /v1/tickets/{ref}/review` | `approve`, `edit` (with the final text) or `reject` |
| `POST /v1/tickets/{ref}/feedback` | customer satisfaction 1–5 |
| `GET /v1/metrics/summary`, `/v1/metrics/daily` | KPIs: auto-resolution, response time, cost per ticket, CSAT |

Authentication: `X-API-Key` (keys in `TRIAGE_API_KEYS`). A worker (`make worker`) claims
queued tickets from Postgres (`FOR UPDATE SKIP LOCKED`), runs the agent up to the human
review, retries failures with backoff. Demo:

```bash
uv run --directory backend triage tickets import --split golden --limit 10
uv run --directory backend triage worker run --exit-when-idle
```

## Review UI

Next.js 16 frontend (`frontend/`): a review queue sorted by priority and age, and a ticket
screen with the customer message, the editable draft, the policies and orders it used, the
fact check and the guardrail decision. "Send" approves the draft as is or sends the edited
text; the API key stays on the server. English and French.

```bash
make api-types        # regenerate the frontend's TypeScript types from the API schema
make frontend-install && make frontend-dev   # http://localhost:3000 (API on :8000)
make frontend-check   # lint, types, unit tests, production build
make frontend-e2e     # Playwright against the running stack
```

## Dashboard

`/en/dashboard` (or `/fr/...`): auto-resolution rate, first-response time, cost per ticket,
customer satisfaction, share classified by the LLM, daily trends and breakdowns by team,
urgency, guardrail decision and status, over 7, 30 or 90 days. Every chart has a hover
tooltip and a data table.

```bash
uv run --directory backend triage demo simulate   # 30 days of simulated history (SIM- tickets)
uv run --directory backend triage demo clear      # remove it
```

The simulation uses the costs, latencies and accuracy measured in this project; reviewer
and customer behaviour is assumed ([ADR 0010](adr/0010-dashboard-simulation-offline-e2e.md)).

**No API key?** `TRIAGE_LLM_OFFLINE=true` runs the whole pipeline with a deterministic
offline LLM (index the knowledge base with `triage kb ingest --embedder hashing`). CI uses
it for the end-to-end tests (`.github/workflows/e2e.yml`).

## API conventions

- Health probes: `GET /health/live` (process up) and `GET /health/ready` (database reachable).
- Every response carries an `X-Request-ID` header (propagated if the caller sends a valid one);
  the same id appears in every log line for that request.
- Errors use [RFC 9457 Problem Details](https://www.rfc-editor.org/rfc/rfc9457)
  (`application/problem+json`) with a stable machine-readable `code`. Server errors never
  expose internal details, and validation errors never echo the submitted input (it may
  contain personal data).

## Configuration

All settings are environment variables prefixed with `TRIAGE_` (see `.env.example` and
`backend/src/triage/config.py`). Outside `local`/`test`, the app refuses to start with the
development database password.
