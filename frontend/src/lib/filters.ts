// Dashboard state lives in the URL, so every view can be shared and reloaded as is.
import { useCallback, useEffect, useRef, useState } from "react";
import type { SectionId } from "./api";

export type Tab = "overview" | SectionId;
export const TABS: Tab[] = ["overview", "government", "private", "international", "mixed"];
/** The order book's two branches: government buyers and orders under a government scheme or policy (whoever the
 *  buyer), and every other order (Indian private and all foreign buyers). */
export type Branch = "all" | "government" | "company";
export const BRANCHES: Branch[] = ["all", "government", "company"];

/** 12m: on historical orders, the 12 months before the fresh window (what the Historical tab opens on); elsewhere
 *  no bound, like "all" */
export type DatePreset = "7d" | "30d" | "90d" | "fytd" | "12m" | "all" | "custom";
/** accepted: verified orders; text: verified and those read from a filing's sentences (unverified, marked) */
export type Review = "accepted" | "text" | "all" | "review";
export type Metric = "value" | "count";
/** Fresh: the 90 days of filings up to the newest order (they roll on with every update); historical: before. */
export type Period = "fresh" | "history" | "all";
export const PERIODS: Period[] = ["fresh", "history", "all"];

export interface Filters {
  branch: Branch;
  tab: Tab;
  /** the order period of the analysis pages (Companies, Awarders, Materiality); the two order tabs fix their own */
  period: Period;
  preset: DatePreset;
  fy: string | null;
  date_from: string | null;
  date_to: string | null;
  bands: string[];
  value_min_cr: number | null;
  value_max_cr: number | null;
  include_undisclosed: boolean;
  threshold: number;
  include_fi: boolean;
  end_client: boolean;
  stages: string[];
  inflow_only: boolean;
  exchange: string | null;
  q: string;
  review: Review;
  /** the Historical orders tab's status (it shows orders read from text by default) */
  hreview: Review;
  subclass: string[];
  state: string | null;
  country: string | null;
  sectors: string[];
  schemes: string[];
  materiality_min: number | null; // order value as % of market cap
  materiality_max: number | null;
  company_id: number | null;
  company_name: string | null;
  awarder_id: number | null;
  awarder_name: string | null;
  sort: "date" | "value";
  metric: Metric;
  order: string | null; // key of the order open in the drawer
}

export const DEFAULTS: Filters = {
  branch: "all",
  tab: "overview",
  period: "fresh",
  preset: "12m",
  fy: null,
  date_from: null,
  date_to: null,
  bands: [],
  value_min_cr: null,
  value_max_cr: null,
  include_undisclosed: true,
  threshold: 24,
  include_fi: false,
  end_client: false,
  stages: [],
  inflow_only: true,
  exchange: null,
  q: "",
  review: "accepted",
  hreview: "text",
  subclass: [],
  state: null,
  country: null,
  sectors: [],
  schemes: [],
  materiality_min: null,
  materiality_max: null,
  company_id: null,
  company_name: null,
  awarder_id: null,
  awarder_name: null,
  sort: "date",
  metric: "value",
  order: null,
};

const LIST_KEYS = new Set(["bands", "stages", "subclass", "sectors", "schemes"]);
const NUM_KEYS = new Set(["value_min_cr", "value_max_cr", "threshold", "company_id", "awarder_id", "materiality_min", "materiality_max"]);
const BOOL_KEYS = new Set(["include_undisclosed", "include_fi", "end_client", "inflow_only"]);

export function parseFilters(search: string): Filters {
  const p = new URLSearchParams(search);
  const f: Record<string, unknown> = { ...DEFAULTS };
  for (const [k, def] of Object.entries(DEFAULTS)) {
    const raw = p.get(k);
    if (raw === null) continue;
    if (LIST_KEYS.has(k)) f[k] = raw ? raw.split(",").filter(Boolean) : [];
    else if (NUM_KEYS.has(k)) {
      const n = Number(raw);
      f[k] = Number.isFinite(n) ? n : def;
    } else if (BOOL_KEYS.has(k)) f[k] = raw === "1" || raw === "true";
    else f[k] = raw;
  }
  const out = f as unknown as Filters;
  if (!TABS.includes(out.tab)) out.tab = "overview";
  if (!BRANCHES.includes(out.branch)) out.branch = "all";
  if (!PERIODS.includes(out.period)) out.period = "fresh";
  return out;
}

export function serializeFilters(f: Filters): string {
  const p = new URLSearchParams();
  for (const [k, def] of Object.entries(DEFAULTS)) {
    const v = (f as unknown as Record<string, unknown>)[k];
    if (LIST_KEYS.has(k)) {
      const arr = v as string[];
      if (arr.length) p.set(k, arr.join(","));
    } else if (BOOL_KEYS.has(k)) {
      if (v !== def) p.set(k, v ? "1" : "0");
    } else if (v !== def && v !== null && v !== "") p.set(k, String(v));
  }
  return p.toString();
}

