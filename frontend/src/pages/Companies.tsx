import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { EChart, type ChartOption } from "../components/EChart";
import { EventList } from "../components/EventList";
import { Pager, ScopedPage, SidePanel, type Scope } from "../components/ScopedPage";
import { Pill, Segmented, StatTile, Swatch } from "../components/ui";
import { OrderBookSection } from "../components/Valuation";
import { api, type CompanyDetail, type CompanyRow, type Metrics } from "../lib/api";
import { count, cr, crLong, day, dayShort, esc, MCAP_SOURCES, pct, plural, signedPct } from "../lib/format";
import { useSearchState } from "../lib/router";
import { useChartColors } from "../lib/theme";

const LIMIT = 50;
type Sort = "value" | "events" | "date";

export function codes(c: { nse_symbol: string | null; bse_scrip: string | null }) {
  return [c.nse_symbol ? `NSE ${c.nse_symbol}` : null, c.bse_scrip ? `BSE ${c.bse_scrip}` : null].filter(Boolean).join(" · ");
}

/** Closing price over the loaded market-data window, with a dot on each order's reaction day. */
function PriceChart({ d }: { d: CompanyDetail }) {
  const colors = useChartColors();
  const rows = d.prices.rows.filter((r) => r[1] !== null);
  const option = useMemo<ChartOption | null>(() => {
    if (rows.length < 2) return null;
    const days = rows.map((r) => r[0]);
    const idx = new Map(days.map((x, i) => [x, i]));
    const byDay = new Map<number, string[]>();
    for (const e of d.events) {
      const at = idx.get(e.market?.t0 ?? e.ist_date);
      if (at === undefined) continue;
      byDay.set(at, [...(byDay.get(at) ?? []), `${e.value.cr !== null ? `₹${cr(e.value.cr)} Cr` : "value undisclosed"} · ${e.awarder_name ?? "awarder not named"}`]);
    }
    const marks = [...byDay.keys()].map((i) => [i, rows[i][1]]);
    return {
      animation: false,
      aria: { enabled: true },
      grid: { left: 8, right: 16, top: 28, bottom: 4, containLabel: true },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "line", lineStyle: { color: colors.baseline, width: 1 } },
        backgroundColor: colors.surface,
        borderColor: colors.grid,
        textStyle: { color: colors.ink, fontSize: 12 },
        extraCssText: "border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.12);max-width:320px;white-space:normal;",
        formatter: (ps: unknown) => {
          const p = (ps as { dataIndex: number }[])[0];
          const i = p.dataIndex;
          const orders = byDay.get(i) ?? [];
          return [
            `<div style="font-weight:600;margin-bottom:4px">${esc(day(days[i]))}</div>`,
            `<div><b>₹${esc(rows[i][1]?.toLocaleString("en-IN", { maximumFractionDigits: 2 }))}</b> <span style="color:${colors.ink2}">close</span></div>`,
            ...orders.map((o) => `<div style="margin-top:4px">● ${esc(o)}</div>`),
          ].join("");
        },
      },
      xAxis: {
        type: "category",
        data: days.map(dayShort),
        boundaryGap: false,
        axisLine: { lineStyle: { color: colors.baseline } },
        axisTick: { show: false },
        axisLabel: { color: colors.ink2, fontSize: 11, hideOverlap: true },
      },
      yAxis: {
        type: "value",
        scale: true,
        splitLine: { lineStyle: { color: colors.grid } },
        axisLabel: { color: colors.ink2, fontSize: 11 },
        name: "₹",
        nameTextStyle: { color: colors.ink2, fontSize: 11, align: "left" },
      },
      series: [
        {
          name: "Close",
          type: "line",
          data: rows.map((r) => r[1]),
          showSymbol: false,
          lineStyle: { width: 2, color: colors.series[0] },
          itemStyle: { color: colors.series[0] },
        },
        {
          name: "Order disclosed",
          type: "scatter",
          data: marks,
          symbolSize: 10,
          itemStyle: { color: colors.ink, borderColor: colors.surface, borderWidth: 2 },
          z: 3,
        },
      ],
    };
  }, [rows, d.events, colors]);
  if (!option) return <p className="py-6 text-center text-xs text-ink-2">No prices loaded for this company</p>;
  return (
    <div>
      <div className="mb-1 flex flex-wrap gap-x-4 text-xs text-ink-2">
        <span className="inline-flex items-center gap-1.5">
          <Swatch color="var(--series-1)" shape="line" />
          Close ({d.prices.exchange})
        </span>
        <span className="inline-flex items-center gap-1.5">
          <Swatch color="var(--text-primary)" shape="dot" />
          Order disclosed (reaction day)
        </span>
      </div>
      <EChart option={option} height={220} label={`${d.company.name} closing price with order disclosures`} />
    </div>
  );
}

