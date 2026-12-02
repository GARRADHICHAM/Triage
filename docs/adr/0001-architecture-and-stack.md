# ADR 0001 — Overall architecture and technology stack

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

An e-commerce support team receives thousands of tickets, most about the same topics
(delivery, returns, invoices). Goal: answer faster without losing quality. This is a
portfolio project with a 3–4 week budget, so scope must stay controlled while the result
remains production-grade (tests, typing, error handling, docs, IaC, CI/CD).

## Decision

**Pipeline.** Ticket → input guardrails (PII anonymization, prompt-injection detection,
scope check) → classification (category + urgency) → routing to a team → LangGraph agent
(knowledge-base RAG + order lookup tools) → draft → grounding check → **human approval**
(LangGraph `interrupt` + Postgres checkpointer) → PII re-identification → send (simulated).

| Concern | Choice | Rationale |
|---|---|---|
| Language / API | Python 3.12, FastAPI, Pydantic v2, mypy `--strict` | Typed end to end |
| Agent | LangGraph | Explicit state machine, native human-in-the-loop |
| LLM provider | Google Gemini through **LiteLLM** `Router` (SDK, no proxy) | Model tiers (lite / flash / pro), retries, fallbacks, per-call cost; AI Studio key locally, Vertex AI (Workload Identity) on GCP |
| Storage | PostgreSQL 16 + pgvector (HNSW, 768-dim embeddings) + full-text search | One database for data, vectors, job queue and agent checkpoints |
| Job queue | Postgres table + `SELECT … FOR UPDATE SKIP LOCKED` | Separate worker without adding Redis/Celery |
| Observability | structlog (JSON) + Langfuse Cloud | Self-hosted Langfuse v3 (ClickHouse, Redis, S3) is too heavy for the budget |
| Frontend | Next.js + TypeScript, client types generated from the FastAPI OpenAPI spec | Review queue + KPI dashboard, FR/EN UI |
| Languages | Code/prompts in English; tickets handled in **English and French**; README in both | Reply in the customer's language |
| Cloud | GCP: GKE Autopilot, Cloud SQL, Artifact Registry, Secret Manager; Terraform | GitHub Actions authenticates with Workload Identity Federation (no JSON keys) |
| Data | Bitext customer-support dataset (EN) + LLM-translated, hand-reviewed FR subset; synthetic orders (Faker, fixed seed) | Labels available for evaluation |

## Consequences

- A single Postgres keeps operations simple; if queue throughput ever becomes a bottleneck,
  the queue can move to Pub/Sub behind the same worker interface.
- Using one LLM family for drafting and judging risks self-preference bias in evaluation:
  the judge uses a different tier and is calibrated against hand-labelled samples.
- Customer satisfaction is **simulated** (no real customers); the docs state this explicitly.
- GKE + Cloud SQL cost money while running: Terraform makes the environment easy to
  create and destroy for demos.
