// The Order book: every company's order book against what it earns and what the market pays for it, on a trailing
// basis, with the verdict "Does the order book change the fate of the company?" (the whiteboard of 19 Dec 2026).
import { useQuery } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";
import { AppHeader } from "../components/AppHeader";
import { BranchSwitch, BRANCH_LABELS } from "../components/BranchSwitch";
import { OrderDrawer } from "../components/OrderDrawer";
import { Pager, type Scope } from "../components/ScopedPage";
import { TabGuide } from "../components/TabGuide";
import { Pill, Segmented, StatTile } from "../components/ui";
import { FIN_SOURCE, VerdictBadge } from "../components/Valuation";
import { api, type OrderBookRow } from "../lib/api";
import { useFilters } from "../lib/filters";
import { count, cr, day } from "../lib/format";
import { useSearchState } from "../lib/router";
import { DEFAULT_THRESHOLDS, times, verdict, type Thresholds, type VerdictId } from "../lib/valuation";
import { CompanyPanel, codes } from "./Companies";

const LIMIT = 100;
const VERDICT_RANK: Record<VerdictId, number> = { yes: 0, no: 1, insufficient: 2 };

interface Col {
  id: string;
  label: string;
  title: string;
  /** the value sorted on (null sorts last) */
  value: (r: Row) => number | string | null;
}

type Row = OrderBookRow & { v: VerdictId; newInBranch: number | null };

const COLS: Col[] = [
  { id: "verdict", label: "Verdict", title: "Does the order book change the fate of the company? (at the thresholds above)", value: (r) => VERDICT_RANK[r.v] },
  { id: "mcap", label: "Market cap", title: "₹ crore, at the latest close", value: (r) => r.mcap_cr },
  { id: "revenue", label: "Revenue (TTM)", title: "₹ crore: the last twelve months (or the last full year, marked FY)", value: (r) => r.revenue_cr },
  { id: "book", label: "Order book", title: "₹ crore: existing (stated, or estimated from the disclosed orders) + new", value: (r) => r.ob_total_cr },
  { id: "new", label: "New", title: "₹ crore: orders after the stated book's date, or in the fresh window (of the chosen branch)", value: (r) => r.newInBranch },
  { id: "obx", label: "Book ÷ revenue", title: "Order book ÷ TTM revenue: years of today's revenue the book holds", value: (r) => r.ob_x_revenue },
  { id: "pe", label: "P/E", title: "Market cap ÷ TTM PAT (= price ÷ EPS)", value: (r) => r.pe },
  { id: "fpe", label: "Fwd P/E", title: "Market cap ÷ a year's PAT from the order book, at the TTM margin", value: (r) => r.fwd_pe },
  { id: "pbt", label: "Mcap ÷ PBT", title: "Market cap ÷ TTM profit before tax", value: (r) => r.mcap_pbt },
  { id: "ev", label: "EV ÷ EBITDA", title: "(Market cap + borrowings − cash) ÷ TTM EBITDA", value: (r) => r.ev_ebitda },
  { id: "pb", label: "P/B", title: "Market cap ÷ book value (the owners' equity)", value: (r) => r.pb },
  { id: "fpb", label: "Fwd P/B", title: "Market cap ÷ (book value + a year's PAT from the order book)", value: (r) => r.fwd_pb },
];

function cmp(a: number | string | null, b: number | string | null, dir: 1 | -1): number {
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  return (a < b ? -1 : a > b ? 1 : 0) * dir;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const monthYear = (iso: string | null) => (iso ? `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}` : "–");

/** "TTM to Sep 2026" (the last twelve months) or "FY to Mar 2026" (the last full year, when no quarters are read) */
function finSub(r: OrderBookRow): string {
  if (!r.fin_source) return "no results yet";
  return `${r.fin_source === "fy" ? "FY" : "TTM"} to ${monthYear(r.fin_end)}`;
}

function Ratio({ x, pat }: { x: number | null; pat?: number | null }) {
  if (x !== null) return <>{times(x)}</>;
  if (pat !== undefined && pat !== null && pat <= 0) return <span className="text-ink-2">loss</span>;
  return <span className="text-ink-2">–</span>;
}

function Threshold({ label, value, min, max, step, onChange, format }: { label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void; format: (v: number) => string }) {
  return (
    <label className="flex min-w-[12rem] flex-1 flex-col gap-1 text-[11px] text-ink-2">
      <span className="flex justify-between gap-2">
        <span>{label}</span>
        <span className="tnum font-medium text-ink">{format(value)}</span>
      </span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} className="w-full accent-[color:var(--series-1)]" />
    </label>
  );
}

