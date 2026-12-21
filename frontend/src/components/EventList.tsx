import type { Market, OrderRow } from "../lib/api";
import { awarderText, day, pct, SECTIONS, signedPct, STAGE_SHORT, valueText, withRupee } from "../lib/format";
import { Pill, Swatch } from "./ui";

/** Orders of one company or one awarder, newest first; a row opens the order's evidence. */
export function EventList({
  events,
  onOpen,
  party,
  empty = "No orders for these filters",
  book = false,
}: {
  events: (OrderRow & { market?: Market | null })[];
  onOpen: (key: string) => void;
  party: "awarder" | "company";
  empty?: string;
  /** the order-book columns: what is left of each order, and the order against TTM and last year's revenue */
  book?: boolean;
}) {
  if (!events.length) return <p className="py-6 text-center text-xs text-ink-2">{empty}</p>;
  const withMarket = events.some((e) => e.market);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead>
          <tr className="border-b border-line text-left text-ink-2">
            <th scope="col" className="py-1.5 pr-2 font-medium">
              Date
            </th>
            <th scope="col" className="py-1.5 pr-2 font-medium">
              {party === "awarder" ? "Awarder" : "Company"}
            </th>
            <th scope="col" className="py-1.5 pr-2 text-right font-medium">
              Value
            </th>
            <th scope="col" className="py-1.5 pr-2 font-medium">
              Stage
            </th>
            <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="Order value as a share of market cap">
              Mcap %
            </th>
            {book && (
              <>
                <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="Order value as a share of the revenue of the four quarters whose results were out by the order's day">
                  TTM rev. %
                </th>
                <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="Order value as a share of the last full year's revenue whose results were due by the order's day">
                  PY rev. %
                </th>
                <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="The share of the order not yet executed on the newest order day (* over an assumed 24-month period)">
                  Left
                </th>
              </>
            )}
            {withMarket && (
              <th scope="col" className="py-1.5 text-right font-medium" title="Abnormal return vs the index, T0 to T+5 (T0 alone while the window is open)">
                Reaction
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {events.map((e) => {
            const v = valueText(e.value);
            const m = e.market;
            return (
              <tr key={e.key} className="border-b border-line/60 last:border-0 hover:bg-hover">
                <td className="tnum whitespace-nowrap py-1.5 pr-2 text-ink-2">{day(e.ist_date)}</td>
                <td className="max-w-[16rem] py-1.5 pr-2">
                  <button type="button" onClick={() => onOpen(e.key)} className="block w-full truncate text-left text-ink underline-offset-2 hover:underline">
                    <span className="mr-1.5 inline-block align-middle">
                      <Swatch color={SECTIONS[e.section].color} shape="dot" />
                    </span>
                    {party === "awarder" ? awarderText(e) : e.company_name}
                  </button>
                  {e.needs_review && (
                    <span className="mt-0.5 inline-block">
                      {e.text_only ? <Pill title="Value or buyer read from the filing's sentences: not verified">read from text</Pill> : <Pill tone="warn">needs review</Pill>}
                    </span>
                  )}
                </td>
                <td className="tnum whitespace-nowrap py-1.5 pr-2 text-right text-ink">{v.kind === "undisclosed" ? <span className="text-ink-2">undisclosed</span> : withRupee(v.main)}</td>
                <td className="whitespace-nowrap py-1.5 pr-2 text-ink-2">{STAGE_SHORT[e.stage ?? "UNKNOWN"] ?? e.stage}</td>
                <td className="tnum py-1.5 pr-2 text-right text-ink">{pct(e.materiality_pct)}</td>
                {book && (
                  <>
                    <td className="tnum py-1.5 pr-2 text-right text-ink">{pct(e.ttm_revenue_pct)}</td>
                    <td className="tnum py-1.5 pr-2 text-right text-ink">{pct(e.revenue_pct)}</td>
                    <td className="tnum whitespace-nowrap py-1.5 pr-2 text-right text-ink">
                      {e.book?.remaining_pct !== null && e.book?.remaining_pct !== undefined ? (
                        <span title={e.book.period_basis === "assumed" ? "over an assumed 24-month period" : e.book.period_basis === "median" ? "over the company's median period" : "over the order's own period"}>
                          {Math.round(e.book.remaining_pct)}%{e.book.period_basis === "assumed" ? "*" : ""}
                        </span>
                      ) : (
                        <span className="text-ink-2" title="Not counted in the order book (held for review, or not an inflow)">
                          –
                        </span>
                      )}
                    </td>
                  </>
                )}
                {withMarket && (
                  <td className="tnum whitespace-nowrap py-1.5 text-right text-ink">
                    {m ? (m.complete ? signedPct(m.car_0_5, 1) : <span title="T0 only: the window is still open">{signedPct(m.ar_t0, 1)}*</span>) : "–"}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      {withMarket && events.some((e) => e.market && !e.market.complete) && (
        <p className="mt-1 text-[11px] text-ink-2">* T0 only: fewer than six sessions since the news.</p>
      )}
    </div>
  );
}
