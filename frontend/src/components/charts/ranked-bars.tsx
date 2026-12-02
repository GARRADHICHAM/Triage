/** Ranked horizontal bars (largest first, one hue) with the figure printed beside each bar. */
export function RankedBars({
  rows,
  color,
  format,
}: {
  rows: { label: string; value: number }[];
  color: string;
  format: (v: number) => string;
}) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return (
    <ul className="space-y-2">
      {rows.map((row) => (
        <li key={row.label} className="grid grid-cols-[minmax(7rem,10rem)_1fr_auto] items-center gap-3 text-sm" title={`${row.label}: ${format(row.value)}`}>
          <span className="truncate text-muted">{row.label}</span>
          <span className="h-2.5 rounded-r bg-[var(--grid)]">
            <span className="block h-full rounded-r" style={{ width: `${(row.value / max) * 100}%`, background: color }} />
          </span>
          <span className="w-14 text-right font-medium tabular-nums">{format(row.value)}</span>
        </li>
      ))}
    </ul>
  );
}
