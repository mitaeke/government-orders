import type { OrderValue, SectionId } from "./api";

const IN = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const IN1 = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 1, minimumFractionDigits: 1 });
const IN2 = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2, minimumFractionDigits: 2 });

/** Crore amount with Indian digit grouping; precision falls as the amount grows. */
export function cr(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  const a = Math.abs(v);
  if (a === 0) return "0";
  if (a < 10) return IN2.format(v);
  if (a < 100) return IN1.format(v);
  return IN.format(v);
}

/** "₹1,234 Cr", or "₹1.26 lakh Cr" from one lakh crore up (hero and tile values). */
export function crLong(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  if (Math.abs(v) >= 100000) return `₹${IN2.format(v / 100000)} lakh Cr`;
  return `₹${cr(v)} Cr`;
}

/** Axis ticks: in full under 10,000, compact above (10K, 20K). */
export function crTick(v: number): string {
  if (Math.abs(v) >= 10000) return `${IN.format(v / 1000)}K`;
  return IN.format(v);
}

export function count(v: number | null | undefined): string {
  if (v === null || v === undefined) return "–";
  return IN.format(v);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function day(iso: string | null | undefined): string {
  if (!iso) return "–";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} ${MONTHS[m - 1]} ${y}`;
}

export function dayShort(iso: string): string {
  const [, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} ${MONTHS[m - 1]}`;
}

export function monthLabel(iso: string): string {
  const [y, m] = iso.slice(0, 10).split("-").map(Number);
  return `${MONTHS[m - 1]} ${y}`;
}

/** Wall-clock time in IST for a UTC timestamp. */
export function istTime(ts: string | null | undefined): string {
  if (!ts) return "";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });
}

