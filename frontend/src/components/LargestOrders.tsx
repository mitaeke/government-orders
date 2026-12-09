import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";
import { awarderText, day, SECTIONS, STAGE_SHORT, valueText, withRupee } from "../lib/format";
import type { Filters } from "../lib/filters";
import { ChartCard, Swatch } from "./ui";

/** The largest orders under the current filters, by disclosed value; a row opens its evidence. */
export function LargestOrders({ qs, filters, update }: { qs: string; filters: Filters; update: (p: Partial<Filters>) => void }) {
  const q = useQuery({
    queryKey: ["largest", qs],
    queryFn: ({ signal }) => api.orders(qs, "value", null, signal),
    placeholderData: keepPreviousData,
  });
  const rows = (q.data?.items ?? []).filter((o) => o.value.cr !== null || o.value.cr_min !== null).slice(0, 8);
  return (
    <ChartCard title="Largest orders" subtitle="By disclosed value (bands by their lower bound); click one for its filings and evidence" dim={q.isPlaceholderData}>
      {rows.length === 0 ? (
        <p className="py-6 text-center text-xs text-ink-2">{q.isPending ? "Loading…" : "No orders with a disclosed value for these filters"}</p>
      ) : (
        <ol className="divide-y divide-line">
          {rows.map((o) => {
            const v = valueText(o.value);
            const awarder = awarderText(o);
            return (
              <li key={o.key}>
                <button
                  type="button"
                  onClick={() => update({ order: o.key })}
                  className={`grid w-full grid-cols-[1fr_auto] items-baseline gap-3 rounded-md px-1.5 py-2 text-left hover:bg-hover ${filters.order === o.key ? "bg-hover" : ""}`}
                >
                  <span className="min-w-0">
                    <span className="block truncate text-xs font-medium text-ink">{o.company_name}</span>
                    <span className="flex min-w-0 items-center gap-1.5 text-[11px] text-ink-2">
                      <Swatch color={SECTIONS[o.section].color} shape="dot" />
                      <span className="truncate">{awarder}</span>
                    </span>
                  </span>
                  <span className="text-right">
                    <span className="tnum block text-sm font-semibold text-ink">{withRupee(v.main)}</span>
                    <span className="tnum block text-[11px] text-ink-2">
                      {STAGE_SHORT[o.stage ?? "UNKNOWN"] ?? o.stage} · {day(o.ist_date)}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </ChartCard>
  );
}
