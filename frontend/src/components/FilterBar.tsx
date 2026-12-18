import { useEffect, useState } from "react";
import type { Meta, Summary } from "../lib/api";
import { STAGES, subclassLabel, tagLabel } from "../lib/format";
import { DEFAULTS, periodRange, type DatePreset, type Filters, type Period } from "../lib/filters";
import { SizeFilter } from "./SizeFilter";
import { Segmented, Toggle } from "./ui";

// inside the fresh window (90 days up to the newest order): "All" is the whole window
const FRESH_PRESETS: { id: DatePreset; label: string; title?: string }[] = [
  { id: "7d", label: "7D" },
  { id: "30d", label: "30D" },
  { id: "all", label: "All 90 days", title: "The whole fresh window" },
  { id: "custom", label: "Custom" },
];
// historical orders: the year before the fresh window first (all years are one click away); a financial year or
// your own dates narrow them
const HISTORY_PRESETS: { id: DatePreset; label: string; title?: string }[] = [
  { id: "12m", label: "Last 12 months", title: "The 12 months before the fresh window" },
  { id: "all", label: "All years", title: "Every year read so far (loads more data)" },
  { id: "custom", label: "Custom dates" },
];
const PERIOD_OPTIONS: { id: Period; label: string; title: string }[] = [
  { id: "fresh", label: "Fresh · 90 days", title: "Orders of the 90 days up to the newest one" },
  { id: "history", label: "Historical", title: "Orders before the fresh window, back to the oldest day read" },
  { id: "all", label: "All time", title: "Fresh and historical orders together" },
];
const REVIEW_OPTIONS = [
  { id: "accepted", label: "Verified" },
  { id: "text", label: "Verified + read from text" },
  { id: "all", label: "All, with held for review" },
  { id: "review", label: "Held for review only" },
];

/** Which date controls the bar shows: the fresh tab's window, the historical tab's years, or a period choice. */
export type PeriodMode = "fresh" | "history" | "choose";

