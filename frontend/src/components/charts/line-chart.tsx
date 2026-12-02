"use client";

import { useState } from "react";

import { makeFormatter, niceTicks, type ValueFormat } from "@/lib/format";

export type Series = { name: string; color: string; values: (number | null)[] };

const W = 640;
const H = 220;
const M = { top: 12, right: 72, bottom: 26, left: 48 };

/**
 * Multi-series line chart, one y-axis. 2px lines, >=8px markers on hover, recessive grid,
 * crosshair + tooltip on hover, legend + direct label at each line's end.
 */
export function LineChart({
  labels,
  series,
  valueFormat,
  locale,
  yMax,
  ariaLabel,
}: {
  labels: string[];
  series: Series[];
  valueFormat: ValueFormat;
  locale: string;
  yMax?: number;
  ariaLabel: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const format = makeFormatter(valueFormat, locale);
  const values = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  const ticks = niceTicks(yMax ?? Math.max(1, ...values));
  const top = ticks[ticks.length - 1];
  const innerW = W - M.left - M.right;
  const innerH = H - M.top - M.bottom;
  const x = (i: number) => M.left + (labels.length <= 1 ? innerW / 2 : (i / (labels.length - 1)) * innerW);
  const y = (v: number) => M.top + innerH - (v / top) * innerH;
  const every = Math.max(1, Math.ceil(labels.length / 8));

  // Direct labels at the line ends, pushed apart so close values never overlap.
  const endLabels = series
    .map((s) => {
      const index = s.values.findLastIndex((v) => v !== null);
      return index < 0 ? null : { name: s.name, index, value: s.values[index] as number, y: 0 };
    })
    .filter((l): l is { name: string; index: number; value: number; y: number } => l !== null)
    .map((l) => ({ ...l, y: y(l.value) }))
    .sort((a, b) => a.y - b.y);
  for (let i = 1; i < endLabels.length; i++) {
    endLabels[i].y = Math.max(endLabels[i].y, endLabels[i - 1].y + 12);
  }

  const path = (vals: (number | null)[]) =>
    vals
      .map((v, i) => (v === null ? null : `${vals[i - 1] === null || i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(v).toFixed(1)}`))
      .filter(Boolean)
      .join(" ");

  return (
    <div className="relative">
      {series.length > 1 ? (
        <ul className="mb-2 flex flex-wrap gap-4 text-xs text-muted">
          {series.map((s) => (
            <li key={s.name} className="flex items-center gap-1.5">
              <span className="inline-block h-0.5 w-4 rounded" style={{ background: s.color }} />
              {s.name}
            </li>
          ))}
        </ul>
      ) : null}
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={ariaLabel} onMouseLeave={() => setHover(null)}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} stroke="var(--grid)" strokeWidth={1} />
            <text x={M.left - 6} y={y(t)} dy="0.32em" textAnchor="end" fontSize={11} fill="var(--muted)">
              {format(t)}
            </text>
          </g>
        ))}
        {labels.map((label, i) =>
          i % every === 0 || i === labels.length - 1 ? (
            <text key={label} x={x(i)} y={H - 6} textAnchor="middle" fontSize={11} fill="var(--muted)">
              {label}
            </text>
          ) : null,
        )}
        {hover !== null ? (
          <line x1={x(hover)} x2={x(hover)} y1={M.top} y2={M.top + innerH} stroke="var(--axis)" strokeDasharray="3 3" />
        ) : null}
        {endLabels.map((label) => (
          <text key={label.name} x={x(label.index) + 6} y={label.y} dy="0.32em" fontSize={11} fill="var(--foreground)">
            {series.length > 1 ? label.name : format(label.value)}
          </text>
        ))}
        {series.map((s) => {
          return (
            <g key={s.name}>
              <path d={path(s.values)} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
              {hover !== null && s.values[hover] !== null ? (
                <circle cx={x(hover)} cy={y(s.values[hover] as number)} r={4.5} fill={s.color} stroke="var(--surface)" strokeWidth={2} />
              ) : null}
            </g>
          );
        })}
        {labels.map((label, i) => (
          <rect
            key={label}
            x={x(i) - innerW / Math.max(1, labels.length - 1) / 2}
            y={M.top}
            width={innerW / Math.max(1, labels.length - 1)}
            height={innerH}
            fill="transparent"
            onMouseEnter={() => setHover(i)}
          />
        ))}
      </svg>
      {hover !== null ? (
        <div
          role="tooltip"
          className="pointer-events-none absolute top-6 z-10 rounded-md border border-border bg-surface px-3 py-2 text-xs shadow-md"
          style={{ left: `${(x(hover) / W) * 100}%`, transform: hover > labels.length / 2 ? "translateX(-110%)" : "translateX(10%)" }}
        >
          <div className="mb-1 font-medium">{labels[hover]}</div>
          {series.map((s) => (
            <div key={s.name} className="flex items-center gap-2">
              <span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />
              <span className="text-muted">{s.name}</span>
              <span className="ml-auto pl-3 font-medium tabular-nums">{s.values[hover] === null ? "—" : format(s.values[hover] as number)}</span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
