// The dashboard's API, answered in the browser from the exported data (govorders.export.appdata), for the
// published copy that has no server. Every endpoint follows its Python original line by line (govorders/api:
// app.py, filters.py, insights.py, review.py, review/queue.py), and tests/test_static_parity.py compares the
// two answer by answer on the same database. Plain data in, plain data out: no DOM, so Node can run it too.

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Rec = Record<string, any>;

/** Records written as columns (govorders.export.appdata.columnar): the field names once, then one row each. */
export interface Columnar {
  columns: string[];
  rows: unknown[][];
}

export function fromColumnar(part: Rec[] | Columnar): Rec[] {
  if (Array.isArray(part)) return part;
  const cols = part.columns;
  return part.rows.map((row) => {
    const r: Rec = {};
    for (let i = 0; i < cols.length; i++) r[cols[i]] = row[i];
    return r;
  });
}

export interface HistoryYear {
  year: string;
  /** the year's older orders that are verified or read from text, and those held for review */
  events: string;
  n: number;
  held: string;
  held_n: number;
  details: string;
}

/** The files a website bundle's page loads when it needs them (govorders.export.appdata.split_bundle). */
export interface Parts {
  details: string | null;
  prices: string | null;
  history: { orders: number; from: string; years: HistoryYear[] } | null;
}

export interface Bundle {
  version: number;
  events: Rec[] | Columnar;
  details: Rec[];
  companies: { id: number; facts: Rec; list: Rec; prices?: Rec }[];
  /** every company's order book and valuation (govorders.orderbook), "yes" first */
  orderbook?: { as_of: string | null; branch: null; thresholds: Rec; rows: Rec[] | Columnar };
  awarders: Rec[];
  meta: Rec;
  health: Rec;
  review: {
    stats: Rec; duplicates: Rec[]; filings: Rec[]; audit: { total: number; items: Rec[] }; known_families?: string[];
    labels?: Record<string, string>; prefix_labels?: Record<string, string>;
  };
  settings: { govt_threshold_pct: number };
  status: Rec | null;
  /** null or absent: the bundle holds every order and everything about them */
  parts?: Parts | null;
}

/** One year's file of older orders (data/history-<year>.json or history-<year>-held.json). */
export interface HistoryPart {
  events: Rec[] | Columnar;
  companies: Bundle["companies"];
}

export class HttpError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : JSON.stringify(detail));
    this.status = status;
    this.detail = detail;
  }
}

// -- constants (govorders.api.filters / app / insights) -------------------------------------------------------
const CRORE = 10 ** 7;
const SECTIONS = ["government", "private", "international", "mixed"] as const;
const SECTION_SET = new Set<string>(SECTIONS);
const GOVT = new Set(["GOVERNMENT", "GOVT_LINKED"]);
const POINT_BASES = new Set(["exact", "approx", "computed"]);
const BANDED_BASES = new Set(["band", "range", "over", "upto"]);
const SIZE_BANDS: [string, string, number, number | null][] = [
  ["lt10", "< ₹10 Cr", 0, 10],
  ["10-50", "₹10–50 Cr", 10, 50],
  ["50-100", "₹50–100 Cr", 50, 100],
  ["100-500", "₹100–500 Cr", 100, 500],
  ["500-1k", "₹500–1,000 Cr", 500, 1000],
  ["1k-5k", "₹1,000–5,000 Cr", 1000, 5000],
  ["gt5k", "> ₹5,000 Cr", 5000, null],
];
const BAND_BY_ID = new Map(SIZE_BANDS.map((b) => [b[0], b]));
const LOG_HIST_EDGES_CR = [0.1, 0.1778, 0.3162, 0.5623, 1.0, 1.7783, 3.1623, 5.6234, 10.0, 17.7828, 31.6228, 56.2341, 100.0,
  177.8279, 316.2278, 562.3413, 1000.0, 1778.2794, 3162.2777, 5623.4133, 10000.0, 17782.7941, 31622.7766];
const MATERIALITY_BUCKETS: [string, string, number, number | null][] = [
  ["lt1", "< 1%", 0.0, 1.0],
  ["1-5", "1–5%", 1.0, 5.0],
  ["5-20", "5–20%", 5.0, 20.0],
  ["ge20", "≥ 20%", 20.0, null],
];
const REACTION_METHOD = "Market-adjusted abnormal return: stock return minus Nifty 500 (Nifty SME Emerge for SME "
  + "stocks). T0 is the session after the news (same day if disseminated before 15:30 IST). "
  + "Materiality uses the market cap at the last close before T0.";

// -- Python's arithmetic where it shows ---------------------------------------------------------------------
/** round(x, n) as Python prints it (correctly rounded; exact ties do not occur in this data). */
export function pyRound(x: number, n: number): number {
  return Number(x.toFixed(n));
}
const cr = (v: number | null | undefined): number | null => (v === null || v === undefined ? null : pyRound(v / CRORE, 4));
/** SQLite's avg(): a compensated (Kahan-Babuska-Neumaier) sum, then one division. */
function mean(xs: number[]): number {
  let s = 0;
  let c = 0;
  for (const x of xs) {
    const t = s + x;
    c += Math.abs(s) >= Math.abs(x) ? s - t + x : x - t + s;
    s = t;
  }
  return (s + c) / xs.length;
}
/** statistics.mean exactly: the sum of the doubles as an exact rational, divided by n, rounded once to the
 *  nearest double (ties to even), as Python's float(Fraction) does. */
export function exactMean(xs: number[]): number {
  if (!xs.length) return NaN;
  const parts = xs.map(decompose);
  const emin = parts.reduce((m, p) => Math.min(m, p.e), Infinity);
  let sum = 0n;
  for (const p of parts) sum += p.m << BigInt(p.e - emin);
  return toDouble(sum, BigInt(xs.length), emin);
}
function decompose(x: number): { m: bigint; e: number } {
  // x = m * 2^e with m an integer
  const dv = new DataView(new ArrayBuffer(8));
  dv.setFloat64(0, x);
  const hi = dv.getUint32(0);
  const lo = dv.getUint32(4);
  const sign = hi >>> 31 ? -1n : 1n;
  const exp = (hi >>> 20) & 0x7ff;
  let mant = (BigInt(hi & 0xfffff) << 32n) | BigInt(lo);
  if (exp === 0) return { m: sign * mant, e: -1074 }; // zero and subnormals
  mant |= 1n << 52n;
  return { m: sign * mant, e: exp - 1075 };
}
function bitLength(n: bigint): number {
  return n === 0n ? 0 : n.toString(2).length;
}
function toDouble(num: bigint, den: bigint, exp: number): number {
  if (num === 0n) return 0;
  const neg = num < 0n;
  let a = neg ? -num : num;
  // scale so that a / den lies in [2^52, 2^53)
  let shift = 53 - (bitLength(a) - bitLength(den));
  if (shift > 0) a <<= BigInt(shift);
  else den <<= BigInt(-shift);
  exp -= shift;
  if (a / den >= 1n << 53n) { den <<= 1n; exp += 1; }
  else if (a / den < 1n << 52n) { a <<= 1n; exp -= 1; }
  let q = a / den;
  const r2 = (a % den) * 2n;
  if (r2 > den || (r2 === den && q & 1n)) q += 1n;
  if (q === 1n << 53n) { q >>= 1n; exp += 1; }
  const v = Number(q) * 2 ** exp;
  return neg ? -v : v;
}

/** statistics.median */
function median(xs: number[]): number {
  const v = [...xs].sort((a, b) => a - b);
  const n = v.length;
  return n % 2 ? v[(n - 1) / 2] : (v[n / 2 - 1] + v[n / 2]) / 2;
}
/** Python's f"{x:g}" for the numbers this app formats (shares in %). */
function fmtG(x: number): string {
  if (x === 0) return "0";
  const exp = Math.floor(Math.log10(Math.abs(x)));
  if (exp < -4 || exp >= 6) {
    const [m, e] = x.toExponential(5).split("e");
    const mant = m.replace(/\.?0+$/, "");
    const ee = Number(e);
    return `${mant}e${ee < 0 ? "-" : "+"}${String(Math.abs(ee)).padStart(2, "0")}`;
  }
  return String(Number(x.toPrecision(6)));
}
/** SQLite's lower(): ASCII letters only. */
const lowerAscii = (s: string) => s.replace(/[A-Z]/g, (c) => c.toLowerCase());
/** SQL LIKE '%q%' on lower(column), q lowered as Python lowers it; % and _ in q stay wildcards as in SQL. */
function likeMatcher(q: string): (s: string | null | undefined) => boolean {
  const pat = q.toLowerCase();
  let re = "";
  for (const ch of pat) re += ch === "%" ? "[\\s\\S]*" : ch === "_" ? "[\\s\\S]" : ch.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
  const rx = new RegExp(re);
  return (s) => s !== null && s !== undefined && rx.test(lowerAscii(String(s)));
}
/** SQLite ORDER BY: NULLs first ascending; text by code unit, numbers by value. */
function cmp(a: any, b: any): number {
  const an = a === null || a === undefined;
  const bn = b === null || b === undefined;
  if (an || bn) return an && bn ? 0 : an ? -1 : 1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  const x = String(a);
  const y = String(b);
  return x < y ? -1 : x > y ? 1 : 0;
}
const isTrue = (v: unknown) => v === true;
const isFalse = (v: unknown) => v === false;

