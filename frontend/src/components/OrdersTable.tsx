import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { createColumnHelper, flexRender, getCoreRowModel, useReactTable } from "@tanstack/react-table";
import { useMemo, type ReactNode } from "react";
import { api, type OrderRow } from "../lib/api";
import { awarderText, count, day, istTime, lag, pct, SECTIONS, STAGE_SHORT, STAGES, subclassLabel, valueText } from "../lib/format";
import type { Filters } from "../lib/filters";
import { Pill, Swatch } from "./ui";

const col = createColumnHelper<OrderRow>();

function ExchangeBadges({ o }: { o: OrderRow }) {
  const b = (on: boolean, t: string, title: string) => (
    <span
      title={title}
      className={`inline-flex h-4 min-w-4 items-center justify-center rounded px-1 text-[10px] font-semibold ${on ? "bg-ink text-surface" : "border border-line text-ink-2/50 line-through"}`}
    >
      {t}
    </span>
  );
  return (
    <span className="inline-flex items-center gap-1">
      {b(o.on_bse, "B", o.on_bse ? "Filed on BSE" : "Not found on BSE")}
      {b(o.on_nse, "N", o.on_nse ? "Filed on NSE" : "Not found on NSE")}
      {o.has_xbrl && (
        <span title="Structured XBRL copy filed" className="inline-flex h-4 items-center rounded border border-line px-1 text-[10px] text-ink-2">
          XBRL
        </span>
      )}
    </span>
  );
}

function awarderBadges(o: OrderRow) {
  const out: ReactNode[] = [];
  for (const b of o.badges) {
    if (b.startsWith("govt_linked:"))
      out.push(
        <Pill key={b} tone="accent" title="Private company with government holding at or above the threshold">
          Govt-linked {b.split(":")[1]}%
        </Pill>,
      );
    else if (b === "class_inferred")
      out.push(
        <Pill key={b} title="Class inferred from the name (rule), not from the awarder registry">
          inferred
        </Pill>,
      );
    else if (b === "follow_up")
      out.push(
        <Pill key={b} title="A later filing of an order already disclosed: its value is counted once, on the first award">
          follow-up
        </Pill>,
      );
    else if (b === "cancelled")
      out.push(
        <Pill key={b} title="A later filing cancels this order: it is not counted as inflow">
          cancelled
        </Pill>,
      );
  }
  if (o.end_client)
    out.push(
      <Pill key="end" title={`Sub-contract; end client ${o.end_client}`}>
        for {o.end_client.length > 28 ? `${o.end_client.slice(0, 26)}…` : o.end_client}
      </Pill>,
    );
  return out;
}

