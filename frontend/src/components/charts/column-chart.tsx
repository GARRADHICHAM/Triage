"use client";

import { useState } from "react";

import { makeFormatter, niceTicks, type ValueFormat } from "@/lib/format";

const W = 640;
const H = 200;
const M = { top: 12, right: 12, bottom: 26, left: 72 }; // room for "0,150 $US" (fr)

/** Single-hue columns: 4px rounded data-end anchored to the baseline, per-column tooltip. */
export function ColumnChart({
  labels,
  values,
  color,
  valueFormat,
  locale,
  ariaLabel,
  tooltipLabel,
}: {
  labels: string[];
  values: number[];
  color: string;
  valueFormat: ValueFormat;
  locale: string;
  ariaLabel: string;
  tooltipLabel: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const format = makeFormatter(valueFormat, locale);
  const ticks = niceTicks(Math.max(...values, 0));
  const top = ticks[ticks.length - 1] || 1;
  const innerW = W - M.left - M.right;
  const innerH = H - M.top - M.bottom;
  const slot = innerW / Math.max(1, values.length);
  const bar = Math.max(2, Math.min(28, slot - 2)); // >= 2px surface gap between columns
  const y = (v: number) => M.top + innerH - (v / top) * innerH;
  const every = Math.max(1, Math.ceil(labels.length / 8));

  const column = (i: number, v: number) => {
    const x0 = M.left + i * slot + (slot - bar) / 2;
    const h = Math.max(0, M.top + innerH - y(v));
    const r = Math.min(4, bar / 2, h);
    const base = M.top + innerH;
    return `M${x0},${base} V${base - h + r} Q${x0},${base - h} ${x0 + r},${base - h} H${x0 + bar - r} Q${x0 + bar},${base - h} ${x0 + bar},${base - h + r} V${base} Z`;
  };

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={ariaLabel} onMouseLeave={() => setHover(null)}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} stroke="var(--grid)" strokeWidth={1} />
            <text x={M.left - 6} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--muted)">
              {format(t)}
            </text>
          </g>
        ))}
        {values.map((v, i) => (
          <g key={labels[i]} onMouseEnter={() => setHover(i)}>
            <rect x={M.left + i * slot} y={M.top} width={slot} height={innerH} fill="transparent" />
            <path d={column(i, v)} fill={color} opacity={hover === null || hover === i ? 1 : 0.55} />
          </g>
        ))}
        {labels.map((label, i) =>
          i % every === 0 || i === labels.length - 1 ? (
            <text key={label} x={M.left + i * slot + slot / 2} y={H - 6} textAnchor="middle" fontSize={11} fill="var(--muted)">
              {label}
            </text>
          ) : null,
        )}
      </svg>
      {hover !== null ? (
        <div
          role="tooltip"
          className="pointer-events-none absolute top-4 z-10 rounded-md border border-border bg-surface px-3 py-2 text-xs shadow-md"
          style={{ left: `${((M.left + hover * slot + slot / 2) / W) * 100}%`, transform: hover > labels.length / 2 ? "translateX(-110%)" : "translateX(10%)" }}
        >
          <div className="font-medium">{labels[hover]}</div>
          <div className="text-muted">
            {tooltipLabel}: <span className="font-medium text-foreground tabular-nums">{format(values[hover])}</span>
          </div>
        </div>
      ) : null}
    </div>
  );
}
