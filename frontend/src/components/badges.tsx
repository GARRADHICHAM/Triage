import type { ReactNode } from "react";

type Tone = "red" | "amber" | "green" | "blue" | "slate" | "violet";

const TONES: Record<Tone, string> = {
  red: "bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-500/10 dark:text-red-300",
  amber: "bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-500/10 dark:text-amber-300",
  green: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-500/10 dark:text-emerald-300",
  blue: "bg-sky-50 text-sky-700 ring-sky-600/20 dark:bg-sky-500/10 dark:text-sky-300",
  slate: "bg-slate-100 text-slate-700 ring-slate-500/20 dark:bg-slate-500/10 dark:text-slate-300",
  violet: "bg-violet-50 text-violet-700 ring-violet-600/20 dark:bg-violet-500/10 dark:text-violet-300",
};

export function Badge({ tone = "slate", children }: { tone?: Tone; children: ReactNode }) {
  return (
    <span
      className={`inline-flex items-center rounded-md px-2 py-0.5 text-xs font-medium ring-1 ring-inset whitespace-nowrap ${TONES[tone]}`}
    >
      {children}
    </span>
  );
}

export const PRIORITY_TONE: Record<string, Tone> = { p1: "red", p2: "amber", p3: "slate" };

export const STATUS_TONE: Record<string, Tone> = {
  queued: "slate",
  processing: "blue",
  awaiting_review: "violet",
  sent: "green",
  rejected: "slate",
  failed: "red",
};

export const GUARDRAIL_TONE: Record<string, Tone> = {
  allow: "green",
  block_injection: "red",
  out_of_scope: "amber",
  needs_review: "amber",
};

export function Card({ title, children, className = "" }: { title?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border border-border bg-surface p-4 shadow-sm ${className}`}>
      {title ? <h2 className="mb-3 text-sm font-semibold tracking-wide text-muted uppercase">{title}</h2> : null}
      {children}
    </section>
  );
}
