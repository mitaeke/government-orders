// The Historical orders tab's own parts: how far back the data goes, and every scheme's orders since it began.
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Pill } from "../components/ui";
import { api, type Meta, type SchemeRow } from "../lib/api";
import { apiQuery, type Filters } from "../lib/filters";
import { awarderText, count, cr, day, plural, valueText, withRupee } from "../lib/format";
import { historyNote, STATIC } from "../static/client";

/** How far back the historical orders go, and how they are read (BSE's archive, a little more each day). */
export function HistoryCoverage({ meta }: { meta?: Meta }) {
  const h = meta?.history;
  const note = historyNote();
  return (
    <section aria-label="What the historical orders cover" className="rounded-xl border border-line bg-surface px-4 py-3 text-xs leading-5 text-ink-2">
      {note ? (
        <p className="text-ink">{note}</p>
      ) : h?.from && h.to ? (
        <p>
          <span className="font-semibold text-ink">BSE's archive read from {day(h.from)} to {day(h.to)}</span>
          {h.complete
            ? " (complete, back to the floor of the walk)."
            : `: a scheduled run reads about four more hours of it each day, newest days first, back to ${day(h.floor)}.`}{" "}
          Orders filed only on NSE are not in history (NSE does not keep past documents), and general updates are not read.
        </p>
      ) : STATIC ? (
        <p>
          <span className="font-semibold text-ink">BSE's archive has not been read yet.</span> A scheduled run reads about four hours of it each day
          (16:10 India time), newest days first, back to April 2015. Until it reaches days before the fresh window, only orders from the live
          tracking that are older than the fresh window show here.
        </p>
      ) : (
        <p>
          <span className="font-semibold text-ink">No part of BSE's archive has been read into this database yet.</span> The published copy reads it by a
          scheduled run (back to April 2015); here, run <code className="rounded bg-hover px-1">govorders history</code>. Orders older than the fresh window
          from the live tracking still show here.
        </p>
      )}
      <p className="mt-1">
        <Pill>read from text</Pill> marks an order whose value or buyer comes only from the filing's sentences (before 2023 most filings have no order
        form): shown, never counted as verified. Choose “Verified” in Status for checked orders only.
      </p>
    </section>
  );
}

function LastOrder({ r, freshFrom, onOpen }: { r: SchemeRow; freshFrom: string | null; onOpen: (key: string) => void }) {
  const o = r.last;
  if (!o) return <span className="text-ink-2">–</span>;
  const v = valueText(o.value);
  const fresh = freshFrom !== null && o.ist_date >= freshFrom;
  return (
    <button type="button" onClick={() => onOpen(o.key)} className="block max-w-[34rem] text-left hover:underline">
      <span className="tnum text-ink-2">{day(o.ist_date)}</span> · <span className="font-medium text-ink">{o.company_name}</span> ·{" "}
      <span className="tnum text-ink">{v.kind === "undisclosed" ? "value undisclosed" : withRupee(v.main)}</span>
      <span className="text-ink-2"> · {awarderText(o)}</span>
      {fresh && (
        <span className="ml-1.5">
          <Pill tone="accent" title="Inside the fresh window: also on the Fresh orders tab">
            fresh
          </Pill>
        </span>
      )}
      {o.needs_review && (
        <span className="ml-1.5">{o.text_only ? <Pill>read from text</Pill> : <Pill tone="warn">needs review</Pill>}</span>
      )}
    </button>
  );
}

/** Every scheme's orders over all the data (fresh and historical): since the scheme began, or the earliest order
 *  the data has. Click a scheme to see its orders below; click its latest order to open it. */
