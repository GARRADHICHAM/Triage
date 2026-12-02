# Triage

AI-assisted customer-support triage for an e-commerce company: classify and route
tickets, draft grounded answers with a LangGraph agent (RAG + order lookup), keep a
human in the loop before anything is sent, and track quality and cost per ticket.

> 🇫🇷 Version française : [README.fr.md](README.fr.md) *(coming with the docs step)*

**Status:** step 1 of 13 — project foundation. See [ADR 0001](docs/adr/0001-architecture-and-stack.md)
for the architecture and stack decisions.

## Repository layout

```
backend/     Python service (FastAPI API, worker, agent) — uv, ruff, mypy --strict, pytest
frontend/    Next.js review queue & dashboard (later step)
deploy/      Dockerfiles, Kubernetes manifests, Terraform for GCP (later step)
docs/        Architecture decision records, evaluation, runbook
```

## Local development

Prerequisites: [uv](https://docs.astral.sh/uv/), Docker, GNU make.

```bash
make install          # backend deps + creates .env from .env.example
make db-up            # Postgres 16 + pgvector, waits until healthy
make run              # API on http://localhost:8000 (docs at /docs)
```

Quality checks (the same ones CI runs):

```bash
make check            # ruff format/lint + mypy --strict + unit tests with coverage
make test-integration # tests against a real Postgres (testcontainers, needs Docker)
make hooks            # install pre-commit hooks (after `git init`)
```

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
