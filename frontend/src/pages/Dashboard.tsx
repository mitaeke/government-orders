import type { ReactNode } from "react";
import type { Agg, SectionId, Summary } from "../lib/api";
import { count, cr, crLong, lag, OWNERSHIP, plural, SECTION_ORDER, SECTIONS, subclassLabel } from "../lib/format";
import { presetRange, type Filters, type Metric } from "../lib/filters";
import { RankedBars, ThinSegmentedBar, type BarRow } from "../components/bars";
import { LargestOrders } from "../components/LargestOrders";
import { StateTileMap } from "../components/StateTileMap";
import { TrendChart } from "../components/TrendChart";
import { ChartCard, DataTable, Segmented, StatTile, TipRow } from "../components/ui";

type Update = (p: Partial<Filters>, o?: { push?: boolean }) => void;

const metricValue = (a: Agg, m: Metric) => (m === "value" ? (a.disclosed_cr ?? 0) : a.events);
const metricLabel = (v: number, m: Metric) => (m === "value" ? `₹${cr(v)} Cr` : count(v));

function splitSegments(by: Partial<Record<SectionId, { events: number; disclosed_cr: number }>> | undefined, m: Metric) {
  return SECTION_ORDER.filter((s) => by?.[s]).map((s) => ({
    key: SECTIONS[s].label,
    value: m === "value" ? by![s]!.disclosed_cr : by![s]!.events,
    color: SECTIONS[s].color,
    label: m === "value" ? `₹${cr(by![s]!.disclosed_cr)} Cr` : count(by![s]!.events),
  }));
}

/** Sum of banded values: "₹1,000–2,500 Cr", or "₹1,000+ Cr" when a band has no upper bound. */
function bandText(a: Agg): string {
  if (a.banded_open || a.banded_max_cr === null || a.banded_max_cr === undefined) return `₹${cr(a.banded_min_cr ?? 0)}+ Cr`;
  return `₹${cr(a.banded_min_cr ?? 0)}–${cr(a.banded_max_cr)} Cr`;
}

function aggTip(a: Agg) {
  return (
    <>
      <TipRow value={`₹${cr(a.disclosed_cr ?? 0)} Cr`} label={`disclosed, ${plural(a.disclosed_count, "order")}`} />
      {(a.banded_count ?? 0) > 0 && <TipRow value={bandText(a)} label={`banded, ${plural(a.banded_count, "order")}`} />}
      {(a.undisclosed_count ?? 0) > 0 && <TipRow value={count(a.undisclosed_count)} label="value undisclosed" />}
      <TipRow value={count(a.events)} label={a.events === 1 ? "order in all" : "orders in all"} />
    </>
  );
}

function rankedTable(rows: { label: string; a: Agg }[], name: string) {
  return (
    <DataTable
      caption={name}
      columns={[{ label: name }, { label: "Orders", align: "right" }, { label: "Disclosed ₹ Cr", align: "right" }, { label: "Banded ₹ Cr", align: "right" }, { label: "Undisclosed", align: "right" }]}
      rows={rows.map(({ label, a }) => [
        label,
        count(a.events),
        cr(a.disclosed_cr ?? 0),
        (a.banded_count ?? 0) > 0 ? bandText(a).replace("₹", "").replace(" Cr", "") : "–",
        count(a.undisclosed_count ?? 0),
      ])}
    />
  );
}

function MetricToggle({ filters, update }: { filters: Filters; update: Update }) {
  return (
    <Segmented
      label="Measure"
      value={filters.metric}
      onChange={(m) => update({ metric: m })}
      options={[
        { id: "value", label: "₹ Cr", title: "Disclosed value (point values; bands and undisclosed are counted separately)" },
        { id: "count", label: "Orders" },
      ]}
    />
  );
}

