import { useQuery } from "@tanstack/react-query";
import { AppHeader } from "../components/AppHeader";
import { RankedBars } from "../components/bars";
import { ChartCard, Segmented, StatTile } from "../components/ui";
import { api, type CoverageDay } from "../lib/api";
import { count, day, istDateTime, lag, plural } from "../lib/format";
import { navigate, useSearchState } from "../lib/router";

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function weekday(iso: string): number {
  return new Date(`${iso}T00:00:00Z`).getUTCDay();
}

/** What a day's row says about capture: gaps on weekdays are worth a look (they may be holidays). */
function dayStatus(r: CoverageDay): { tone: "good" | "warning" | "critical"; text: string } {
  const wd = weekday(r.day);
  const weekend = wd === 0 || wd === 6;
  if (r.errors > 0) return { tone: "critical", text: `${plural(r.errors, "filing")} failed to read` };
  if (!weekend && r.bse === 0 && r.nse_pr === 0 && r.nse_rss === 0) return { tone: "warning", text: "No filings captured (holiday?)" };
  if (!weekend && r.bse === 0) return { tone: "warning", text: "No BSE filings captured" };
  if (!weekend && r.nse_pr === 0 && r.nse_rss === 0) return { tone: "warning", text: "No NSE filings captured" };
  return { tone: "good", text: weekend ? "Weekend" : "Captured" };
}

function StatusMark({ tone, text }: { tone: "good" | "warning" | "critical"; text: string }) {
  const color = tone === "good" ? "var(--status-good)" : tone === "warning" ? "var(--status-warning)" : "var(--status-critical)";
  return (
    <span className="inline-flex items-center gap-1.5 text-ink">
      <svg aria-hidden width="10" height="10" viewBox="0 0 10 10">
        {tone === "good" ? <circle cx="5" cy="5" r="4" fill={color} /> : tone === "warning" ? <path d="M5 1 9.5 9h-9z" fill={color} /> : <rect x="1" y="1" width="8" height="8" fill={color} />}
      </svg>
      {text}
    </span>
  );
}

const STATUS_LABEL: Record<string, string> = {
  new: "Not yet read",
  processed: "Read",
  no_document: "No document (headline only)",
  error: "Failed",
};

const TIER_LABEL: Record<string, string> = {
  order: "Order subjects",
  hint: "Order hints",
  generic: "Other Regulation 30",
  skip: "Not order-related (skipped)",
};

