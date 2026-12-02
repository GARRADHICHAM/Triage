# Triage — frontend

Next.js 16 (App Router, Cache Components, Partial Prerendering), TypeScript strict,
Tailwind CSS 4, next-intl (English / French).

- **BFF pattern**: pages and Server Actions run on the server and call the FastAPI backend
  with an API key that never reaches the browser (`server-only` client, env vars without
  `NEXT_PUBLIC_`).
- **Typed contract**: `src/lib/api/schema.ts` is generated from the backend's OpenAPI schema
  (`make api-types`); CI fails if it is stale.
- **Review flow**: queue sorted by priority then age → ticket detail (draft, sources, orders,
  fact check, guardrails) → send as is (approve), send edited (edit) or close (reject). The
  action is decided on the server by comparing the text with the draft.

```bash
cp .env.example .env.local   # TRIAGE_API_URL, TRIAGE_API_KEY (the "frontend" key)
npm ci
npm run dev                  # http://localhost:3000 (API must run on :8000)
npm run lint && npm run typecheck && npm test && npm run build
npm run test:e2e             # Playwright, against a running stack with tickets to review
```
