import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, type ReactNode } from "react";
import { api, type Meta } from "../lib/api";
import { apiQuery, useFilters, type Filters, type Period, type Tab } from "../lib/filters";
import { SECTION_ORDER, SECTIONS } from "../lib/format";
import type { Page } from "../lib/router";
import { AppHeader } from "./AppHeader";
import { BranchSwitch } from "./BranchSwitch";
import { FilterBar, type PeriodMode } from "./FilterBar";
import { OrderDrawer } from "./OrderDrawer";
import { TabGuide } from "./TabGuide";
import { Swatch } from "./ui";

export type Update = (patch: Partial<Filters>, opts?: { push?: boolean }) => void;

export interface Scope {
  filters: Filters;
  update: Update;
  /** the API query for the filters, section included, cut to the page's period */
  qs: string;
  meta?: Meta;
  period: Period;
}

/** Section switch for pages without the dashboard's tab row: same URL key (`tab`), same colours. */
function SectionSwitch({ value, onChange }: { value: Tab; onChange: (t: Tab) => void }) {
  const opts: { id: Tab; label: string; color?: string }[] = [
    { id: "overview", label: "All sections" },
    ...SECTION_ORDER.map((s) => ({ id: s as Tab, label: SECTIONS[s].label, color: SECTIONS[s].color })),
  ];
  return (
    <div role="radiogroup" aria-label="Awarder section" className="inline-flex flex-wrap rounded-lg border border-line bg-surface p-0.5">
      {opts.map((o) => (
        <button
          key={o.id}
          type="button"
          role="radio"
          aria-checked={value === o.id}
          onClick={() => onChange(o.id)}
          className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs ${value === o.id ? "bg-ink text-surface" : "text-ink-2 hover:bg-hover"}`}
        >
          {o.color && <Swatch color={o.color} />}
          {o.label}
        </button>
      ))}
    </div>
  );
}

/**
 * A page scoped by the dashboard's order filters: the same filter bar, a section switch, and the
 * order drawer.  The filters travel with the reader between these pages (see `navigate`).
 */
export function ScopedPage({
  page,
  title,
  blurb,
  children,
  mode = "choose",
}: {
  page: Page;
  title: string;
  blurb: ReactNode;
  children: (scope: Scope) => ReactNode;
  mode?: PeriodMode;
}) {
  const [filters, update] = useFilters();
  const meta = useQuery({ queryKey: ["meta"], queryFn: ({ signal }) => api.meta(signal), staleTime: 5 * 60_000 });
  const period: Period = mode === "fresh" ? "fresh" : mode === "history" ? "history" : filters.period;
  // the period's dates need the fresh window from meta: no query goes out before it is known
  const qs = apiQuery(filters, { period, freshFrom: meta.data?.fresh?.from, review: mode === "history" ? filters.hreview : undefined });
  const closeDrawer = useCallback(() => update({ order: null }), [update]);
  return (
    <>
      <AppHeader page={page} subtitle={blurb} />
      <main className="mx-auto max-w-[1400px] space-y-4 px-4 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-ink">{title}</h2>
          <div className="flex flex-wrap items-center gap-2">
            <BranchSwitch filters={filters} update={update} />
            <SectionSwitch value={filters.tab} onChange={(t) => update({ tab: t, subclass: [], order: null }, { push: true })} />
          </div>
        </div>
        <TabGuide page={page} />
        <FilterBar filters={filters} update={update} meta={meta.data} mode={mode} />
        {meta.data ? (
          children({ filters, update, qs, meta: meta.data, period })
        ) : meta.isError ? (
          <p className="text-sm text-[color:var(--status-critical)]">Could not load the data: {String(meta.error)}</p>
        ) : (
          <p className="py-12 text-center text-xs text-ink-2">Loading…</p>
        )}
      </main>
      {filters.order && <OrderDrawer orderKey={filters.order} qs={qs} onClose={closeDrawer} />}
    </>
  );
}

/** Previous / next for offset-paged lists. */
export function Pager({ total, offset, limit, onChange }: { total: number; offset: number; limit: number; onChange: (offset: number) => void }) {
  if (total <= limit) return null;
  return (
    <div className="flex items-center justify-end gap-2 pt-3 text-xs text-ink-2">
      <span className="tnum">
        {offset + 1}–{Math.min(offset + limit, total)} of {total}
      </span>
      <button
        type="button"
        disabled={offset === 0}
        onClick={() => onChange(Math.max(0, offset - limit))}
        className="rounded-md border border-line px-2 py-0.5 text-ink enabled:hover:bg-hover disabled:opacity-40"
      >
        Previous
      </button>
      <button
        type="button"
        disabled={offset + limit >= total}
        onClick={() => onChange(offset + limit)}
        className="rounded-md border border-line px-2 py-0.5 text-ink enabled:hover:bg-hover disabled:opacity-40"
      >
        Next
      </button>
    </div>
  );
}

/** A side panel over the page (company, awarder): Escape and the backdrop close it. */
export function SidePanel({ label, title, sub, onClose, children }: { label: string; title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // an order opened from the panel sits on top: Escape closes that first
      if (e.key === "Escape" && !document.querySelector('[role="dialog"][aria-label="Order details"]')) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-30 flex justify-end" role="dialog" aria-modal="true" aria-label={label}>
      <button type="button" aria-label="Close panel" tabIndex={-1} className="absolute inset-0 cursor-default bg-black/30" onClick={onClose} />
      <div className="relative flex h-full w-full max-w-2xl flex-col overflow-y-auto bg-surface shadow-2xl">
        <div className="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-line bg-surface px-5 py-4">
          <div className="min-w-0">
            <h2 className="text-base font-semibold text-ink">{title}</h2>
            {sub && <div className="mt-0.5 text-xs text-ink-2">{sub}</div>}
          </div>
          <button type="button" autoFocus onClick={onClose} className="rounded-md border border-line px-2 py-1 text-xs text-ink hover:bg-hover">
            Close
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