export function HealthPage() {
  const [st, set] = useSearchState({ days: "45" });
  const days = [14, 45, 120, 400].includes(Number(st.days)) ? Number(st.days) : 45;
  const q = useQuery({ queryKey: ["health", days], queryFn: ({ signal }) => api.dataHealth(days, signal), refetchInterval: 60_000 });
  const h = q.data;
  const cov = h ? [...h.coverage].sort((a, b) => b.day.localeCompare(a.day)) : [];
  const flagged = cov.filter((r) => dayStatus(r).tone !== "good").length;
  const review = h ? h.review.orders + h.review.duplicates + h.review.filings : 0;
  const byReason = (h?.review.by_reason as { family: string; label: string; events: number }[] | undefined) ?? [];

  return (
    <>
      <AppHeader page="health" subtitle="What has been captured, read and matched, and what is waiting for a person" />
      <main className="mx-auto max-w-[1400px] space-y-4 px-4 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-ink">Data health</h2>
          <Segmented
            label="Days shown"
            value={String(days)}
            onChange={(v) => set({ days: v })}
            options={[
              { id: "14", label: "14 days" },
              { id: "45", label: "45 days" },
              { id: "120", label: "120 days" },
              { id: "400", label: "400 days" },
            ]}
          />
        </div>
        {q.isError && <p className="rounded-lg border border-[color:var(--status-critical)] bg-surface p-3 text-sm text-ink">Could not load data health: {String(q.error)}</p>}
        {!h ? (
          !q.isError && <p className="py-20 text-center text-sm text-ink-2">Loading…</p>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
              <StatTile label="Orders (after merging)" value={count(h.dedup.events)} sub={`from ${plural(h.dedup.items, "order item")} in the filings`} />
              <StatTile
                label="Filed on both exchanges"
                value={h.dedup.events ? `${Math.round((h.dedup.both_exchanges / h.dedup.events) * 100)}%` : "–"}
                sub={`${count(h.dedup.both_exchanges)} orders · ${count(h.dedup.with_xbrl)} with XBRL${h.dedup.median_lag_s !== null ? ` · median gap ${lag(h.dedup.median_lag_s)}` : ""}`}
              />
              <StatTile
                label="Waiting for review"
                value={count(review)}
                sub={
                  <button type="button" className="underline underline-offset-2 hover:text-ink" onClick={() => navigate("review")}>
                    {count(h.review.orders)} orders, {count(h.review.duplicates)} duplicate pairs, {count(h.review.filings)} filings
                  </button>
                }
              />
              <StatTile label="Documents read" value={count(h.documents.total)} sub={`${count(h.documents.with_ocr)} by OCR · ${count(h.documents.errors)} failed`} />
              <StatTile
                label="Market data"
                value={plural(h.market.days, "session")}
                sub={h.market.first_day ? `${day(h.market.first_day)} – ${day(h.market.last_day)} · ${count(h.market.complete_reaction)} complete reaction windows` : "Not loaded: run govorders market fetch"}
              />
            </div>

            <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
              <div className="xl:col-span-2">
                <ChartCard
                  title="Capture by day"
                  subtitle={
                    flagged
                      ? `${plural(flagged, "day")} to check: a weekday without filings from an exchange is a holiday or a capture gap`
                      : "Every day in range has filings from both exchanges"
                  }
                >
                  <div className="max-h-[32rem] overflow-auto">
                    <table className="w-full text-xs">
                      <caption className="sr-only">Filings captured and orders found per day</caption>
                      <thead className="sticky top-0 bg-surface">
                        <tr className="border-b border-line text-left text-ink-2">
                          <th scope="col" className="py-1.5 pr-2 font-medium">
                            Day (IST)
                          </th>
                          <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="BSE announcements, all categories">
                            BSE
                          </th>
                          <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="NSE live RSS feed (with documents)">
                            NSE live
                          </th>
                          <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="NSE daily announcements file (text only)">
                            NSE daily
                          </th>
                          <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="Filings whose subject is about orders">
                            Order subjects
                          </th>
                          <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="Order items extracted from the day's filings">
                            Items
                          </th>
                          <th scope="col" className="py-1.5 pr-2 text-right font-medium" title="Orders after merging BSE, NSE and XBRL copies">
                            Orders
                          </th>
                          <th scope="col" className="py-1.5 font-medium">
                            Status
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {cov.map((r) => (
                          <tr key={r.day} className="border-b border-line/60 last:border-0">
                            <td className="tnum whitespace-nowrap py-1.5 pr-2 text-ink">
                              {WEEKDAYS[weekday(r.day)]} {day(r.day)}
                            </td>
                            <td className="tnum py-1.5 pr-2 text-right text-ink">{count(r.bse)}</td>
                            <td className="tnum py-1.5 pr-2 text-right text-ink">{count(r.nse_rss)}</td>
                            <td className="tnum py-1.5 pr-2 text-right text-ink">{count(r.nse_pr)}</td>
                            <td className="tnum py-1.5 pr-2 text-right text-ink">{count(r.order_tier)}</td>
                            <td className="tnum py-1.5 pr-2 text-right text-ink">{count(r.orders)}</td>
                            <td className="tnum py-1.5 pr-2 text-right text-ink">{count(r.events ?? 0)}</td>
                            <td className="whitespace-nowrap py-1.5">
                              <StatusMark {...dayStatus(r)} />
                            </td>
                          </tr>
                        ))}
                        {cov.length === 0 && (
                          <tr>
                            <td colSpan={8} className="py-6 text-center text-ink-2">
                              Nothing captured in this range
                            </td>
                          </tr>
                        )}
                      </tbody>
                    </table>
                  </div>
                  <p className="mt-2 text-[11px] text-ink-2">
                    NSE's live feed only carries the current day, so it has rows only for days captured live; the daily file covers every day but has no document
                    links.
                  </p>
                </ChartCard>
              </div>
              <ChartCard title="Why orders wait for review" subtitle="Reasons on orders held out of the accepted totals; one order can have several">
                <RankedBars
                  nameWidth="58%"
                  rows={byReason.slice(0, 12).map((r) => ({
                    id: r.family,
                    label: r.label,
                    value: r.events,
                    valueLabel: count(r.events),
                    color: "var(--series-1)",
                  }))}
                  empty="Nothing waiting"
                />
                <button type="button" className="mt-3 text-xs text-ink underline underline-offset-2" onClick={() => navigate("review")}>
                  Open the review queue
                </button>
              </ChartCard>
            </div>

            <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
              <ChartCard title="Filings by tier" subtitle="How each captured filing was routed">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-line text-left text-ink-2">
                      <th className="py-1.5 font-medium">Tier</th>
                      <th className="py-1.5 font-medium">Status</th>
                      <th className="py-1.5 text-right font-medium">Filings</th>
                    </tr>
                  </thead>
                  <tbody>
                    {h.pipeline.status.map((r) => (
                      <tr key={`${r.tier}:${r.status}`} className="border-b border-line/60 last:border-0">
                        <td className="py-1.5 text-ink">{TIER_LABEL[r.tier ?? ""] ?? r.tier ?? "–"}</td>
                        <td className="py-1.5 text-ink-2">{STATUS_LABEL[r.status] ?? r.status}</td>
                        <td className="tnum py-1.5 text-right text-ink">{count(r.n)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </ChartCard>
              <ChartCard title="Classifier decisions" subtitle="Filings read by the pipeline, by outcome and pipeline version">
                <dl className="divide-y divide-line text-xs">
                  {Object.entries(h.pipeline.decisions)
                    .filter(([k]) => k !== "none")
                    .map(([k, n]) => (
                      <div key={k} className="flex justify-between py-1.5">
                        <dt className="text-ink-2">{k === "order" ? "Order" : k === "not_order" ? "Not an order" : k === "review" ? "Unsure: review" : k}</dt>
                        <dd className="tnum text-ink">{count(n)}</dd>
                      </div>
                    ))}
                  {Object.entries(h.pipeline.versions).map(([v, n]) => (
                    <div key={v} className="flex justify-between py-1.5">
                      <dt className="text-ink-2">Read by pipeline {v}</dt>
                      <dd className="tnum text-ink">{count(n)}</dd>
                    </div>
                  ))}
                </dl>
              </ChartCard>
              <ChartCard title="Sources and settings">
                <dl className="divide-y divide-line text-xs">
                  {h.sources.map((s) => (
                    <div key={s.key} className="flex justify-between gap-3 py-1.5">
                      <dt className="truncate text-ink-2">{s.key.replace(/[_:]/g, " ")}</dt>
                      <dd className="tnum whitespace-nowrap text-ink">{istDateTime(s.updated_at)}</dd>
                    </div>
                  ))}
                  <div className="flex justify-between py-1.5">
                    <dt className="text-ink-2">Govt-linked threshold (default)</dt>
                    <dd className="text-ink">{h.settings.govt_threshold_pct}%</dd>
                  </div>
                  <div className="flex justify-between py-1.5">
                    <dt className="text-ink-2">OCR for scanned filings</dt>
                    <dd className="text-ink">{h.settings.ocr ? "On" : "Off (scans go to review)"}</dd>
                  </div>
                  <div className="flex justify-between py-1.5">
                    <dt className="text-ink-2">NSE JSON API</dt>
                    <dd className="text-ink">{h.settings.nse_api ? "On" : "Off (RSS and daily files)"}</dd>
                  </div>
                </dl>
              </ChartCard>
            </div>
          </>
        )}
      </main>
    </>
  );
}