// -- filters (govorders.api.filters.OrderFilters, built as filters_dep builds it) --------------------------------
export interface Filters {
  section: string | null;
  subclass: string[];
  ownership: string[];
  date_from: string | null;
  date_to: string | null;
  fy: string | null;
  value_min_cr: number | null;
  value_max_cr: number | null;
  bands: string[];
  band_mode: string;
  include_undisclosed: boolean;
  stages: string[];
  inflow_only: boolean;
  exchange: string | null;
  company_id: number | null;
  awarder_id: number | null;
  state: string | null;
  country: string | null;
  sectors: string[];
  schemes: string[];
  /** government (government buyers and government schemes) | company */
  branch: string | null;
  materiality_min: number | null;
  materiality_max: number | null;
  q: string | null;
  threshold: number;
  include_fi: boolean;
  end_client: boolean;
  review: string;
  include_related: boolean;
}

const split = (s: string | null) => (s ?? "").split(",").map((x) => x.trim()).filter(Boolean);
function bool(p: URLSearchParams, k: string, def: boolean): boolean {
  const v = p.get(k);
  if (v === null) return def;
  const t = v.trim().toLowerCase();
  if (["1", "true", "on", "yes", "t", "y"].includes(t)) return true;
  if (["0", "false", "off", "no", "f", "n"].includes(t)) return false;
  throw new HttpError(422, [{ loc: ["query", k], msg: "Input should be a valid boolean" }]);
}
function num(p: URLSearchParams, k: string, opts: { ge?: number; le?: number; int?: boolean } = {}): number | null {
  const v = p.get(k);
  if (v === null || v === "") return v === "" ? fail(k) : null;
  const n = Number(v);
  if (!Number.isFinite(n) || (opts.int && !Number.isInteger(n))) return fail(k);
  if ((opts.ge !== undefined && n < opts.ge) || (opts.le !== undefined && n > opts.le)) return fail(k);
  return n;
}
function fail(k: string): never {
  throw new HttpError(422, [{ loc: ["query", k], msg: "Invalid value" }]);
}
function pattern(p: URLSearchParams, k: string, allowed: string[], def: string | null): string | null {
  const v = p.get(k);
  if (v === null) return def;
  if (!allowed.includes(v)) fail(k);
  return v;
}
const isoDay = (p: URLSearchParams, k: string) => {
  const v = p.get(k);
  if (v === null || v === "") return v === "" ? fail(k) : null;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(v) || Number.isNaN(Date.parse(`${v}T00:00:00Z`))) fail(k);
  return v;
};
const str = (p: URLSearchParams, k: string) => p.get(k);

export function parseFilters(p: URLSearchParams, defaultThreshold: number): Filters {
  const section = str(p, "section");
  if (section !== null && !SECTION_SET.has(section)) throw new HttpError(422, `section must be one of ('government', 'private', 'international', 'mixed')`);
  const q = str(p, "q");
  if (q !== null && q.length > 100) fail("q");
  const threshold = num(p, "threshold", { ge: 0, le: 100 });
  return {
    section,
    subclass: split(str(p, "subclass")),
    ownership: split(str(p, "ownership")),
    date_from: isoDay(p, "date_from"),
    date_to: isoDay(p, "date_to"),
    fy: str(p, "fy"),
    value_min_cr: num(p, "value_min_cr", { ge: 0 }),
    value_max_cr: num(p, "value_max_cr", { ge: 0 }),
    bands: split(str(p, "bands")),
    band_mode: pattern(p, "band_mode", ["overlap", "midpoint"], "overlap") as string,
    include_undisclosed: bool(p, "include_undisclosed", true),
    stages: split(str(p, "stages")),
    inflow_only: bool(p, "inflow_only", false),
    exchange: pattern(p, "exchange", ["bse", "nse", "both", "bse_only", "nse_only"], null),
    company_id: num(p, "company_id", { int: true }),
    awarder_id: num(p, "awarder_id", { int: true }),
    state: str(p, "state"),
    country: str(p, "country"),
    sectors: split(str(p, "sector")),
    schemes: split(str(p, "scheme")),
    branch: pattern(p, "branch", ["government", "company"], null),
    materiality_min: num(p, "materiality_min", { ge: 0 }),
    materiality_max: num(p, "materiality_max", { ge: 0 }),
    q,
    threshold: threshold ?? defaultThreshold,
    include_fi: bool(p, "include_fi", false),
    end_client: bool(p, "end_client", false),
    review: pattern(p, "review", ["accepted", "text", "review", "all"], "accepted") as string,
    include_related: bool(p, "include_related", false),
  };
}

export function sectionOf(e: Rec, f: Pick<Filters, "threshold" | "include_fi" | "end_client">): string {
  const pct = f.include_fi ? e.govt_pct_fi : e.govt_pct;
  if (e.domicile === "INTERNATIONAL") return "international";
  if (e.domicile === null || e.domicile !== "DOMESTIC" || e.ownership === null || e.ownership === "UNKNOWN") return "mixed";
  if (f.end_client && GOVT.has(e.end_client_ownership)) return "government";
  if (pct !== null && pct !== undefined) return pct >= f.threshold || pct >= 51 ? "government" : "private";
  if (GOVT.has(e.ownership)) return "government";
  return "private";
}

/** OrderFilters.government_branch: a government buyer (at this threshold) or a government scheme. */
export function governmentBranch(e: Rec, f: Pick<Filters, "threshold" | "include_fi" | "end_client">): boolean {
  return sectionOf(e, f) === "government" || ((e.schemes as string[] | undefined)?.length ?? 0) > 0;
}

function valueRanges(f: Filters): [number, number | null][] {
  const out: [number, number | null][] = [];
  for (const b of f.bands) {
    const band = BAND_BY_ID.get(b);
    if (band) out.push([band[2], band[3]]);
  }
  if (f.value_min_cr !== null || f.value_max_cr !== null) out.push([f.value_min_cr || 0, f.value_max_cr]);
  return out;
}