function KpiRow({ s, filters, update, section }: { s: Summary; filters: Filters; update: Update; section: SectionId | null }) {
  const k = s.kpi;
  const banded = (k.banded_count ?? 0) > 0;
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
      <div className="sm:col-span-2">
        <StatTile
          hero
          label={`${filters.inflow_only ? "Order inflow" : "Orders, all stages"}: disclosed value${section ? ` · ${SECTIONS[section].label}` : ""}`}
          value={crLong(k.disclosed_cr ?? 0)}
          sub={`${plural(k.disclosed_count, "order")} with a stated value. Banded and undisclosed values are counted separately, never added in.`}
        />
      </div>
      <StatTile
        label="Orders"
        value={count(k.events)}
        sub={
          filters.inflow_only && k.non_inflow_events
            ? `${count(k.non_inflow_events)} L1 / MoU / framework items not counted as inflow`
            : `${count(k.inflow_events ?? 0)} count as order inflow`
        }
      />
      <StatTile
        label="Banded values"
        value={banded ? (k.banded_open ? `₹${cr(k.banded_min_cr ?? 0)}+ Cr` : `₹${cr(k.banded_min_cr ?? 0)}–${cr(k.banded_max_cr ?? 0)} Cr`) : "–"}
        sub={
          banded
            ? `${plural(k.banded_count, "order")} disclosed only as a range or band${k.banded_open ? `, ${count(k.banded_open)} with no upper bound` : ""}`
            : "No range or band disclosures"
        }
      />
      <StatTile
        label="Value undisclosed"
        value={count(k.undisclosed_count ?? 0)}
        sub={
          k.review_events ? (
            <span>
              {count(k.review_events)} more {k.review_events === 1 ? "awaits" : "await"} review ·{" "}
              <button type="button" className="underline underline-offset-2 hover:text-ink" onClick={() => update({ review: "all" })}>
                include
              </button>
            </span>
          ) : filters.review !== "accepted" ? (
            "Including orders that need review"
          ) : (
            "Orders whose filing gives no amount"
          )
        }
      />
    </div>
  );
}

function SectionCards({ s, filters, update }: { s: Summary; filters: Filters; update: Update }) {
  const m = filters.metric;
  const parts = s.sections.map((x) => ({ key: x.section, value: metricValue(x, m), color: SECTIONS[x.section].color, title: SECTIONS[x.section].label }));
  return (
    <ChartCard
      title="Who awarded the orders"
      subtitle={`Share of ${m === "value" ? "disclosed value" : "orders"} by awarder section. Government includes private companies with at least ${filters.threshold}% government holding.`}
      actions={<MetricToggle filters={filters} update={update} />}
      table={rankedTable(
        s.sections.map((x) => ({ label: SECTIONS[x.section].label, a: x })),
        "Section",
      )}
    >
      <ThinSegmentedBar parts={parts} label={parts.map((p) => `${p.title} ${metricLabel(p.value, m)}`).join(", ")} />
      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {s.sections.map((x) => {
          const total = parts.reduce((a, p) => a + p.value, 0);
          const share = total > 0 ? Math.round((metricValue(x, m) / total) * 100) : 0;
          return (
            <button
              key={x.section}
              type="button"
              onClick={() => update({ tab: x.section, order: null }, { push: true })}
              className="flex flex-col justify-start rounded-lg border border-line p-3 text-left hover:bg-hover"
            >
              <div className="flex items-center gap-2 text-xs text-ink">
                <span aria-hidden className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: SECTIONS[x.section].color }} />
                <span className="font-medium">{SECTIONS[x.section].label}</span>
                <span className="tnum ml-auto text-ink-2">{share}%</span>
              </div>
              <div className="mt-2 text-xl font-semibold text-ink">{crLong(x.disclosed_cr ?? 0)}</div>
              <div className="mt-0.5 text-xs text-ink-2">
                {plural(x.events, "order")}
                {(x.undisclosed_count ?? 0) > 0 ? ` · ${count(x.undisclosed_count)} undisclosed` : ""}
                {(x.banded_count ?? 0) > 0 ? ` · ${count(x.banded_count)} banded` : ""}
              </div>
              <p className="mt-2 text-[11px] leading-4 text-ink-2">{SECTIONS[x.section].blurb}</p>
            </button>
          );
        })}
      </div>
    </ChartCard>
  );
}

function Trend({ s, filters, update, sections }: { s: Summary; filters: Filters; update: Update; sections: SectionId[] }) {
  const r = filters.preset === "custom" ? { from: filters.date_from, to: filters.date_to } : presetRange(filters.preset);
  const props = { summary: s, sections, metric: filters.metric, from: r.from, to: r.to };
  return (
    <ChartCard
      title={`Orders per ${s.bucket}`}
      subtitle={filters.metric === "value" ? "Disclosed value, ₹ crore, by first filing date (IST)" : "Number of orders, by first filing date (IST)"}
      actions={<MetricToggle filters={filters} update={update} />}
      table={<TrendChart {...props} view="table" />}
    >
      <TrendChart {...props} view="chart" />
    </ChartCard>
  );
}

