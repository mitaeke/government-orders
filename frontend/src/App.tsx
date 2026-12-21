import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useCallback } from "react";
import { AppHeader } from "./components/AppHeader";
import { BranchSwitch } from "./components/BranchSwitch";
import { FilterBar } from "./components/FilterBar";
import { OrderDrawer } from "./components/OrderDrawer";
import { OrdersTable } from "./components/OrdersTable";
import { TabGuide } from "./components/TabGuide";
import { api, type Meta, type Summary } from "./lib/api";
import { apiQuery, useFilters, type Filters, type Tab } from "./lib/filters";
import { count, day, SECTION_ORDER, SECTIONS } from "./lib/format";
import { usePage } from "./lib/router";
import { Dashboard } from "./pages/Dashboard";
import { HistoryCoverage, SchemesSinceInception } from "./pages/History";

function SectionTabs({ filters, update, s }: { filters: Filters; update: (p: Partial<Filters>, o?: { push?: boolean }) => void; s?: Summary }) {
  const tabs: { id: Tab; label: string; n?: number; color?: string }[] = [
    { id: "overview", label: "Overview", n: s?.sections.reduce((a, x) => a + x.events, 0) },
    ...SECTION_ORDER.map((id) => ({ id, label: SECTIONS[id].label, n: s?.sections.find((x) => x.section === id)?.events, color: SECTIONS[id].color })),
  ];
  return (
    <nav className="mx-auto flex max-w-[1400px] gap-1 overflow-x-auto px-4" aria-label="Sections">
      {tabs.map((t) => {
        const on = filters.tab === t.id;
        return (
          <button
            key={t.id}
            type="button"
            aria-current={on ? "page" : undefined}
            onClick={() => update({ tab: t.id, subclass: [], order: null }, { push: true })}
            className={`-mb-px inline-flex items-center gap-2 whitespace-nowrap border-b-2 px-3 py-2 text-sm ${on ? "border-ink font-medium text-ink" : "border-transparent text-ink-2 hover:text-ink"}`}
          >
            {t.color && <span aria-hidden className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: t.color }} />}
            {t.label}
            {t.n !== undefined && <span className="tnum rounded-full bg-hover px-1.5 text-[11px] text-ink-2">{count(t.n)}</span>}
          </button>
        );
      })}
    </nav>
  );
}

function freshLine(meta?: Meta): string {
  const f = meta?.fresh;
  return f?.from && f.through ? `${day(f.from)} – ${day(f.through)}` : "";
}

/** The two order tabs: Fresh orders (the fresh window) and Historical orders (before it), the same dashboard over
 *  their own period; the historical one adds the schemes since inception and shows orders read from text. */