/** Orders after the stated book's date (or in the fresh window, when the book is estimated) are new. */
function isNewOrder(m: Metrics | null | undefined, istDate: string): boolean {
  if (!m?.ob_new_since) return false;
  return m.ob_kind === "stated" ? istDate > m.ob_new_since : istDate >= m.ob_new_since;
}

export function CompanyPanel({ id, scope, onClose }: { id: number; scope: Scope; onClose: () => void }) {
  const q = useQuery({ queryKey: ["company", id, scope.qs], queryFn: ({ signal }) => api.company(id, scope.qs, signal) });
  const d = q.data;
  const complete = d?.events.filter((e) => e.market?.complete && e.market.car_0_5 !== null) ?? [];
  const meanCar = complete.length ? complete.reduce((a, e) => a + (e.market!.car_0_5 ?? 0), 0) / complete.length : null;
  const disclosed = d?.events.reduce((a, e) => a + (e.value.basis && ["exact", "approx", "computed"].includes(e.value.basis) ? (e.value.cr ?? 0) : 0), 0) ?? 0;
  return (
    <SidePanel
      label="Company details"
      title={d?.company.name ?? "Loading…"}
      sub={
        d ? (
          <span>
            {codes(d.company)}
            {d.company.isin ? ` · ${d.company.isin}` : ""}
            {d.company.is_sme ? " · SME platform" : ""}
            {d.company.listing_status === "delisted" ? " · delisted (its orders stay in history)" : ""}
            {d.company.listing_status === "suspended" ? " · trading suspended" : ""}
          </span>
        ) : null
      }
      onClose={onClose}
    >
      {q.isError && <p className="p-5 text-sm text-[color:var(--status-critical)]">Could not load this company: {String(q.error)}</p>}
      {d && (
        <div className="space-y-4 px-5 py-4">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatTile label="Orders" value={count(d.events.length)} />
            <StatTile label="Disclosed value" value={crLong(disclosed)} />
            <StatTile
              label="Market cap"
              value={d.company.mcap_cr !== null ? crLong(d.company.mcap_cr) : "–"}
              sub={d.company.mcap_as_of ? `${day(d.company.mcap_as_of)} · ${d.company.mcap_source}` : d.company.mcap_source}
            />
            <StatTile label="Mean reaction" value={meanCar !== null ? signedPct(meanCar, 1) : "–"} sub={`T0..T+5 vs index, ${plural(complete.length, "order")}`} />
          </div>
          {d.metrics && (
            <section>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-2">Order book and valuation</h3>
              <OrderBookSection key={d.company.id} m={d.metrics} />
            </section>
          )}
          <section>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-2">Price</h3>
            <PriceChart d={d} />
          </section>
          {d.metrics ? (
            <>
              <section>
                <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-ink-2">New orders</h3>
                <p className="mb-2 text-[11px] text-ink-2">
                  {d.metrics.ob_kind === "stated" ? "After the stated order book's date" : "In the fresh window"}, {day(d.metrics.ob_new_since)} on
                </p>
                <EventList
                  events={d.events.filter((e) => isNewOrder(d.metrics, e.ist_date))}
                  party="awarder"
                  book
                  empty="No new orders"
                  onOpen={(key) => scope.update({ order: key }, { push: true })}
                />
              </section>
              <section>
                <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-ink-2">Earlier orders (the existing book)</h3>
                <p className="mb-2 text-[11px] text-ink-2">“Left” is the share not yet executed on {day(d.metrics.as_of)}, over each order's period (* assumed 24 months).</p>
                <EventList
                  events={d.events.filter((e) => !isNewOrder(d.metrics, e.ist_date))}
                  party="awarder"
                  book
                  empty="No earlier orders"
                  onOpen={(key) => scope.update({ order: key }, { push: true })}
                />
              </section>
            </>
          ) : (
            <section>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-2">Orders</h3>
              <EventList events={d.events} party="awarder" onOpen={(key) => scope.update({ order: key }, { push: true })} />
            </section>
          )}
        </div>
      )}
    </SidePanel>
  );
}

function LargestVsMcap({ c }: { c: CompanyRow }) {
  const m = c.max_materiality_mcap;
  if (c.max_materiality_pct === null) return <>–</>;
  return (
    <span className="block">
      <span className="text-ink">{pct(c.max_materiality_pct)}</span>
      {m && m.cr !== null && (
        <span className="block text-[11px] leading-4 text-ink-2" title={m.source ? `Source: ${MCAP_SOURCES[m.source] ?? m.source}` : undefined}>
          of ₹{cr(m.cr)} Cr{m.as_of ? ` as on ${day(m.as_of)}` : ""}
        </span>
      )}
    </span>
  );
}