export function SchemesSinceInception({ filters, update, meta }: { filters: Filters; update: (p: Partial<Filters>, o?: { push?: boolean }) => void; meta: Meta }) {
  const freshFrom = meta.fresh?.from ?? null;
  // all time, under the tab's other filters (section, size, status…), not its dates
  const qs = apiQuery({ ...filters, preset: "all", fy: null, schemes: [] }, { period: "all", freshFrom, review: filters.hreview });
  const q = useQuery({ queryKey: ["schemes", qs], queryFn: ({ signal }) => api.schemes(qs, signal), placeholderData: keepPreviousData });
  const [showEmpty, setShowEmpty] = useState(false);
  const rows = q.data?.items ?? [];
  const live = rows.filter((r) => r.events > 0);
  const empty = rows.filter((r) => r.events === 0);
  const selected = new Set(filters.schemes);
  const dataFrom = meta.date_range.min;
  return (
    <section className="rounded-xl border border-line bg-surface p-4">
      <div className="mb-3">
        <h3 className="text-sm font-semibold text-ink">Schemes since inception</h3>
        <p className="text-xs text-ink-2">
          Each government scheme's orders over all the data, fresh and historical: since the scheme began, or the earliest order the data has
          {dataFrom ? ` (the data starts on ${day(dataFrom)})` : ""}. A scheme counts when the filing names it. Click a scheme to see its orders below; click
          its latest order to open it.
        </p>
      </div>
      {q.isError && <p className="text-sm text-[color:var(--status-critical)]">Could not load the schemes: {String(q.error)}</p>}
      {!q.data && !q.isError && <p className="py-6 text-center text-xs text-ink-2">Loading…</p>}
      {q.data && (
        <div className={`overflow-x-auto transition-opacity ${q.isPlaceholderData ? "opacity-60" : ""}`}>
          <table className="w-full text-xs">
            <caption className="sr-only">Orders by government scheme since inception</caption>
            <thead>
              <tr className="border-b border-line text-left text-ink-2">
                <th scope="col" className="py-2 pr-3 font-medium">
                  Scheme
                </th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">
                  Orders
                </th>
                <th scope="col" className="py-2 pr-3 text-right font-medium" title="Exact and approximate values only; bands and undisclosed values are not added">
                  Disclosed ₹ Cr
                </th>
                <th scope="col" className="py-2 pr-3 text-right font-medium">
                  Companies
                </th>
                <th scope="col" className="py-2 pr-3 font-medium">
                  First order
                </th>
                <th scope="col" className="py-2 font-medium">
                  Most recent order
                </th>
              </tr>
            </thead>
            <tbody>
              {live.map((r) => {
                const on = selected.has(r.scheme);
                return (
                  <tr key={r.scheme} className={`border-b border-line/60 last:border-0 ${on ? "bg-hover" : "hover:bg-hover"}`}>
                    <td className="py-2 pr-3 align-top">
                      <button
                        type="button"
                        aria-pressed={on}
                        onClick={() => update({ schemes: on ? [] : [r.scheme], order: null })}
                        className="text-left font-medium text-ink underline-offset-2 hover:underline"
                      >
                        {r.label}
                      </button>
                      {r.launched && <div className="text-[11px] text-ink-2">launched {r.launched}</div>}
                    </td>
                    <td className="tnum py-2 pr-3 text-right align-top text-ink">
                      {count(r.events)}
                      {r.fresh_events > 0 && <div className="text-[11px] text-ink-2">{r.fresh_events} fresh</div>}
                    </td>
                    <td className="tnum py-2 pr-3 text-right align-top text-ink">{cr(r.disclosed_cr)}</td>
                    <td className="tnum py-2 pr-3 text-right align-top text-ink">{count(r.companies)}</td>
                    <td className="tnum whitespace-nowrap py-2 pr-3 align-top text-ink-2">{day(r.first_date)}</td>
                    <td className="py-2 align-top">
                      <LastOrder r={r} freshFrom={freshFrom} onOpen={(key) => update({ order: key }, { push: true })} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {empty.length > 0 && (
            <p className="mt-3 text-xs text-ink-2">
              {plural(empty.length, "scheme")} with no order found under these filters
              {showEmpty ? `: ${empty.map((r) => r.label).join(", ")}.` : ". "}
              {!showEmpty && (
                <button type="button" className="text-ink underline underline-offset-2" onClick={() => setShowEmpty(true)}>
                  Show them
                </button>
              )}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