export function OrdersTable({ filters, qs, update, showSection }: { filters: Filters; qs: string; update: (p: Partial<Filters>) => void; showSection: boolean }) {
  const q = useInfiniteQuery({
    queryKey: ["orders", qs, filters.sort],
    queryFn: ({ pageParam, signal }) => api.orders(qs, filters.sort, pageParam, signal),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    placeholderData: keepPreviousData,
  });
  const rows = useMemo(() => q.data?.pages.flatMap((p) => p.items) ?? [], [q.data]);
  const total = q.data?.pages[0]?.total ?? 0;

  const columns = useMemo(
    () => [
      col.accessor("ist_date", {
        header: "Date",
        cell: (c) => (
          <div className="whitespace-nowrap">
            <div className="tnum text-ink">{day(c.getValue())}</div>
            <div className="tnum text-[11px] text-ink-2">{istTime(c.row.original.first_disseminated_at)} IST</div>
          </div>
        ),
      }),
      col.accessor("company_name", {
        header: "Company",
        cell: (c) => (
          <div className="max-w-[220px]">
            <div className="truncate font-medium text-ink" title={c.getValue()}>
              {c.getValue()}
            </div>
            <div className="truncate text-[11px] text-ink-2" title={c.row.original.headline ?? undefined}>
              {c.row.original.headline}
            </div>
          </div>
        ),
      }),
      col.display({
        id: "awarder",
        header: "Awarded by",
        cell: (c) => {
          const o = c.row.original;
          const name = awarderText(o);
          // a unit can itself be a place ("Druk Green Power Corporation Limited, Bhutan"): show each place once
          const where = [o.awarder_unit, o.state, o.country && o.country !== "India" ? o.country : null]
            .filter((x, i, all): x is string => !!x && all.findIndex((y) => y?.toLowerCase() === x.toLowerCase()) === i)
            .join(" · ");
          return (
            <div className="max-w-[300px]">
              <div className={`truncate ${o.awarder_undisclosed ? "italic text-ink-2" : "text-ink"}`} title={name}>
                {name}
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[11px] text-ink-2">
                <span>{subclassLabel(o.subclass)}</span>
                {where && o.awarder_unit === null && <span className="truncate">· {where}</span>}
                {awarderBadges(o)}
              </div>
              {where && o.awarder_unit !== null && (
                <div className="truncate text-[11px] text-ink-2" title={where}>
                  {where}
                </div>
              )}
            </div>
          );
        },
      }),
      ...(showSection
        ? [
            col.accessor("section", {
              header: "Section",
              cell: (c) => (
                <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-ink">
                  <Swatch color={SECTIONS[c.getValue()].color} shape="dot" />
                  {SECTIONS[c.getValue()].short}
                </span>
              ),
            }),
          ]
        : []),
      col.accessor("stage", {
        header: "Stage",
        cell: (c) => (
          <span title={STAGES[c.getValue() ?? "UNKNOWN"]} className="whitespace-nowrap text-ink">
            {STAGE_SHORT[c.getValue() ?? "UNKNOWN"] ?? c.getValue()}
          </span>
        ),
      }),
      col.display({
        id: "value",
        header: () => <span className="block text-right">Value (₹ Cr)</span>,
        cell: (c) => {
          const o = c.row.original;
          const v = valueText(o.value);
          return (
            <div className="text-right">
              <div className={`tnum whitespace-nowrap ${v.kind === "undisclosed" ? "text-ink-2" : "font-medium text-ink"}`}>{v.main}</div>
              <div className="ml-auto flex max-w-[170px] justify-end gap-1 text-[11px] text-ink-2">
                {v.sub && (
                  <span className="truncate" title={v.sub}>
                    {v.sub}
                  </span>
                )}
                {o.badges.includes("incl_gst") && <span title="Value includes GST">incl. GST</span>}
              </div>
            </div>
          );
        },
      }),
      col.accessor("materiality_pct", {
        header: () => (
          <span className="block text-right" title="Order value as % of the company's market capitalisation on the previous trading day">
            % mcap
          </span>
        ),
        cell: (c) => <div className="tnum text-right text-ink">{pct(c.getValue())}</div>,
      }),
      col.accessor((o) => o.revenue_pct ?? null, {
        id: "revenue_pct",
        header: () => (
          <span
            className="block text-right"
            title="Order value as % of the company's revenue in its last financial year whose results were out before the order (consolidated when it files them)"
          >
            % revenue
          </span>
        ),
        cell: (c) => <div className="tnum text-right text-ink">{pct(c.getValue())}</div>,
      }),
      col.display({
        id: "filed",
        header: "Filed on",
        cell: (c) => {
          const o = c.row.original;
          return (
            <div className="whitespace-nowrap">
              <ExchangeBadges o={o} />
              {o.exchange_lag_s !== null && <div className="tnum mt-0.5 text-[11px] text-ink-2">{lag(o.exchange_lag_s)}</div>}
              {o.needs_review && (
                <div className="mt-0.5">
                  {o.text_only ? (
                    <Pill title={`Not verified: its value or buyer is read from the filing's sentences, not from a labelled field (${o.review_reasons.join(", ")})`}>
                      read from text
                    </Pill>
                  ) : (
                    <Pill tone="warn" title={o.review_reasons.join(", ")}>
                      needs review
                    </Pill>
                  )}
                </div>
              )}
            </div>
          );
        },
      }),
    ],
    [showSection],
  );

  const table = useReactTable({ data: rows, columns, getCoreRowModel: getCoreRowModel() });

  return (
    <section className="rounded-xl border border-line bg-surface">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-ink">Orders</h2>
          <p className="text-xs text-ink-2">
            {q.isPending ? "Loading…" : `${count(rows.length)} of ${count(total)} shown`} · one row per order, after merging BSE, NSE and XBRL copies
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label className="text-xs text-ink-2">
            Sort{" "}
            <select
              className="ml-1 rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink"
              value={filters.sort}
              onChange={(e) => update({ sort: e.target.value as Filters["sort"] })}
            >
              <option value="date">Newest first</option>
              <option value="value">Largest first</option>
            </select>
          </label>
          <a className="rounded-md border border-line px-2 py-1 text-xs text-ink hover:bg-hover" href={api.csvUrl(qs, filters.sort)} download title="The orders under these filters as CSV">
            CSV
          </a>
          <a className="rounded-md border border-line px-2 py-1 text-xs text-ink hover:bg-hover" href={api.xlsxUrl(qs, filters.sort)} download title="Excel workbook: the orders under these filters, plus a sheet on sources and method">
            Excel
          </a>
        </div>
      </div>
      <div className={`overflow-x-auto transition-opacity ${q.isPlaceholderData ? "opacity-60" : ""}`}>
        <table className="w-full text-xs">
          <thead>
            {table.getHeaderGroups().map((hg) => (
              <tr key={hg.id} className="border-b border-line text-left text-ink-2">
                {hg.headers.map((h) => (
                  <th key={h.id} scope="col" className="px-3 py-2 font-medium">
                    {flexRender(h.column.columnDef.header, h.getContext())}
                  </th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody>
            {table.getRowModel().rows.map((r) => (
              <tr
                key={r.id}
                tabIndex={0}
                aria-label={`Open order: ${r.original.company_name}, ${day(r.original.ist_date)}`}
                onClick={() => update({ order: r.original.key })}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    update({ order: r.original.key });
                  }
                }}
                className={`cursor-pointer border-b border-line/70 align-top last:border-0 hover:bg-hover ${filters.order === r.original.key ? "bg-hover" : ""}`}
              >
                {r.getVisibleCells().map((c) => (
                  <td key={c.id} className="px-3 py-2">
                    {flexRender(c.column.columnDef.cell, c.getContext())}
                  </td>
                ))}
              </tr>
            ))}
            {!q.isPending && rows.length === 0 && (
              <tr>
                <td colSpan={columns.length} className="px-3 py-10 text-center text-ink-2">
                  No orders match these filters.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {q.isError && <p className="px-4 py-3 text-xs text-[color:var(--status-critical)]">Could not load orders: {String(q.error)}</p>}
      {q.hasNextPage && (
        <div className="border-t border-line p-3 text-center">
          <button
            type="button"
            className="rounded-md border border-line px-3 py-1.5 text-xs text-ink hover:bg-hover disabled:opacity-50"
            disabled={q.isFetchingNextPage}
            onClick={() => q.fetchNextPage()}
          >
            {q.isFetchingNextPage ? "Loading…" : `Load more (${count(total - rows.length)} left)`}
          </button>
        </div>
      )}
    </section>
  );
}
