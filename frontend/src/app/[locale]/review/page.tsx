import { connection } from "next/server";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { Suspense } from "react";

import { Badge, GUARDRAIL_TONE, PRIORITY_TONE, STATUS_TONE } from "@/components/badges";
import { Link } from "@/i18n/navigation";
import { apiClient, type TicketStatus, unwrap } from "@/lib/api/client";
import { formatAge, humanize, sortQueue } from "@/lib/review";

const STATUS_TABS = ["awaiting_review", "failed", "sent", "rejected", "all"] as const;
type StatusTab = (typeof STATUS_TABS)[number];
const TEAMS = ["orders_delivery", "returns_refunds", "billing", "accounts", "customer_care", "trust_safety"];

type Props = {
  params: Promise<{ locale: string }>;
  searchParams: Promise<{ status?: string; team?: string; done?: string }>;
};

export default async function ReviewPage({ params, searchParams }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("Queue");
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold">{t("title")}</h1>
        <p className="text-sm text-muted">{t("subtitle")}</p>
      </div>
      <Suspense fallback={<p className="text-muted">{t("loading")}</p>}>
        <Queue searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

async function Queue({ searchParams }: { searchParams: Props["searchParams"] }) {
  const query = await searchParams;
  const tab: StatusTab = STATUS_TABS.includes(query.status as StatusTab) ? (query.status as StatusTab) : "awaiting_review";
  const team = TEAMS.includes(query.team ?? "") ? query.team : undefined;
  const t = await getTranslations("Queue");
  const labels = await getTranslations("Labels");

  const data = unwrap(
    await apiClient().GET("/v1/tickets", {
      params: {
        query: {
          status: tab === "all" ? undefined : [tab as TicketStatus],
          team,
          limit: 200,
        },
      },
    }),
  );
  const tickets = tab === "awaiting_review" ? sortQueue(data.items) : data.items;
  // Ages are relative to the request time: opt this component out of prerendering first.
  await connection();
  const now = new Date();

  return (
    <div className="space-y-4">
      {query.done ? (
        <p role="status" className="rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800 dark:bg-emerald-500/10 dark:text-emerald-200">
          {t("done", { ref: query.done })}
        </p>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        {STATUS_TABS.map((s) => (
          <Link
            key={s}
            href={{ pathname: "/review", query: { status: s, ...(team ? { team } : {}) } }}
            className={`rounded-full px-3 py-1 text-sm ${s === tab ? "bg-accent text-white" : "bg-surface text-muted ring-1 ring-border hover:text-foreground"}`}
          >
            {t(`statusTabs.${s}`)}
          </Link>
        ))}
        <span className="mx-2 h-5 w-px bg-border" />
        <Link
          href={{ pathname: "/review", query: { status: tab } }}
          className={`rounded-full px-3 py-1 text-sm ${!team ? "bg-slate-800 text-white dark:bg-slate-200 dark:text-slate-900" : "text-muted ring-1 ring-border"}`}
        >
          {t("allTeams")}
        </Link>
        {TEAMS.map((name) => (
          <Link
            key={name}
            href={{ pathname: "/review", query: { status: tab, team: name } }}
            className={`rounded-full px-3 py-1 text-sm ${team === name ? "bg-slate-800 text-white dark:bg-slate-200 dark:text-slate-900" : "text-muted ring-1 ring-border hover:text-foreground"}`}
          >
            {labels(`team.${name}`)}
          </Link>
        ))}
      </div>

      {tickets.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border p-10 text-center text-muted">{t("empty")}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-border text-xs tracking-wide text-muted uppercase">
              <tr>
                <th className="px-4 py-3">{t("columns.ticket")}</th>
                <th className="px-4 py-3">{t("columns.received")}</th>
                <th className="px-4 py-3">{t("columns.request")}</th>
                <th className="px-4 py-3">{t("columns.team")}</th>
                <th className="px-4 py-3">{t("columns.priority")}</th>
                <th className="px-4 py-3">{t("columns.checks")}</th>
              </tr>
            </thead>
            <tbody>
              {tickets.map((ticket) => (
                <tr key={ticket.ticket_ref} className="border-b border-border last:border-0 hover:bg-background/60">
                  <td className="px-4 py-3">
                    <Link href={`/tickets/${ticket.ticket_ref}`} className="font-mono font-medium text-accent hover:underline">
                      {ticket.ticket_ref}
                    </Link>
                    <div className="text-xs text-muted">
                      {ticket.language.toUpperCase()} · {ticket.customer_ref ?? t("unknownCustomer")}
                    </div>
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap text-muted" title={ticket.created_at}>
                    {formatAge(ticket.created_at, now)}
                  </td>
                  <td className="px-4 py-3">
                    <div>{humanize(ticket.intent)}</div>
                    {ticket.classifier_source === "llm" ? <div className="text-xs text-muted">{t("byLlm")}</div> : null}
                  </td>
                  <td className="px-4 py-3">{ticket.team ? labels(`team.${ticket.team}`) : "—"}</td>
                  <td className="px-4 py-3">
                    {ticket.priority ? <Badge tone={PRIORITY_TONE[ticket.priority]}>{labels(`priority.${ticket.priority}`)}</Badge> : "—"}
                  </td>
                  <td className="space-x-1 px-4 py-3">
                    {tab === "all" ? <Badge tone={STATUS_TONE[ticket.status]}>{labels(`status.${ticket.status}`)}</Badge> : null}
                    {ticket.guardrail_decision ? (
                      <Badge tone={GUARDRAIL_TONE[ticket.guardrail_decision]}>{labels(`guardrail.${ticket.guardrail_decision}`)}</Badge>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