/** OrderFilters.conditions as one predicate. */
export function matcher(f: Filters, withSection = true): (e: Rec) => boolean {
  const ranges = valueRanges(f).map(([lo, hi]) => [Math.trunc(lo * CRORE), hi === null ? null : Math.trunc(hi * CRORE)] as const);
  const like = f.q ? likeMatcher(f.q) : null;
  const subclass = new Set(f.subclass);
  const ownership = new Set(f.ownership);
  const stages = new Set(f.stages);
  const named = new Set(f.sectors.filter((x) => x !== "none"));
  const noneSector = f.sectors.includes("none");
  const schemes = new Set(f.schemes);
  const ex = (f.exchange ?? "").toLowerCase();
  return (e) => {
    if (withSection && f.section && sectionOf(e, f) !== f.section) return false;
    if (f.branch && (f.branch === "government") !== governmentBranch(e, f)) return false;
    if (f.subclass.length && !subclass.has(e.subclass)) return false;
    if (f.ownership.length && !ownership.has(e.ownership)) return false;
    if (f.date_from && !(e.ist_date >= f.date_from)) return false;
    if (f.date_to && !(e.ist_date <= f.date_to)) return false;
    if (f.fy && e.fy !== f.fy) return false;
    if (ranges.length) {
      let ok = false;
      for (const [lo, hi] of ranges) {
        let c: boolean;
        if (f.band_mode === "midpoint") {
          c = e.value_inr_sort !== null && e.value_inr_sort >= lo && (hi === null || e.value_inr_sort < hi);
        } else {
          c = e.value_inr_min !== null && (e.value_inr_max === null || e.value_inr_max >= lo) && (hi === null || e.value_inr_min < hi);
        }
        if (c) { ok = true; break; }
      }
      if (!ok && f.include_undisclosed && e.value_inr_min === null) ok = true;
      if (!ok) return false;
    } else if (!f.include_undisclosed && e.value_inr_min === null) return false;
    if (f.stages.length && !stages.has(e.stage)) return false;
    if (f.inflow_only && !isTrue(e.counts_as_inflow)) return false;
    if (ex === "bse" && !isTrue(e.on_bse)) return false;
    if (ex === "nse" && !isTrue(e.on_nse)) return false;
    if (ex === "both" && !(isTrue(e.on_bse) && isTrue(e.on_nse))) return false;
    if (ex === "bse_only" && !(isTrue(e.on_bse) && isFalse(e.on_nse))) return false;
    if (ex === "nse_only" && !(isTrue(e.on_nse) && isFalse(e.on_bse))) return false;
    if (f.company_id !== null && e.company_id !== f.company_id) return false;
    if (f.awarder_id !== null && e.awarder_id !== f.awarder_id) return false;
    if (f.state && e.state !== f.state) return false;
    if (f.country && e.country !== f.country) return false;
    if (f.sectors.length && !((e.sector !== null && named.has(e.sector)) || (noneSector && e.sector === null))) return false;
    if (f.schemes.length && !(e.schemes as string[]).some((x) => schemes.has(x))) return false;
    if (f.materiality_min !== null && !(e.materiality_pct !== null && e.materiality_pct >= f.materiality_min)) return false;
    if (f.materiality_max !== null && !(e.materiality_pct !== null && e.materiality_pct < f.materiality_max)) return false;
    if (like && !(like(e.company_name) || like(e.awarder_name) || like(e.headline) || like(e.awarder_descriptor))) return false;
    if (f.review === "accepted" && !isFalse(e.needs_review)) return false;
    if (f.review === "text" && !(isFalse(e.needs_review) || isTrue(e.text_only))) return false;
    if (f.review === "review" && !isTrue(e.needs_review)) return false;
    if (!f.include_related && !(e.related_party === null || e.related_party === false)) return false;
    return true;
  };
}

// -- one order (app.order_out, app.badges) --------------------------------------------------------------------
function badges(e: Rec, section: string, f: Filters): string[] {
  const out: string[] = [];
  if (e.value_basis === "approx") out.push("approx");
  if (BANDED_BASES.has(e.value_basis)) out.push(e.value_basis);
  if (e.value_basis === null || e.value_basis === "undisclosed" || e.value_inr_min === null) out.push("undisclosed");
  if (e.gst === "incl") out.push("incl_gst");
  if (e.currency && e.currency !== "INR") out.push(`fx:${e.currency}`);
  const pct = f.include_fi ? e.govt_pct_fi : e.govt_pct;
  if (section === "government" && e.ownership === "GOVT_LINKED" && pct !== null && pct !== undefined) out.push(`govt_linked:${fmtG(pct)}`);
  const src = e.class_source || "";
  if (e.class_confidence === "low" || src.startsWith("rule:company_suffix") || src.startsWith("descriptor")) out.push("class_inferred");
  if (e.awarder_undisclosed) out.push("awarder_undisclosed");
  if (!e.counts_as_inflow) out.push("not_inflow");
  if (e.thread_role === "follow_up" || e.thread_role === "cancelled") out.push(e.thread_role);
  return out;
}

export function orderOut(e: Rec, section: string, f: Filters): Rec {
  return {
    key: e.key, company_id: e.company_id, company_name: e.company_name, ist_date: e.ist_date,
    first_disseminated_at: e.first_disseminated_at, fy: e.fy, fy_q: e.fy_q, headline: e.headline,
    section, domicile: e.domicile, ownership: e.ownership, subclass: e.subclass,
    govt_pct: e.govt_pct, govt_pct_fi: e.govt_pct_fi, class_source: e.class_source,
    class_confidence: e.class_confidence, state: e.state, country: e.country,
    awarder_id: e.awarder_id, awarder_name: e.awarder_name, awarder_unit: e.awarder_unit,
    awarder_undisclosed: e.awarder_undisclosed, awarder_descriptor: e.awarder_descriptor,
    end_client: e.end_client, end_client_ownership: e.end_client_ownership,
    value: {
      basis: e.value_basis, currency: e.currency, amount: e.amount, amount_high: e.amount_high,
      amount_inr_stated: e.amount_inr_stated, gst: e.gst, band: e.band,
      undisclosed_reason: e.undisclosed_reason, inr_min: e.value_inr_min, inr_max: e.value_inr_max,
      inr_sort: e.value_inr_sort, cr_min: cr(e.value_inr_min), cr_max: cr(e.value_inr_max),
      cr: cr(e.value_inr_sort), fx_rate: e.fx_rate, level: e.value_level,
    },
    stage: e.stage, counts_as_inflow: e.counts_as_inflow, nature: e.nature,
    period_months: e.period_months, on_bse: e.on_bse, on_nse: e.on_nse, has_xbrl: e.has_xbrl,
    first_exchange: e.first_exchange, exchange_lag_s: e.exchange_lag_s, n_members: e.n_members,
    dedup_rule: e.dedup_rule, materiality_pct: e.materiality_pct, sector: e.sector,
    revenue_pct: e.revenue_pct ?? null,
    record: { x_median: e.x_median ?? null, prior_orders: e.prior_orders ?? null, prior_bigger: e.prior_bigger ?? null,
              nth_from_buyer: e.nth_from_buyer ?? null },
    caution: e.caution || [],
    revenue: e.revenue_inr ? { cr: cr(e.revenue_inr), fy_end: e.revenue_fy_end ?? null, basis: e.revenue_basis ?? null } : null,
    book: e.ob_branch ? { branch: e.ob_branch, remaining_pct: e.ob_remaining_pct ?? null, period_basis: e.ob_period_basis ?? null } : null,
    ttm_revenue_pct: e.ttm_revenue_pct ?? null,
    ttm_revenue: e.ttm_revenue_inr ? { cr: cr(e.ttm_revenue_inr), end: e.ttm_end ?? null, basis: e.ttm_basis ?? null } : null,
    needs_review: e.needs_review,
    review_reasons: e.review_reasons || [],
    text_only: isTrue(e.text_only),
    thread: e.thread_key ? { key: e.thread_key, role: e.thread_role ?? null, first_disclosure: e.first_disclosure ?? null } : null,
    badges: badges(e, section, f),
  };
}

function marketOut(m: Rec | null | undefined, withPath = true): Rec | null {
  if (!m) return null;
  const out: Rec = {
    exchange: m.exchange, ref_day: m.ref_day, mcap_cr: cr(m.mcap_inr), mcap_source: m.mcap_source,
    mcap_as_of: m.mcap_day ?? null, t0: m.t0, ret_t0: m.ret_t0, ar_t0: m.ar_t0, ar_t1: m.ar_t1, car_0_5: m.car_0_5,
    vol_ratio: m.vol_ratio, benchmark: m.benchmark, complete: m.complete, flags: m.flags || [],
    news_timing: m.news_timing ?? null, gap_t0: m.gap_t0 ?? null, gap_ar_t0: m.gap_ar_t0 ?? null,
    circuit_t0: m.circuit_t0 ?? null, turnover_cr: m.turnover_cr ?? null, runup_10: m.runup_10 ?? null,
  };
  if (withPath) out.path = m.path || [];
  return out;
}

// -- aggregation (app.stats_summary's agg and rowdict) ------------------------------------------------------------
const isPoint = (e: Rec) => POINT_BASES.has(e.value_basis) && e.value_inr_sort !== null;
const isBanded = (e: Rec) => BANDED_BASES.has(e.value_basis) && e.value_inr_min !== null;
const pointSum = (rows: Rec[]) => rows.reduce((a, e) => a + (isPoint(e) ? e.value_inr_sort : 0), 0);