function isoDay(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/** Date bounds for a preset (Indian financial year starts 1 April). */
export function presetRange(preset: DatePreset, today = new Date()): { from: string | null; to: string | null } {
  const t = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const back = (n: number) => {
    const d = new Date(t);
    d.setDate(d.getDate() - (n - 1));
    return isoDay(d);
  };
  switch (preset) {
    case "7d":
      return { from: back(7), to: isoDay(t) };
    case "30d":
      return { from: back(30), to: isoDay(t) };
    case "90d":
      return { from: back(90), to: isoDay(t) };
    case "fytd": {
      const fyStart = t.getMonth() >= 3 ? t.getFullYear() : t.getFullYear() - 1;
      return { from: `${fyStart}-04-01`, to: isoDay(t) };
    }
    default:
      return { from: null, to: null };
  }
}

function yearBefore(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCFullYear(d.getUTCFullYear() - 1);
  return d.toISOString().slice(0, 10);
}

function dayBefore(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}
const later = (a: string | null, b: string) => (a !== null && a > b ? a : b);
const earlier = (a: string | null, b: string) => (a !== null && a < b ? a : b);

export interface QueryOptions {
  withSection?: boolean;
  /** the period to cut the dates to (default: the filters' own) */
  period?: Period;
  /** the first day of the fresh window (meta.fresh.from): without it no period cut is made */
  freshFrom?: string | null;
  /** the status to ask for (default: the filters' own) */
  review?: Review;
}

/** The dates a query covers: the preset or custom range, cut to the period. Relative presets (last 7 days…) mean
 *  nothing among historical orders, so there only a custom range or a financial year narrows them. */
export function periodRange(f: Filters, period: Period, freshFrom: string | null | undefined): { from: string | null; to: string | null } {
  let r = f.preset === "custom" ? { from: f.date_from, to: f.date_to } : presetRange(f.preset);
  if (period === "history" && f.preset !== "custom") {
    // the last 12 months before the fresh window, unless all years are asked for (or a financial year)
    r = { from: f.preset === "12m" && freshFrom && !f.fy ? yearBefore(freshFrom) : null, to: null };
  }
  if (freshFrom) {
    if (period === "fresh") r = { from: later(r.from, freshFrom), to: r.to };
    else if (period === "history") r = { from: r.from, to: earlier(r.to, dayBefore(freshFrom)) };
  }
  return r;
}

/** Query string for the API: the filters that scope data (not view state such as sort or tab). */
export function apiQuery(f: Filters, opts: QueryOptions = {}): string {
  const p = new URLSearchParams();
  const withSection = opts.withSection ?? true;
  if (f.branch !== "all") p.set("branch", f.branch);
  if (withSection && f.tab !== "overview") p.set("section", f.tab);
  const r = periodRange(f, opts.period ?? f.period, opts.freshFrom);
  if (r.from) p.set("date_from", r.from);
  if (r.to) p.set("date_to", r.to);
  if (f.fy) p.set("fy", f.fy);
  if (f.bands.length) p.set("bands", f.bands.join(","));
  if (f.value_min_cr !== null) p.set("value_min_cr", String(f.value_min_cr));
  if (f.value_max_cr !== null) p.set("value_max_cr", String(f.value_max_cr));
  if (!f.include_undisclosed) p.set("include_undisclosed", "false");
  if (f.threshold !== DEFAULTS.threshold) p.set("threshold", String(f.threshold));
  if (f.include_fi) p.set("include_fi", "true");
  if (f.end_client) p.set("end_client", "true");
  if (f.stages.length) p.set("stages", f.stages.join(","));
  if (f.inflow_only) p.set("inflow_only", "true");
  if (f.exchange) p.set("exchange", f.exchange);
  if (f.q.trim()) p.set("q", f.q.trim());
  const review = opts.review ?? f.review;
  if (review !== "accepted") p.set("review", review);
  if (f.subclass.length) p.set("subclass", f.subclass.join(","));
  if (f.state) p.set("state", f.state);
  if (f.country) p.set("country", f.country);
  if (f.sectors.length) p.set("sector", f.sectors.join(","));
  if (f.schemes.length) p.set("scheme", f.schemes.join(","));
  if (f.materiality_min !== null) p.set("materiality_min", String(f.materiality_min));
  if (f.materiality_max !== null) p.set("materiality_max", String(f.materiality_max));
  if (f.company_id !== null) p.set("company_id", String(f.company_id));
  if (f.awarder_id !== null) p.set("awarder_id", String(f.awarder_id));
  return p.toString();
}

/** The filter query plus any keys of the page's own (a selected company, a list view…) already in the URL. */
function withForeignKeys(qs: string): string {
  const out = new URLSearchParams(qs);
  const cur = new URLSearchParams(window.location.search);
  cur.forEach((v, k) => {
    if (!(k in DEFAULTS) && !out.has(k)) out.set(k, v);
  });
  return out.toString();
}

/** URL-backed filter state. `push` adds a history entry (tab changes); other edits replace it. */
export function useFilters(): [Filters, (patch: Partial<Filters>, opts?: { push?: boolean }) => void] {
  const [filters, setFilters] = useState<Filters>(() => parseFilters(window.location.search));
  const current = useRef(filters);

  useEffect(() => {
    const onPop = () => {
      current.current = parseFilters(window.location.search);
      setFilters(current.current);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const update = useCallback((patch: Partial<Filters>, opts: { push?: boolean } = {}) => {
    const next = { ...current.current, ...patch };
    current.current = next;
    const qs = withForeignKeys(serializeFilters(next));
    const url = `${window.location.pathname}${qs ? `?${qs}` : ""}`;
    if (opts.push) window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
    setFilters(next);
  }, []);

  return [filters, update];
}
