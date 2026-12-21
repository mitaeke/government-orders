// Typed client for the FastAPI backend (govorders.api.app).
import { downloadHref, STATIC, staticRequest } from "../static/client";

export type SectionId = "government" | "private" | "international" | "mixed";

export interface SizeBand {
  id: string;
  label: string;
  min_cr: number;
  max_cr: number | null;
}

export interface Meta {
  sections: { id: SectionId; label: string }[];
  subclasses: string[];
  stages: string[];
  states: string[];
  countries: string[];
  fys: string[];
  size_bands: SizeBand[];
  date_range: { min: string | null; max: string | null };
  govt_threshold_pct?: number;
  sectors?: { id: string; label: string }[];
  schemes?: { id: string; label: string; launched?: number | null }[];
  /** the fresh window: the days up to the newest order; older orders are historical */
  fresh?: { days: number; from: string | null; through: string | null };
  /** how far back BSE's archive has been read for historical orders (null: no history walk) */
  history?: { floor: string | null; from: string | null; to: string | null; complete: boolean; tiers: string[] } | null;
  [k: string]: unknown;
}

/** One scheme's orders over all the data (since it began, or the earliest order the data has). */
export interface SchemeRow {
  scheme: string;
  label: string;
  launched: number | null;
  events: number;
  fresh_events: number;
  disclosed_cr: number;
  companies: number;
  first_date: string | null;
  last_date: string | null;
  last: OrderRow | null;
}

/** One aggregate row: counts and the three value numbers (never blended). */
export interface Agg {
  events: number;
  inflow_events?: number;
  disclosed_inr?: number;
  inflow_disclosed_inr?: number;
  disclosed_count?: number;
  banded_min_inr?: number;
  banded_max_inr?: number | null;
  banded_open?: number;
  banded_count?: number;
  undisclosed_count?: number;
  disclosed_cr?: number;
  inflow_disclosed_cr?: number;
  banded_min_cr?: number;
  banded_max_cr?: number | null;
}

export interface Kpi extends Agg {
  review_events: number | null;
  non_inflow_events: number | null;
}

export interface Summary {
  kpi: Kpi;
  sections: ({ section: SectionId } & Agg)[];
  bucket: "day" | "week" | "month";
  series: ({ period: string; section: SectionId } & Agg)[];
  top_companies: ({ company_name: string; company_id: number; by_section: Partial<Record<SectionId, { events: number; disclosed_cr: number }>> } & Agg)[];
  top_awarders: ({ awarder: string; awarder_id: number | null } & Agg)[];
  by_subclass: ({ subclass: string | null } & Agg)[];
  by_ownership: ({ ownership: string | null } & Agg)[];
  by_state: ({ state: string } & Agg)[];
  by_country: ({ country: string } & Agg)[];
  by_sector: ({ sector: string; by_section?: Partial<Record<SectionId, { events: number; disclosed_cr: number }>> } & Agg)[];
  by_scheme: { scheme: string; events: number; disclosed_cr: number }[];
  size_hist: { band: string; label: string; min_cr: number | null; max_cr: number | null; events: number }[];
  value_hist: { min_cr: number; max_cr: number | null; events: number }[];
  exchange: { both: number; bse_only: number; nse_only: number; with_xbrl: number; median_lag_s: number | null; lag_n: number };
  as_of: string;
}

export interface OrderValue {
  basis: string | null;
  currency: string | null;
  amount: string | null;
  amount_high: string | null;
  amount_inr_stated: string | null;
  gst: string | null;
  band: string | null;
  undisclosed_reason: string | null;
  inr_min: number | null;
  inr_max: number | null;
  inr_sort: number | null;
  cr_min: number | null;
  cr_max: number | null;
  cr: number | null;
  fx_rate: number | null;
  level: number | null;
}