export function istDateTime(ts: string | null | undefined): string {
  if (!ts) return "–";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return "–";
  const date = d.toLocaleDateString("en-GB", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric" });
  return `${date}, ${istTime(ts)} IST`;
}

/** Exchange lag (first NSE minus first BSE filing, seconds) in words. */
export function lag(s: number | null | undefined): string {
  if (s === null || s === undefined) return "";
  const a = Math.abs(s);
  const txt =
    a < 60 ? `${Math.round(a)}s` : a < 3600 ? `${Math.round(a / 60)} min` : a < 86400 ? `${(a / 3600).toFixed(1)} h` : `${(a / 86400).toFixed(1)} d`;
  if (a < 1) return "same time";
  return s > 0 ? `NSE ${txt} after BSE` : `NSE ${txt} before BSE`;
}

export const SECTIONS: Record<SectionId, { label: string; short: string; color: string; on: string; blurb: string }> = {
  government: {
    label: "Government",
    short: "Government",
    color: "var(--series-1)",
    on: "var(--on-series-1)",
    blurb: "Central and state governments, PSUs, statutory bodies, and private companies with government holding at or above the threshold",
  },
  private: {
    label: "Other private",
    short: "Private",
    color: "var(--series-2)",
    on: "var(--on-series-2)",
    blurb: "Domestic private awarders below the government-holding threshold",
  },
  international: {
    label: "International",
    short: "International",
    color: "var(--series-3)",
    on: "var(--on-series-3)",
    blurb: "Foreign governments, state-owned companies and private companies",
  },
  mixed: {
    label: "Mixed / unclassified",
    short: "Unclassified",
    color: "var(--series-4)",
    on: "var(--on-series-4)",
    blurb: "Undisclosed or unresolved awarders, and baskets across several awarders",
  },
};

export const SECTION_ORDER: SectionId[] = ["government", "private", "international", "mixed"];

export const SUBCLASS: Record<string, string> = {
  central_govt: "Central government",
  state_govt: "State government",
  local_body: "Local body",
  statutory_body: "Statutory / development body",
  cpse: "Central PSU",
  spse: "State PSU",
  govt_jv: "Government JV",
  psu_bank: "PSU bank / insurer",
  govt_company: "Government company",
  autonomous_body: "Autonomous body",
  government: "Government (level unstated)",
  govt_linked: "Govt-linked private",
  private_company: "Private company",
  cooperative: "Cooperative",
  non_profit: "Non-profit / trust",
  foreign_govt: "Foreign government",
  foreign_soe: "Foreign state-owned company",
  foreign_private: "Foreign private",
  multilateral: "Multilateral",
  basket: "Several awarders (basket)",
  unknown: "Unclassified",
};

export const OWNERSHIP: Record<string, string> = {
  GOVERNMENT: "Government",
  GOVT_LINKED: "Govt-linked (≥ threshold)",
  PRIVATE: "Private",
  UNKNOWN: "Ownership unknown",
};

export const STAGES: Record<string, string> = {
  LOA: "Letter of award",
  LOI: "Letter of intent",
  WORK_ORDER: "Work order",
  PO: "Purchase order",
  CONTRACT: "Contract",
  ADDITIONAL: "Additional / repeat",
  L1: "L1 (lowest bidder)",
  MOU: "MoU",
  EMPANELMENT: "Empanelment",
  RATE_CONTRACT: "Rate contract",
  ORDER_BOOK_UPDATE: "Order-book update",
  AGGREGATE_UPDATE: "Aggregate update",
  TERMINATION: "Termination",
  UNKNOWN: "Unspecified",
};

export const STAGE_SHORT: Record<string, string> = {
  LOA: "LoA",
  LOI: "LoI",
  WORK_ORDER: "WO",
  PO: "PO",
  CONTRACT: "Contract",
  ADDITIONAL: "Repeat",
  L1: "L1",
  MOU: "MoU",
  EMPANELMENT: "Empanel",
  RATE_CONTRACT: "Rate ctr",
  ORDER_BOOK_UPDATE: "Book upd",
  AGGREGATE_UPDATE: "Aggregate",
  TERMINATION: "Terminated",
  UNKNOWN: "–",
};

export function subclassLabel(s: string | null | undefined): string {
  if (!s) return "Unclassified";
  const label = SUBCLASS[s] ?? s.replace(/_/g, " ");
  return label.charAt(0).toUpperCase() + label.slice(1);
}

/** Readable review reason: "value:periodic_per_annum" → "Value: periodic per annum". */
export function reasonLabel(r: string): string {
  const [head, ...rest] = r.split(":");
  const tail = rest.join(":").replace(/_/g, " ");
  const h = head.replace(/_/g, " ");
  return tail ? `${h.charAt(0).toUpperCase()}${h.slice(1)}: ${tail}` : `${h.charAt(0).toUpperCase()}${h.slice(1)}`;
}

export interface ValueText {
  main: string;
  sub: string | null;
  kind: "point" | "band" | "undisclosed";
}

/** How an order's value reads in the table: exact, approximate, banded or undisclosed. */
export function valueText(v: OrderValue): ValueText {
  const basis = v.basis ?? "undisclosed";
  const fx = v.currency && v.currency !== "INR" && v.amount ? fxAmount(v.currency, v.amount) : null;
  if (v.cr_min === null && v.cr === null) {
    return { main: "Undisclosed", sub: v.undisclosed_reason ? v.undisclosed_reason.replace(/_/g, " ") : null, kind: "undisclosed" };
  }
  if (basis === "band" || basis === "range") {
    const hi = v.cr_max === null ? "+" : `–${cr(v.cr_max)}`;
    return { main: `${cr(v.cr_min)}${hi}`, sub: v.band ? `band: ${v.band}` : basis, kind: "band" };
  }
  if (basis === "over") return { main: `> ${cr(v.cr_min)}`, sub: fx, kind: "band" };
  if (basis === "upto") return { main: `≤ ${cr(v.cr_max ?? v.cr_min)}`, sub: fx, kind: "band" };
  const approx = basis === "approx" ? "≈ " : "";
  return { main: `${approx}${cr(v.cr)}`, sub: fx, kind: "point" };
}

export function esc(s: unknown): string {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** "≈ 3.23" → "≈ ₹3.23 Cr"; "1,000–2,500" → "₹1,000–2,500 Cr". */
export function withRupee(main: string): string {
  const m = main.match(/^([≈>≤]\s*)?(.*)$/);
  return `${m?.[1] ?? ""}₹${m?.[2] ?? main} Cr`;
}

/** Foreign amounts in the grouping their readers use: "USD 145 mn", "EUR 274,817". */
export function fxAmount(currency: string, amount: string | number): string {
  const a = Number(amount);
  if (!Number.isFinite(a)) return `${currency} ${amount}`;
  if (Math.abs(a) >= 1e6) return `${currency} ${new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(a / 1e6)} mn`;
  return `${currency} ${new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(a)}`;
}

/** "1 order", "3 orders". */
export function plural(n: number | null | undefined, word: string, many = `${word}s`): string {
  const v = n ?? 0;
  return `${count(v)} ${v === 1 ? word : many}`;
}

export function pct(v: number | null | undefined): string {
  if (v === null || v === undefined) return "–";
  return `${v < 10 ? v.toFixed(1) : Math.round(v)}%`;
}

/** How the awarder reads in a list: the name, or "Undisclosed: <how the filing describes it>". */
export function awarderText(o: { awarder_name: string | null; awarder_descriptor: string | null; awarder_undisclosed: boolean }): string {
  const d = o.awarder_descriptor?.trim().replace(/[.;,:]+$/, "") || null;
  if (o.awarder_undisclosed) return d ? `Undisclosed: ${d}` : "Undisclosed";
  return o.awarder_name ?? d ?? "–";
}

/** A return given as a fraction, signed: 0.0123 → "+1.23%", −0.004 → "−0.40%". */
export function signedPct(f: number | null | undefined, digits = 2): string {
  if (f === null || f === undefined || !Number.isFinite(f)) return "–";
  const v = f * 100;
  if (Math.abs(v) < 0.005) return `0.${"0".repeat(digits)}%`;
  return `${v > 0 ? "+" : "−"}${Math.abs(v).toFixed(digits)}%`;
}

/** Why a price reaction is partial or unreliable. */
export const MARKET_FLAGS: Record<string, string> = {
  time_unknown: "Filing time unknown: T0 assumes after-hours",
  t0_not_trading_day: "No session on the expected reaction day",
  no_prices: "No prices for the stock",
  extreme_return: "A daily move above 35% in the window",
  no_trade_sessions: "Sessions with no trade (counted as 0%)",
  window_incomplete: "Fewer than 6 sessions since the news",
  corporate_action_in_window: "Corporate action (split, bonus, dividend…) in the window",
  short_history: "Under 10 sessions of volume history",
};

export const MCAP_SOURCES: Record<string, string> = {
  nse_mcap: "NSE market-cap file",
  nse_shares: "NSE issue size × close",
  bse_derived: "BSE shares × close",
  scrip_master: "BSE scrip master",
};

/** "Railways", "Kavach" from the meta lists; unknown keys read as words. */
export function tagLabel(list: { id: string; label: string }[] | undefined, key: string | null | undefined): string {
  if (!key || key === "none") return "Unclassified";
  return list?.find((x) => x.id === key)?.label ?? key.replace(/_/g, " ");
}
