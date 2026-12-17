import { useQuery } from "@tanstack/react-query";
import { AppHeader } from "../components/AppHeader";
import { api } from "../lib/api";
import { day } from "../lib/format";
import { CALCULATIONS, TAB_GUIDES } from "../lib/guide";
import { navigate, pageHref } from "../lib/router";

/** Every tab: what it shows, its features, its period and how far back it goes; then every figure the dashboard
 *  works out and how. */
export function GuidePage() {
  const meta = useQuery({ queryKey: ["meta"], queryFn: ({ signal }) => api.meta(signal), staleTime: 5 * 60_000 });
  const m = meta.data;
  const h = m?.history;
  return (
    <>
      <AppHeader page="guide" subtitle="What every tab covers, for which period, and how every figure is worked out" />
      <main className="mx-auto max-w-[1100px] space-y-6 px-4 py-6 text-sm leading-6 text-ink">
        {m && (
          <section className="rounded-xl border border-line bg-surface p-4 text-xs leading-5 text-ink-2">
            <h2 className="mb-1 text-sm font-semibold text-ink">The data right now</h2>
            <ul className="list-disc space-y-1 pl-4">
              {m.fresh?.from && m.fresh.through && (
                <li>
                  Fresh window: {day(m.fresh.from)} – {day(m.fresh.through)} ({m.fresh.days} days up to the newest order).
                </li>
              )}
              {m.date_range.min && <li>Oldest order in the data: {day(m.date_range.min)}.</li>}
              {h?.from && h.to && (
                <li>
                  BSE's archive read from {day(h.from)} to {day(h.to)}
                  {h.complete ? " (complete)." : `, still going back to ${day(h.floor)} (a little more each day).`}
                </li>
              )}
              <li>Updated every Saturday morning (India time) by a scheduled run on GitHub; the header shows the last update.</li>
            </ul>
          </section>
        )}
        <section className="space-y-4">
          <h2 className="text-base font-semibold">The tabs</h2>
          {TAB_GUIDES.filter((g) => g.page !== "guide").map((g) => (
            <article key={g.page} className="rounded-xl border border-line bg-surface p-4">
              <h3 className="text-sm font-semibold">
                <a
                  href={pageHref(g.page)}
                  onClick={(e) => {
                    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
                    e.preventDefault();
                    navigate(g.page);
                  }}
                  className="underline-offset-2 hover:underline"
                >
                  {g.title}
                </a>
              </h3>
              <p className="mt-1 text-xs text-ink-2">{g.what}</p>
              <div className="mt-2 grid gap-3 text-xs leading-5 text-ink-2 md:grid-cols-2">
                {g.features.length > 0 && (
                  <div>
                    <h4 className="mb-1 font-semibold text-ink">Features</h4>
                    <ul className="list-disc space-y-1 pl-4">
                      {g.features.map((f) => (
                        <li key={f}>{f}</li>
                      ))}
                    </ul>
                  </div>
                )}
                <div>
                  <h4 className="mb-1 font-semibold text-ink">Period and how far back</h4>
                  <ul className="list-disc space-y-1 pl-4">
                    {g.period.map((f) => (
                      <li key={f}>{f}</li>
                    ))}
                  </ul>
                </div>
              </div>
            </article>
          ))}
        </section>
        <section className="space-y-3">
          <h2 className="text-base font-semibold">Figures the dashboard works out</h2>
          <p className="text-xs text-ink-2">
            Everything else is as the companies filed it: values, dates, names and terms come from the filings, each with its evidence (open an order to see it).
          </p>
          <dl className="space-y-3">
            {CALCULATIONS.map((c) => (
              <div key={c.name} className="rounded-xl border border-line bg-surface p-4">
                <dt className="text-sm font-semibold">{c.name}</dt>
                <dd className="mt-1 text-xs leading-5 text-ink-2">{c.how}</dd>
              </div>
            ))}
          </dl>
        </section>
        <p className="pb-8 text-[11px] text-ink-2">
          Disclosed orders only: listed companies must disclose material orders under SEBI's listing rules (LODR Regulation 30), and many disclose smaller
          ones. Not investment advice.
        </p>
      </main>
    </>
  );
}
