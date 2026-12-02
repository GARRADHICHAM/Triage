# ADR 0010 — Dashboard, simulated history and keyless end-to-end tests

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

The dashboard must show the four KPIs of the brief (auto-resolution rate, response time,
cost, satisfaction) and their trends. A portfolio project has no real traffic, and a dozen
demo tickets make meaningless charts. End-to-end tests must run in CI, where the Gemini
key is not available.

## Decision

1. **Dashboard** (`/[locale]/dashboard`, 7 / 30 / 90 days, window computed on the server's
   clock via `?days=`): a KPI row (tickets, auto-resolution, median first response with p90
   and draft time, cost per ticket avg / p90 / total, CSAT with count, share classified by
   the LLM), daily lines (volume received vs. replied, auto-resolution rate), columns (LLM
   cost per day, CSAT distribution), ranked bars (team, urgency, guardrail, status).
   - Built with the data-viz method: form chosen per data job, one axis per chart,
     categorical slots 1–2 validated by script for colour-vision deficiency and contrast in
     light *and* dark (dark steps selected, not flipped), 2 px lines, 4 px rounded data
     ends, recessive grid, legend + direct end labels (pushed apart when close), hover
     crosshair / per-column tooltips, and a data table under every chart (also the relief
     for the light-mode orange's 2.9:1 contrast).
   - Plain SVG components (no chart library). Server Components pass a serialisable
     format spec (`"count" | "percent" | "usd"`), not functions, to the client charts.
   - Screenshots in both themes were reviewed; three layout bugs were found and fixed
     (overlapping end labels, French currency axis labels clipped, wrapped KPI values).
2. **Simulated history** (`triage demo simulate`, `SIM-` tickets, idempotent replace):
   classification accuracy, classifier source per language, guardrail rates, per-call
   costs and latencies, and the revision rate come from this project's measurements;
   reviewer behaviour (approve / edit / reject), review delays (opening hours) and CSAT are
   explicit assumptions in `SimulationConfig`. The dashboard states that it includes
   simulated history. Simulated tickets are always closed, so the review queue only shows
   tickets with a real agent run.
3. **Offline LLM mode** (`TRIAGE_LLM_OFFLINE=true`, refused in staging / production): a
   deterministic router answers each step by its purpose (passed in LiteLLM `metadata`,
   never sent to a model) and embeddings use the hashing embedder. The real graph,
   guardrails, queue, worker and API run unchanged.
4. **End-to-end CI** (`.github/workflows/e2e.yml`): Postgres service → migrations, data
   build, seed, hashing index, baseline training → worker processes 12 golden tickets
   offline → simulated history → API + production frontend build → Playwright (review
   approve / edit, not-found, language switch, dashboard KPIs, tooltip, data table,
   period selector).

## Consequences

- The KPIs are computed by the same SQL whether tickets are real or simulated; with real
  traffic, `triage demo clear` removes the simulation.
- Simulated reviewer / customer behaviour must not be read as a result of the project:
  only the cost, latency and accuracy inputs are measured.
- Offline mode needs a knowledge base indexed with the hashing embedder
  (`triage kb ingest --embedder hashing`); mixing vector spaces returns irrelevant policies.
- Writing the simulation's tests exposed a real bug (LLM calls generated for tickets that
  were then dropped, leaving orphan `llm_calls` rows); fixed before commit.