export interface OrderRow {
  key: string;
  company_id: number;
  company_name: string;
  ist_date: string;
  first_disseminated_at: string | null;
  fy: string | null;
  fy_q: string | null;
  headline: string | null;
  section: SectionId;
  domicile: string | null;
  ownership: string | null;
  subclass: string | null;
  govt_pct: number | null;
  govt_pct_fi: number | null;
  class_source: string | null;
  class_confidence: string | null;
  state: string | null;
  country: string | null;
  awarder_id: number | null;
  awarder_name: string | null;
  awarder_unit: string | null;
  awarder_undisclosed: boolean;
  awarder_descriptor: string | null;
  end_client: string | null;
  end_client_ownership: string | null;
  value: OrderValue;
  stage: string | null;
  counts_as_inflow: boolean;
  nature: string | null;
  period_months: number | null;
  on_bse: boolean;
  on_nse: boolean;
  has_xbrl: boolean;
  first_exchange: string | null;
  exchange_lag_s: number | null;
  n_members: number;
  dedup_rule: string | null;
  /** one order disclosed in several filings: the first filing's key, this filing's part, the first day */
  thread?: { key: string; role: string | null; first_disclosure: string | null } | null;
  materiality_pct: number | null;
  /** the order against the revenue of the company's last year whose results were due before it */
  revenue_pct?: number | null;
  revenue?: { cr: number | null; fy_end: string | null; basis: string | null } | null;
  /** the order in its company's order book: its branch, its unexecuted share on the newest order day (%) and what its
   *  execution period rests on (stated | median | assumed); null when it is not counted (held, not an inflow) */
  book?: { branch: "government" | "company" | null; remaining_pct: number | null; period_basis: string | null } | null;
  /** the order against the revenue of the company's last four quarters whose results were out by its day */
  ttm_revenue_pct?: number | null;
  ttm_revenue?: { cr: number | null; end: string | null; basis: string | null } | null;
  /** the order against the company's own record */
  record?: { x_median: number | null; prior_orders: number | null; prior_bigger: string | null; nth_from_buyer: number | null };
  /** facts worth checking: revenue_2x | buyer_unknown | runup | burst | sme_first_foreign */
  caution?: string[];
  sector?: string | null;
  needs_review: boolean;
  review_reasons: string[];
  /** held only because its value or buyer was read from the filing's sentences: shown as unverified */
  text_only?: boolean;
  badges: string[];
}

export interface OrdersPage {
  total: number;
  next_cursor: string | null;
  items: OrderRow[];
}

export interface Evidence {
  source: string;
  text: string;
  level: number;
  page?: number | null;
}

export interface Filing {
  role: string;
  rule: string | null;
  why: Record<string, unknown> | null;
  exchange: string;
  source: string;
  exch_id: string;
  disseminated_at: string | null;
  subject: string | null;
  headline: string | null;
  url: string | null;
  is_xbrl: boolean;
  item_index: number;
  stage: string | null;
  value: { basis: string | null; currency: string | null; amount: string | null; cr: number | null; level: number | null };
  awarder: string | null;
  needs_review: boolean;
  review_reasons: string[];
}

export interface Holding {
  holder: string;
  kind: string | null;
  pct: number;
  start: string | null;
  end: string | null;
  source: string | null;
  verified: boolean;
}

/** Price reaction to the news: market-adjusted returns around T0 (fractions, not %). */
export interface Market {
  exchange: string;
  ref_day: string | null;
  mcap_cr: number | null;
  mcap_source: string | null;
  /** the day that market cap is as of (absent on records made before it was kept) */
  mcap_as_of?: string | null;
  t0: string | null;
  ret_t0: number | null;
  ar_t0: number | null;
  ar_t1: number | null;
  car_0_5: number | null;
  vol_ratio: number | null;
  benchmark: string | null;
  complete: boolean;
  flags: string[];
  /** pre_open | market_hours | after_close | closed_day */
  news_timing?: string | null;
  /** T0's open against the previous close, and less the benchmark's */
  gap_t0?: number | null;
  gap_ar_t0?: number | null;
  /** hit its upper or lower price band on T0 */
  circuit_t0?: string | null;
  /** median value traded a session in the 20 before T0, ₹ Cr */
  turnover_cr?: number | null;
  /** abnormal returns of the ten sessions before T0, added up */
  runup_10?: number | null;
  /** [offset, day, stock return, benchmark return, abnormal return] */
  path?: [number, string, number | null, number | null, number | null][];
}