function agg(rows: Rec[]): Rec {
  const none = rows.length === 0;
  let inflow = 0, disclosed = 0, inflowDisclosed = 0, disclosedN = 0, bMin = 0, bMax = 0, bMaxAny = false, bOpen = 0, bN = 0, undisclosed = 0;
  for (const e of rows) {
    const point = isPoint(e);
    const banded = isBanded(e);
    if (isTrue(e.counts_as_inflow)) inflow += 1;
    if (point) { disclosed += e.value_inr_sort; disclosedN += 1; }
    if (point && isTrue(e.counts_as_inflow)) inflowDisclosed += e.value_inr_sort;
    if (banded) {
      bMin += e.value_inr_min;
      bN += 1;
      if (e.value_inr_max === null) bOpen += 1;
      else { bMax += e.value_inr_max; bMaxAny = true; }
    } else bMaxAny = true; // SUM(CASE … ELSE 0): a non-banded row adds 0, not NULL
    if (e.value_inr_min === null) undisclosed += 1;
  }
  const d: Rec = {
    events: rows.length,
    inflow_events: none ? null : inflow,
    disclosed_inr: disclosed,
    inflow_disclosed_inr: inflowDisclosed,
    disclosed_count: none ? null : disclosedN,
    banded_min_inr: bMin,
    banded_max_inr: none || !bMaxAny ? 0 : bMax,
    banded_open: none ? null : bOpen,
    banded_count: none ? null : bN,
    undisclosed_count: none ? null : undisclosed,
  };
  for (const k of ["disclosed_inr", "inflow_disclosed_inr", "banded_min_inr", "banded_max_inr"]) d[k.replace("_inr", "_cr")] = cr(d[k]);
  return d;
}

function groupBy<K>(rows: Rec[], key: (e: Rec) => K): Map<K, Rec[]> {
  const m = new Map<K, Rec[]>();
  for (const e of rows) {
    const k = key(e);
    const list = m.get(k);
    if (list) list.push(e);
    else m.set(k, [e]);
  }
  return m;
}

/** app._with_sections: each row's disclosed value and count per section. */
function withSections(rows: Rec[], key: string, f: Filters, filtered: Rec[], col: (e: Rec) => any): Rec[] {
  const ids = new Set(rows.map((r) => r[key]).filter((v) => v !== null && v !== undefined));
  if (!ids.size) return rows;
  const split = new Map<any, Rec>();
  for (const e of filtered) {
    const k = col(e);
    if (!ids.has(k)) continue;
    const sec = sectionOf(e, f);
    const slot = split.get(k) ?? {};
    const cur = slot[sec] ?? { events: 0, v: 0 };
    cur.events += 1;
    if (isPoint(e)) cur.v += e.value_inr_sort;
    slot[sec] = cur;
    split.set(k, slot);
  }
  for (const r of rows) {
    const slot = split.get(r[key]) ?? {};
    const out: Rec = {};
    for (const [sec, v] of Object.entries(slot)) out[sec] = { events: v.events, disclosed_cr: cr(v.v) };
    r.by_section = out;
  }
  return rows;
}

const dayNum = (iso: string) => Date.UTC(Number(iso.slice(0, 4)), Number(iso.slice(5, 7)) - 1, Number(iso.slice(8, 10))) / 86_400_000;
const isoOf = (n: number) => new Date(n * 86_400_000).toISOString().slice(0, 10);
function period(iso: string, bucket: string): string {
  if (bucket === "day") return iso;
  if (bucket === "month") return `${iso.slice(0, 7)}-01`;
  const n = dayNum(iso);
  const dow = new Date(n * 86_400_000).getUTCDay(); // 0 = Sunday
  return isoOf(n + ((7 - dow) % 7) - 6); // date(d, 'weekday 0', '-6 days'): the Monday of its week
}

/** Endpoints answered from figures the build worked out over all the orders (no order records needed). */
const FROM_THE_BUNDLE = new Set(["/api/meta", "/api/health/data", "/api/review/status", "/api/review/stats", "/api/review/audit", "/api/review/awarders"]);

/** The bundle's order of events: newest day first, then latest filing time, then key (appdata._sort_events). */
function eventOrder(a: Rec, b: Rec): number {
  return cmp(b.ist_date, a.ist_date) || cmp(b.t_sort || "", a.t_sort || "") || cmp(b.key, a.key);
}

class Api {
  b: Bundle;
  events: Rec[];
  byKey: Map<string, Rec>;
  /** the main file's orders (their details are in parts.details, not in a year's file) */
  mainKeys: Set<string>;
  details: Map<string, Rec>;
  companies: Map<number, Bundle["companies"][number]>;
  /** every company's price series (data/prices.json), once loaded; until then the companies' own */
  priceMap: Map<string, Rec> | null = null;
  awardersById: Map<number, Rec>;
  awardersByKey: Map<string, Rec>;
  /** the order book's rows, in the API's order, and by company */
  bookRows: Rec[];
  bookByCompany: Map<number, Rec>;
  /** the part files added so far */
  loaded = new Set<string>();

  /** none: the bundle holds every order; available: the older orders are files, loaded as questions need them;
   *  unavailable: they cannot be loaded here (the one-file download) */
  historyState: "none" | "available" | "unavailable";

  constructor(b: Bundle) {
    this.b = b;
    this.events = fromColumnar(b.events);
    this.byKey = new Map(this.events.map((e) => [e.key, e]));
    this.mainKeys = new Set(this.byKey.keys());
    this.details = new Map(b.details.map((d) => [d.key, d]));
    this.companies = new Map(b.companies.map((c) => [c.id, c]));
    this.awardersById = new Map(b.awarders.map((a) => [a.awarder_id, a]));
    this.awardersByKey = new Map(b.awarders.map((a) => [a.key, a]));
    this.bookRows = b.orderbook ? fromColumnar(b.orderbook.rows) : [];
    this.bookByCompany = new Map(this.bookRows.map((r) => [r.company.id, r]));
    this.historyState = b.parts?.history ? "available" : "none";
  }

  /** Add one of the bundle's part files (named in b.parts) with its content. */
  addFile(name: string, content: any) {
    this.loaded.add(name);
    const parts = this.b.parts;
    if (!parts) return;
    if (name === parts.details) return this.addDetails(content as Rec[]);
    if (name === parts.prices) {
      this.priceMap = new Map(Object.entries(content as Record<string, Rec>));
      return;
    }
    const y = parts.history?.years.find((x) => x.events === name || x.held === name || x.details === name);
    if (!y) return;
    if (name === y.details) return this.addDetails(content as Rec[]);
    this.addHistory(content as HistoryPart);
  }

  /** Add a year's older orders; the answers then cover them as if the bundle had held them all along. */
  addHistory(h: HistoryPart) {
    const add = fromColumnar(h.events).filter((e) => !this.byKey.has(e.key));
    if (add.length) {
      this.events = [...this.events, ...add].sort(eventOrder);
      for (const e of add) this.byKey.set(e.key, e);
    }
    for (const c of h.companies) if (!this.companies.has(c.id)) this.companies.set(c.id, c);
  }

  /** Add order details (data/details-fresh.json or a year's data/history-details-<year>.json). */
  addDetails(list: Rec[]) {
    for (const d of list) if (!this.details.has(d.key)) this.details.set(d.key, d);
  }

  /** A company's price series, from data/prices.json once loaded. */
  pricesOf(id: number): Rec | null {
    if (this.priceMap) return this.priceMap.get(String(id)) ?? null;
    return this.companies.get(id)?.prices ?? null;
  }

  /** Every order in the bundle and its files, loaded or not (what /api/health counts). */
  totalEvents(): number {
    const h = this.b.parts?.history;
    return h ? this.mainKeys.size + h.years.reduce((a, y) => a + y.n + y.held_n, 0) : this.events.length;
  }

