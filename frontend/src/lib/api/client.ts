import "server-only";

import createClient from "openapi-fetch";

import type { components, paths } from "./schema";

export type Ticket = components["schemas"]["TicketOut"];
export type TicketDetail = components["schemas"]["TicketDetailOut"];
export type MetricsSummary = components["schemas"]["MetricsSummaryOut"];
export type DailyPoint = components["schemas"]["DailyPointOut"];
export type TicketStatus = Ticket["status"];

/** RFC 9457 problem returned by the API, surfaced with its stable `code`. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

function requireEnv(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`${name} is not set (see frontend/.env.example)`);
  return value;
}

/** Server-side client: the API key never reaches the browser. */
export function apiClient() {
  return createClient<paths>({
    baseUrl: requireEnv("TRIAGE_API_URL"),
    headers: { "X-API-Key": requireEnv("TRIAGE_API_KEY") },
    cache: "no-store",
  });
}

type Problem = { detail?: string; code?: string; title?: string; request_id?: string };

/** Return the data or throw an ApiError built from the problem details. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.data !== undefined) return result.data;
  const problem = (result.error ?? {}) as Problem;
  throw new ApiError(
    result.response.status,
    problem.code ?? "unknown_error",
    problem.detail ?? problem.title ?? `API error ${result.response.status}`,
    problem.request_id,
  );
}
