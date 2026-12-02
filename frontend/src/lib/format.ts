/** Number formatting for the dashboard (locale-aware, unit-tested). */

export function formatPercent(value: number | null | undefined, locale: string, digits = 0): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat(locale, { style: "percent", maximumFractionDigits: digits }).format(value);
}

export function formatUsd(value: number | string | null | undefined, locale: string, digits = 4): string {
  if (value === null || value === undefined) return "—";
  return new Intl.NumberFormat(locale, {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(Number(value));
}

export function formatNumber(value: number, locale: string): string {
  return new Intl.NumberFormat(locale).format(value);
}

/** 42 s, 37 min, 12 h 5 min, 2 d 3 h: compact and readable at a glance. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h ${minutes % 60} min`;
  return `${Math.floor(hours / 24)} d ${hours % 24} h`;
}

/** "2026-11-30" -> "30/11" (en: "11/30" is ambiguous on an axis, use day first everywhere). */
export function shortDay(isoDay: string): string {
  const [, month, day] = isoDay.split("-");
  return `${day}/${month}`;
}

/** Up to `count` evenly spaced "nice" ticks from 0 to >= max. */
export function niceTicks(max: number, count = 4): number[] {
  if (max <= 0) return [0, 1];
  const rough = max / count;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= rough) ?? rough;
  const ticks: number[] = [];
  for (let v = 0; v <= max + step * 0.999; v += step) ticks.push(Number(v.toPrecision(12)));
  return ticks;
}

/** Serializable formatter spec: Server Components cannot pass functions to client charts. */
export type ValueFormat = "count" | "percent" | "usd";

export function makeFormatter(kind: ValueFormat, locale: string): (value: number) => string {
  switch (kind) {
    case "percent":
      return (v) => formatPercent(v, locale);
    case "usd":
      return (v) => formatUsd(v, locale, v >= 1 ? 2 : 3);
    default:
      return (v) => formatNumber(v, locale);
  }
}