function Exchanges({ s }: { s: Summary }) {
  const e = s.exchange;
  const total = e.both + e.bse_only + e.nse_only;
  const pct = (n: number) => (total ? `${Math.round((n / total) * 100)}%` : "–");
  const rows: [string, string, string][] = [
    ["Filed on both exchanges", count(e.both), pct(e.both)],
    ["BSE only", count(e.bse_only), pct(e.bse_only)],
    ["NSE only", count(e.nse_only), pct(e.nse_only)],
    ["With an XBRL copy", count(e.with_xbrl), pct(e.with_xbrl)],
  ];
  return (
    <ChartCard title="Exchange coverage" subtitle="Each order counted once, after merging its BSE, NSE and XBRL filings">
      <dl className="divide-y divide-line text-xs">
        {rows.map(([k, v, p]) => (
          <div key={k} className="flex items-baseline justify-between py-2">
            <dt className="text-ink-2">{k}</dt>
            <dd className="tnum text-ink">
              <span className="font-medium">{v}</span> <span className="text-ink-2">· {p}</span>
            </dd>
          </div>
        ))}
        <div className="flex items-baseline justify-between py-2">
          <dt className="text-ink-2">Median gap between BSE and NSE copies</dt>
          <dd className="text-ink">{e.median_lag_s !== null ? `${lag(e.median_lag_s)} (${count(e.lag_n)} timed pairs)` : "No timed pairs yet"}</dd>
        </div>
      </dl>
      <p className="mt-2 text-[11px] text-ink-2">NSE filings carry timestamps only from the live feed; the daily NSE file confirms a listing without a time.</p>
    </ChartCard>
  );
}

function Ranked({
  title,
  subtitle,
  rows,
  name,
  filters,
  update,
  section,
}: {
  title: string;
  subtitle?: string;
  rows: { id: string; label: string; sub?: string; a: Agg & { by_section?: Partial<Record<SectionId, { events: number; disclosed_cr: number }>> }; onClick?: () => void; active?: boolean }[];
  name: string;
  filters: Filters;
  update: Update;
  section: SectionId | null;
}) {
  const m = filters.metric;
  // rank by the measure; a row with only banded values follows, by its band's lower bound
  const rank = (a: Agg) => [metricValue(a, m), m === "value" ? (a.banded_min_cr ?? 0) : 0];
  const sorted = [...rows]
    .sort((x, y) => {
      const [a1, a2] = rank(x.a);
      const [b1, b2] = rank(y.a);
      return b1 - a1 || b2 - a2;
    })
    .slice(0, 10);
  const bars: BarRow[] = sorted.map((r) => ({
    id: r.id,
    label: r.label,
    sub: r.sub,
    value: metricValue(r.a, m),
    valueLabel:
      m === "value" && metricValue(r.a, m) === 0 && (r.a.banded_count ?? 0) > 0 ? `band ${bandText(r.a)}` : metricLabel(metricValue(r.a, m), m),
    color: section ? SECTIONS[section].color : undefined,
    segments: section ? undefined : splitSegments(r.a.by_section, m),
    tip: aggTip(r.a),
    onClick: r.onClick,
    active: r.active,
  }));
  return (
    <ChartCard title={title} subtitle={subtitle} actions={<MetricToggle filters={filters} update={update} />} table={rankedTable(sorted.map((r) => ({ label: r.label, a: r.a })), name)}>
      <RankedBars rows={bars} />
    </ChartCard>
  );
}

