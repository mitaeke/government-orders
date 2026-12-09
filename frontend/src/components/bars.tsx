import type { ReactNode } from "react";
import { TipRow, useTooltip } from "./ui";

export interface Segment {
  key: string;
  value: number;
  color: string;
  label: string;
}

export interface BarRow {
  id: string;
  label: string;
  sub?: string;
  value: number; // bar length
  valueLabel: string; // the one number at the bar's tip
  color?: string; // single-hue bar
  segments?: Segment[]; // stacked by part (a 2px surface gap separates them)
  tip?: ReactNode; // extra tooltip lines
  onClick?: () => void;
  active?: boolean;
}

/**
 * Ranked horizontal bars on one baseline, largest first. Each row is a button (the hit target is
 * the whole row, not the painted bar); the bar is capped at 14px thick with a 4px rounded data
 * end and a square baseline end; the value sits at the tip in text ink.
 */
export function RankedBars({ rows, empty = "Nothing to show for these filters", nameWidth = "42%" }: { rows: BarRow[]; empty?: string; nameWidth?: string }) {
  const { host, bind, node } = useTooltip();
  const max = Math.max(0, ...rows.map((r) => r.value));
  if (!rows.length) return <p className="py-6 text-center text-xs text-ink-2">{empty}</p>;
  return (
    <div ref={host} className="relative">
      <ul className="space-y-0.5">
        {rows.map((r) => {
          const pct = max > 0 ? (r.value / max) * 100 : 0;
          const tip = (
            <div>
              <div className="mb-1 font-medium text-ink">{r.label}</div>
              {r.segments && r.segments.length > 1
                ? r.segments.filter((s) => s.value > 0).map((s) => <TipRow key={s.key} color={s.color} value={s.label} label={s.key} />)
                : null}
              {r.tip}
            </div>
          );
          return (
            <li key={r.id}>
              <button
                type="button"
                onClick={r.onClick}
                disabled={!r.onClick}
                aria-pressed={r.onClick ? !!r.active : undefined}
                aria-label={`${r.label}: ${r.valueLabel}`}
                className={`grid w-full grid-cols-[var(--nw)_1fr] items-center gap-3 rounded-md px-1.5 py-1 text-left enabled:cursor-pointer enabled:hover:bg-hover ${r.active ? "bg-hover" : ""}`}
                style={{ ["--nw" as string]: nameWidth }}
                {...bind(tip)}
              >
                <span className="min-w-0">
                  <span className="block truncate text-xs text-ink">{r.label}</span>
                  {r.sub && <span className="block truncate text-[11px] text-ink-2">{r.sub}</span>}
                </span>
                <span className="flex min-w-0 items-center gap-2">
                  <span className="flex h-3.5 min-w-0 items-stretch" style={{ width: `calc(${pct}% * 0.78)` }}>
                    {r.segments && r.segments.length ? (
                      r.segments
                        .filter((s) => s.value > 0)
                        .map((s, i, arr) => (
                          <span
                            key={s.key}
                            className="h-full"
                            style={{
                              flexGrow: s.value,
                              flexBasis: 0,
                              minWidth: 2,
                              background: s.color,
                              marginRight: i < arr.length - 1 ? 2 : 0,
                              borderRadius: i === arr.length - 1 ? "0 4px 4px 0" : 0,
                            }}
                          />
                        ))
                    ) : (
                      <span className="h-full w-full" style={{ background: r.color ?? "var(--series-1)", borderRadius: "0 4px 4px 0", minWidth: r.value > 0 ? 2 : 0 }} />
                    )}
                  </span>
                  <span className="tnum shrink-0 text-xs text-ink">{r.valueLabel}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>
      {node}
    </div>
  );
}

/** Thin segmented bar (8px, fully rounded ends, no text): one whole split into parts. The text
 * beside it carries the figures. */
export function ThinSegmentedBar({ parts, label }: { parts: { key: string; value: number; color: string; title: string }[]; label: string }) {
  const total = parts.reduce((a, p) => a + p.value, 0);
  const shown = parts.filter((p) => p.value > 0);
  return (
    <div role="img" aria-label={label} className="flex h-2 w-full overflow-hidden rounded-full bg-grid">
      {total > 0 &&
        shown.map((p, i) => (
          <span
            key={p.key}
            title={p.title}
            style={{ flexGrow: p.value, flexBasis: 0, background: p.color, marginRight: i < shown.length - 1 ? 2 : 0 }}
          />
        ))}
    </div>
  );
}
