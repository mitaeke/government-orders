import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { EChart, type ChartClick, type ChartOption } from "../components/EChart";
import { ScopedPage, type Scope } from "../components/ScopedPage";
import { ChartCard, DataTable, Segmented, StatTile, Swatch } from "../components/ui";
import { api, type Reaction, type ReactionPoint } from "../lib/api";
import { count, cr, day, esc, MARKET_FLAGS, pct, plural, SECTIONS, signedPct } from "../lib/format";
import { useSearchState } from "../lib/router";
import { useChartColors, type ChartColors } from "../lib/theme";

const BUCKETS = ["lt1", "1-5", "5-20", "ge20"] as const;
const MIN_X = 0.01; // materiality below 0.01% sits on the axis floor (the tooltip gives the true value)

/** Materiality buckets are ordered, so they take one hue from light (small) to dark (large); on dark
 * surfaces the anchor flips. Steps validated with the dataviz palette checker in both modes. */
function bucketColors(c: ChartColors): Record<string, string> {
  const steps = c.dark ? [c.seq[5], c.seq[4], c.seq[3], c.seq[1]] : [c.seq[2], c.seq[3], c.seq[5], c.seq[6]];
  return Object.fromEntries(BUCKETS.map((b, i) => [b, steps[i]]));
}

const tooltipBase = (colors: ChartColors) => ({
  backgroundColor: colors.surface,
  borderColor: colors.grid,
  textStyle: { color: colors.ink, fontSize: 12 },
  extraCssText: "border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.12);max-width:340px;white-space:normal;",
});

function Scatter({ points, measure, onOpen }: { points: ReactionPoint[]; measure: "car" | "t0"; onOpen: (key: string) => void }) {
  const colors = useChartColors();
  const shown = useMemo(
    () =>
      points.filter((p) => p.materiality_pct !== null && (measure === "car" ? p.complete && p.car_0_5 !== null : p.ar_t0 !== null)),
    [points, measure],
  );
  const option = useMemo<ChartOption>(
    () => ({
      animation: false,
      aria: { enabled: true },
      grid: { left: 8, right: 24, top: 24, bottom: 24, containLabel: true },
      tooltip: {
        trigger: "item",
        ...tooltipBase(colors),
        formatter: (p: unknown) => {
          const q = shown[(p as { dataIndex: number }).dataIndex];
          const flags = q.flags.filter((f) => f !== "window_incomplete").map((f) => MARKET_FLAGS[f] ?? f);
          return [
            `<div style="font-weight:600">${esc(q.company_name)}</div>`,
            `<div style="color:${colors.ink2};margin-bottom:4px">${esc(day(q.ist_date))} · ${esc(SECTIONS[q.section].label)}</div>`,
            `<div><b>${esc(measure === "car" ? signedPct(q.car_0_5) : signedPct(q.ar_t0))}</b> <span style="color:${colors.ink2}">${measure === "car" ? "abnormal return, T0 to T+5" : "abnormal return on T0"}</span></div>`,
            `<div><b>${esc(pct(q.materiality_pct))}</b> <span style="color:${colors.ink2}">of market cap (₹${esc(cr(q.value_cr))} Cr order)</span></div>`,
            q.vol_ratio !== null ? `<div><b>${q.vol_ratio.toFixed(1)}×</b> <span style="color:${colors.ink2}">usual volume on T0</span></div>` : "",
            ...flags.map((f) => `<div style="color:${colors.ink2}">⚠ ${esc(f)}</div>`),
            `<div style="color:${colors.ink2};margin-top:4px">Click for the filing and evidence</div>`,
          ].join("");
        },
      },
      xAxis: {
        type: "log",
        logBase: 10,
        min: MIN_X,
        name: "order value, % of market cap (log scale)",
        nameLocation: "middle",
        nameGap: 26,
        nameTextStyle: { color: colors.ink2, fontSize: 11 },
        axisLine: { lineStyle: { color: colors.baseline } },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: colors.grid } },
        axisLabel: { color: colors.ink2, fontSize: 11, formatter: (v: number) => `${v}%` },
      },
      yAxis: {
        type: "value",
        name: measure === "car" ? "abnormal return, T0..T+5" : "abnormal return, T0",
        nameTextStyle: { color: colors.ink2, fontSize: 11, align: "left" },
        splitLine: { lineStyle: { color: colors.grid } },
        axisLabel: { color: colors.ink2, fontSize: 11, formatter: (v: number) => `${v}%` },
      },
      series: [
        {
          name: "Order",
          type: "scatter",
          symbolSize: 10,
          itemStyle: { color: colors.series[0], borderColor: colors.surface, borderWidth: 2, opacity: 0.9 },
          emphasis: { scale: 1.4 },
          data: shown.map((p) => [Math.max(p.materiality_pct ?? MIN_X, MIN_X), ((measure === "car" ? p.car_0_5 : p.ar_t0) ?? 0) * 100]),
          markLine: {
            silent: true,
            symbol: "none",
            label: { show: false },
            lineStyle: { color: colors.baseline, width: 1, type: "solid" },
            data: [{ yAxis: 0 }],
          },
        },
      ],
    }),
    [shown, colors, measure],
  );
  if (!shown.length) return <p className="py-10 text-center text-xs text-ink-2">No orders with both a materiality and a {measure === "car" ? "complete reaction window" : "T0 reaction"}</p>;
  return <EChart option={option} height={340} label="Each order's abnormal return against its size relative to market cap" onClick={(p: ChartClick) => onOpen(shown[p.dataIndex].key)} />;
}

