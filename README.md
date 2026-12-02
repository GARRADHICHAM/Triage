# Triage

AI-assisted customer-support triage for an e-commerce company: classify and route
tickets, draft grounded answers with a LangGraph agent (RAG + order lookup), keep a
human in the loop before anything is sent, and track quality and cost per ticket.

> 🇫🇷 Version française : [README.fr.md](README.fr.md) *(coming with the docs step)*

**Status:** step 7 of 13 — LangGraph agent with human review. Architecture decisions:
[ADR 0001](docs/adr/0001-architecture-and-stack.md) (stack),
[ADR 0002](docs/adr/0002-dataset-and-synthetic-back-office.md) (dataset),
[ADR 0003](docs/adr/0003-rag-hybrid-retrieval.md) (retrieval),
[ADR 0004](docs/adr/0004-llm-layer.md) (LLM layer),
[ADR 0005](docs/adr/0005-guardrails.md) (guardrails),
[ADR 0006](docs/adr/0006-classification-cascade.md) (classification),
[ADR 0007](docs/adr/0007-agent-workflow.md) (agent).

## Repository layout

```
backend/     Python service (FastAPI API, worker, agent) — uv, ruff, mypy --strict, pytest
data/        kb/ (policy documents EN/FR), eval/ (golden set); raw/ + generated/ rebuilt by `make data`
frontend/    Next.js review queue & dashboard (later step)
deploy/      Dockerfiles, Kubernetes manifests, Terraform for GCP (later step)
docs/        Architecture decision records, evaluation, runbook
```

## Local development

Prerequisites: [uv](https://docs.astral.sh/uv/), Docker, GNU make.

```bash
make install          # backend deps + creates .env from .env.example
make db-up            # Postgres 16 + pgvector, waits until healthy
make db-migrate       # apply Alembic migrations
make data             # download the pinned Bitext dataset + build labelled tickets
make db-seed          # load the synthetic back office (customers, orders, refunds)
make kb-ingest        # embed + index the knowledge base (needs GEMINI_API_KEY in .env)
make eval-retrieval   # hit@k / MRR of vector, keyword and hybrid search on the golden set
make llm-check        # ping each model tier (fast / smart / strong) with your key
make data-translate   # build the French golden set (translation with Gemini)
make eval-guardrails  # PII leaks + injection / out-of-scope screening
make model-train      # train the TF-IDF baseline, tune the cascade threshold
make eval-classification # baseline vs. LLM vs. cascade (intent, urgency, team, cost)
make agent-setup      # create the LangGraph checkpoint tables
make eval-agent       # end-to-end agent run up to human review on a golden sample
make run              # API on http://localhost:8000 (docs at /docs)
```

Quality checks (the same ones CI runs):

```bash
make check            # ruff format/lint + mypy --strict + unit tests with coverage
make test-integration # tests against a real Postgres (testcontainers, needs Docker)
make hooks            # install pre-commit hooks (after `git init`)
```

## Data

Support tickets come from the public [Bitext dataset](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)
(CDLA-Sharing-1.0), linked to a deterministic synthetic back office: 2,000 customers,
6,000 orders with realistic lifecycles (late shipments, returns, refunds). Each ticket
carries ground truth for every stage: category, intent, urgency, the order it is about,
and the exact personal data it contains. See [data/eval/README.md](data/eval/README.md).

## Retrieval (RAG)

28 policy documents (14 per language) are chunked by section and indexed in Postgres with
both a pgvector embedding (Gemini, 768-d, HNSW) and a language-aware full-text vector.
Search fuses the two rankings with Reciprocal Rank Fusion and stays in the ticket's
language. Results: [docs/evaluation](docs/evaluation/).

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
[docs/evaluation/guardrails.md](docs/evaluation/guardrails.md).

## Classification and routing

A local TF-IDF + logistic-regression model classifies the ticket (intent, urgency) when it
is confident and knows the language; otherwise a fast-tier LLM does. Intent → category →
team, urgency → priority. On the golden sets the cascade reaches 98.4% intent and 100% team
accuracy at $0.10 per 1,000 tickets, 3× cheaper than the LLM alone:
[docs/evaluation/classification.md](docs/evaluation/classification.md).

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
customer's language, $0.0027 and 7 s (p50) per ticket: [docs/evaluation/agent.md](docs/evaluation/agent.md).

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