  /** The part files this request needs that are not loaded yet (ask again after adding them: an order of a shared
   *  link is found first, then its details). Older orders come year by year, by the request's dates; those held
   *  for review only when the request counts or lists them. */
  filesFor(_method: string, path: string): string[] {
    const parts = this.b.parts;
    if (!parts) return [];
    const url = new URL(path, "http://local");
    const p = url.pathname.replace(/\/+$/, "");
    const want: string[] = [];
    const need = (name: string | null | undefined) => {
      if (name && !this.loaded.has(name) && !want.includes(name)) want.push(name);
    };
    // answered from what the build worked out over every order
    if (FROM_THE_BUNDLE.has(p) || p === "/api/health") return want;
    const years = this.historyState === "available" ? parts.history?.years ?? [] : [];
    const order = p.match(/^\/api\/orders\/([^/]+)$/);
    if (order && order[1] !== "orders.csv") {
      const key = decodeURIComponent(order[1]);
      const e = this.byKey.get(key);
      if (!e) {
        // an order not loaded yet (a shared link): the older years' orders, those held for review last
        for (const y of years) need(y.events);
        if (!want.length) for (const y of years) need(y.held);
        return want;
      }
      if (!this.details.has(key)) {
        if (this.mainKeys.has(key)) need(parts.details);
        else need(years.find((y) => y.year === String(e.ist_date).slice(0, 4))?.details);
      }
      return want;
    }
    const company = p.match(/^\/api\/companies\/([^/]+)$/);
    if (company) {
      need(parts.prices);
      // a company only older orders name: its record comes with their year's file (held ones last)
      if (!this.companies.has(Number(decodeURIComponent(company[1])))) {
        const before = want.length;
        for (const y of years) need(y.events);
        if (want.length === before) for (const y of years) need(y.held);
        if (want.length > before) return want;
      }
    }
    if (!years.length) return want;
    if (p === "/api/review/queue") {
      if ((url.searchParams.get("kind") ?? "orders") !== "filings") for (const y of years) { need(y.events); need(y.held); }
      return want;
    }
    const from = url.searchParams.get("date_from");
    const to = url.searchParams.get("date_to");
    const fresh = this.b.meta?.fresh?.from;
    if (from && fresh && from >= fresh) return want; // the fresh window is all in the main file
    // financial years: FY27 runs from April 2026 to March 2027
    const fyYears = new Set<string>();
    for (const fy of url.searchParams.getAll("fy")) {
      const m = fy.match(/^FY(\d{2})/);
      if (m) {
        const end = 2000 + Number(m[1]);
        fyYears.add(String(end - 1));
        fyYears.add(String(end));
      }
    }
    const review = url.searchParams.get("review") ?? "accepted";
    // the summary counts the orders held for review beside the ones it shows (app.stats_summary)
    const held = review === "review" || review === "all" || p === "/api/stats/summary";
    for (const y of years) {
      if (from && y.year < from.slice(0, 4)) continue;
      if (to && y.year > to.slice(0, 4)) continue;
      if (fyYears.size && !fyYears.has(y.year)) continue;
      need(y.events);
      if (held) need(y.held);
    }
    return want;
  }

  filters(p: URLSearchParams): Filters {
    return parseFilters(p, this.b.settings.govt_threshold_pct);
  }

  select(f: Filters, withSection = true): Rec[] {
    const m = matcher(f, withSection);
    return this.events.filter(m);
  }

  // -- /api/meta, /api/health ----------------------------------------------------------------------------
  meta(): Rec {
    return this.b.meta;
  }

  // -- /api/orders ------------------------------------------------------------------------------------------
  orders(p: URLSearchParams): Rec {
    const f = this.filters(p);
    const sort = pattern(p, "sort", ["date", "value"], "date") as string;
    const limit = num(p, "limit", { ge: 1, le: 500, int: true }) ?? 50;
    const cursor = p.get("cursor");
    const rows = this.select(f);
    const sv = (e: Rec) => (e.value_inr_sort === null ? -1 : e.value_inr_sort);
    if (sort === "value") rows.sort((a, b) => sv(b) - sv(a) || b.id - a.id);
    else rows.sort((a, b) => -cmpNullsLast(a.t_sort, b.t_sort) || b.id - a.id);
    let page = rows;
    if (cursor) {
      let c: any[];
      try {
        c = JSON.parse(decodeB64(cursor));
      } catch {
        throw new HttpError(422, "bad cursor");
      }
      const [v, i] = c;
      page = sort === "value"
        ? rows.filter((e) => sv(e) < v || (sv(e) === v && e.id < i))
        : rows.filter((e) => e.t_sort !== null && (e.t_sort < v || (e.t_sort === v && e.id < i)));
    }
    const more = page.length > limit;
    page = page.slice(0, limit);
    let next: string | null = null;
    if (more && page.length) {
      const last = page[page.length - 1];
      next = encodeB64(JSON.stringify(sort === "value" ? [sv(last), last.id] : [last.t_sort, last.id]));
    }
    return { total: rows.length, next_cursor: next, items: page.map((e) => orderOut(e, sectionOf(e, f), f)) };
  }

  order(key: string, p: URLSearchParams): Rec {
    const e = this.byKey.get(key);
    if (!e) throw new HttpError(404, "no such order");
    const threshold = num(p, "threshold");
    const f = parseFilters(new URLSearchParams(), threshold ?? this.b.settings.govt_threshold_pct);
    f.include_fi = bool(p, "include_fi", false);
    const out = orderOut(e, sectionOf(e, f), f);
    // this endpoint is serialised by FastAPI's jsonable_encoder, which writes UTC as "+00:00"
    if (typeof out.first_disseminated_at === "string") out.first_disseminated_at = out.first_disseminated_at.replace(/Z$/, "+00:00");
    const d = this.details.get(key) ?? {};
    const { key: _k, decisions: _d, ...extras } = d;
    return { ...out, ...extras };
  }

  // -- /api/stats/summary -------------------------------------------------------------------------------------
  summary(p: URLSearchParams): Rec {
    const f = this.filters(p);
    const askedBucket = pattern(p, "bucket", ["day", "week", "month"], null);
    const rows = this.select(f);
    const kpi = agg(rows);
    const bySec = groupBy(this.select(f, false), (e) => sectionOf(e, f));
    const sections = SECTIONS.map((k) => {
      const g = bySec.get(k);
      return g ? { section: k, ...agg(g), } : { section: k, events: 0 };
    });
    // the bucket follows the date span unless asked for
    let bucket = askedBucket;
    if (!bucket) {
      let lo: string | null = null;
      let hi: string | null = null;
      for (const e of rows) {
        if (lo === null || e.ist_date < lo) lo = e.ist_date;
        if (hi === null || e.ist_date > hi) hi = e.ist_date;
      }
      lo = f.date_from || lo;
      hi = f.date_to || hi;
      if (lo === null || hi === null) bucket = "day";
      else {
        const span = dayNum(hi) - dayNum(lo);
        bucket = span <= 62 ? "day" : span <= 400 ? "week" : "month";
      }
    }
    const series = [...groupBy(rows, (e) => `${period(e.ist_date, bucket as string)}|${sectionOf(e, f)}`).entries()]
      .map(([k, g]) => {
        const [per, sec] = k.split("|");
        return { ...agg(g), period: per, section: sec };
      })
      .sort((a, b) => cmp(a.period, b.period) || cmp(a.section, b.section));
    let reviewEvents: number | null = null;
    if (f.review === "accepted") reviewEvents = this.select({ ...f, review: "review" }).length;
    else if (f.review === "text") reviewEvents = this.select({ ...f, review: "review" }).filter((e) => !isTrue(e.text_only)).length;

    const top = (col: (e: Rec) => any, label: string, n: number, where?: (e: Rec) => boolean, key?: [string, (e: Rec) => any]) => {
      const src = where ? rows.filter(where) : rows;
      const groups = groupBy(src, (e) => JSON.stringify([col(e), key ? key[1](e) : null]));
      const out = [...groups.values()].map((g) => {
        const r: Rec = { [label]: col(g[0]), ...(key ? { [key[0]]: key[1](g[0]) } : {}), ...agg(g) };
        r._v = pointSum(g);
        return r;
      });
      out.sort((a, b) => b._v - a._v || b.events - a.events || cmp(a[label], b[label]) || (key ? cmp(a[key[0]], b[key[0]]) : 0));
      return out.slice(0, n).map(({ _v, ...r }) => r);
    };
    const awarder = (e: Rec) => e.awarder_name ?? e.awarder_descriptor;
    const sectorCol = (e: Rec) => e.sector ?? "none";

    // size facets: under every filter except the size filter itself
    const nosize = this.select({ ...f, bands: [], value_min_cr: null, value_max_cr: null, include_undisclosed: true });
    const hist: Rec[] = SIZE_BANDS.map(([bid, label, lo, hi]) => ({
      band: bid, label, min_cr: lo, max_cr: hi,
      events: nosize.filter((e) => e.value_inr_sort !== null && e.value_inr_sort >= Math.trunc(lo * CRORE) && (hi === null || e.value_inr_sort < Math.trunc(hi * CRORE))).length,
    }));
    hist.push({ band: "undisclosed", label: "Undisclosed", min_cr: null, max_cr: null, events: nosize.filter((e) => e.value_inr_min === null).length });
    const valueHist = logHist(nosize.filter((e) => e.value_inr_sort !== null).map((e) => e.value_inr_sort));
    const count = (pred: (e: Rec) => boolean) => rows.filter(pred).length;
    const lags = rows.filter((e) => e.exchange_lag_s !== null).map((e) => e.exchange_lag_s as number).sort((a, b) => a - b);
    kpi.review_events = reviewEvents;
    kpi.non_inflow_events = null;
    if (f.inflow_only) kpi.non_inflow_events = this.select({ ...f, inflow_only: false }).filter((e) => !isTrue(e.counts_as_inflow)).length;
    return {
      kpi,
      sections,
      bucket,
      series,
      top_companies: withSections(top((e) => e.company_name, "company_name", 10, undefined, ["company_id", (e) => e.company_id]), "company_id", f, rows, (e) => e.company_id),
      top_awarders: withSections(top(awarder, "awarder", 10, (e) => isFalse(e.awarder_undisclosed) && awarder(e) !== null && awarder(e) !== undefined,
        ["awarder_id", (e) => e.awarder_id]), "awarder", f, rows, awarder),
      by_subclass: withSections(top((e) => e.subclass, "subclass", 30), "subclass", f, rows, (e) => e.subclass),
      by_ownership: withSections(top((e) => e.ownership, "ownership", 10), "ownership", f, rows, (e) => e.ownership),
      by_state: withSections(top((e) => e.state, "state", 40, (e) => e.state !== null), "state", f, rows, (e) => e.state),
      by_country: withSections(top((e) => e.country, "country", 40, (e) => e.country !== null), "country", f, rows, (e) => e.country),
      by_sector: withSections(top(sectorCol, "sector", 40), "sector", f, rows, sectorCol),
      by_scheme: byScheme(rows),
      size_hist: hist,
      value_hist: valueHist,
      exchange: {
        both: count((e) => isTrue(e.on_bse) && isTrue(e.on_nse)),
        bse_only: count((e) => isTrue(e.on_bse) && !isTrue(e.on_nse)),
        nse_only: count((e) => isTrue(e.on_nse) && !isTrue(e.on_bse)),
        with_xbrl: count((e) => isTrue(e.has_xbrl)),
        median_lag_s: lags.length ? lags[Math.floor(lags.length / 2)] : null,
        lag_n: lags.length,
      },
      as_of: this.b.status?.updated_at ?? new Date().toISOString(),
    };
  }