/** Mean abnormal return cumulated around the news, anchored at the close before it, by materiality bucket. */
function EventStudy({ r, view }: { r: Reaction; view: "chart" | "table" }) {
  const colors = useChartColors();
  const bc = bucketColors(colors);
  const studies = r.event_study.filter((s) => (BUCKETS as readonly string[]).includes(s.bucket) && s.events > 0);
  const ks = Array.from({ length: 11 }, (_, i) => i - 5);
  const cum = useMemo(
    () =>
      Object.fromEntries(
        studies.map((s) => {
          // anchored at the close before the news (T-1 = 0): after it the mean abnormal returns add up
          // from T0; before it they are taken off going backwards, so a rise into T-1 is drift
          const ar = (k: number) => s.path.find((x) => x.k === k)?.mean_ar ?? null;
          return [
            s.bucket,
            ks.map((k) => {
              if (k === -1) return 0;
              const span = k >= 0 ? ks.filter((j) => j >= 0 && j <= k) : ks.filter((j) => j > k && j <= -1);
              const vals = span.map(ar);
              if (vals.some((v) => v === null)) return null;
              const sum = (vals as number[]).reduce((a, b) => a + b, 0);
              return (k >= 0 ? sum : -sum) * 100;
            }),
          ];
        }),
      ) as Record<string, (number | null)[]>,
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [r],
  );
  const label = (k: number) => (k === 0 ? "T0" : k > 0 ? `T+${k}` : `T${k}`);
  const option = useMemo<ChartOption>(
    () => ({
      animation: false,
      aria: { enabled: true },
      grid: { left: 8, right: 16, top: 24, bottom: 4, containLabel: true },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "line", lineStyle: { color: colors.baseline } },
        ...tooltipBase(colors),
        formatter: (ps: unknown) => {
          const arr = ps as { dataIndex: number; seriesIndex: number; value: number | null }[];
          const k = ks[arr[0].dataIndex];
          return [
            `<div style="font-weight:600;margin-bottom:4px">${label(k)} <span style="font-weight:400;color:${colors.ink2}">vs the close before the news</span></div>`,
            ...arr
              .slice()
              .reverse()
              .map((p) => {
                const s = studies[p.seriesIndex];
                const n = s.path.find((x) => x.k === k)?.n ?? 0;
                return `<div style="display:flex;gap:8px;align-items:baseline"><span style="display:inline-block;width:12px;height:2px;border-radius:2px;background:${bc[s.bucket]};transform:translateY(-3px)"></span><b>${p.value === null ? "–" : esc(signedPct(p.value / 100))}</b><span style="color:${colors.ink2}">${esc(s.label)} · n=${n}</span></div>`;
              }),
          ].join("");
        },
      },
      xAxis: {
        type: "category",
        data: ks.map(label),
        boundaryGap: false,
        axisLine: { lineStyle: { color: colors.baseline } },
        axisTick: { show: false },
        axisLabel: { color: colors.ink2, fontSize: 11 },
      },
      yAxis: {
        type: "value",
        splitLine: { lineStyle: { color: colors.grid } },
        axisLabel: { color: colors.ink2, fontSize: 11, formatter: (v: number) => `${v}%` },
      },
      series: studies.map((s, i) => ({
        name: s.label,
        type: "line" as const,
        data: cum[s.bucket],
        connectNulls: true,
        symbol: "circle",
        symbolSize: 6,
        showSymbol: false,
        lineStyle: { width: 2, color: bc[s.bucket] },
        itemStyle: { color: bc[s.bucket], borderColor: colors.surface, borderWidth: 2 },
        ...(i === 0
          ? {
              markLine: {
                silent: true,
                symbol: "none",
                lineStyle: { color: colors.baseline, width: 1, type: "dashed" as const },
                label: { color: colors.ink2, fontSize: 11, formatter: "news" },
                data: [{ xAxis: "T0" }],
              },
            }
          : {}),
      })),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [studies, cum, colors],
  );
  if (view === "table")
    return (
      <DataTable
        caption="Mean abnormal return per session, by materiality"
        columns={[{ label: "Materiality" }, ...ks.map((k) => ({ label: label(k), align: "right" as const }))]}
        rows={studies.map((s) => [
          `${s.label} (${s.events})`,
          ...ks.map((k) => {
            const row = s.path.find((x) => x.k === k);
            return row && row.mean_ar !== null ? `${signedPct(row.mean_ar)} (${row.n})` : "–";
          }),
        ])}
      />
    );
  if (!studies.length) return <p className="py-10 text-center text-xs text-ink-2">No orders with a materiality and a price path</p>;
  return (
    <div>
      <div className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        {studies.map((s) => (
          <span key={s.bucket} className="inline-flex items-center gap-1.5">
            <Swatch color={bc[s.bucket]} shape="line" />
            {s.label} of market cap ({plural(s.events, "order")})
          </span>
        ))}
      </div>
      <EChart option={option} height={300} label="Mean cumulative abnormal return around the news, by order size relative to market cap" />
    </div>
  );
}

