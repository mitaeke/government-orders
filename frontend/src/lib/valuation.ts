// The order book's forward earnings and the verdict, as govorders/orderbook.py works them out (the same arithmetic),
// here so the company page's sliders and the Order book page's thresholds recompute them in the browser.
import type { Metrics } from "./api";

export interface Thresholds {
  /** the order book at least this many times TTM revenue */
  obX: number;
  /** the forward P/E at most this share of the trailing P/E */
  peRatio: number;
}
export const DEFAULT_THRESHOLDS: Thresholds = { obX: 1, peRatio: 0.5 };
/** a year's revenue from the book is at most the book */
export const MIN_YEARS = 1;
/** a stated book's run, which the disclosed orders do not tell */
export const DEFAULT_YEARS = 2;

const r2 = (x: number) => Math.round(x * 100) / 100;

/** a ÷ b to two decimals when both are positive (a loss or a missing figure: null) */
export function ratio(a: number | null | undefined, b: number | null | undefined): number | null {
  return a !== null && a !== undefined && b !== null && b !== undefined && a > 0 && b > 0 ? r2(a / b) : null;
}

/** The years the book runs by default: the orders' weighted remaining years (at least one) for an estimate, the
 *  default for a stated book. */
export function defaultYears(m: Metrics): number {
  return m.ob_kind === "estimated" && m.ob_years && m.ob_years > 0 ? Math.max(MIN_YEARS, m.ob_years) : DEFAULT_YEARS;
}

export interface Forward {
  years: number;
  margin: number | null;
  /** the order book's revenue a year, ₹ Cr */
  revenue: number | null;
  pat: number | null;
  pe: number | null;
  pb: number | null;
}

/** Order-book revenue a year = order book ÷ years; forward PAT = that × margin; forward P/E = market cap ÷ forward
 *  PAT; forward P/B = market cap ÷ (book value + forward PAT). */
export function forward(m: Metrics, opts: { margin?: number | null; years?: number | null } = {}): Forward {
  const years = Math.max(MIN_YEARS, opts.years ?? defaultYears(m));
  const margin = opts.margin !== undefined ? opts.margin : m.margin;
  const ob = m.ob_total_cr;
  const revenue = ob !== null && ob > 0 ? ob / years : null;
  const pat = revenue !== null && margin !== null && margin > 0 ? revenue * margin : null;
  return {
    years,
    margin,
    revenue,
    pat,
    pe: ratio(m.mcap_cr, pat),
    pb: m.book_value_cr !== null && pat !== null ? ratio(m.mcap_cr, m.book_value_cr + pat) : null,
  };
}

export type VerdictId = "yes" | "no" | "insufficient";

export interface VerdictOut {
  verdict: VerdictId;
  /** order book ≥ obX × TTM revenue (null: not known) */
  obOk: boolean | null;
  /** forward P/E ≤ peRatio × trailing P/E */
  peOk: boolean | null;
  missing: string[];
}

/** "Does the order book change the fate of the company?" yes when both hold, no when either fails, insufficient
 *  when an input is missing (a loss leaves no P/E). */
export function verdict(m: Metrics, fwdPe: number | null, t: Thresholds): VerdictOut {
  let missing: string[] = [];
  const add = (name: string, x: unknown) => {
    if (x === null || x === undefined) missing.push(name);
  };
  add("market cap", m.mcap_cr);
  add("TTM revenue", m.revenue_cr);
  add("order book", m.ob_total_cr);
  add("trailing P/E", m.pe);
  add("forward P/E", fwdPe);
  if (m.pat_cr !== null && m.pat_cr <= 0) missing = [...missing.filter((x) => x !== "trailing P/E" && x !== "forward P/E"), "profit (loss-making)"];
  const obOk = m.ob_x_revenue !== null ? m.ob_x_revenue >= t.obX : null;
  const peOk = m.pe !== null && fwdPe !== null ? fwdPe <= t.peRatio * m.pe : null;
  return { verdict: missing.length ? "insufficient" : obOk && peOk ? "yes" : "no", obOk, peOk, missing };
}

export const VERDICT_LABEL: Record<VerdictId, string> = {
  yes: "Yes: analyse further",
  no: "No: revisit later",
  insufficient: "Not enough data",
};

/** "18.7×", or "–" */
export function times(x: number | null | undefined, digits = 1): string {
  return x === null || x === undefined || !Number.isFinite(x) ? "–" : `${x.toFixed(digits)}×`;
}