function CompanyTable({ rows, onOpen }: { rows: CompanyRow[]; onOpen: (id: number) => void }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <caption className="sr-only">Companies by order wins</caption>
        <thead>
          <tr className="border-b border-line text-left text-ink-2">
            <th scope="col" className="py-2 pr-3 font-medium">
              Company
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Orders
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Disclosed ₹ Cr
            </th>
            <th
              scope="col"
              className="py-2 pr-3 text-right font-medium"
              title="The company's largest order as a share of its market cap at the last close before that order's news; below it, that market cap and the day it is as on"
            >
              Largest order vs market cap
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium" title="Mean abnormal return T0..T+5 over orders with a complete window">
              Mean reaction
            </th>
            <th scope="col" className="py-2 font-medium">
              Last order
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => (
            <tr key={c.company_id} className="border-b border-line/60 last:border-0 hover:bg-hover">
              <td className="max-w-[22rem] py-2 pr-3">
                <button type="button" onClick={() => onOpen(c.company_id)} className="block max-w-full truncate text-left font-medium text-ink underline-offset-2 hover:underline">
                  {c.company_name}
                </button>
                <span className="text-[11px] text-ink-2">
                  {codes(c)}
                  {c.is_sme && (
                    <span className="ml-1.5">
                      <Pill>SME</Pill>
                    </span>
                  )}
                </span>
              </td>
              <td className="tnum py-2 pr-3 text-right text-ink">{count(c.events)}</td>
              <td className="tnum py-2 pr-3 text-right text-ink">{cr(c.disclosed_cr)}</td>
              <td className="tnum py-2 pr-3 text-right">
                <LargestVsMcap c={c} />
              </td>
              <td className="tnum py-2 pr-3 text-right text-ink">
                {c.mean_car_0_5 !== null ? (
                  <span title={plural(c.reaction_n, "order")}>
                    {signedPct(c.mean_car_0_5, 1)} <span className="text-ink-2">({c.reaction_n})</span>
                  </span>
                ) : (
                  "–"
                )}
              </td>
              <td className="tnum whitespace-nowrap py-2 text-ink-2">{day(c.last_date)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CompaniesBody({ scope }: { scope: Scope }) {
  const [st, set] = useSearchState({ co: "", cs: "value", cp: "0" });
  const sort = (["value", "events", "date"].includes(st.cs) ? st.cs : "value") as Sort;
  const offset = Math.max(0, Number(st.cp) || 0);
  const q = useQuery({
    queryKey: ["companies", scope.qs, sort, offset],
    queryFn: ({ signal }) => api.companies(scope.qs, sort, LIMIT, offset, signal),
    placeholderData: keepPreviousData,
  });
  const open = Number(st.co) || null;
  return (
    <section className="rounded-xl border border-line bg-surface p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-ink">Listed companies winning orders</h3>
          <p className="text-xs text-ink-2">
            {q.data ? `${plural(q.data.total, "company", "companies")} under these filters. ` : ""}Click a company for its price, orders and reactions.
          </p>
        </div>
        <Segmented
          label="Sort companies"
          value={sort}
          onChange={(v) => set({ cs: v, cp: "0" })}
          options={[
            { id: "value", label: "Disclosed value" },
            { id: "events", label: "Orders" },
            { id: "date", label: "Latest" },
          ]}
        />
      </div>
      {q.isError && <p className="text-sm text-[color:var(--status-critical)]">Could not load companies: {String(q.error)}</p>}
      <div className={`transition-opacity ${q.isPlaceholderData ? "opacity-60" : ""}`}>
        {q.data ? q.data.items.length ? <CompanyTable rows={q.data.items} onOpen={(id) => set({ co: String(id) }, true)} /> : <p className="py-8 text-center text-xs text-ink-2">No companies for these filters</p> : <p className="py-8 text-center text-xs text-ink-2">Loading…</p>}
      </div>
      {q.data && <Pager total={q.data.total} offset={offset} limit={LIMIT} onChange={(o) => set({ cp: String(o) })} />}
      {open !== null && <CompanyPanel id={open} scope={scope} onClose={() => set({ co: "" })} />}
    </section>
  );
}

export function CompaniesPage() {
  return (
    <ScopedPage page="companies" title="Companies" blurb="Each listed company's disclosed order wins, their size against its market cap, and how its stock reacted">
      {(scope) => <CompaniesBody scope={scope} />}
    </ScopedPage>
  );
}
