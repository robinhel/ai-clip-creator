/** Ett värde i ett stapeldiagram. sub är en andra rad under etiketten. */
export interface Bar {
  key: string;
  label: string;
  value: number;
  text: string;
  sub?: string;
}

/** Stående staplar i SVG, med värdet ovanför och etiketten under. Samma ritning som WeekChart på Overview.
 * max: toppen på skalan, till exempel 100 för procent. */
export function BarChart({ bars, label, color, max }: { bars: Bar[]; label: string; color: string; max?: number }) {
  const top = max ?? Math.max(...bars.map((b) => b.value), 0);
  const H = 120;
  const bar = 34;
  const gap = 18;
  const width = bars.length * (bar + gap);
  const below = bars.some((b) => b.sub) ? 52 : 40;
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${width} ${H + below}`} className="h-48 w-full max-w-full" preserveAspectRatio="xMinYMid meet">
      {bars.map((b, i) => {
        const h = top > 0 ? Math.max(2, (b.value / top) * H) : 2;
        const x = i * (bar + gap) + gap / 2;
        return (
          <g key={b.key} data-bar={b.key}>
            <rect x={x} y={18 + H - h} width={bar} height={h} rx={5} className={b.value > 0 ? color : "fill-line"} />
            <text x={x + bar / 2} y={12 + H - h} textAnchor="middle" className="fill-foreground text-[10px] tabular-nums">
              {b.text}
            </text>
            <text x={x + bar / 2} y={H + 34} textAnchor="middle" className="fill-muted-foreground text-[10px]">
              {b.label}
            </text>
            {b.sub && (
              <text x={x + bar / 2} y={H + 46} textAnchor="middle" className="fill-muted-foreground text-[9px] tabular-nums">
                {b.sub}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

/** Liggande staplar i SVG: namnet till vänster, stapeln och talet. Den största fyller bredden. */
export function HorizontalBars({ rows, label }: { rows: { name: string; value: number }[]; label: string }) {
  const top = Math.max(...rows.map((r) => r.value), 1);
  const W = 640;
  const name = 150;
  const row = 28;
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${W} ${rows.length * row}`} className="w-full max-w-[760px]">
      {rows.map((r, i) => {
        const w = Math.max(2, (r.value / top) * (W - name - 50));
        const y = i * row + 5;
        return (
          <g key={r.name} data-reason={r.name}>
            <text x={0} y={y + 13} className="fill-foreground text-[13px]">
              {r.name}
            </text>
            <rect x={name} y={y} width={w} height={18} rx={5} className="fill-bad" opacity={1 - Math.min(i, 5) * 0.12} />
            <text x={name + w + 8} y={y + 13} className="fill-muted-foreground text-[12px] tabular-nums">
              {r.value}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
