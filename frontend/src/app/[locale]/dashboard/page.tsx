import { getTranslations, setRequestLocale } from "next-intl/server";
import { Suspense } from "react";

import { Card } from "@/components/badges";
import { ColumnChart } from "@/components/charts/column-chart";
import { DataTable } from "@/components/charts/data-table";
import { LineChart } from "@/components/charts/line-chart";
import { RankedBars } from "@/components/charts/ranked-bars";
import { Link } from "@/i18n/navigation";
import { apiClient, unwrap } from "@/lib/api/client";
import { formatDuration, formatNumber, formatPercent, formatUsd, shortDay } from "@/lib/format";

const PERIODS = [7, 30, 90] as const;

type Props = {
  params: Promise<{ locale: string }>;
  searchParams: Promise<{ days?: string }>;
};

export default async function DashboardPage({ params, searchParams }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("Dashboard");
  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-semibold">{t("title")}</h1>
      <Suspense fallback={<p className="text-muted">{t("loading")}</p>}>
        <Metrics locale={locale} searchParams={searchParams} />
      </Suspense>
    </div>
  );
}

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-xl border border-border bg-surface p-4 shadow-sm">
      <div className="text-xs font-medium tracking-wide text-muted uppercase">{label}</div>
      <div className="mt-1 text-2xl font-semibold whitespace-nowrap tabular-nums">{value}</div>
      {hint ? <div className="mt-1 text-xs text-muted">{hint}</div> : null}
    </div>
  );
}