  // -- /api/companies ----------------------------------------------------------------------------------------
  companiesList(p: URLSearchParams): Rec {
    const f = this.filters(p);
    const sort = pattern(p, "sort", ["value", "events", "date"], "value") as string;
    const limit = num(p, "limit", { ge: 1, le: 500, int: true }) ?? 100;
    const offset = num(p, "offset", { ge: 0, int: true }) ?? 0;
    const rows = this.select(f).filter((e) => e.company_id !== null);
    const groups = [...groupBy(rows, (e) => e.company_id).entries()].map(([cid, g]) => {
      const cars = g.filter((e) => e.market && isTrue(e.market.complete) && e.market.car_0_5 !== null).map((e) => e.market.car_0_5 as number);
      const mats = g.filter((e) => e.materiality_pct !== null).map((e) => e.materiality_pct as number);
      // the market cap the largest order against market cap was compared with (insights.largest_vs_mcap)
      let largest: Rec | null = null;
      for (const e of g) {
        if (e.materiality_pct === null || !e.market) continue;
        const better =
          largest === null ||
          e.materiality_pct > largest.materiality_pct ||
          (e.materiality_pct === largest.materiality_pct && (cmp(e.t_sort ?? "", largest.t_sort ?? "") > 0 || (e.t_sort === largest.t_sort && cmp(e.key, largest.key) > 0)));
        if (better) largest = e;
      }
      return {
        _largest: largest ? { cr: cr(largest.market.mcap_inr), as_of: largest.market.mcap_day ?? null, source: largest.market.mcap_source } : null,
        company_id: cid,
        company_name: g.reduce((m: string | null, e) => (m === null || cmp(e.company_name, m) > 0 ? e.company_name : m), null),
        events: g.length,
        _v: pointSum(g),
        last_date: g.reduce((m: string, e) => (e.ist_date > m ? e.ist_date : m), ""),
        max_materiality_pct: mats.length ? Math.max(...mats) : null,
        _car: cars.length ? mean(cars) : null,
        reaction_n: cars.length,
      };
    });
    const order = sort === "value" ? (a: Rec, b: Rec) => b._v - a._v : sort === "events" ? (a: Rec, b: Rec) => b.events - a.events : (a: Rec, b: Rec) => cmp(b.last_date, a.last_date);
    groups.sort((a, b) => order(a, b) || a.company_id - b.company_id);
    const items = groups.slice(offset, offset + limit).map((g) => {
      const facts = this.companies.get(g.company_id)?.list ?? { nse_symbol: null, bse_scrip: null, is_sme: false, mcap_cr: null };
      return {
        company_id: g.company_id, company_name: g.company_name, events: g.events, last_date: g.last_date,
        max_materiality_pct: g.max_materiality_pct, mean_car_0_5: g._car === null ? null : pyRound(g._car, 5),
        reaction_n: g.reaction_n, disclosed_cr: cr(g._v), ...facts, max_materiality_mcap: g._largest,
      };
    });
    return { total: groups.length, items: withSections(items, "company_id", f, rows, (e) => e.company_id) };
  }

  // -- /api/schemes (insights.schemes) ---------------------------------------------------------------------------
  schemesList(p: URLSearchParams): Rec {
    const f = this.filters(p);
    const fresh = this.b.meta.fresh ?? { days: null, from: null, through: null };
    const freshFrom: string | null = fresh.from ?? null;
    const by = new Map<string, Rec[]>();
    for (const e of this.select(f)) {
      for (const k of (e.schemes as string[]) || []) {
        if (!by.has(k)) by.set(k, []);
        by.get(k)!.push(e);
      }
    }
    const later = (a: Rec, b: Rec) => cmp(a.ist_date, b.ist_date) || cmp(a.t_sort ?? "", b.t_sort ?? "") || cmp(a.key, b.key);
    const items = ((this.b.meta.schemes as Rec[]) || []).map((sc) => {
      const rows = by.get(sc.id) ?? [];
      let last: Rec | null = null;
      for (const e of rows) if (last === null || later(e, last) > 0) last = e;
      const days = rows.map((e) => e.ist_date as string);
      return {
        scheme: sc.id,
        label: sc.label,
        launched: sc.launched ?? null,
        events: rows.length,
        fresh_events: freshFrom === null ? 0 : days.filter((d) => d >= freshFrom).length,
        disclosed_cr: cr(pointSum(rows)),
        companies: new Set(rows.map((e) => e.company_id).filter((x) => x !== null)).size,
        first_date: days.length ? days.reduce((a, b) => (b < a ? b : a)) : null,
        last_date: days.length ? days.reduce((a, b) => (b > a ? b : a)) : null,
        last: last ? orderOut(last, sectionOf(last, f), f) : null,
      };
    });
    items.sort((a, b) => (a.last_date === null ? 1 : 0) - (b.last_date === null ? 1 : 0) || cmp(b.last_date, a.last_date) || cmp(a.label, b.label));
    return { fresh, items };
  }

  company(id: number, p: URLSearchParams): Rec {
    const c = this.companies.get(id);
    if (!c) throw new HttpError(404, "no such company");
    const f = this.filters(p);
    f.company_id = id;
    const rows = this.select(f).sort((a, b) => -cmpNullsLast(a.t_sort, b.t_sort) || b.id - a.id);
    const book = this.bookByCompany.get(id);
    let metrics: Rec | null = null;
    if (book) {
      const { company: _company, ...rest } = book;
      metrics = rest;
    }
    return {
      company: c.facts,
      events: rows.map((e) => ({ ...orderOut(e, sectionOf(e, f), f), market: marketOut(e.market, false) })),
      prices: this.pricesOf(id),
      metrics,
    };
  }

  // -- /api/orderbook ----------------------------------------------------------------------------------------
  orderbook(p: URLSearchParams): Rec {
    const branch = pattern(p, "branch", ["government", "company"], null);
    const rows = this.bookRows.filter((r) =>
      branch === "government" ? !!r.n_gov_orders : branch === "company" ? !!r.n_co_orders : true);
    const asOf = rows.reduce((m: string | null, r) => (m === null || cmp(r.as_of, m) > 0 ? r.as_of : m), null);
    return { as_of: asOf, branch, thresholds: this.b.orderbook?.thresholds ?? null, rows };
  }

