import { STATIC, staticRequest } from "../static/client";
// Client for the review API (govorders.api.review).  Reads are open; writes carry the admin token,
// which is kept for this browser tab only (sessionStorage).

export interface ReasonOut {
  code: string;
  family: string;
  label: string;
}

export interface QueueEvent {
  key: string;
  company_name: string;
  ist_date: string;
  first_disseminated_at: string | null;
  headline: string | null;
  value: { basis: string | null; currency: string | null; amount: string | null; amount_high: string | null; inr_sort: number | null; level: number | null };
  awarder_name: string | null;
  awarder_descriptor: string | null;
  awarder_undisclosed: boolean;
  ownership: string | null;
  domicile: string | null;
  stage: string | null;
  on_bse: boolean;
  on_nse: boolean;
  has_xbrl: boolean;
  n_members: number;
  reasons: ReasonOut[];
  possible_duplicates: number;
}

export interface DupPair {
  rule: string | null;
  features: Record<string, unknown> | null;
  keys: [string, string];
  a: QueueEvent;
  b: QueueEvent;
}

export interface QueueFiling {
  announcement_id: number;
  exchange: string;
  exch_id: string;
  company_name: string;
  ist_date: string;
  disseminated_at: string | null;
  subject: string | null;
  headline: string | null;
  url: string | null;
  is_xbrl: boolean;
  decision: string | null;
  decision_kind: string | null;
  status: string | null;
  error: string | null;
  reasons: string[];
  stage: string | null;
}

export interface Queue<T> {
  kind: string;
  total: number;
  offset: number;
  items: T[];
}

export interface ReviewStats {
  orders: number;
  events_total: number;
  duplicates: number;
  filings: number;
  by_reason: { family: string; label: string; events: number }[];
  by_kind: { kind: string; label: string; events: number }[];
}

export interface AuditEntry {
  id: number;
  at: string;
  actor: string;
  action: string;
  target: string;
  detail: Record<string, unknown> | null;
}

export interface Override {
  id: number;
  announcement_id: number;
  item_index: number;
  group: string;
  value: Record<string, unknown>;
  note: string | null;
  actor: string | null;
  at: string | null;
}

export interface LinkRow {
  id: number;
  kind: "must" | "cannot";
  a: [number, number];
  b: [number, number];
  note: string | null;
  actor: string | null;
  at: string | null;
}

export interface RegistryHit {
  key: string;
  name: string;
  kind: string;
  domicile: string;
  ownership: string;
  subclass: string;
  govt_pct: number | null;
  state: string | null;
  country: string | null;
  aliases: string[];
  parent: string | null;
}

export interface ActionResult {
  ok: boolean;
  seconds: number;
  events: number;
  key?: string | null;
  needs_review?: boolean | null;
}

export interface ValueIn {
  basis: string;
  currency?: string;
  unit?: string;
  amount?: string;
  amount_high?: string;
  amount_inr_stated?: string;
  inr_stated_unit?: string;
  gst?: string | null;
  undisclosed_reason?: string;
}

export interface AwarderIn {
  name?: string;
  unit?: string;
  undisclosed?: boolean;
  descriptor?: string;
  end_client?: string;
  key?: string;
  class?: { domicile: string; ownership: string; subclass?: string; govt_pct?: number };
}

export interface FixIn {
  value?: ValueIn;
  awarder?: AwarderIn;
  stage?: { stage: string };
  accept?: boolean;
  note?: string;
}

const TOKEN = "ow-admin-token";
const NAME = "ow-reviewer";

export const credentials = {
  token(): string {
    try {
      return sessionStorage.getItem(TOKEN) ?? "";
    } catch {
      return "";
    }
  },
  name(): string {
    try {
      return localStorage.getItem(NAME) ?? "";
    } catch {
      return "";
    }
  },
  set(token: string, name: string) {
    try {
      if (token) sessionStorage.setItem(TOKEN, token);
      else sessionStorage.removeItem(TOKEN);
      if (name) localStorage.setItem(NAME, name);
    } catch {
      /* storage unavailable */
    }
  },
};

function headers(json = false): HeadersInit {
  const h: Record<string, string> = { Accept: "application/json" };
  const t = credentials.token();
  if (t) h.Authorization = `Bearer ${t}`;
  const n = credentials.name();
  if (n) h["X-Reviewer"] = n;
  if (json) h["Content-Type"] = "application/json";
  return h;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function call<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  if (STATIC) {
    // the published copy: read-only, answered here from the exported data
    const res = await staticRequest(method, path);
    if (res.status !== 200) {
      const d = (res.body as { detail?: unknown }).detail;
      throw new ApiError(res.status, typeof d === "string" ? d : JSON.stringify(d));
    }
    return res.body as T;
  }
  const r = await fetch(path, { method, signal, headers: headers(body !== undefined), body: body === undefined ? undefined : JSON.stringify(body) });
  if (!r.ok) {
    let detail = r.statusText;
    try {
      const j = await r.json();
      detail = typeof j.detail === "string" ? j.detail : Array.isArray(j.detail) ? j.detail.map((d: { msg?: string }) => d.msg).join("; ") : JSON.stringify(j.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(r.status, detail);
  }
  return (await r.json()) as T;
}

const enc = encodeURIComponent;

export const review = {
  status: (signal?: AbortSignal) => call<{ enabled: boolean; authorized: boolean }>("GET", "/api/review/status", undefined, signal),
  stats: (signal?: AbortSignal) => call<ReviewStats>("GET", "/api/review/stats", undefined, signal),
  queue: <T>(kind: string, params: { reason?: string; q?: string; offset?: number; limit?: number }, signal?: AbortSignal) => {
    const p = new URLSearchParams({ kind });
    if (params.reason) p.set("reason", params.reason);
    if (params.q) p.set("q", params.q);
    if (params.offset) p.set("offset", String(params.offset));
    p.set("limit", String(params.limit ?? 50));
    return call<Queue<T>>("GET", `/api/review/queue?${p}`, undefined, signal);
  },
  audit: (offset = 0, signal?: AbortSignal) => call<{ total: number; items: AuditEntry[] }>("GET", `/api/review/audit?limit=100&offset=${offset}`, undefined, signal),
  decisions: (key: string, signal?: AbortSignal) => call<{ overrides: Override[]; links: LinkRow[] }>("GET", `/api/review/orders/${enc(key)}/decisions`, undefined, signal),
  awarders: (q: string, signal?: AbortSignal) => call<{ items: RegistryHit[] }>("GET", `/api/review/awarders?q=${enc(q)}`, undefined, signal),
  accept: (key: string, note?: string) => call<ActionResult>("POST", `/api/review/orders/${enc(key)}/accept`, { note: note || null }),
  fix: (key: string, body: FixIn) => call<ActionResult>("POST", `/api/review/orders/${enc(key)}/fix`, body),
  exclude: (key: string, reason: string, note?: string) => call<ActionResult>("POST", `/api/review/orders/${enc(key)}/exclude`, { reason, note: note || null }),
  decideFiling: (annId: number, body: { decision: "order" | "not_order" } & Omit<FixIn, "accept">) =>
    call<ActionResult>("POST", `/api/review/filings/${annId}/decision`, body),
  link: (a: string, b: string, same: boolean, note?: string) => call<ActionResult>("POST", "/api/review/links", { a, b, same, note: note || null }),
  undoOverride: (id: number) => call<ActionResult>("DELETE", `/api/review/overrides/${id}`),
  undoLink: (id: number) => call<ActionResult>("DELETE", `/api/review/links/${id}`),
};