export interface Tag {
  key: string;
  label: string;
  score?: number;
  /** "headline: kavach", "awarder sector: railways" … */
  evidence: string[];
}

export interface OrderDetail extends OrderRow {
  recipient?: string | null;
  market?: Market | null;
  sectors?: Tag[];
  schemes?: Tag[];
  filings: Filing[];
  evidence: Record<string, Evidence[]> | null;
  awarder_match: {
    key?: string | null;
    method?: string;
    alias?: string;
    score?: number;
    class?: Record<string, string>;
    ownership_path?: string[];
    [k: string]: unknown;
  } | null;
  nse_listing?: { match: string; rows: { subject: string | null; description: string | null; ist_date: string | null; is_xbrl: boolean; url: string | null }[] };
  possible_duplicates: { key?: string; rule?: string; other?: string; [k: string]: unknown }[];
  awarder: {
    key: string;
    name: string;
    kind: string;
    state: string | null;
    country: string | null;
    parents: string[];
    verified: boolean;
    source: string | null;
    holdings: Holding[];
    match: { method?: string; alias?: string; score?: number };
  } | null;
}

type SectionSplit = Partial<Record<SectionId, { events: number; disclosed_cr: number }>>;

export interface CompanyRow {
  company_id: number;
  company_name: string;
  events: number;
  disclosed_cr: number;
  last_date: string | null;
  max_materiality_pct: number | null;
  mean_car_0_5: number | null;
  reaction_n: number;
  nse_symbol: string | null;
  bse_scrip: string | null;
  is_sme: boolean;
  mcap_cr: number | null;
  /** the market cap the largest order (against market cap) was compared with, and the day it is as of */
  max_materiality_mcap?: { cr: number | null; as_of: string | null; source: string | null } | null;
  by_section?: SectionSplit;
}

export interface CompanyDetail {
  company: {
    id: number;
    name: string;
    nse_symbol: string | null;
    bse_scrip: string | null;
    isin: string | null;
    is_sme: boolean;
    /** "active", "suspended" or "delisted" (BSE's scrip master); null when no master lists it */
    listing_status?: string | null;
    mcap_cr: number | null;
    mcap_as_of: string | null;
    mcap_source: string;
  };
  events: (OrderRow & { market: Market | null })[];
  /** [day, close, volume] */
  prices: { exchange: string | null; rows: [string, number | null, number | null][] };
  /** the company's order book and valuation on a trailing basis (govorders.orderbook); null: no orders in it */
  metrics?: Metrics | null;
}

/** A company's order book and valuation (govorders.orderbook, rebuilt by every update): money in ₹ crore. */
export interface Metrics {
  as_of: string;
  mcap_cr: number | null;
  mcap_day: string | null;
  /** where the trailing twelve months come from: pdf (the results PDF, checked against BSE) | bse (BSE's four
   *  quarters) | fy (the last full year, when no quarters are in) */
  fin_source: "pdf" | "bse" | "fy" | null;
  fin_basis: string | null;
  fin_end: string | null;
  revenue_cr: number | null;
  pbt_cr: number | null;
  /** the owners' share when known (pat_owners), else the group's whole profit */
  pat_cr: number | null;
  pat_owners: boolean | null;
  ebitda_cr: number | null;
  bs_date: string | null;
  book_value_cr: number | null;
  borrowings_cr: number | null;
  cash_cr: number | null;
  py_revenue_cr: number | null;
  py_fy_end: string | null;
  ob_kind: "stated" | "estimated" | null;
  ob_existing_cr: number | null;
  ob_existing_date: string | null;
  ob_new_cr: number | null;
  ob_new_since: string | null;
  ob_new_count: number | null;
  ob_total_cr: number | null;
  ob_gov_existing_cr: number | null;
  ob_gov_new_cr: number | null;
  ob_co_existing_cr: number | null;
  ob_co_new_cr: number | null;
  ob_years: number | null;
  ob_assumed_pct: number | null;
  n_gov_orders: number | null;
  n_co_orders: number | null;
  stated_cr: number | null;
  stated_as_on: string | null;
  stated_source: string | null;
  stated_text: string | null;
  pe: number | null;
  mcap_pbt: number | null;
  ev_cr: number | null;
  ev_ebitda: number | null;
  pb: number | null;
  margin: number | null;
  ob_x_revenue: number | null;
  ob_x_mcap: number | null;
  fwd_revenue_cr: number | null;
  fwd_pat_cr: number | null;
  fwd_pe: number | null;
  fwd_pb: number | null;
  verdict: "yes" | "no" | "insufficient" | null;
  verdict_missing: string[] | null;
}