  // -- /api/awarders -----------------------------------------------------------------------------------------
  awardersList(p: URLSearchParams): Rec {
    const f = this.filters(p);
    const resolved = bool(p, "resolved", true);
    const limit = num(p, "limit", { ge: 1, le: 500, int: true }) ?? 100;
    const offset = num(p, "offset", { ge: 0, int: true }) ?? 0;
    const filtered = this.select(f);
    const maxOf = (xs: any[]) => xs.filter((x) => x !== null && x !== undefined).reduce((m, x) => (m === null || cmp(x, m) > 0 ? x : m), null);
    const common = (g: Rec[]) => ({
      events: g.length, _v: pointSum(g),
      companies: new Set(g.map((e) => e.company_id).filter((x) => x !== null)).size,
      last_date: maxOf(g.map((e) => e.ist_date)),
    });
    let rows: Rec[];
    if (resolved) {
      const src = filtered.filter((e) => e.awarder_id !== null && this.awardersById.has(e.awarder_id));
      rows = [...groupBy(src, (e) => e.awarder_id).entries()].map(([aid, g]) => {
        const a = this.awardersById.get(aid) as Rec;
        return {
          awarder_id: aid, key: a.key, name: a.name, kind: a.kind, registry_ownership: a.registry_ownership,
          subclass: a.subclass, state: a.state, country: a.country, verified: a.verified, sector: a.sector,
          ...common(g), govt_pct: maxOf(g.map((e) => e.govt_pct)), govt_pct_fi: maxOf(g.map((e) => e.govt_pct_fi)),
        };
      });
      rows.sort((a, b) => b._v - a._v || b.events - a.events || a.awarder_id - b.awarder_id);
    } else {
      const src = filtered.filter((e) => e.awarder_id === null && e.awarder_name !== null && isFalse(e.awarder_undisclosed));
      rows = [...groupBy(src, (e) => e.awarder_name).entries()].map(([name, g]) => ({
        name, ...common(g), ownership: maxOf(g.map((e) => e.ownership)), class_source: maxOf(g.map((e) => e.class_source)),
      }));
      rows.sort((a, b) => b._v - a._v || b.events - a.events || cmp(a.name, b.name));
    }
    const total = rows.length;
    let items: Rec[] = rows.slice(offset, offset + limit).map(({ _v, ...r }) => ({ ...r, disclosed_cr: cr(_v) }));
    if (resolved) items = withSections(items, "awarder_id", f, filtered, (e) => e.awarder_id);
    return { total, items };
  }

  awarder(key: string, p: URLSearchParams): Rec {
    const a = this.awardersByKey.get(key);
    if (!a || !a.facts) throw new HttpError(404, "no such awarder");
    const f = this.filters(p);
    f.awarder_id = a.facts.id;
    const rows = this.select(f).sort((x, y) => -cmpNullsLast(x.t_sort, y.t_sort) || y.id - x.id).slice(0, 500);
    return { awarder: a.facts, events: rows.map((e) => orderOut(e, sectionOf(e, f), f)) };
  }

  // -- /api/stats/reaction -----------------------------------------------------------------------------------
  reaction(p: URLSearchParams): Rec {
    const f = this.filters(p);
    const rows = this.select(f).filter((e) => e.market).sort((a, b) => cmp(a.ist_date, b.ist_date) || cmp(a.key, b.key));
    const bucketOf = (pct: number | null) => {
      if (pct === null) return "unknown";
      for (const [bid, , lo, hi] of MATERIALITY_BUCKETS) if (pct >= lo && (hi === null || pct < hi)) return bid;
      return "unknown";
    };
    const points: Rec[] = [];
    const paths = new Map<string, any[][]>();
    for (const e of rows) {
      const m = e.market;
      const b = bucketOf(e.materiality_pct);
      if (m.car_0_5 !== null || m.ar_t0 !== null) {
        points.push({
          key: e.key, company_name: e.company_name, ist_date: e.ist_date, value_cr: cr(e.value_inr_sort), basis: e.value_basis,
          materiality_pct: e.materiality_pct, section: sectionOf(e, f), bucket: b, ar_t0: m.ar_t0, car_0_5: m.car_0_5,
          vol_ratio: m.vol_ratio, complete: m.complete, flags: m.flags || [],
        });
      }
      // the abnormal returns of T-5..T+5 (appdata.path_ars), as [offset, abnormal] pairs
      if (m.ars && m.ars.length) {
        const path = (m.ars as (number | null)[]).map((ar, i) => [i - 5, ar]);
        for (const k of [b, "all"]) (paths.get(k) ?? paths.set(k, []).get(k) as any[][]).push(path);
      }
    }
    const labels: Record<string, string> = Object.fromEntries(MATERIALITY_BUCKETS.map((x) => [x[0], x[1]]));
    labels.unknown = "Value or market cap unknown";
    labels.all = "All orders";
    const study = ["all", ...MATERIALITY_BUCKETS.map((x) => x[0]), "unknown"].map((b) => {
      const ps = paths.get(b) ?? [];
      const byK = new Map<number, number[]>();
      for (const path of ps) for (const [k, ar] of path) if (ar !== null) (byK.get(k) ?? byK.set(k, []).get(k) as number[]).push(ar);
      const series: Rec[] = [];
      let car = 0;
      for (let k = -5; k <= 5; k++) {
        const vals = byK.get(k) ?? [];
        const m = vals.length ? exactMean(vals) : null;
        if (k >= 0 && m !== null) car += m;
        series.push({
          k, mean_ar: m === null ? null : pyRound(m, 5), median_ar: vals.length ? pyRound(median(vals), 5) : null, n: vals.length,
          mean_car: k >= 0 && m !== null ? pyRound(car, 5) : null,
        });
      }
      return { bucket: b, label: labels[b], events: ps.length, path: series };
    });
    const complete = points.filter((x) => x.complete && x.car_0_5 !== null).map((x) => x.car_0_5 as number);
    return {
      points,
      event_study: study,
      buckets: MATERIALITY_BUCKETS.map((x) => ({ id: x[0], label: x[1], min_pct: x[2], max_pct: x[3] })),
      summary: {
        events: rows.length, with_reaction: points.length, complete: complete.length,
        mean_car_0_5: complete.length ? pyRound(exactMean(complete), 5) : null,
        median_car_0_5: complete.length ? pyRound(median(complete), 5) : null,
        positive_share: complete.length ? pyRound(complete.filter((c) => c > 0).length / complete.length, 4) : null,
      },
      method: REACTION_METHOD,
    };
  }

  // -- /api/health/data ----------------------------------------------------------------------------------------
  health(p: URLSearchParams): Rec {
    const days = num(p, "days", { ge: 1, le: 800, int: true }) ?? 45;
    const h = this.b.health;
    const { last_day: last, ...rest } = h;
    const lo = last ? isoOf(dayNum(last) - days + 1) : null;
    return { ...rest, coverage: lo ? (h.coverage as Rec[]).filter((c) => c.day >= lo) : h.coverage };
  }

  // -- the review queue (read-only here) -------------------------------------------------------------------------
  reviewQueue(p: URLSearchParams): Rec {
    const kind = pattern(p, "kind", ["orders", "duplicates", "filings"], "orders") as string;
    const reason = p.get("reason");
    const q = p.get("q");
    if (q !== null && q.length > 100) fail("q");
    const limit = num(p, "limit", { ge: 1, le: 200, int: true }) ?? 50;
    const offset = num(p, "offset", { ge: 0, int: true }) ?? 0;
    const like = q && q.trim() ? likeMatcher(q.trim()) : null;
    if (kind === "filings") {
      const rows = this.b.review.filings.filter((x) => !like || like(x.company_name) || like(x.subject));
      return { kind, total: rows.length, offset, items: rows.slice(offset, offset + limit) };
    }
    const held = this.events
      .filter((e) => isTrue(e.needs_review) && (!like || like(e.company_name) || like(e.headline)))
      .sort((a, b) => -cmpNullsLast(a.t_sort, b.t_sort) || b.id - a.id);
    if (kind === "duplicates") {
      const pairs = new Map<string, Rec>();
      for (const e of held) {
        for (const d of e.possible_duplicates || []) {
          const k = [e.key, d.event].sort().join("\u0000");
          // d.get("rule"), d.get("features"): a missing key is None (null), never absent
          if (!pairs.has(k)) pairs.set(k, { rule: d.rule ?? null, features: d.features ?? null, keys: [e.key, d.event].sort() });
        }
      }
      const out: Rec[] = [];
      for (const pr of pairs.values()) {
        const [ka, kb] = pr.keys;
        const a = this.byKey.get(ka);
        const bb = this.byKey.get(kb);
        if (a && bb) out.push({ ...pr, a: reviewEntry(a), b: reviewEntry(bb) });
      }
      const tStr = (k: string) => this.byKey.get(k)?.t_str ?? "None";
      const tMax = (pr: Rec) => maxStr(tStr(pr.keys[0]), tStr(pr.keys[1]));
      out.sort((x, y) => cmp(tMax(y), tMax(x)));
      return { kind, total: out.length, offset, items: out.slice(offset, offset + limit) };
    }
    const rows = held.filter((e) => matchesReason(e.review_reasons, reason));
    return { kind, total: rows.length, offset, items: rows.slice(offset, offset + limit).map(reviewEntry) };
  }

