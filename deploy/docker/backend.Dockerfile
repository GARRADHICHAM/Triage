# syntax=docker/dockerfile:1.7
# Backend image: API, worker and one-off jobs (migrations, seeding, indexing) share it.
# Build from the repository root:  docker build -f deploy/docker/backend.Dockerfile .

ARG PYTHON_IMAGE=python:3.12-slim-bookworm

FROM ${PYTHON_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

# ---------------------------------------------------------------- dependencies + package
FROM base AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /bin/uv
WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable

# ---------------------------------------------------------------- baseline model
# Trained at build time from the pinned, checksum-verified Bitext dataset: reproducible.
FROM builder AS model
ENV TRIAGE_DATA_DIR=/app/data LITELLM_MODE=PRODUCTION LITELLM_LOCAL_MODEL_COST_MAP=True
COPY data/eval /app/data/eval
RUN /app/backend/.venv/bin/triage data download \
 && /app/backend/.venv/bin/triage data build \
 && /app/backend/.venv/bin/triage model train

# ---------------------------------------------------------------- runtime
FROM base AS runtime
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --no-create-home app
WORKDIR /app/backend
COPY --from=builder /app/backend/.venv ./.venv
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY data/kb /app/data/kb
COPY data/eval /app/data/eval
COPY --from=model /app/data/generated/models /app/data/generated/models
# Test-split tickets, only used by the optional demo-history job.
COPY --from=model /app/data/generated/tickets_test.jsonl /app/data/generated/
ENV PATH=/app/backend/.venv/bin:$PATH \
    TRIAGE_DATA_DIR=/app/data \
    TRIAGE_LOG_FORMAT=json \
    LITELLM_MODE=PRODUCTION \
    LITELLM_LOCAL_MODEL_COST_MAP=True \
    HOME=/tmp \
    XDG_CACHE_HOME=/tmp/.cache
USER 10001:10001
EXPOSE 8000
# Default: the API. The worker and jobs override the command (see deploy/k8s).
CMD ["uvicorn", "triage.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers"]