export interface OrderBookRow extends Metrics {
  company: { id: number; name: string; nse_symbol: string | null; bse_scrip: string | null; is_sme: boolean };
}

export interface OrderBookPage {
  as_of: string | null;
  branch: "government" | "company" | null;
  thresholds: { ob_x: number; pe_ratio: number; default_years: number; assumed_months: number; stated_max_days: number } | null;
  rows: OrderBookRow[];
}

export interface AwarderRow {
  awarder_id: number;
  key: string;
  name: string;
  kind: string | null;
  registry_ownership: string | null;
  subclass: string | null;
  state: string | null;
  country: string | null;
  verified: boolean;
  sector: string | null;
  events: number;
  disclosed_cr: number;
  companies: number;
  last_date: string | null;
  govt_pct: number | null;
  govt_pct_fi: number | null;
  by_section?: SectionSplit;
}

export interface UnresolvedAwarder {
  name: string;
  events: number;
  disclosed_cr: number;
  companies: number;
  last_date: string | null;
  ownership: string | null;
  class_source: string | null;
}

export interface AwarderDetail {
  awarder: {
    id: number;
    key: string;
    name: string;
    short_name: string | null;
    kind: string;
    ownership: string | null;
    subclass: string | null;
    domicile: string | null;
    state: string | null;
    country: string | null;
    cin: string | null;
    sector: string | null;
    verified: boolean;
    source: string | null;
    notes: string | null;
    aliases: string[];
    parents: { key: string; name: string }[];
    children: { key: string; name: string }[];
    govt_pct_today: number | null;
    govt_pct_fi_today: number | null;
    foreign_govt_pct_today: number | null;
    govt_pct_basis: string | null;
    govt_pct_path: string[];
    holdings: (Holding & { holder_key: string | null })[];
  };
  events: OrderRow[];
}

export interface ReactionPoint {
  key: string;
  company_name: string;
  ist_date: string;
  value_cr: number | null;
  basis: string | null;
  materiality_pct: number | null;
  section: SectionId;
  bucket: string;
  ar_t0: number | null;
  car_0_5: number | null;
  vol_ratio: number | null;
  complete: boolean;
  flags: string[];
}

export interface Reaction {
  points: ReactionPoint[];
  event_study: { bucket: string; label: string; events: number; path: { k: number; mean_ar: number | null; median_ar: number | null; n: number; mean_car: number | null }[] }[];
  buckets: { id: string; label: string; min_pct: number; max_pct: number | null }[];
  summary: { events: number; with_reaction: number; complete: number; mean_car_0_5: number | null; median_car_0_5: number | null; positive_share: number | null };
  method: string;
}

export interface CoverageDay {
  day: string;
  bse: number;
  nse_rss: number;
  nse_pr: number;
  order_tier: number;
  orders: number;
  errors: number;
  events?: number;
}

export interface DataHealth {
  coverage: CoverageDay[];
  pipeline: { status: { tier: string | null; status: string; n: number }[]; decisions: Record<string, number>; versions: Record<string, number> };
  review: { orders: number; duplicates: number; filings: number; [k: string]: unknown };
  dedup: { events: number; both_exchanges: number; with_xbrl: number; median_lag_s: number | null; lag_n: number; items: number };
  documents: { total: number; errors: number; with_ocr: number };
  market: { days: number; first_day: string | null; last_day: string | null; events_with_mcap: number; events_with_market_row: number; complete_reaction: number };
  sources: {
    key: string;
    updated_at: string | null;
    info?: { start?: string | null; through?: string | null; days?: number; entries?: number | null };
  }[];
  jobs: WorkerJob[];
  holidays: string[];
  settings: { govt_threshold_pct: number; ocr: boolean; nse_api: boolean };
}