  /** Route one request: (method, path with query) → JSON body, or an HttpError. */
  handle(method: string, url: string): unknown {
    const u = new URL(url, "http://static.invalid");
    const path = u.pathname.replace(/\/+$/, "");
    const p = u.searchParams;
    if (method !== "GET") throw new HttpError(403, "This is a published copy: review decisions are made in the full app.");
    let m: RegExpMatchArray | null;
    if (path === "/api/health") return { status: "ok", events: this.totalEvents(), items: null, latest_filing: this.b.health.last_day ?? null };
    if (path === "/api/meta") return this.meta();
    if (path === "/api/orders") return this.orders(p);
    if ((m = path.match(/^\/api\/orders\/([^/]+)$/))) return this.order(decodeURIComponent(m[1]), p);
    if (path === "/api/stats/summary") return this.summary(p);
    if (path === "/api/stats/reaction") return this.reaction(p);
    if (path === "/api/companies") return this.companiesList(p);
    if (path === "/api/schemes") return this.schemesList(p);
    if (path === "/api/orderbook") return this.orderbook(p);
    if ((m = path.match(/^\/api\/companies\/(-?\d+)$/))) return this.company(Number(m[1]), p);
    if (path === "/api/awarders") return this.awardersList(p);
    if ((m = path.match(/^\/api\/awarders\/([^/]+)$/))) return this.awarder(decodeURIComponent(m[1]), p);
    if (path === "/api/health/data") return this.health(p);
    if (path === "/api/review/status") return { enabled: false, authorized: false, published_copy: true };
    if (path === "/api/review/stats") return this.b.review.stats;
    if (path === "/api/review/queue") return this.reviewQueue(p);
    if (path === "/api/review/audit") {
      const limit = num(p, "limit", { ge: 1, le: 500, int: true }) ?? 100;
      const offset = num(p, "offset", { ge: 0, int: true }) ?? 0;
      return { total: this.b.review.audit.total, items: this.b.review.audit.items.slice(offset, offset + limit) };
    }
    if ((m = path.match(/^\/api\/review\/orders\/([^/]+)\/decisions$/))) {
      const key = decodeURIComponent(m[1]);
      if (!this.byKey.has(key)) throw new HttpError(404, "no such order");
      return this.details.get(key)?.decisions ?? { overrides: [], links: [] };
    }
    if (path === "/api/review/awarders") return { items: [] };
    throw new HttpError(404, "no such endpoint");
  }

  /** The orders under these filters, newest first (the CSV and XLSX downloads). */
  exportRows(p: URLSearchParams): { e: Rec; section: string }[] {
    const f = this.filters(p);
    return this.select(f).sort((a, b) => cmp(b.ist_date, a.ist_date) || b.id - a.id).map((e) => ({ e, section: sectionOf(e, f) }));
  }

  filtersOf(p: URLSearchParams): Filters {
    return this.filters(p);
  }
}

function logHist(values: number[]): Rec[] {
  const edges = LOG_HIST_EDGES_CR;
  const counts = new Array(edges.length + 1).fill(0);
  for (const v of values) {
    const x = v / CRORE;
    let i = 0;
    while (i < edges.length && x >= edges[i]) i++;
    counts[i] += 1;
  }
  return counts.map((c, i) => ({ min_cr: i > 0 ? edges[i - 1] : 0.0, max_cr: i < edges.length ? edges[i] : null, events: c }));
}

function byScheme(rows: Rec[]): Rec[] {
  const m = new Map<string, { n: number; v: number }>();
  for (const e of rows) {
    for (const s of e.schemes as string[]) {
      const cur = m.get(s) ?? { n: 0, v: 0 };
      cur.n += 1;
      if (isPoint(e)) cur.v += e.value_inr_sort;
      m.set(s, cur);
    }
  }
  return [...m.entries()].sort((a, b) => b[1].n - a[1].n || cmp(a[0], b[0])).map(([k, x]) => ({ scheme: k, events: x.n, disclosed_cr: cr(x.v) }));
}

function cmpNullsLast(a: any, b: any): number {
  // for DESC orders: SQLite puts NULLs last when sorting descending
  const an = a === null || a === undefined;
  const bn = b === null || b === undefined;
  if (an || bn) return an && bn ? 0 : an ? -1 : 1;
  return a < b ? -1 : a > b ? 1 : 0;
}
const maxStr = (a: any, b: any) => (String(a) > String(b) ? String(a) : String(b));

/** review.queue._matches */
function matchesReason(reasons: string[] | null, reason: string | null): boolean {
  if (!reason) return true;
  return (reasons || []).some((r) => r === reason || reasonFamily(r) === reason || r.startsWith(`${reason.replace(/:+$/, "")}:`));
}
const REASON_FAMILIES_KNOWN = new Set<string>();
const REASON_LABELS = new Map<string, string>();
const PREFIX_LABELS = new Map<string, string>();

/** Python's str.title(): a letter after a non-letter is upper case, every other letter lower case. */
function pyTitle(s: string): string {
  let out = "";
  let prevLetter = false;
  for (const ch of s) {
    const letter = ch.toLowerCase() !== ch.toUpperCase();
    out += letter ? (prevLetter ? ch.toLowerCase() : ch.toUpperCase()) : ch;
    prevLetter = letter;
  }
  return out;
}

/** review.queue.reason_label */
function reasonLabel(r: string): string {
  const fam = reasonFamily(r);
  const known = REASON_LABELS.get(fam);
  if (known !== undefined) return known;
  const i = fam.indexOf(":");
  const head = i < 0 ? fam : fam.slice(0, i);
  const rest = i < 0 ? "" : fam.slice(i + 1);
  return rest ? `${PREFIX_LABELS.get(head) ?? pyTitle(head)}: ${rest.replace(/_/g, " ")}` : fam;
}

/** The review queue's entry for an order (appdata.record_entry, review.queue._event_entry). */
function reviewEntry(e: Rec): Rec {
  return {
    key: e.key, company_name: e.company_name, ist_date: e.ist_date, first_disseminated_at: e.first_disseminated_at,
    headline: e.headline,
    value: { basis: e.value_basis, currency: e.currency, amount: e.amount, amount_high: e.amount_high, inr_sort: e.value_inr_sort, level: e.value_level },
    awarder_name: e.awarder_name, awarder_descriptor: e.awarder_descriptor, awarder_undisclosed: e.awarder_undisclosed,
    ownership: e.ownership, domicile: e.domicile, stage: e.stage, on_bse: e.on_bse, on_nse: e.on_nse, has_xbrl: e.has_xbrl,
    n_members: e.n_members,
    reasons: ((e.review_reasons || []) as string[]).map((r) => ({ code: r, family: reasonFamily(r), label: reasonLabel(r) })),
    possible_duplicates: (e.possible_duplicates || []).length,
  };
}
/** review.queue.reason_family (the "filing:other" fold needs the known families, shipped in the stats) */
function reasonFamily(r: string): string {
  const fam = r.split(":").slice(0, 2).join(":");
  if (fam.startsWith("filing:") && REASON_FAMILIES_KNOWN.size && !REASON_FAMILIES_KNOWN.has(fam)) return "filing:other";
  return fam;
}

function encodeB64(s: string): string {
  const bytes = new TextEncoder().encode(s);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_");
}
function decodeB64(s: string): string {
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

export function createApi(b: Bundle): Api {
  for (const f of b.review.known_families ?? []) REASON_FAMILIES_KNOWN.add(f);
  for (const [k, v] of Object.entries(b.review.labels ?? {})) REASON_LABELS.set(k, v);
  for (const [k, v] of Object.entries(b.review.prefix_labels ?? {})) PREFIX_LABELS.set(k, v);
  return new Api(b);
}
export type StaticApi = Api;