function Select(props: { label: string; value: string; onChange: (v: string) => void; options: { id: string; label: string }[]; title?: string }) {
  return (
    <label className="inline-flex items-center gap-1.5 text-xs text-ink-2" title={props.title}>
      {props.label}
      <select className="rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink" value={props.value} onChange={(e) => props.onChange(e.target.value)}>
        {props.options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

/** The last day of a financial year ("FY27" ends on 31 March 2027). */
function fyEnd(fy: string): string {
  const n = Number(fy.replace(/\D/g, ""));
  return Number.isFinite(n) ? `20${String(n).padStart(2, "0")}-03-31` : "9999-12-31";
}

/** One filter block above everything it scopes: every chart, tile and the table re-render
 * against the same slice. */
export function FilterBar({
  filters,
  update,
  meta,
  summary,
  mode = "choose",
}: {
  filters: Filters;
  update: (p: Partial<Filters>) => void;
  meta?: Meta;
  summary?: Summary;
  mode?: PeriodMode;
}) {
  const [q, setQ] = useState(filters.q);
  useEffect(() => setQ(filters.q), [filters.q]);
  useEffect(() => {
    const t = setTimeout(() => {
      if (q !== filters.q) update({ q });
    }, 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);

  const stageValue = filters.stages.length === 1 ? filters.stages[0] : filters.inflow_only ? "__inflow" : "__all";
  const period: Period = mode === "fresh" ? "fresh" : mode === "history" ? "history" : filters.period;
  const freshFrom = meta?.fresh?.from ?? null;
  const range = periodRange(filters, period, freshFrom);
  const presets = period === "fresh" ? FRESH_PRESETS : HISTORY_PRESETS;
  const presetValue = presets.some((x) => x.id === filters.preset) ? filters.preset : "all";
  const reviewKey = mode === "history" ? "hreview" : "review";
  const fys = (meta?.fys ?? []).filter((fy) => period !== "fresh" || !freshFrom || fyEnd(fy) >= freshFrom);

  const facets: { key: string; label: string; clear: Partial<Filters> }[] = [];
  if (filters.company_id !== null) facets.push({ key: "co", label: `Company: ${filters.company_name ?? filters.company_id}`, clear: { company_id: null, company_name: null } });
  if (filters.awarder_id !== null) facets.push({ key: "aw", label: `Awarder: ${filters.awarder_name ?? filters.awarder_id}`, clear: { awarder_id: null, awarder_name: null } });
  if (filters.state) facets.push({ key: "st", label: `State: ${filters.state}`, clear: { state: null } });
  if (filters.country) facets.push({ key: "ct", label: `Country: ${filters.country}`, clear: { country: null } });
  for (const s of filters.subclass) facets.push({ key: `sc:${s}`, label: `Type: ${subclassLabel(s)}`, clear: { subclass: filters.subclass.filter((x) => x !== s) } });
  if (filters.sectors.length > 1)
    for (const s of filters.sectors) facets.push({ key: `se:${s}`, label: `Sector: ${tagLabel(meta?.sectors, s)}`, clear: { sectors: filters.sectors.filter((x) => x !== s) } });
  if (filters.schemes.length > 1)
    for (const s of filters.schemes) facets.push({ key: `sh:${s}`, label: `Scheme: ${tagLabel(meta?.schemes, s)}`, clear: { schemes: filters.schemes.filter((x) => x !== s) } });
  if (filters.materiality_max !== null)
    facets.push({
      key: "mat",
      label: `Materiality: ${filters.materiality_min ?? 0}–${filters.materiality_max}% of market cap`,
      clear: { materiality_min: null, materiality_max: null },
    });

  const changed =
    facets.length > 0 ||
    filters.preset !== DEFAULTS.preset ||
    filters.bands.length > 0 ||
    filters.value_min_cr !== null ||
    filters.value_max_cr !== null ||
    !filters.include_undisclosed ||
    filters.threshold !== DEFAULTS.threshold ||
    filters.include_fi ||
    filters.end_client ||
    filters.stages.length > 0 ||
    !filters.inflow_only ||
    filters.exchange !== null ||
    filters.q !== "" ||
    filters.review !== DEFAULTS.review ||
    filters.hreview !== DEFAULTS.hreview ||
    filters.fy !== null ||
    filters.sectors.length > 0 ||
    filters.schemes.length > 0 ||
    filters.materiality_min !== null ||
    filters.materiality_max !== null;

  // one value in a select; several (picked from the charts) read as a count, removable as chips below
  const many = (n: number) => (n > 1 ? [{ id: "__many", label: `${n} selected` }] : []);
  const pick = (list: string[]) => (list.length === 1 ? list[0] : list.length > 1 ? "__many" : "");

  return (
    <div className="space-y-3 rounded-xl border border-line bg-surface p-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        {mode === "choose" && (
          <Segmented label="Period" value={filters.period} options={PERIOD_OPTIONS} onChange={(p) => update({ period: p as Period, preset: "all", date_from: null, date_to: null })} />
        )}
        <Segmented
          label="Date range"
          value={presetValue}
          options={presets}
          onChange={(p) => update(p === "custom" ? { preset: p, date_from: range.from, date_to: range.to } : { preset: p, date_from: null, date_to: null })}
        />
        {period !== "fresh" && fys.length > 0 && (
          <Select
            label="Financial year"
            value={filters.fy ?? ""}
            title="April to March: FY27 is April 2026 to March 2027"
            onChange={(v) => update({ fy: v || null })}
            options={[{ id: "", label: "Any" }, ...[...fys].reverse().map((fy) => ({ id: fy, label: fy }))]}
          />
        )}
        {filters.preset === "custom" && (
          <span className="inline-flex items-center gap-1 text-xs text-ink-2">
            <input
              type="date"
              aria-label="From date"
              className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-xs text-ink"
              value={filters.date_from ?? ""}
              min={meta?.date_range.min ?? undefined}
              onChange={(e) => update({ date_from: e.target.value || null })}
            />
            –
            <input
              type="date"
              aria-label="To date"
              className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-xs text-ink"
              value={filters.date_to ?? ""}
              max={meta?.date_range.max ?? undefined}
              onChange={(e) => update({ date_to: e.target.value || null })}
            />
          </span>
        )}
        <Select
          label="Stage"
          value={stageValue}
          title="Inflow stages: letters of award, work and purchase orders, contracts, repeat orders. L1, MoUs, empanelments, rate contracts and order-book updates are not inflow."
          onChange={(v) =>
            v === "__inflow" ? update({ stages: [], inflow_only: true }) : v === "__all" ? update({ stages: [], inflow_only: false }) : update({ stages: [v], inflow_only: false })
          }
          options={[
            { id: "__inflow", label: "Order inflow (LoA, WO, PO…)" },
            { id: "__all", label: "All stages (incl. L1, MoU…)" },
            ...(meta?.stages ?? []).map((s) => ({ id: s, label: STAGES[s] ?? s })),
          ]}
        />
        <Select
          label="Exchange"
          value={filters.exchange ?? ""}
          onChange={(v) => update({ exchange: v || null })}
          options={[
            { id: "", label: "Any" },
            { id: "both", label: "Filed on both" },
            { id: "bse_only", label: "BSE only" },
            { id: "nse_only", label: "NSE only" },
          ]}
        />
        <Select
          label="Status"
          value={filters[reviewKey]}
          title="Verified orders passed every evidence check. Orders read from text (value or buyer only from the filing's sentences) and orders held for review are shown only when asked for, and are marked."
          onChange={(v) => update({ [reviewKey]: v as Filters["review"] })}
          options={REVIEW_OPTIONS}
        />
        <label className="ml-auto inline-flex min-w-[200px] flex-1 items-center sm:flex-none">
          <span className="sr-only">Search company, awarder or headline</span>
          <input
            type="search"
            placeholder="Search company, awarder, headline"
            className="w-full rounded-md border border-line bg-surface px-2.5 py-1 text-xs text-ink placeholder:text-ink-2 sm:w-64"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Select
          label="Sector"
          value={pick(filters.sectors)}
          title="Tagged from the order's nature, headline, awarder and letter text by keyword rules"
          onChange={(v) => v !== "__many" && update({ sectors: v ? [v] : [] })}
          options={[{ id: "", label: "Any" }, ...many(filters.sectors.length), ...(meta?.sectors ?? []), { id: "none", label: "Unclassified" }]}
        />
        <Select
          label="Scheme"
          value={pick(filters.schemes)}
          title="Orders whose filing names a government scheme or mission"
          onChange={(v) => v !== "__many" && update({ schemes: v ? [v] : [] })}
          options={[{ id: "", label: "Any" }, ...many(filters.schemes.length), ...(meta?.schemes ?? [])]}
        />
        <Select
          label="Materiality"
          value={filters.materiality_max !== null ? "__range" : filters.materiality_min !== null ? String(filters.materiality_min) : ""}
          title="Order value as a share of the company's market cap at the close before the news"
          onChange={(v) => v !== "__range" && update({ materiality_min: v ? Number(v) : null, materiality_max: null })}
          options={[
            { id: "", label: "Any" },
            ...(filters.materiality_max !== null ? [{ id: "__range", label: `${filters.materiality_min ?? 0}–${filters.materiality_max}%` }] : []),
            { id: "1", label: "≥ 1% of market cap" },
            { id: "5", label: "≥ 5% of market cap" },
            { id: "20", label: "≥ 20% of market cap" },
          ]}
        />
      </div>

      <SizeFilter filters={filters} update={update} summary={summary} />

      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 border-t border-line pt-3">
        <label className="inline-flex items-center gap-1.5 text-xs text-ink" title="A private company counts as a government awarder when governments and PSUs together hold at least this share">
          Govt-linked at ≥
          <select
            className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-xs"
            value={filters.threshold}
            onChange={(e) => update({ threshold: Number(e.target.value) })}
          >
            {[10, 20, 24, 26, 33, 40, 49, 51].map((t) => (
              <option key={t} value={t}>
                {t}%
              </option>
            ))}
          </select>
          government holding
        </label>
        <Toggle
          checked={filters.include_fi}
          onChange={(v) => update({ include_fi: v })}
          label="Count LIC / bank / insurer stakes as government"
          hint="Portfolio stakes of state-owned financial investors are excluded by default"
        />
        <Toggle
          checked={filters.end_client}
          onChange={(v) => update({ end_client: v })}
          label="Count sub-contracts for a government end client"
          hint="A private main contractor's order for, say, an NHAI project moves to Government"
        />
        {changed && (
          <button
            type="button"
            className="ml-auto rounded-md px-2 py-1 text-xs text-ink-2 underline-offset-2 hover:underline"
            onClick={() =>
              update({
                ...DEFAULTS,
                tab: filters.tab,
                sort: filters.sort,
                metric: filters.metric,
                order: null,
              })
            }
          >
            Reset filters
          </button>
        )}
      </div>

      {facets.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {facets.map((f) => (
            <button
              key={f.key}
              type="button"
              onClick={() => update(f.clear)}
              className="inline-flex items-center gap-1 rounded-full border border-line bg-hover px-2.5 py-0.5 text-xs text-ink hover:border-ink-2"
              aria-label={`Remove filter ${f.label}`}
            >
              {f.label}
              <span aria-hidden className="text-ink-2">
                ×
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
