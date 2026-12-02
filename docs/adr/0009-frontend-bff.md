# ADR 0009 — Frontend: Next.js as a backend-for-frontend with a generated API contract

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

Reviewers need a fast queue and a ticket screen showing everything the agent used (draft,
sources, orders, fact check, guardrails), in English or French. The backend API is
protected by API keys that must never reach a browser. Backend and frontend evolve
together and must not drift apart silently.

## Decision

1. **Next.js 16 (App Router) as a BFF**: data is read in Server Components and mutations go
   through Server Actions; the API client is `server-only` and its key comes from server
   env vars (no `NEXT_PUBLIC_`). Verified: the key appears in no HTML page and no JS bundle.
2. **Generated contract**: the backend exports its OpenAPI schema
   (`triage api openapi`, deterministic output); `openapi-typescript` generates the types and
   `openapi-fetch` gives a typed client. CI regenerates both and fails on any difference.
3. **Cache Components + Partial Prerendering** (defaults of this Next version): the shell
   (header, titles, filters) is prerendered; ticket data is fetched uncached inside
   `<Suspense>`. The locale comes from `next/root-params` so pages with a runtime `ref` stay
   prerenderable.
4. **i18n with next-intl** (`/en`, `/fr`, `Accept-Language` redirect via `proxy.ts`, the Next
   16 name for middleware); every domain label (status, team, priority, guardrail) is
   translated; both catalogues are checked for identical keys.
5. **Review semantics decided server-side**: the reviewer only chooses "send" or "reject";
   the Server Action re-reads the draft from the API and sends `approve` if the text is
   unchanged, `edit` otherwise. A modified client cannot inflate the auto-resolution KPI.
6. **Tests**: Vitest for pure logic (queue ordering, approve/edit decision, formatting);
   Playwright end-to-end on the real stack (language switch, approve, edit, unknown ticket).

## Consequences

- Any backend schema change breaks the frontend build or the contract check: drift is
  caught in CI, not in production.
- With streaming, a missing ticket cannot return HTTP 404 (the shell is already sent with
  200); the page renders a "ticket not found" message in place.
- Lessons from this version: `middleware` is `proxy`; reading `params` outside `<Suspense>`
  fails the build; `"use server"` files may only export async functions. Reading the docs
  shipped in `node_modules/next/dist/docs` avoided several wrong assumptions.
- Reviewer identity is a name stored in a cookie for now; per-user login (OIDC) and an
  audit trail would come with a real deployment.