export interface WorkerJob {
  job: string;
  ok: boolean;
  started: string;
  finished: string;
  seconds: number;
  summary: string;
  runs: number;
  failures: number;
  last_ok: string | null;
}

async function getJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
  if (STATIC) {
    // the published copy: the same API, answered here from the exported data
    const { status, body } = await staticRequest("GET", path);
    if (status !== 200) throw new Error(`${status} ${JSON.stringify((body as { detail?: unknown }).detail ?? "")}`.trim());
    return body as T;
  }
  const r = await fetch(path, { signal, headers: { Accept: "application/json" } });
  if (!r.ok) {
    let detail = "";
    try {
      detail = JSON.stringify((await r.json()).detail ?? "");
    } catch {
      /* not JSON */
    }
    throw new Error(`${r.status} ${r.statusText} ${detail}`.trim());
  }
  return (await r.json()) as T;
}

export const api = {
  meta: (signal?: AbortSignal) => getJSON<Meta>("/api/meta", signal),
  summary: (qs: string, signal?: AbortSignal) => getJSON<Summary>(`/api/stats/summary?${qs}`, signal),
  orders: (qs: string, sort: string, cursor: string | null, signal?: AbortSignal) => {
    const p = new URLSearchParams(qs);
    p.set("sort", sort);
    p.set("limit", "50");
    if (cursor) p.set("cursor", cursor);
    return getJSON<OrdersPage>(`/api/orders?${p.toString()}`, signal);
  },
  order: (key: string, qs: string, signal?: AbortSignal) => {
    const p = new URLSearchParams(qs);
    const keep = new URLSearchParams();
    for (const k of ["threshold", "include_fi"]) {
      const v = p.get(k);
      if (v !== null) keep.set(k, v);
    }
    return getJSON<OrderDetail>(`/api/orders/${encodeURIComponent(key)}?${keep.toString()}`, signal);
  },
  csvUrl: (qs: string, sort: string) => {
    const p = new URLSearchParams(qs);
    p.set("sort", sort);
    return STATIC ? downloadHref("csv", p.toString()) : `/api/orders.csv?${p.toString()}`;
  },
  xlsxUrl: (qs: string, sort: string) => {
    const p = new URLSearchParams(qs);
    p.set("sort", sort);
    return STATIC ? downloadHref("xlsx", p.toString()) : `/api/orders.xlsx?${p.toString()}`;
  },
  companies: (qs: string, sort: string, limit: number, offset: number, signal?: AbortSignal) => {
    const p = new URLSearchParams(qs);
    p.set("sort", sort);
    p.set("limit", String(limit));
    p.set("offset", String(offset));
    return getJSON<{ total: number; items: CompanyRow[] }>(`/api/companies?${p.toString()}`, signal);
  },
  company: (id: number, qs: string, signal?: AbortSignal) => getJSON<CompanyDetail>(`/api/companies/${id}?${qs}`, signal),
  orderbook: (branch: string | null, signal?: AbortSignal) =>
    getJSON<OrderBookPage>(`/api/orderbook${branch ? `?branch=${encodeURIComponent(branch)}` : ""}`, signal),
  awarders: (qs: string, resolved: boolean, limit: number, offset: number, signal?: AbortSignal) => {
    const p = new URLSearchParams(qs);
    p.set("resolved", String(resolved));
    p.set("limit", String(limit));
    p.set("offset", String(offset));
    return getJSON<{ total: number; items: (AwarderRow | UnresolvedAwarder)[] }>(`/api/awarders?${p.toString()}`, signal);
  },
  awarder: (key: string, qs: string, signal?: AbortSignal) => getJSON<AwarderDetail>(`/api/awarders/${encodeURIComponent(key)}?${qs}`, signal),
  reaction: (qs: string, signal?: AbortSignal) => getJSON<Reaction>(`/api/stats/reaction?${qs}`, signal),
  schemes: (qs: string, signal?: AbortSignal) =>
    getJSON<{ fresh: NonNullable<Meta["fresh"]>; items: SchemeRow[] }>(`/api/schemes?${qs}`, signal),
  dataHealth: (days: number, signal?: AbortSignal) => getJSON<DataHealth>(`/api/health/data?days=${days}`, signal),
};