function bucketSummary(r: Reaction) {
  return r.buckets.map((b) => {
    const ps = r.points.filter((p) => p.bucket === b.id);
    const t0 = ps.filter((p) => p.ar_t0 !== null).map((p) => p.ar_t0!);
    const car = ps.filter((p) => p.complete && p.car_0_5 !== null).map((p) => p.car_0_5!);
    const mean = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
    return { ...b, n: ps.length, t0: mean(t0), car: mean(car), carN: car.length, pos: car.length ? car.filter((x) => x > 0).length / car.length : null };
  });
}

function ReactionBody({ scope }: { scope: Scope }) {
  const [st, set] = useSearchState({ rm: "car", rv: "chart" });
  const measure = st.rm === "t0" ? "t0" : "car";
  const q = useQuery({ queryKey: ["reaction", scope.qs], queryFn: ({ signal }) => api.reaction(scope.qs, signal), placeholderData: keepPreviousData });
  const r = q.data;
  const open = (key: string) => scope.update({ order: key }, { push: true });
  if (q.isError) return <p className="text-sm text-[color:var(--status-critical)]">Could not load reactions: {String(q.error)}</p>;
  if (!r) return <p className="py-20 text-center text-sm text-ink-2">Loading…</p>;
  const s = r.summary;
  const buckets = bucketSummary(r);
  const noMat = r.points.filter((p) => p.materiality_pct === null).length;
  return (
    <div className={`space-y-4 transition-opacity ${q.isPlaceholderData ? "opacity-60" : ""}`}>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="Orders with a price reaction" value={count(s.with_reaction)} sub={`of ${plural(s.events, "order")} matched to market data`} />
        <StatTile label="Mean reaction, T0 to T+5" value={signedPct(s.mean_car_0_5, 2)} sub={`abnormal return vs index, ${plural(s.complete, "complete window")}`} />
        <StatTile label="Median reaction" value={signedPct(s.median_car_0_5, 2)} sub="half the orders above, half below" />
        <StatTile label="Positive reactions" value={s.positive_share !== null ? `${Math.round(s.positive_share * 100)}%` : "–"} sub="share of complete windows above zero" />
      </div>

      <ChartCard
        title="Does a bigger order move the stock more?"
        subtitle={
          <>
            Each dot is one order: its value as a share of the company's market cap (log scale) against the stock's return beyond the index. Click a dot for the
            filing.{noMat ? ` ${plural(noMat, "order")} without a disclosed value or market cap ${noMat === 1 ? "is" : "are"} left out.` : ""}
          </>
        }
        actions={
          <Segmented
            label="Reaction measure"
            value={measure}
            onChange={(v) => set({ rm: v })}
            options={[
              { id: "car", label: "T0 to T+5", title: "Cumulative abnormal return over six sessions (complete windows only)" },
              { id: "t0", label: "T0 only", title: "Abnormal return on the first session after the news" },
            ]}
          />
        }
        table={
          <DataTable
            caption="Orders with a price reaction"
            columns={[
              { label: "Company" },
              { label: "Date" },
              { label: "Value ₹ Cr", align: "right" },
              { label: "Mcap %", align: "right" },
              { label: "AR T0", align: "right" },
              { label: "T0..T+5", align: "right" },
              { label: "Volume ×", align: "right" },
            ]}
            rows={[...r.points]
              .sort((a, b) => (b.materiality_pct ?? -1) - (a.materiality_pct ?? -1))
              .map((p) => [
                p.company_name,
                day(p.ist_date),
                cr(p.value_cr),
                pct(p.materiality_pct),
                signedPct(p.ar_t0),
                p.complete ? signedPct(p.car_0_5) : "pending",
                p.vol_ratio !== null ? p.vol_ratio.toFixed(1) : "–",
              ])}
          />
        }
      >
        <Scatter points={r.points} measure={measure} onOpen={open} />
      </ChartCard>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <ChartCard
            title="Around the news, by order size"
            subtitle="Mean abnormal return added up from the close before the news (T−1 = 0). The jump at T0 is the market's reaction; a climb into T−1 is anticipation or leakage"
            actions={
              <Segmented
                label="Event study view"
                value={st.rv === "table" ? "table" : "chart"}
                onChange={(v) => set({ rv: v })}
                options={[
                  { id: "chart", label: "Chart" },
                  { id: "table", label: "Table" },
                ]}
              />
            }
          >
            <EventStudy r={r} view={st.rv === "table" ? "table" : "chart"} />
          </ChartCard>
        </div>
        <ChartCard title="By materiality" subtitle="Click a row to filter every page to that size">
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-line text-left text-ink-2">
                <th className="py-1.5 font-medium">Order vs mcap</th>
                <th className="py-1.5 text-right font-medium">Orders</th>
                <th className="py-1.5 text-right font-medium">T0</th>
                <th className="py-1.5 text-right font-medium">T0..T+5</th>
                <th className="py-1.5 text-right font-medium">Up</th>
              </tr>
            </thead>
            <tbody>
              {buckets.map((b) => {
                const on = (scope.filters.materiality_min ?? 0) === b.min_pct && scope.filters.materiality_max === b.max_pct;
                return (
                  <tr key={b.id} className={`border-b border-line/60 last:border-0 ${on ? "bg-hover" : ""}`}>
                    <td className="py-1.5">
                      <button
                        type="button"
                        aria-pressed={on}
                        className="text-left text-ink underline-offset-2 hover:underline"
                        onClick={() => scope.update(on ? { materiality_min: null, materiality_max: null } : { materiality_min: b.min_pct || null, materiality_max: b.max_pct })}
                      >
                        {b.label}
                      </button>
                    </td>
                    <td className="tnum py-1.5 text-right text-ink">{count(b.n)}</td>
                    <td className="tnum py-1.5 text-right text-ink">{signedPct(b.t0, 1)}</td>
                    <td className="tnum py-1.5 text-right text-ink">
                      {signedPct(b.car, 1)} <span className="text-ink-2">({b.carN})</span>
                    </td>
                    <td className="tnum py-1.5 text-right text-ink">{b.pos !== null ? `${Math.round(b.pos * 100)}%` : "–"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-3 text-[11px] leading-4 text-ink-2">{r.method}</p>
          <p className="mt-2 text-[11px] leading-4 text-ink-2">
            Averages over few orders are noisy: read them with the counts beside them. Windows with a corporate action or a daily move above 35% are kept but
            flagged on each order.
          </p>
        </ChartCard>
      </div>
    </div>
  );
}

export function ReactionPage() {
  return (
    <ScopedPage page="reaction" title="Materiality and price reaction" blurb="How big each order is against the company's market cap, and how the stock moved beyond the market on the news">
      {(scope) => <ReactionBody scope={scope} />}
    </ScopedPage>
  );
}
