# Triage

[![CI backend](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-backend.yml/badge.svg)](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-backend.yml)
[![CI frontend](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-frontend.yml/badge.svg)](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-frontend.yml)
[![End-to-end](https://github.com/GARRADHICHAM/Triage/actions/workflows/e2e.yml/badge.svg)](https://github.com/GARRADHICHAM/Triage/actions/workflows/e2e.yml)
[![CI deploy](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-deploy.yml/badge.svg)](https://github.com/GARRADHICHAM/Triage/actions/workflows/ci-deploy.yml)

AI-assisted customer support for an e-commerce company, in English and French. Triage
classifies and routes incoming tickets, drafts a grounded reply with a LangGraph agent
(policy documents + the customer's own orders), and **always waits for a human** before
anything is sent. Personal data never reaches the LLM, prompt injections and off-topic
requests are screened out, and every LLM call is costed per ticket.

> 🇫🇷 [Version française](README.fr.md)

## Results

Measured on held-out golden sets (243 tickets, EN + FR); every number links to its report.

| | Result |
|---|---|
| Retrieval | hit@3 **95.7%** EN / **95.1%** FR — [report](docs/evaluation/retrieval.md) |
| Guardrails | **100%** of known personal data masked; **38/38** attacks blocked; 240/243 legitimate tickets allowed — [report](docs/evaluation/guardrails.md) |
| Classification | intent **98.4%**, team **100%**, **$0.10 per 1,000 tickets** (3× cheaper than LLM-only) — [report](docs/evaluation/classification.md) |
| Agent | 100% routed right, grounded and in the customer's language; **$0.0027** and 7 s per ticket — [report](docs/evaluation/agent.md) |
| Reply quality | **81.3%** of drafts sendable after at most a light edit, by an LLM judge that caught 24/24 injected defects — [report](docs/evaluation/answers.md) |

What did *not* work as well is documented too: the agent's self-check is too lenient on
invented "we don't do X" statements ([ADR 0011](docs/adr/0011-llm-judge-evaluation.md)).

## How it works

```mermaid
flowchart LR
    C[Customer message] --> API[FastAPI] --> Q[(Postgres queue)] --> W[Worker]
    W --> A[LangGraph agent<br/>mask PII · screen · classify · retrieve · draft · fact-check]
    A --> R{Human review<br/>Next.js UI}
    R -->|approve / edit / reject| S[Reply sent]
    A -. cost, latency .-> D[Dashboard]
```

- **Guardrails first** — Presidio + spaCy anonymise locally; heuristics, then a
  nonce-delimited LLM screen catch injections and off-topic requests; fail closed.
- **Cheap where possible** — a local TF-IDF model classifies confident tickets, the LLM
  takes the rest; LiteLLM routes each task to a `fast`, `smart` or `strong` Gemini tier
  with fallbacks.
- **Deterministic agent** — a fixed LangGraph workflow (no free tool loop for an injected
  prompt to hijack), checkpointed in Postgres so the human review can happen hours later.
- **Measured, not assumed** — every stage has a ground-truth evaluation; reply quality is
  scored by an LLM judge that is itself validated.

Details: [architecture](docs/architecture.md) · [decisions (ADRs)](docs/adr/README.md) ·
[evaluation](docs/evaluation/) · [deployment](deploy/README.md) · [runbook](docs/runbook.md)

## Stack

Python 3.12 · LangGraph · LiteLLM (Gemini) · FastAPI · SQLAlchemy · Postgres 16 + pgvector ·
Presidio/spaCy · scikit-learn · Langfuse (optional) · Next.js 16 · Docker · Kubernetes ·
Terraform (GCP: GKE Autopilot, Cloud SQL, Secret Manager, IAP) · GitHub Actions

## Try it

**Without an API key** (deterministic offline LLM, the same path the end-to-end tests use):

```bash
make install db-up db-migrate data db-seed model-train agent-setup
cd backend
export TRIAGE_LLM_OFFLINE=true
uv run triage kb ingest --embedder hashing
uv run triage tickets import --split golden --limit 8
uv run triage worker run --exit-when-idle
uv run triage demo simulate                     # 30 days of history for the dashboard
make -C .. run                                  # API on :8000; in another terminal:
cp ../frontend/.env.example ../frontend/.env.local
make -C .. frontend-install frontend-dev        # UI on http://localhost:3000
```

**With a Gemini key** (`GEMINI_API_KEY` in `.env`): the same without `TRIAGE_LLM_OFFLINE`
and `--embedder hashing`, or the whole app from the production images:
`make app-up` (UI on :3000).

## Repository layout

```
backend/     Python service: API, worker, agent, guardrails, RAG, evaluation (uv, mypy --strict)
frontend/    Next.js review UI and dashboard (BFF, typed API client, EN/FR)
data/        kb/ policy documents EN/FR, eval/ golden sets and frozen evaluation cases
deploy/      Dockerfiles, Kubernetes (Kustomize), Terraform for GCP, deploy scripts
docs/        architecture, ADRs, evaluation reports, runbook
```

## Development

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
make worker           # process queued tickets (Ctrl+C to stop)
make run              # API on http://localhost:8000 (docs at /docs)
```

Quality checks (the same ones CI runs):

```bash
make check            # ruff format/lint + mypy --strict + unit tests
make test-all         # unit + integration (real Postgres) with coverage >= 85%, as in CI
make hooks            # install pre-commit hooks (after `git init`)
```

## Quality and delivery

| Workflow | What it does |
|---|---|
| CI backend | ruff, mypy --strict, unit + integration tests on real Postgres, coverage ≥ 85% |
| CI frontend | lint, types, Vitest, production build |
| End-to-end | whole stack with the offline LLM, Playwright on the review UI and dashboard |
| CI deploy | Terraform validate, kubeconform on every manifest, image build + hardened smoke test, actionlint |
| Deploy | after all of the above are green on `main`: push images (SBOM, provenance), migrate, roll out to GKE |
| Answer quality gate | weekly: real agent drafts judged by an LLM, fails below 80% sendable |

Secrets never leave Secret Manager; CI authenticates to GCP with OIDC (no keys); pre-commit
hooks run gitleaks.

## Data and licence

Tickets come from the [Bitext customer-support dataset](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)
(CDLA-Sharing-1.0, pinned by revision and checksum), linked to a deterministic synthetic
back office (2,000 customers, 6,000 orders). All customer data in this repository is
synthetic. "Lumen" is a fictional shop.