function OrdersPage({ page }: { page: "dashboard" | "history" }) {
  const history = page === "history";
  const [filters, update] = useFilters();
  const meta = useQuery({ queryKey: ["meta"], queryFn: ({ signal }) => api.meta(signal), staleTime: 5 * 60_000 });
  const freshFrom = meta.data?.fresh?.from ?? null;
  const qs = apiQuery(filters, { period: history ? "history" : "fresh", freshFrom, review: history ? filters.hreview : undefined });
  const ready = meta.data !== undefined;
  const summary = useQuery({
    queryKey: ["summary", qs],
    queryFn: ({ signal }) => api.summary(qs, signal),
    placeholderData: keepPreviousData,
    enabled: ready,
  });
  const closeDrawer = useCallback(() => update({ order: null }), [update]);

  const s = summary.data;
  const window = freshLine(meta.data);
  const subtitle = history ? (
    <>
      Orders disclosed before the fresh window{freshFrom ? ` (before ${day(freshFrom)})` : ""}, back to the oldest day read from BSE's archive, with every scheme's
      orders since it began
    </>
  ) : (
    <>
      New order wins disclosed by BSE- and NSE-listed companies, each counted once across both exchanges
      {window ? ` · the 90 days up to the newest order: ${window}` : ""}
    </>
  );

  return (
    <>
      <AppHeader page={page} subtitle={subtitle}>
        <div className="mx-auto max-w-[1400px] px-4 pb-2">
          <BranchSwitch filters={filters} update={update} />
        </div>
        <SectionTabs filters={filters} update={update} s={s} />
      </AppHeader>

      <main className="mx-auto max-w-[1400px] space-y-4 px-4 py-4">
        <TabGuide page={page} />
        {history && <HistoryCoverage meta={meta.data} />}
        <FilterBar filters={filters} update={update} meta={meta.data} summary={s} mode={history ? "history" : "fresh"} />
        {filters.tab !== "overview" && <p className="text-xs text-ink-2">{SECTIONS[filters.tab].blurb}.</p>}
        {(meta.isError || summary.isError) && (
          <p className="rounded-lg border border-[color:var(--status-critical)] bg-surface p-3 text-sm text-ink">
            Could not load the data: {String(meta.error ?? summary.error)}
          </p>
        )}
        {history && ready && <SchemesSinceInception filters={filters} update={update} meta={meta.data!} />}
        {s ? (
          <div className={`transition-opacity ${summary.isPlaceholderData ? "opacity-60" : ""}`}>
            <Dashboard s={s} filters={filters} update={update} qs={qs} meta={meta.data} />
          </div>
        ) : (
          !summary.isError && !meta.isError && <p className="py-20 text-center text-sm text-ink-2">Loading…</p>
        )}
        {ready && <OrdersTable filters={filters} qs={qs} update={update} showSection={filters.tab === "overview"} />}
        <footer className="space-y-1 pb-8 pt-2 text-[11px] leading-4 text-ink-2">
          <p>
            Disclosed orders only. Listed companies must disclose material orders under SEBI LODR Regulation 30; many also disclose smaller ones. Values in ₹
            crore (1 crore = 10 million); banded and undisclosed values are shown separately, never added to the disclosed total.
          </p>
          <p>
            Every figure comes from a deterministic parser with evidence for each field. Orders whose value or awarder could not be confirmed are held for review
            and are excluded unless you include them{history ? "; orders read from text are shown marked, never as verified" : ""}. Source filings: BSE and NSE
            corporate announcements. Not investment advice.
          </p>
        </footer>
      </main>

      {filters.order && <OrderDrawer orderKey={filters.order} qs={qs} onClose={closeDrawer} />}
    </>
  );
}

const OrderBookPage = lazy(() => import("./pages/OrderBook").then((m) => ({ default: m.OrderBookPage })));
const ReviewPage = lazy(() => import("./pages/Review").then((m) => ({ default: m.ReviewPage })));
const CompaniesPage = lazy(() => import("./pages/Companies").then((m) => ({ default: m.CompaniesPage })));
const AwardersPage = lazy(() => import("./pages/Awarders").then((m) => ({ default: m.AwardersPage })));
const ReactionPage = lazy(() => import("./pages/Reaction").then((m) => ({ default: m.ReactionPage })));
const HealthPage = lazy(() => import("./pages/Health").then((m) => ({ default: m.HealthPage })));
const GuidePage = lazy(() => import("./pages/Guide").then((m) => ({ default: m.GuidePage })));

const OTHER_PAGES = { orderbook: OrderBookPage, review: ReviewPage, companies: CompaniesPage, awarders: AwardersPage, reaction: ReactionPage, health: HealthPage, guide: GuidePage };

export default function App() {
  const page = usePage();
  const Other = page === "dashboard" || page === "history" ? null : OTHER_PAGES[page];
  return (
    <div className="min-h-screen bg-page">
      {Other ? (
        <Suspense fallback={<p className="py-20 text-center text-sm text-ink-2">Loading…</p>}>
          {/* keyed by page: each page mounts fresh and reads its own query string */}
          <Other key={page} />
        </Suspense>
      ) : (
        <OrdersPage key={page} page={page === "history" ? "history" : "dashboard"} />
      )}
    </div>
  );
}
