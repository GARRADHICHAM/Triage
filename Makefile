.DEFAULT_GOAL := help
SHELL := /bin/bash
BACKEND := backend
UV := uv run --directory $(BACKEND)

.PHONY: images app-up app-down deploy-check eval-answers frontend-install frontend-dev frontend-check frontend-e2e api-types test-all help install hooks db-up db-down db-reset db-migrate db-seed data-download data-build data kb-ingest eval-retrieval llm-check data-translate eval-guardrails model-train eval-classification agent-setup eval-agent worker run lint format typecheck test test-integration check

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

install: ## Install backend dependencies (creates backend/.venv)
	uv sync --directory $(BACKEND)
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example")

hooks: ## Install git pre-commit hooks (needs `git init` first)
	$(UV) pre-commit install

db-up: ## Start Postgres + pgvector and wait until healthy
	docker compose up -d --wait postgres

db-down: ## Stop local services (data is kept)
	docker compose down

db-reset: ## Stop local services and DELETE the database volume
	docker compose down -v

db-migrate: ## Apply database migrations (alembic upgrade head)
	$(UV) alembic upgrade head

db-seed: ## Load the synthetic back office (customers, orders, refunds) into Postgres
	$(UV) triage db seed

data-download: ## Download the pinned Bitext dataset into data/raw
	$(UV) triage data download

data-build: ## Build labelled tickets: data/generated (train/test) + data/eval (golden)
	$(UV) triage data build

data: data-download data-build ## Download + build the dataset

kb-ingest: ## Embed and index the knowledge base (data/kb) into Postgres (needs GEMINI_API_KEY)
	$(UV) triage kb ingest

eval-retrieval: ## Evaluate retrieval on the golden set; report in docs/evaluation/retrieval.md
	$(UV) triage eval retrieval --output ../docs/evaluation/retrieval.md

llm-check: ## Ping every model tier (fast/smart/strong) with the configured key
	$(UV) triage llm check

data-translate: ## Build the French golden set by translating test tickets (Gemini)
	$(UV) triage data translate

eval-guardrails: ## PII leaks, injection and scope screening; report in docs/evaluation/guardrails.md
	$(UV) triage eval guardrails --output ../docs/evaluation/guardrails.md

model-train: ## Train the TF-IDF baseline and tune the cascade threshold (dev split)
	$(UV) triage model train

eval-classification: ## Baseline vs. LLM vs. cascade; report in docs/evaluation/classification.md
	$(UV) triage eval classification --output ../docs/evaluation/classification.md

agent-setup: ## Create the LangGraph checkpoint tables in Postgres (idempotent)
	$(UV) triage agent setup

eval-agent: ## End-to-end agent run up to review on a golden sample; docs/evaluation/agent.md
	$(UV) triage eval agent --output ../docs/evaluation/agent.md

worker: ## Run the queue worker (processes queued tickets until Ctrl+C)
	$(UV) triage worker run

run: ## Run the API with auto-reload on http://localhost:8000
	$(UV) uvicorn triage.api.app:create_app --factory --reload --no-access-log

format: ## Auto-format and auto-fix lint issues
	$(UV) ruff format .
	$(UV) ruff check --fix .

lint: ## Check formatting and lint rules
	$(UV) ruff format --check .
	$(UV) ruff check .

typecheck: ## Static type checking (mypy --strict)
	$(UV) mypy

test: ## Unit tests (fast, no Docker)
	$(UV) pytest -m "not integration"

test-integration: ## Integration tests (needs Docker)
	$(UV) pytest -m integration

test-all: ## Unit + integration tests with coverage (>= 85%, as in CI; needs Docker)
	$(UV) pytest --cov --cov-report=term-missing

check: lint typecheck test ## Lint, types and unit tests (`make test-all` adds integration + coverage)

frontend-install: ## Install frontend dependencies (npm ci)
	cd frontend && npm ci

frontend-dev: ## Next.js dev server on http://localhost:3000 (needs the API running)
	cd frontend && npm run dev

frontend-check: ## Frontend lint + typecheck + unit tests + production build
	cd frontend && npm run lint && npm run typecheck && npm test && npm run build

frontend-e2e: ## Playwright tests against a running stack (API + built frontend on :3000)
	cd frontend && npm run test:e2e

api-types: ## Export the OpenAPI schema and regenerate the frontend TypeScript types
	$(UV) triage api openapi --output ../frontend/openapi.json
	cd frontend && npm run gen:api

eval-answers: ## Agent drafts on golden tickets + LLM judge report (docs/evaluation/answers.md)
	$(UV) triage eval answers-generate
	$(UV) triage eval answers-judge --output ../docs/evaluation/answers.md

images: ## Build the production images (backend + frontend) locally
	docker compose --profile app build bootstrap frontend

app-up: ## Run the whole app from the production images (Postgres, bootstrap, API, worker, UI)
	docker compose --profile app up -d

app-down: ## Stop the containerised app (Postgres data is kept)
	docker compose --profile app down

deploy-check: ## Validate Terraform and render + schema-check every Kubernetes manifest
	deploy/scripts/validate.sh
