# Triage

AI-assisted customer-support triage for an e-commerce company: classify and route
tickets, draft grounded answers with a LangGraph agent (RAG + order lookup), keep a
human in the loop before anything is sent, and track quality and cost per ticket.

> 🇫🇷 Version française : [README.fr.md](README.fr.md) *(coming with the docs step)*

**Status:** step 12 of 13 — deployment on GCP. Architecture decisions:
[ADR 0001](docs/adr/0001-architecture-and-stack.md) (stack),
[ADR 0002](docs/adr/0002-dataset-and-synthetic-back-office.md) (dataset),
[ADR 0003](docs/adr/0003-rag-hybrid-retrieval.md) (retrieval),
[ADR 0004](docs/adr/0004-llm-layer.md) (LLM layer),
[ADR 0005](docs/adr/0005-guardrails.md) (guardrails),
[ADR 0006](docs/adr/0006-classification-cascade.md) (classification),
[ADR 0007](docs/adr/0007-agent-workflow.md) (agent),
[ADR 0008](docs/adr/0008-api-and-postgres-queue.md) (API and queue),
[ADR 0009](docs/adr/0009-frontend-bff.md) (frontend),
[ADR 0010](docs/adr/0010-dashboard-simulation-offline-e2e.md) (dashboard, simulation, e2e),
[ADR 0011](docs/adr/0011-llm-judge-evaluation.md) (LLM judge),
[ADR 0012](docs/adr/0012-gcp-deployment.md) (GCP deployment).

## Repository layout

```
backend/     Python service (FastAPI API, worker, agent) — uv, ruff, mypy --strict, pytest
data/        kb/ (policy documents EN/FR), eval/ (golden set); raw/ + generated/ rebuilt by `make data`
frontend/    Next.js review UI (BFF, typed API client, EN/FR) — see frontend/README.md
deploy/      Dockerfiles, Kubernetes manifests, Terraform for GCP — see deploy/README.md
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
make agent-setup      # LangGraph checkpoint tables
make worker           # process queued tickets (Ctrl+C to stop)
make run              # API on http://localhost:8000 (docs at /docs)
```

Quality checks (the same ones CI runs):

```bash
make check            # ruff format/lint + mypy --strict + unit tests
make test-all         # unit + integration (real Postgres) with coverage >= 85%, as in CI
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
and customer behaviour is assumed ([ADR 0010](docs/adr/0010-dashboard-simulation-offline-e2e.md)).

**No API key?** `TRIAGE_LLM_OFFLINE=true` runs the whole pipeline with a deterministic
offline LLM (index the knowledge base with `triage kb ingest --embedder hashing`). CI uses
it for the end-to-end tests (`.github/workflows/e2e.yml`).

## Evaluation

| What | Result | Report |
|---|---|---|
| Retrieval (EN / FR) | hit@3 95.7% / 95.1% | [retrieval](docs/evaluation/retrieval.md) |
| Guardrails | 100% of known PII masked, 38/38 attacks blocked, 240/243 golden allowed | [guardrails](docs/evaluation/guardrails.md) |
| Classification (cascade) | intent 98.4%, team 100%, $0.10 / 1,000 tickets | [classification](docs/evaluation/classification.md) |
| Agent end-to-end | 100% routed, grounded and in the right language (54 tickets) | [agent](docs/evaluation/agent.md) |
| Reply quality (LLM judge) | 81.3% sendable after at most a light touch; judge caught 24/24 injected defects, κ 0.62 vs. reference labels | [answers](docs/evaluation/answers.md) |

`make eval-answers` regenerates the drafts and judges them; `.github/workflows/eval.yml`
runs it weekly as a quality gate (needs the `GEMINI_API_KEY` repository secret).

## Deployment

Production images (`deploy/docker`), Kubernetes manifests (`deploy/k8s`, Kustomize) and
Terraform for GCP (`deploy/terraform`): GKE Autopilot, Cloud SQL Postgres + pgvector,
Artifact Registry, Secret Manager + External Secrets, Workload Identity, Identity-Aware
Proxy in front of the UI. Step-by-step guide and architecture: [deploy/README.md](deploy/README.md).

```bash
make app-up        # whole app from the production images, locally (Docker Compose)
make deploy-check  # terraform validate + kubeconform on every rendered manifest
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
