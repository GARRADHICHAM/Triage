import { cookies } from "next/headers";
import { locale as rootLocale } from "next/root-params";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { Suspense } from "react";

import { Badge, Card, GUARDRAIL_TONE, PRIORITY_TONE, STATUS_TONE } from "@/components/badges";
import { Link } from "@/i18n/navigation";
import { ApiError, apiClient, type TicketDetail, unwrap } from "@/lib/api/client";
import { humanize } from "@/lib/review";
import { REVIEWER_COOKIE } from "@/lib/reviewer-cookie";

import { ReviewForm } from "./review-form";

type Props = { params: Promise<{ locale: string; ref: string }> };

/** Shape of the review payload built by the agent (see backend `human_review`). */
type ReviewPayload = {
  draft: string | null;
  needs_human_action: boolean;
  internal_note: string | null;
  sources: { doc_id: string; heading: string }[];
  orders: string | null;
  grounding: { grounded: boolean; unsupported_claims: string[]; policy_violations: string[] } | null;
  classification: { confidence: number } | null;
  routing: { reason: string } | null;
  guardrail: { injection_reason?: string | null; scope_reason?: string | null; heuristic_hits?: string[] };
};

export default async function TicketPage({ params }: Props) {
  // The root param is known at build time; `ref` is only read inside <Suspense>.
  const locale = await rootLocale();
  setRequestLocale(locale);
  const t = await getTranslations("Ticket");
  return (
    <div className="space-y-4">
      <Link href="/review" className="text-sm text-muted hover:text-foreground">
        {t("back")}
      </Link>
      <Suspense fallback={<p className="text-muted">{t("loading")}</p>}>
        <TicketView params={params} />
      </Suspense>
    </div>
  );
}

/** The ticket, or null if it does not exist (other API errors go to the error boundary). */
async function load(ref: string): Promise<TicketDetail | null> {
  try {
    return unwrap(await apiClient().GET("/v1/tickets/{ticket_ref}", { params: { path: { ticket_ref: ref } } }));
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

async function TicketView({ params }: Props) {
  const { locale, ref } = await params;
  const ticket = await load(decodeURIComponent(ref));
  const t = await getTranslations("Ticket");
  if (ticket === null) {
    // The page shell is already streamed (HTTP 200), so this is rendered in place.
    return (
      <p className="rounded-xl border border-dashed border-border p-10 text-center font-medium">{t("notFound")}</p>
    );
  }
  const reviewer = (await cookies()).get(REVIEWER_COOKIE)?.value ?? "";
  const labels = await getTranslations("Labels");
  const review = ticket.review as ReviewPayload | null;
  const awaiting = ticket.status === "awaiting_review";

  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-2 font-mono text-xl font-semibold">{ticket.ticket_ref}</h1>
        <Badge tone={STATUS_TONE[ticket.status]}>{labels(`status.${ticket.status}`)}</Badge>
        {ticket.priority ? <Badge tone={PRIORITY_TONE[ticket.priority]}>{labels(`priority.${ticket.priority}`)}</Badge> : null}
        {ticket.team ? <Badge tone="blue">{labels(`team.${ticket.team}`)}</Badge> : null}
        <span className="text-sm text-muted">
          {ticket.language.toUpperCase()} · {ticket.customer_ref ?? ticket.sender_email} ·{" "}
          {new Date(ticket.created_at).toLocaleString(locale, { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" })} UTC
        </span>
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card title={t("message")}>
            <p className="text-sm leading-relaxed whitespace-pre-wrap">{ticket.body}</p>
          </Card>

          {awaiting ? (
            <Card title={t("draft")}>
              {review?.needs_human_action ? (
                <p className="mb-3 rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-500/10 dark:text-amber-200">
                  ⚑ {t("humanAction")}
                  {review.internal_note ? ` — ${review.internal_note}` : ""}
                </p>
              ) : null}
              <ReviewForm ticketRef={ticket.ticket_ref} locale={locale} draft={review?.draft ?? null} reviewer={reviewer} />
            </Card>
          ) : ticket.final_reply ? (
            <Card title={t("finalReply")}>
              <p className="text-sm leading-relaxed whitespace-pre-wrap">{ticket.final_reply}</p>
              <p className="mt-3 text-xs text-muted">
                {ticket.review_action} · {ticket.reviewed_by}
                {ticket.csat_score ? ` · ${t("csat")}: ${"★".repeat(ticket.csat_score)}` : ""}
              </p>
            </Card>
          ) : null}
        </div>

        <aside className="space-y-4">
          <Card title={t("classification")}>
            <dl className="grid grid-cols-2 gap-y-2 text-sm">
              <dt className="text-muted">{t("intent")}</dt>
              <dd>{humanize(ticket.intent)}</dd>
              <dt className="text-muted">{t("urgency")}</dt>
              <dd>{ticket.urgency ? labels(`urgency.${ticket.urgency}`) : "—"}</dd>
              <dt className="text-muted">{t("classifier")}</dt>
              <dd>
                {ticket.classifier_source ?? "—"}
                {review?.classification ? ` · ${Math.round(review.classification.confidence * 100)}%` : ""}
              </dd>
              <dt className="text-muted">{t("routing")}</dt>
              <dd className="text-xs">{review?.routing?.reason ?? "—"}</dd>
            </dl>
          </Card>

          <Card title={t("guardrails")}>
            {ticket.guardrail_decision ? (
              <Badge tone={GUARDRAIL_TONE[ticket.guardrail_decision]}>{labels(`guardrail.${ticket.guardrail_decision}`)}</Badge>
            ) : (
              "—"
            )}
            {review?.guardrail?.injection_reason || review?.guardrail?.scope_reason ? (
              <p className="mt-2 text-xs text-muted">{review.guardrail.injection_reason ?? review.guardrail.scope_reason}</p>
            ) : null}
            {review?.guardrail?.heuristic_hits?.length ? (
              <p className="mt-2 font-mono text-xs text-muted">{review.guardrail.heuristic_hits.join(", ")}</p>
            ) : null}
          </Card>

          {awaiting ? (
            <>
              <Card title={t("grounding")}>
                {!review?.grounding ? (
                  <p className="text-sm text-muted">{t("notChecked")}</p>
                ) : review.grounding.grounded ? (
                  <p className="text-sm text-emerald-700 dark:text-emerald-300">✓ {t("grounded")}</p>
                ) : (
                  <div className="text-sm text-red-700 dark:text-red-300">
                    <p>{t("notGrounded")}</p>
                    <ul className="mt-1 list-disc pl-5">
                      {[...review.grounding.unsupported_claims, ...review.grounding.policy_violations].map((issue) => (
                        <li key={issue}>{issue}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </Card>

              <Card title={t("sources")}>
                <ul className="space-y-1 text-sm">
                  {[...new Map((review?.sources ?? []).map((s) => [s.heading, s])).values()].map((source) => (
                    <li key={source.heading}>
                      <span className="font-mono text-xs text-muted">{source.doc_id}</span>
                      <div>{source.heading}</div>
                    </li>
                  ))}
                </ul>
              </Card>

              <Card title={t("orders")}>
                {review?.orders && !review.orders.startsWith("(no orders") ? (
                  <pre className="overflow-x-auto text-xs leading-relaxed whitespace-pre-wrap">{review.orders}</pre>
                ) : (
                  <p className="text-sm text-muted">{t("noOrders")}</p>
                )}
              </Card>
            </>
          ) : null}
        </aside>
      </div>
    </>
  );
}