export function Dashboard({ s, filters, update, qs }: { s: Summary; filters: Filters; update: Update; qs: string }) {
  const section = filters.tab === "overview" ? null : filters.tab;
  const sections = section ? [section] : SECTION_ORDER;

  const companies = s.top_companies.map((c) => ({
    id: String(c.company_id),
    label: c.company_name,
    a: c,
    active: filters.company_id === c.company_id,
    onClick: () =>
      filters.company_id === c.company_id ? update({ company_id: null, company_name: null }) : update({ company_id: c.company_id, company_name: c.company_name }),
  }));
  const awarders = s.top_awarders.map((a) => ({
    id: `${a.awarder}:${a.awarder_id ?? ""}`,
    label: a.awarder,
    a,
    active: a.awarder_id !== null && filters.awarder_id === a.awarder_id,
    onClick:
      a.awarder_id !== null
        ? () =>
            filters.awarder_id === a.awarder_id ? update({ awarder_id: null, awarder_name: null }) : update({ awarder_id: a.awarder_id, awarder_name: a.awarder })
        : undefined,
  }));
  const subclasses = s.by_subclass.map((x) => ({
    id: x.subclass ?? "none",
    label: subclassLabel(x.subclass),
    a: x,
    active: !!x.subclass && filters.subclass.includes(x.subclass),
    onClick: x.subclass
      ? () => update({ subclass: filters.subclass.includes(x.subclass!) ? filters.subclass.filter((y) => y !== x.subclass) : [...filters.subclass, x.subclass!] })
      : undefined,
  }));
  const countries = s.by_country.map((x) => ({
    id: x.country,
    label: x.country,
    a: x,
    active: filters.country === x.country,
    onClick: () => update({ country: filters.country === x.country ? null : x.country }),
  }));
  // in aggregate, an unknown owner is mostly an awarder the filing does not name
  const ownership = s.by_ownership.map((x) => ({
    id: x.ownership ?? "none",
    label: !x.ownership || x.ownership === "UNKNOWN" ? "Unknown or undisclosed" : (OWNERSHIP[x.ownership] ?? x.ownership),
    a: x,
  }));

  const stateMap = (
    <ChartCard
      title="State-level awarders"
      subtitle="State governments, their PSUs and local bodies, by state. Central awarders carry no state."
      actions={<MetricToggle filters={filters} update={update} />}
      table={rankedTable(
        s.by_state.map((x) => ({ label: x.state, a: x })),
        "State",
      )}
    >
      <StateTileMap rows={s.by_state} metric={filters.metric} selected={filters.state} onSelect={(st) => update({ state: st })} />
    </ChartCard>
  );

  const largest = <LargestOrders qs={qs} filters={filters} update={update} />;
  const typeCard = <Ranked title="Awarder type" subtitle="Click a type to filter" rows={subclasses} name="Awarder type" filters={filters} update={update} section={section} />;
  const countryCard = (
    <Ranked title="Awarder country" subtitle="Where the awarding entity is domiciled; click one to filter" rows={countries} name="Country" filters={filters} update={update} section={section} />
  );
  const ownershipCard =
    section === "government" || section === "international" ? (
      <Ranked
        title={section === "government" ? "Government vs govt-linked" : "Foreign government vs private"}
        subtitle={section === "government" ? `Govt-linked: private companies with at least ${filters.threshold}% government holding` : "By the awarder's ownership"}
        rows={ownership}
        name="Ownership"
        filters={filters}
        update={update}
        section={section}
      />
    ) : null;

  // row pairs below the trend and the top lists, per page
  const rows: [ReactNode, ReactNode][] =
    section === null
      ? [
          [typeCard, countryCard],
          [stateMap, largest],
        ]
      : section === "government"
        ? [
            [typeCard, stateMap],
            [largest, <Exchanges s={s} />],
          ]
        : section === "international"
          ? [
              [typeCard, countryCard],
              [largest, <Exchanges s={s} />],
            ]
          : [[typeCard, largest]];

  return (
    <div className="space-y-4">
      <KpiRow s={s} filters={filters} update={update} section={section} />
      {!section && <SectionCards s={s} filters={filters} update={update} />}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <Trend s={s} filters={filters} update={update} sections={sections} />
        </div>
        {ownershipCard ?? <Exchanges s={s} />}
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Ranked
          title="Top awarders"
          subtitle={section ? "Named awarders; click one to filter" : "Named awarders, coloured by section; click one to filter"}
          rows={awarders}
          name="Awarder"
          filters={filters}
          update={update}
          section={section}
        />
        <Ranked
          title="Top companies"
          subtitle={section ? "Listed recipients; click one to filter" : "Listed recipients, split by awarder section; click one to filter"}
          rows={companies}
          name="Company"
          filters={filters}
          update={update}
          section={section}
        />
      </div>

      {rows.map(([a, b], i) => (
        <div key={i} className="grid grid-cols-1 gap-4 xl:grid-cols-2">
          {a}
          {b}
        </div>
      ))}
    </div>
  );
}
