// Typed client for the FastAPI backend (govorders.api.app).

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
  [k: string]: unknown;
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
  materiality_pct: number | null;
  needs_review: boolean;
  review_reasons: string[];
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

export interface OrderDetail extends OrderRow {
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

async function getJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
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
    return `/api/orders.csv?${p.toString()}`;
  },
};