export function OrderBookPage() {
  const [filters, update] = useFilters();
  const [st, set] = useSearchState({ co: "", v: "", sort: "", dir: "", ox: "", pr: "", q: "", p: "0" });
  const branch = filters.branch === "all" ? null : filters.branch;
  const q = useQuery({ queryKey: ["orderbook", branch], queryFn: ({ signal }) => api.orderbook(branch, signal), staleTime: 5 * 60_000 });
  const t: Thresholds = {
    obX: Number(st.ox) > 0 ? Number(st.ox) : DEFAULT_THRESHOLDS.obX,
    peRatio: Number(st.pr) > 0 ? Number(st.pr) : DEFAULT_THRESHOLDS.peRatio,
  };
  const rows: Row[] = useMemo(
    () =>
      (q.data?.rows ?? []).map((r) => ({
        ...r,
        v: verdict(r, r.fwd_pe, t).verdict,
        newInBranch: branch === "government" ? r.ob_gov_new_cr : branch === "company" ? r.ob_co_new_cr : r.ob_new_cr,
      })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [q.data, branch, t.obX, t.peRatio],
  );
  const search = st.q.trim().toLowerCase();
  const shown = useMemo(() => {
    let out = rows.filter((r) => (!st.v || r.v === st.v) && (!search || r.company.name.toLowerCase().includes(search) || (r.company.nse_symbol ?? "").toLowerCase().includes(search) || String(r.company.bse_scrip ?? "").includes(search)));
    const col = st.sort === "name" ? { value: (r: Row) => r.company.name.toLowerCase() } : COLS.find((c) => c.id === st.sort);
    if (col) {
      const dir = st.dir === "asc" ? 1 : -1;
      out = [...out].sort((a, b) => cmp(col.value(a), col.value(b), dir) || cmp(a.company.name, b.company.name, 1));
    } else {
      out = [...out].sort((a, b) => VERDICT_RANK[a.v] - VERDICT_RANK[b.v] || cmp(a.ob_x_revenue, b.ob_x_revenue, -1) || cmp(a.company.name, b.company.name, 1));
    }
    return out;
  }, [rows, st.v, st.sort, st.dir, search]);
  const offset = Math.max(0, Number(st.p) || 0);
  const tally = (v: VerdictId) => rows.filter((r) => r.v === v).length;
  const stated = rows.filter((r) => r.ob_kind === "stated").length;
  const read = rows.filter((r) => r.fin_source === "pdf" || r.fin_source === "bse").length;
  const open = Number(st.co) || null;
  const scope: Scope = { filters, update, qs: "", period: "all" };
  const closeDrawer = useCallback(() => update({ order: null }), [update]);
  const sortBy = (id: string) => {
    if (st.sort === id) set({ dir: st.dir === "asc" ? "desc" : "asc", p: "0" });
    else set({ sort: id, dir: id === "verdict" || id === "name" ? "asc" : "desc", p: "0" });
  };
  const subtitle = (
    <>
      Each company's order book against what it earns and what the market pays for it, on a trailing basis
      {q.data?.as_of ? ` · as of ${day(q.data.as_of)}, the newest order day` : ""}
    </>
  );

  return (
    <>
      <AppHeader page="orderbook" subtitle={subtitle}>
        <div className="mx-auto max-w-[1400px] px-4 pb-2">
          <BranchSwitch filters={filters} update={update} />
        </div>
      </AppHeader>
      <main className="mx-auto max-w-[1400px] space-y-4 px-4 py-4">
        <TabGuide page="orderbook" />
        {q.isError && <p className="rounded-lg border border-[color:var(--status-critical)] bg-surface p-3 text-sm text-ink">Could not load the order book: {String(q.error)}</p>}
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <StatTile label={branch ? `Companies with ${BRANCH_LABELS[branch].label.toLowerCase()}` : "Companies with orders"} value={q.data ? count(rows.length) : "…"} sub={`${count(read)} with their results read`} />
          <StatTile label="Yes: analyse further" value={q.data ? count(tally("yes")) : "…"} sub={`at ${times(t.obX, 2)} revenue and ${Math.round(t.peRatio * 100)}% of P/E`} />
          <StatTile label="No: revisit later" value={q.data ? count(tally("no")) : "…"} sub={`${count(tally("insufficient"))} with not enough data`} />
          <StatTile label="Order books stated" value={q.data ? count(stated) : "…"} sub={`the rest estimated from their disclosed orders`} />
        </div>
        <section aria-label="Verdict thresholds" className="rounded-xl border border-line bg-surface p-4">
          <h2 className="text-sm font-semibold text-ink">Does the order book change the fate of the company?</h2>
          <p className="mt-0.5 text-xs text-ink-2">
            Yes when the order book is at least the first threshold × the last twelve months' revenue, and the forward P/E it gives (a year's PAT from the
            book at today's margin) is at most the second threshold of today's P/E. Every input is in the table; open a company to test its margin and years.
          </p>
          <div className="mt-3 flex flex-wrap gap-6">
            <Threshold label="Order book at least … × TTM revenue" value={t.obX} min={0.25} max={6} step={0.25} onChange={(x) => set({ ox: String(x), p: "0" })} format={(x) => `${x.toFixed(2)}×`} />
            <Threshold label="Forward P/E at most … of trailing P/E" value={t.peRatio} min={0.1} max={1} step={0.05} onChange={(x) => set({ pr: String(x), p: "0" })} format={(x) => `${Math.round(x * 100)}%`} />
          </div>
          {(t.obX !== DEFAULT_THRESHOLDS.obX || t.peRatio !== DEFAULT_THRESHOLDS.peRatio) && (
            <button type="button" onClick={() => set({ ox: "", pr: "" })} className="mt-2 text-[11px] text-ink-2 underline underline-offset-2 hover:text-ink">
              Back to the defaults (1× revenue, 50% of P/E)
            </button>
          )}
        </section>
        <section className="rounded-xl border border-line bg-surface p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <Segmented
              label="Verdict"
              value={st.v || "all"}
              onChange={(v) => set({ v: v === "all" ? "" : v, p: "0" })}
              options={[
                { id: "all", label: "All" },
                { id: "yes", label: "Yes" },
                { id: "no", label: "No" },
                { id: "insufficient", label: "Not enough data" },
              ]}
            />
            <input
              type="search"
              value={st.q}
              onChange={(e) => set({ q: e.target.value, p: "0" })}
              placeholder="Find a company"
              aria-label="Find a company"
              className="w-56 rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink"
            />
          </div>
          {q.data ? (
            shown.length ? (
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <caption className="sr-only">Companies by order book and valuation</caption>
                  <thead>
                    <tr className="border-b border-line text-left text-ink-2">
                      <th scope="col" className="py-2 pr-3 font-medium">
                        <button type="button" onClick={() => sortBy("name")} className="hover:text-ink">
                          Company
                        </button>
                      </th>
                      {COLS.map((c) => (
                        <th key={c.id} scope="col" className={`py-2 pr-3 font-medium ${c.id === "verdict" ? "" : "text-right"}`} title={c.title} aria-sort={st.sort === c.id ? (st.dir === "asc" ? "ascending" : "descending") : undefined}>
                          <button type="button" onClick={() => sortBy(c.id)} className={`whitespace-nowrap hover:text-ink ${st.sort === c.id ? "text-ink" : ""}`}>
                            {c.label}
                            {st.sort === c.id ? (st.dir === "asc" ? " ↑" : " ↓") : ""}
                          </button>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {shown.slice(offset, offset + LIMIT).map((r) => (
                      <tr key={r.company.id} className="border-b border-line/60 last:border-0 hover:bg-hover">
                        <td className="max-w-[18rem] py-2 pr-3">
                          <button type="button" onClick={() => set({ co: String(r.company.id) }, true)} className="block max-w-full truncate text-left font-medium text-ink underline-offset-2 hover:underline">
                            {r.company.name}
                          </button>
                          <span className="text-[11px] text-ink-2">
                            {codes({ nse_symbol: r.company.nse_symbol, bse_scrip: r.company.bse_scrip })}
                            {r.company.is_sme && (
                              <span className="ml-1.5">
                                <Pill>SME</Pill>
                              </span>
                            )}
                          </span>
                        </td>
                        <td className="py-2 pr-3">
                          <VerdictBadge v={r.v} />
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">{cr(r.mcap_cr)}</td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          {cr(r.revenue_cr)}
                          <span className="block text-[11px] leading-4 text-ink-2" title={r.fin_source ? FIN_SOURCE[r.fin_source] : undefined}>
                            {finSub(r)}
                          </span>
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          {cr(r.ob_total_cr)}
                          <span className="block text-[11px] leading-4 text-ink-2">
                            {r.ob_kind === "stated" ? `stated ${day(r.ob_existing_date)}` : r.ob_kind === "estimated" ? "estimated" : ""}
                          </span>
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">{cr(r.newInBranch)}</td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          <Ratio x={r.ob_x_revenue} />
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          <Ratio x={r.pe} pat={r.pat_cr} />
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          <Ratio x={r.fwd_pe} pat={r.pat_cr} />
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          <Ratio x={r.mcap_pbt} pat={r.pbt_cr} />
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          <Ratio x={r.ev_ebitda} />
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          <Ratio x={r.pb} />
                        </td>
                        <td className="tnum py-2 pr-3 text-right text-ink">
                          <Ratio x={r.fwd_pb} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="py-8 text-center text-xs text-ink-2">No companies for this choice</p>
            )
          ) : (
            !q.isError && <p className="py-8 text-center text-xs text-ink-2">Loading…</p>
          )}
          <Pager total={shown.length} offset={offset} limit={LIMIT} onChange={(o) => set({ p: String(o) })} />
          <p className="mt-3 text-[11px] leading-4 text-ink-2">
            Ratios use the latest market cap and the last twelve months' results (marked FY where only the last full year is read). “loss”: a loss leaves no
            ratio. An estimated order book counts the disclosed orders only, so it is the least the book holds. Not investment advice.
          </p>
        </section>
      </main>
      {open !== null && <CompanyPanel id={open} scope={scope} onClose={() => set({ co: "" })} />}
      {filters.order && <OrderDrawer orderKey={filters.order} qs="" onClose={closeDrawer} />}
    </>
  );
}