async function Metrics({ locale, searchParams }: { locale: string; searchParams: Props["searchParams"] }) {
  const query = await searchParams;
  const days = PERIODS.find((p) => String(p) === query.days) ?? 30;
  const t = await getTranslations("Dashboard");
  const labels = await getTranslations("Labels");
  const api = apiClient();
  const [summary, daily] = await Promise.all([
    api.GET("/v1/metrics/summary", { params: { query: { days } } }).then(unwrap),
    api.GET("/v1/metrics/daily", { params: { query: { days } } }).then(unwrap),
  ]);

  const count = (v: number) => formatNumber(v, locale);
  const dayLabels = daily.map((d) => shortDay(d.day));
  const simulated = summary.tickets > 0; // the demo database is seeded with SIM- history
  const sortedEntries = (record: Record<string, number>) =>
    Object.entries(record).sort((a, b) => b[1] - a[1]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <p className="text-sm text-muted">{t("subtitle", { days })}</p>
        <div className="ml-auto flex gap-1" role="group" aria-label={t("period")}>
          {PERIODS.map((p) => (
            <Link
              key={p}
              href={{ pathname: "/dashboard", query: { days: p } }}
              aria-current={p === days ? "true" : undefined}
              className={`rounded-full px-3 py-1 text-sm ${p === days ? "bg-accent text-white" : "text-muted ring-1 ring-border hover:text-foreground"}`}
            >
              {t("days", { days: p })}
            </Link>
          ))}
        </div>
      </div>
      {simulated ? <p className="text-xs text-muted">ⓘ {t("simulated")}</p> : null}

      {summary.tickets === 0 ? (
        <p className="rounded-xl border border-dashed border-border p-10 text-center text-muted">{t("empty")}</p>
      ) : (
        <>
          <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6" aria-label="KPIs">
            <Tile label={t("kpi.tickets")} value={count(summary.tickets)} />
            <Tile
              label={t("kpi.autoResolution")}
              value={formatPercent(summary.auto_resolution_rate, locale)}
              hint={t("kpi.autoResolutionHint", { count: summary.auto_resolved, sent: summary.sent })}
            />
            <Tile
              label={t("kpi.responseTime")}
              value={formatDuration(summary.response_time_p50_s)}
              hint={t("kpi.responseTimeHint", {
                p90: formatDuration(summary.response_time_p90_s),
                draft: formatDuration(summary.draft_time_p50_s),
              })}
            />
            <Tile
              label={t("kpi.cost")}
              value={formatUsd(summary.cost_per_ticket_avg_usd, locale)}
              hint={t("kpi.costHint", {
                p90: formatUsd(summary.cost_per_ticket_p90_usd, locale),
                total: formatUsd(summary.cost_total_usd, locale, 2),
              })}
            />
            <Tile
              label={t("kpi.csat")}
              value={summary.csat_avg === null ? "—" : summary.csat_avg.toFixed(2)}
              hint={t("kpi.csatHint", { count: summary.csat_count })}
            />
            <Tile
              label={t("kpi.llmShare")}
              value={formatPercent(summary.llm_classification_share, locale)}
              hint={t("kpi.llmShareHint")}
            />
          </section>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card title={t("charts.volume")}>
              <LineChart
                ariaLabel={t("charts.volume")}
                labels={dayLabels}
                valueFormat="count"
                locale={locale}
                series={[
                  { name: t("charts.received"), color: "var(--series-1)", values: daily.map((d) => d.received) },
                  { name: t("charts.sent"), color: "var(--series-2)", values: daily.map((d) => d.sent) },
                ]}
              />
              <DataTable
                summary={t("charts.table")}
                columns={[t("charts.day"), t("charts.received"), t("charts.sent")]}
                rows={daily.map((d) => [d.day, d.received, d.sent])}
              />
            </Card>

            <Card title={t("charts.autoResolution")}>
              <LineChart
                ariaLabel={t("charts.autoResolution")}
                labels={dayLabels}
                valueFormat="percent"
                locale={locale}
                yMax={1}
                series={[{ name: t("charts.rate"), color: "var(--series-1)", values: daily.map((d) => d.auto_resolution_rate) }]}
              />
              <DataTable
                summary={t("charts.table")}
                columns={[t("charts.day"), t("charts.rate")]}
                rows={daily.map((d) => [d.day, formatPercent(d.auto_resolution_rate, locale)])}
              />
            </Card>

            <Card title={t("charts.cost")}>
              <ColumnChart
                ariaLabel={t("charts.cost")}
                labels={dayLabels}
                values={daily.map((d) => Number(d.cost_usd))}
                color="var(--series-1)"
                valueFormat="usd"
                locale={locale}
                tooltipLabel={t("charts.costTooltip")}
              />
              <DataTable
                summary={t("charts.table")}
                columns={[t("charts.day"), t("charts.costTooltip")]}
                rows={daily.map((d) => [d.day, formatUsd(d.cost_usd, locale)])}
              />
            </Card>

            <Card title={t("charts.csat")}>
              <ColumnChart
                ariaLabel={t("charts.csat")}
                labels={["1 ★", "2 ★", "3 ★", "4 ★", "5 ★"]}
                values={[1, 2, 3, 4, 5].map((s) => summary.csat_distribution[String(s)] ?? 0)}
                color="var(--series-1)"
                valueFormat="count"
                locale={locale}
                tooltipLabel={t("charts.csatTooltip")}
              />
              <DataTable
                summary={t("charts.table")}
                columns={[t("charts.score"), t("charts.count")]}
                rows={[1, 2, 3, 4, 5].map((s) => [`${s} ★`, summary.csat_distribution[String(s)] ?? 0])}
              />
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card title={t("charts.teams")}>
              <RankedBars
                color="var(--series-1)"
                format={count}
                rows={sortedEntries(summary.by_team).map(([team, n]) => ({ label: labels(`team.${team}`), value: n }))}
              />
            </Card>
            <Card title={t("charts.urgency")}>
              <RankedBars
                color="var(--series-1)"
                format={count}
                rows={["high", "medium", "low"].map((u) => ({ label: labels(`urgency.${u}`), value: summary.by_urgency[u] ?? 0 }))}
              />
            </Card>
            <Card title={t("charts.guardrails")}>
              <RankedBars
                color="var(--series-1)"
                format={count}
                rows={sortedEntries(summary.by_guardrail).map(([decision, n]) => ({ label: labels(`guardrail.${decision}`), value: n }))}
              />
              <div className="mt-4 border-t border-border pt-3">
                <h3 className="mb-2 text-xs font-medium tracking-wide text-muted uppercase">{t("charts.status")}</h3>
                <RankedBars
                  color="var(--series-1)"
                  format={count}
                  rows={sortedEntries(summary.by_status).map(([status, n]) => ({ label: labels(`status.${status}`), value: n }))}
                />
              </div>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
