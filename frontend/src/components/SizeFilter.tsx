import { useEffect, useMemo, useState } from "react";
import type { Summary } from "../lib/api";
import { count, cr } from "../lib/format";
import type { Filters } from "../lib/filters";
import { Toggle } from "./ui";

// slider domain: ₹0.1 Cr (10 lakh) to ₹31,623 Cr on a log scale; the ends mean "no bound"
const LO = -1;
const HI = 4.5;
const STEPS = 1000;
const toCr = (pos: number) => 10 ** (LO + (pos / STEPS) * (HI - LO));
const toPos = (v: number) => Math.round(((Math.log10(Math.max(v, 10 ** LO)) - LO) / (HI - LO)) * STEPS);

function niceCr(v: number): number {
  // snap to 2 significant figures so the URL and the readout stay tidy
  const p = 10 ** (Math.floor(Math.log10(v)) - 1);
  return Math.round(v / p) * p;
}

/**
 * Order-size filter: band chips with counts, a log-scale range slider with the value
 * histogram drawn behind its track, and the "include undisclosed" switch. Chips and slider are
 * alternatives: choosing one clears the other.
 */
export function SizeFilter({ filters, update, summary }: { filters: Filters; update: (p: Partial<Filters>) => void; summary?: Summary }) {
  const bands = summary?.size_hist.filter((b) => b.band !== "undisclosed") ?? [];
  const undisclosed = summary?.size_hist.find((b) => b.band === "undisclosed")?.events ?? 0;
  const [range, setRange] = useState<[number, number]>([
    filters.value_min_cr !== null ? toPos(filters.value_min_cr) : 0,
    filters.value_max_cr !== null ? toPos(filters.value_max_cr) : STEPS,
  ]);

  // follow outside changes (chips, reset, back button)
  useEffect(() => {
    setRange([filters.value_min_cr !== null ? toPos(filters.value_min_cr) : 0, filters.value_max_cr !== null ? toPos(filters.value_max_cr) : STEPS]);
  }, [filters.value_min_cr, filters.value_max_cr]);

  // commit the slider after the hand stops moving
  useEffect(() => {
    const t = setTimeout(() => {
      const min = range[0] <= 0 ? null : niceCr(toCr(range[0]));
      const max = range[1] >= STEPS ? null : niceCr(toCr(range[1]));
      if (min !== filters.value_min_cr || max !== filters.value_max_cr) {
        update({ value_min_cr: min, value_max_cr: max, ...(min !== null || max !== null ? { bands: [] } : {}) });
      }
    }, 350);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [range]);

  const hist = summary?.value_hist ?? [];
  const hmax = Math.max(1, ...hist.map((h) => h.events));
  const bars = useMemo(
    () =>
      hist.map((h) => {
        const lo = h.min_cr > 0 ? Math.log10(h.min_cr) : LO - 0.25;
        const hi = h.max_cr !== null ? Math.log10(h.max_cr) : HI + 0.25;
        const x0 = Math.max(0, (lo - LO) / (HI - LO));
        const x1 = Math.min(1, (hi - LO) / (HI - LO));
        const mid = (Math.max(lo, LO) + Math.min(hi, HI)) / 2;
        const midPos = ((mid - LO) / (HI - LO)) * STEPS;
        return { x0, x1, h: h.events / hmax, n: h.events, inRange: midPos >= range[0] && midPos <= range[1], lo: h.min_cr, hi: h.max_cr };
      }),
    [hist, hmax, range],
  );

  const toggleBand = (id: string) => {
    const has = filters.bands.includes(id);
    update({ bands: has ? filters.bands.filter((b) => b !== id) : [...filters.bands, id], value_min_cr: null, value_max_cr: null });
  };

  const minLabel = range[0] <= 0 ? "any" : `₹${cr(niceCr(toCr(range[0])))} Cr`;
  const maxLabel = range[1] >= STEPS ? "any" : `₹${cr(niceCr(toCr(range[1])))} Cr`;

  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Order size bands">
        <span className="mr-1 text-xs font-medium text-ink">Order size</span>
        {bands.map((b) => {
          const on = filters.bands.includes(b.band);
          return (
            <button
              key={b.band}
              type="button"
              aria-pressed={on}
              onClick={() => toggleBand(b.band)}
              className={`rounded-full border px-2.5 py-0.5 text-xs ${on ? "border-transparent bg-ink text-surface" : "border-line bg-surface text-ink hover:bg-hover"}`}
            >
              {b.label.replace("₹", "")}
              <span className={`tnum ml-1 ${on ? "opacity-80" : "text-ink-2"}`}>{count(b.events)}</span>
            </button>
          );
        })}
      </div>

      <div className="flex min-w-[260px] flex-1 items-center gap-3">
        <span className="tnum w-20 shrink-0 text-right text-xs text-ink-2" aria-live="polite">
          {minLabel}
        </span>
        <div className="relative min-w-[160px] flex-1">
          {/* value histogram behind the track (disclosed values, counted without the size filter) */}
          <svg className="absolute inset-x-0 bottom-[14px] h-6 w-full" viewBox="0 0 1000 24" preserveAspectRatio="none" aria-hidden>
            {bars.map((b, i) =>
              b.n > 0 ? (
                <rect
                  key={i}
                  x={b.x0 * 1000 + 1}
                  width={Math.max(1, (b.x1 - b.x0) * 1000 - 2)}
                  y={24 - Math.max(2, b.h * 24)}
                  height={Math.max(2, b.h * 24)}
                  fill={b.inRange ? "var(--series-1)" : "var(--baseline)"}
                  opacity={b.inRange ? 0.45 : 0.6}
                />
              ) : null,
            )}
          </svg>
          <div className="range-dual">
            <div className="absolute inset-x-0 top-[13px] h-0.5 rounded bg-baseline" />
            <div
              className="absolute top-[13px] h-0.5 rounded bg-accent"
              style={{ left: `${(range[0] / STEPS) * 100}%`, right: `${100 - (range[1] / STEPS) * 100}%` }}
            />
            <input
              type="range"
              min={0}
              max={STEPS}
              value={range[0]}
              aria-label="Minimum order value (log scale)"
              aria-valuetext={minLabel}
              onChange={(e) => setRange(([, hi]) => [Math.min(Number(e.target.value), hi - 10), hi])}
            />
            <input
              type="range"
              min={0}
              max={STEPS}
              value={range[1]}
              aria-label="Maximum order value (log scale)"
              aria-valuetext={maxLabel}
              onChange={(e) => setRange(([lo]) => [lo, Math.max(Number(e.target.value), lo + 10)])}
            />
          </div>
          <div className="tnum relative h-3 text-[10px] text-ink-2" aria-hidden>
            {[
              [-1, "0.1"],
              [0, "1"],
              [1, "10"],
              [2, "100"],
              [3, "1K"],
              [4, "10K Cr"],
            ].map(([d, t]) => (
              <span key={t} className="absolute -translate-x-1/2 whitespace-nowrap" style={{ left: `${(((d as number) - LO) / (HI - LO)) * 100}%` }}>
                {t}
              </span>
            ))}
          </div>
        </div>
        <span className="tnum w-20 shrink-0 text-xs text-ink-2">{maxLabel}</span>
      </div>

      <Toggle
        checked={filters.include_undisclosed}
        onChange={(v) => update({ include_undisclosed: v })}
        label={summary ? `Include undisclosed value (${count(undisclosed)})` : "Include undisclosed value"}
        hint="Orders whose filing gives no value stay listed under a size filter unless this is off"
      />
    </div>
  );
}
