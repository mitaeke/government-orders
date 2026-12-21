// A company's order book and what it says about its earnings (the whiteboard of 19 Dec 2026): Analysis ① (existing and
// new orders by branch, against market cap and revenue) and ② (P/E, market cap ÷ PBT, EV ÷ EBITDA, P/B, trailing and
// forward), and the verdict "Does the order book change the fate of the company?" with adjustable thresholds.
import { useState, type ReactNode } from "react";
import type { Metrics } from "../lib/api";
import { crLong, day, plural } from "../lib/format";
import {
  DEFAULT_THRESHOLDS,
  defaultYears,
  forward,
  MIN_YEARS,
  times,
  verdict,
  VERDICT_LABEL,
  type Thresholds,
  type VerdictId,
} from "../lib/valuation";
import { Swatch } from "./ui";

export const FIN_SOURCE: Record<string, string> = {
  pdf: "read from the results PDF, each line checked against BSE's figures",
  bse: "BSE's four quarters summed (the results PDF did not read)",
  fy: "the last full year (no quarters read yet)",
};

export const BRANCH_COLOR = { government: "var(--series-1)", company: "var(--series-2)" };

/** Yes / No / Not enough data, with its icon (never colour alone). */
export function VerdictBadge({ v, large = false }: { v: VerdictId; large?: boolean }) {
  const color = v === "yes" ? "var(--status-good)" : v === "no" ? "var(--text-secondary)" : "var(--status-warning)";
  const icon = v === "yes" ? "M2 6.5 4.8 9 10 3" : v === "no" ? "M3 3l6 6M9 3 3 9" : "M6 2.5v4.2M6 8.8v.7";
  return (
    <span
      className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border font-medium text-ink ${large ? "px-3 py-1 text-sm" : "px-2 py-px text-[11px] leading-4"}`}
      style={{ borderColor: color }}
    >
      <svg aria-hidden width={large ? 13 : 10} height={large ? 13 : 10} viewBox="0 0 12 12">
        <path d={icon} fill="none" stroke={color} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
      {VERDICT_LABEL[v]}
    </span>
  );
}

function Fact({ label, value, sub, title }: { label: ReactNode; value: ReactNode; sub?: ReactNode; title?: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-line p-2.5" title={title}>
      <div className="text-[11px] leading-4 text-ink-2">{label}</div>
      <div className="tnum mt-0.5 text-base font-semibold text-ink">{value}</div>
      {sub && <div className="mt-0.5 text-[11px] leading-4 text-ink-2">{sub}</div>}
    </div>
  );
}

function Slider({ label, value, min, max, step, onChange, format }: { label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void; format: (v: number) => string }) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-[11px] text-ink-2">
      <span className="flex justify-between gap-2">
        <span>{label}</span>
        <span className="tnum font-medium text-ink">{format(value)}</span>
      </span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} className="w-full accent-[color:var(--series-1)]" />
    </label>
  );
}

const multiple = (x: number | null, pat: number | null) => (x !== null ? times(x) : pat !== null && pat <= 0 ? "loss-making" : "–");

/** The verdict with its two tests, each shown with its inputs; the thresholds can be changed. */
function VerdictCard({ m, fwdPe, t, setT }: { m: Metrics; fwdPe: number | null; t: Thresholds; setT: (t: Thresholds) => void }) {
  const v = verdict(m, fwdPe, t);
  const mark = (ok: boolean | null) => (ok === null ? "–" : ok ? "✓" : "✗");
  return (
    <section aria-label="Does the order book change the fate of the company?" className="rounded-xl border border-line p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink">Does the order book change the fate of the company?</h3>
        <VerdictBadge v={v.verdict} large />
      </div>
      <ul className="mt-2 space-y-1 text-xs text-ink">
        <li>
          <span className="tnum mr-1.5 inline-block w-3 text-center">{mark(v.obOk)}</span>
          Order book {times(m.ob_x_revenue)} TTM revenue (needs at least {times(t.obX)})
        </li>
        <li>
          <span className="tnum mr-1.5 inline-block w-3 text-center">{mark(v.peOk)}</span>
          Forward P/E {times(fwdPe)} against trailing {multiple(m.pe, m.pat_cr)} (needs at most {Math.round(t.peRatio * 100)}% of it
          {m.pe !== null ? `: ${times(t.peRatio * m.pe)}` : ""})
        </li>
      </ul>
      {v.missing.length > 0 && <p className="mt-1.5 text-[11px] text-ink-2">Missing: {v.missing.join(", ")}. Never a guess.</p>}
      <p className="mt-1.5 text-[11px] leading-4 text-ink-2">
        {v.verdict === "yes"
          ? "Yes: the book is large against what the company earns now, and the price has not caught up with it. Do the fundamental and technical work."
          : v.verdict === "no"
            ? "No: at these thresholds the order book does not change the company's fate. Revisit after its next orders or results."
            : "Not enough data to answer: see what is missing above."}
      </p>
      <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Slider label="Order book at least … × TTM revenue" value={t.obX} min={0.25} max={6} step={0.25} onChange={(x) => setT({ ...t, obX: x })} format={(x) => `${x.toFixed(2)}×`} />
        <Slider label="Forward P/E at most … of trailing" value={t.peRatio} min={0.1} max={1} step={0.05} onChange={(x) => setT({ ...t, peRatio: x })} format={(x) => `${Math.round(x * 100)}%`} />
      </div>
      {(t.obX !== DEFAULT_THRESHOLDS.obX || t.peRatio !== DEFAULT_THRESHOLDS.peRatio) && (
        <button type="button" onClick={() => setT(DEFAULT_THRESHOLDS)} className="mt-2 text-[11px] text-ink-2 underline underline-offset-2 hover:text-ink">
          Back to the default thresholds (1× revenue, 50% of P/E)
        </button>
      )}
    </section>
  );
}

/** Analysis ①: existing and new orders, by branch, against revenue and market cap. */
function BookCard({ m }: { m: Metrics }) {
  const stated = m.ob_kind === "stated";
  const existingSub = stated
    ? `stated for ${day(m.ob_existing_date)} (${m.stated_source === "results" ? "results filing" : "a filing"})`
    : `estimated: what is left of the orders before ${day(m.ob_existing_date)}${m.ob_assumed_pct ? `; ${Math.round(m.ob_assumed_pct)}% on assumed 24-month periods` : ""}`;
  const branchRow = (b: "government" | "company", label: string, existing: number | null, nw: number | null) => (
    <tr className="border-b border-line/60 last:border-0">
      <th scope="row" className="py-1 pr-2 text-left font-normal text-ink">
        <span className="mr-1.5 inline-block align-middle">
          <Swatch color={BRANCH_COLOR[b]} />
        </span>
        {label}
      </th>
      <td className="tnum py-1 pr-2 text-right text-ink">{stated ? <span className="text-ink-2">not split</span> : crLong(existing)}</td>
      <td className="tnum py-1 text-right text-ink">{crLong(nw)}</td>
    </tr>
  );
  return (
    <section aria-label="Order book" className="rounded-xl border border-line p-3">
      <h3 className="text-sm font-semibold text-ink">Order book: existing and new</h3>
      <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <Fact label={stated ? "Existing (stated)" : "Existing (estimated)"} value={crLong(m.ob_existing_cr)} sub={existingSub} />
        <Fact label="New" value={crLong(m.ob_new_cr)} sub={`${plural(m.ob_new_count ?? 0, "order")} ${stated ? "after" : "since"} ${day(m.ob_new_since)}`} />
        <Fact label="Order book" value={crLong(m.ob_total_cr)} sub={`${times(m.ob_x_revenue)} TTM revenue · ${times(m.ob_x_mcap)} market cap`} />
      </div>
      <table className="mt-2 w-full text-xs">
        <caption className="sr-only">Order book by branch</caption>
        <thead>
          <tr className="border-b border-line text-ink-2">
            <th scope="col" className="py-1 pr-2 text-left font-medium">
              Branch
            </th>
            <th scope="col" className="py-1 pr-2 text-right font-medium">
              Existing
            </th>
            <th scope="col" className="py-1 text-right font-medium">
              New
            </th>
          </tr>
        </thead>
        <tbody>
          {branchRow("government", `Government + schemes (${plural(m.n_gov_orders ?? 0, "order")})`, m.ob_gov_existing_cr, m.ob_gov_new_cr)}
          {branchRow("company", `Company (${plural(m.n_co_orders ?? 0, "order")})`, m.ob_co_existing_cr, m.ob_co_new_cr)}
        </tbody>
      </table>
      {m.stated_cr !== null && (
        <p className="mt-2 text-[11px] leading-4 text-ink-2">
          Stated {crLong(m.stated_cr)} for {day(m.stated_as_on)}
          {!stated ? " (not used: older than six months, or out of line with revenue)" : ""}: “…{m.stated_text}…”
        </p>
      )}
      {!stated && (
        <p className="mt-2 text-[11px] leading-4 text-ink-2">
          The company has not stated its order book in the filings read: this estimate counts its disclosed orders only (banded and undisclosed values are
          left out), so it is the least the book holds.
        </p>
      )}
    </section>
  );
}

/** Analysis ②: the trailing multiples, then the forward ones from the order book with margin and years sliders. */
function MultiplesCard({ m, margin, setMargin, years, setYears }: { m: Metrics; margin: number | null; setMargin: (x: number) => void; years: number; setYears: (x: number) => void }) {
  const f = forward(m, { margin, years });
  const ttm = m.fin_source === "fy" ? `FY to ${day(m.fin_end)}` : `12 months to ${day(m.fin_end)}`;
  const netDebt = m.borrowings_cr !== null && m.cash_cr !== null ? m.borrowings_cr - m.cash_cr : null;
  return (
    <section aria-label="Valuation" className="rounded-xl border border-line p-3">
      <h3 className="text-sm font-semibold text-ink">Trailing: what the price pays for today's earnings</h3>
      <p className="mt-0.5 text-[11px] leading-4 text-ink-2">
        {m.fin_source ? `${ttm}, ${m.fin_basis ?? ""} figures, ${FIN_SOURCE[m.fin_source]}` : "No results read yet"}
        {m.mcap_day ? ` · market cap of ${day(m.mcap_day)}` : ""}
      </p>
      <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Fact label="Market cap" value={crLong(m.mcap_cr)} />
        <Fact label="Revenue (TTM)" value={crLong(m.revenue_cr)} sub={m.py_revenue_cr !== null ? `last full year ${crLong(m.py_revenue_cr)}` : undefined} />
        <Fact label={m.pat_owners === false ? "PAT (group, minority included)" : "PAT (owners)"} value={crLong(m.pat_cr)} sub={m.margin !== null ? `margin ${(m.margin * 100).toFixed(1)}%` : undefined} />
        <Fact label="EBITDA (TTM)" value={crLong(m.ebitda_cr)} sub="PBT before exceptional items + finance costs + depreciation" />
        <Fact label="P/E" title="Market cap ÷ TTM PAT: also price ÷ EPS" value={multiple(m.pe, m.pat_cr)} sub="price ÷ EPS = market cap ÷ PAT" />
        <Fact label="Market cap ÷ PBT" value={multiple(m.mcap_pbt, m.pbt_cr)} />
        <Fact label="EV ÷ EBITDA" value={times(m.ev_ebitda)} sub={m.ev_cr !== null ? `EV ${crLong(m.ev_cr)}` : "needs the balance sheet"} />
        <Fact
          label="P/B"
          value={times(m.pb)}
          sub={m.book_value_cr !== null ? `book ${crLong(m.book_value_cr)}${netDebt !== null ? ` · net debt ${crLong(netDebt)}` : ""}${m.bs_date ? ` (${day(m.bs_date)})` : ""}` : "balance sheet not read yet"}
        />
      </div>
      <h3 className="mt-4 text-sm font-semibold text-ink">Forward: what the order book could earn</h3>
      <p className="mt-0.5 text-[11px] leading-4 text-ink-2">
        Order-book revenue a year = order book ÷ the years it runs; PAT at the margin below. Move the sliders to test other margins and execution speeds.
      </p>
      <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Slider label="PAT margin" value={(margin ?? 0) * 100} min={0} max={40} step={0.5} onChange={(x) => setMargin(x / 100)} format={(x) => `${x.toFixed(1)}%`} />
        <Slider label="Years the order book runs" value={years} min={MIN_YEARS} max={6} step={0.25} onChange={setYears} format={(x) => `${x.toFixed(2)} yr`} />
      </div>
      <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Fact label="Revenue a year" value={crLong(f.revenue)} sub={m.revenue_cr && f.revenue ? `${times(f.revenue / m.revenue_cr)} TTM revenue` : undefined} />
        <Fact label="PAT a year" value={crLong(f.pat)} sub={m.pat_cr && f.pat && m.pat_cr > 0 ? `${times(f.pat / m.pat_cr)} TTM PAT` : undefined} />
        <Fact label="Forward P/E" value={times(f.pe)} sub={m.pe !== null ? `trailing ${times(m.pe)}` : undefined} />
        <Fact label="Forward P/B" value={times(f.pb)} sub="market cap ÷ (book + a year's PAT)" />
      </div>
    </section>
  );
}

/** The company page's order book and valuation; the verdict follows the forward sliders. */
export function OrderBookSection({ m }: { m: Metrics }) {
  const [t, setT] = useState<Thresholds>(DEFAULT_THRESHOLDS);
  const [margin, setMargin] = useState<number | null>(m.margin);
  const [years, setYears] = useState<number>(defaultYears(m));
  const f = forward(m, { margin, years });
  return (
    <div className="space-y-3">
      <VerdictCard m={m} fwdPe={f.pe} t={t} setT={setT} />
      <BookCard m={m} />
      <MultiplesCard m={m} margin={margin} setMargin={setMargin} years={years} setYears={setYears} />
    </div>
  );
}
