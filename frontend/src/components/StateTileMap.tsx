import type { Agg } from "../lib/api";
import { count, cr } from "../lib/format";
import type { Metric } from "../lib/filters";
import { useChartColors } from "../lib/theme";
import { TipRow, useTooltip } from "./ui";

// A tile-grid map of India's states and union territories: one equal tile each, placed roughly
// where it lies (north at the top). No boundary data is needed.
const TILES: [string, string, number, number][] = [
  ["JK", "Jammu and Kashmir", 2, 0],
  ["LA", "Ladakh", 3, 0],
  ["CH", "Chandigarh", 1, 1],
  ["PB", "Punjab", 2, 1],
  ["HP", "Himachal Pradesh", 3, 1],
  ["UK", "Uttarakhand", 4, 1],
  ["AR", "Arunachal Pradesh", 8, 1],
  ["RJ", "Rajasthan", 1, 2],
  ["HR", "Haryana", 2, 2],
  ["DL", "Delhi", 3, 2],
  ["UP", "Uttar Pradesh", 4, 2],
  ["BR", "Bihar", 5, 2],
  ["SK", "Sikkim", 6, 2],
  ["AS", "Assam", 7, 2],
  ["NL", "Nagaland", 8, 2],
  ["GJ", "Gujarat", 1, 3],
  ["MP", "Madhya Pradesh", 2, 3],
  ["CG", "Chhattisgarh", 3, 3],
  ["JH", "Jharkhand", 4, 3],
  ["WB", "West Bengal", 5, 3],
  ["ML", "Meghalaya", 7, 3],
  ["MN", "Manipur", 8, 3],
  ["DN", "Dadra and Nagar Haveli and Daman and Diu", 0, 4],
  ["MH", "Maharashtra", 1, 4],
  ["TG", "Telangana", 2, 4],
  ["OD", "Odisha", 3, 4],
  ["TR", "Tripura", 7, 4],
  ["MZ", "Mizoram", 8, 4],
  ["GA", "Goa", 0, 5],
  ["KA", "Karnataka", 1, 5],
  ["AP", "Andhra Pradesh", 2, 5],
  ["LD", "Lakshadweep", 0, 6],
  ["KL", "Kerala", 1, 6],
  ["TN", "Tamil Nadu", 2, 6],
  ["PY", "Puducherry", 3, 6],
  ["AN", "Andaman and Nicobar Islands", 5, 6],
];

const COLS = 9;
const ROWS = 7;

/** Five classes on the one-hue blue ramp (more is darker; the anchor flips in dark mode). */
function classes(values: number[]): number[] {
  const v = values.filter((x) => x > 0).sort((a, b) => a - b);
  if (!v.length) return [];
  const q = (p: number) => v[Math.min(v.length - 1, Math.floor(p * v.length))];
  return Array.from(new Set([q(0.2), q(0.4), q(0.6), q(0.8)])).sort((a, b) => a - b);
}

export function StateTileMap({
  rows,
  metric,
  selected,
  onSelect,
}: {
  rows: ({ state: string } & Agg)[];
  metric: Metric;
  selected: string | null;
  onSelect: (state: string | null) => void;
}) {
  const colors = useChartColors();
  const { host, bind, node } = useTooltip();
  const by = new Map(rows.map((r) => [r.state, r]));
  const val = (r?: Agg) => (r ? (metric === "value" ? (r.disclosed_cr ?? 0) : r.events) : 0);
  const breaks = classes(rows.map((r) => val(r)));
  // steps from the ramp (index into seq 100..700); light: 200,300,400,500,700; dark: flipped
  const lightSteps = [1, 2, 3, 4, 6];
  const darkSteps = [6, 5, 4, 2, 1];
  const steps = colors.dark ? darkSteps : lightSteps;
  const klass = (x: number) => {
    let k = 0;
    while (k < breaks.length && x > breaks[k]) k++;
    return Math.min(k, steps.length - 1);
  };
  const fmt = (x: number) => (metric === "value" ? `₹${cr(x)} Cr` : `${count(x)} order${x === 1 ? "" : "s"}`);
  // label ink inside a fill: white on the dark steps, near-black on the light ones
  const inkOn = (step: number) => (step >= 3 ? "#ffffff" : "#0b0b0b");

  return (
    <div ref={host} className="relative">
      <div className="grid max-w-[420px] gap-[3px]" style={{ gridTemplateColumns: `repeat(${COLS}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${ROWS}, auto)` }}>
        {TILES.map(([code, name, c, r]) => {
          const row = by.get(name);
          const x = val(row);
          const step = x > 0 ? steps[klass(x)] : -1;
          const fill = step >= 0 ? colors.seq[step] : "transparent";
          const isSel = selected === name;
          return (
            <button
              key={code}
              type="button"
              aria-label={`${name}: ${x > 0 ? fmt(x) : "no orders"}`}
              aria-pressed={isSel}
              disabled={x <= 0 && !isSel}
              onClick={() => onSelect(isSel ? null : name)}
              className="flex aspect-square items-center justify-center rounded-[4px] text-[10px] font-medium enabled:cursor-pointer"
              style={{
                gridColumn: c + 1,
                gridRow: r + 1,
                background: fill,
                color: step >= 0 ? inkOn(step) : "var(--text-secondary)",
                boxShadow: isSel ? `0 0 0 2px ${colors.surface}, 0 0 0 4px ${colors.ink}` : step < 0 ? `inset 0 0 0 1px ${colors.grid}` : undefined,
              }}
              {...bind(
                <div>
                  <div className="mb-1 font-medium text-ink">{name}</div>
                  {row ? (
                    <>
                      <TipRow value={`₹${cr(row.disclosed_cr ?? 0)} Cr`} label="disclosed value" />
                      <TipRow value={count(row.events)} label={row.events === 1 ? "order" : "orders"} />
                    </>
                  ) : (
                    <span className="text-ink-2">No orders from this state's bodies</span>
                  )}
                </div>,
              )}
            >
              {code}
            </button>
          );
        })}
      </div>
      {breaks.length > 0 && (
        <div className="mt-3 flex items-center gap-2 text-[11px] text-ink-2" aria-label="Colour scale">
          <span>{metric === "value" ? "₹ Cr" : "Orders"}</span>
          {steps.map((s, i) => {
            if (i > breaks.length) return null;
            const lo = i === 0 ? 0 : breaks[i - 1];
            const hi = breaks[i];
            return (
              <span key={i} className="inline-flex items-center gap-1">
                <span className="inline-block h-2.5 w-4 rounded-sm" style={{ background: colors.seq[s] }} />
                <span className="tnum">{hi !== undefined ? `≤${metric === "value" ? cr(hi) : count(hi)}` : `>${metric === "value" ? cr(lo) : count(lo)}`}</span>
              </span>
            );
          })}
        </div>
      )}
      {node}
    </div>
  );
}
