import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, type ReactNode } from "react";
import { api, type Evidence, type Filing, type OrderDetail } from "../lib/api";
import { cr, day, fxAmount, istDateTime, lag, OWNERSHIP, pct, reasonLabel, SECTIONS, STAGES, subclassLabel, valueText } from "../lib/format";
import { Pill, Swatch } from "./ui";

const RULES: Record<string, string> = {
  same_document: "Same document on both exchanges (identical file)",
  same_text: "Same letter text once the exchange address block is removed",
  xbrl_copy: "Structured XBRL copy of the same order (value and awarder agree)",
  cross_exchange_keys: "Separate BSE and NSE filings whose value, awarder and references match",
  revision: "Revised filing; its fields override the earlier one",
  press_release_companion: "Press release accompanying the order filing",
  reviewer_must: "Merged by a reviewer",
};

const ROLES: Record<string, string> = {
  primary: "Primary",
  xbrl: "XBRL copy",
  revision: "Revision",
  superseded: "Superseded",
  companion: "Press release",
  twin: "Same filing",
};

const SOURCES: Record<string, string> = {
  annexure: "Regulation 30 annexure",
  narrative: "Letter text",
  xbrl: "XBRL",
  headline: "Headline",
  subject: "Subject",
  table: "Table",
};

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-line px-5 py-4">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-2">{title}</h3>
      {children}
    </section>
  );
}

function Fact({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] text-ink-2">{k}</dt>
      <dd className="mt-0.5 text-sm text-ink">{v}</dd>
    </div>
  );
}

function EvidenceList({ items }: { items: Evidence[] }) {
  return (
    <ul className="space-y-2">
      {items.map((e, i) => (
        <li key={i} className="rounded-lg border border-line p-2.5">
          <div className="mb-1 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-2">
            <Pill title="Evidence level: E1 heuristic, E2 narrative pattern, E3 labelled field, E4 labelled and corroborated">E{e.level}</Pill>
            <span>{SOURCES[e.source] ?? e.source}</span>
            {e.page ? <span>· page {e.page}</span> : null}
          </div>
          <p className="whitespace-pre-wrap break-words text-xs text-ink">{e.text}</p>
        </li>
      ))}
    </ul>
  );
}

function FilingRow({ f }: { f: Filing }) {
  const positives = Array.isArray(f.why?.positives) ? (f.why!.positives as string[]) : [];
  return (
    <li className="rounded-lg border border-line p-2.5">
      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
        <span className="inline-flex h-4 items-center rounded bg-ink px-1 font-semibold text-surface">{f.exchange}</span>
        <Pill>{ROLES[f.role] ?? f.role}</Pill>
        {f.is_xbrl && <Pill>XBRL</Pill>}
        <span className="tnum text-ink-2">{istDateTime(f.disseminated_at)}</span>
      </div>
      <p className="mt-1 text-xs text-ink">{f.headline || f.subject}</p>
      {f.rule && f.rule !== "single" && (
        <p className="mt-1 text-[11px] text-ink-2">
          Why merged: {RULES[f.rule] ?? f.rule}
          {positives.length ? ` (agree on ${positives.join(", ").replace(/_/g, " ")})` : ""}
        </p>
      )}
      <div className="mt-1 flex flex-wrap items-center gap-3 text-[11px]">
        {f.value.cr !== null && <span className="tnum text-ink-2">₹{cr(f.value.cr)} Cr</span>}
        {f.awarder && <span className="truncate text-ink-2">{f.awarder}</span>}
        {f.url && (
          <a className="text-[color:var(--series-1)] underline-offset-2 hover:underline" href={f.url} target="_blank" rel="noopener noreferrer">
            Open filing ↗
          </a>
        )}
      </div>
    </li>
  );
}

export function OrderDrawer({ orderKey, qs, onClose }: { orderKey: string; qs: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["order", orderKey, qs], queryFn: ({ signal }) => api.order(orderKey, qs, signal) });
  const closeBtn = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    closeBtn.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const o: OrderDetail | undefined = q.data;
  return (
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true" aria-label="Order details">
      <button type="button" aria-label="Close details" className="absolute inset-0 cursor-default bg-black/30" onClick={onClose} />
      <div className="relative flex h-full w-full max-w-xl flex-col overflow-y-auto bg-surface shadow-2xl">
        <div className="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-line bg-surface px-5 py-4">
          <div className="min-w-0">
            <div className="text-xs text-ink-2">{o ? day(o.ist_date) : ""}</div>
            <h2 className="text-base font-semibold text-ink">{o?.company_name ?? "Loading…"}</h2>
            {o?.headline && <p className="mt-0.5 text-xs text-ink-2">{o.headline}</p>}
          </div>
          <button ref={closeBtn} type="button" onClick={onClose} className="rounded-md border border-line px-2 py-1 text-xs text-ink hover:bg-hover">
            Close
          </button>
        </div>

        {q.isError && <p className="p-5 text-sm text-[color:var(--status-critical)]">Could not load this order: {String(q.error)}</p>}

        {o && (
          <>
            <div className="px-5 py-4">
              <dl className="grid grid-cols-2 gap-x-4 gap-y-3">
                <Fact
                  k="Value"
                  v={
                    <span>
                      <span className="text-lg font-semibold">{valueText(o.value).main}</span>
                      {valueText(o.value).kind !== "undisclosed" && <span className="text-ink-2"> ₹ Cr</span>}
                      <span className="block text-[11px] text-ink-2">
                        {[
                          o.value.basis,
                          o.value.currency && o.value.currency !== "INR" && o.value.amount ? fxAmount(o.value.currency, o.value.amount) : null,
                          o.value.fx_rate ? `at ₹${o.value.fx_rate} per ${o.value.currency}` : null,
                          o.value.gst ? `GST ${o.value.gst}` : null,
                          o.value.level ? `evidence E${o.value.level}` : null,
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </span>
                  }
                />
                <Fact k="Stage" v={`${STAGES[o.stage ?? "UNKNOWN"] ?? o.stage}${o.counts_as_inflow ? "" : " (not counted as inflow)"}`} />
                <Fact
                  k="Section"
                  v={
                    <span className="inline-flex items-center gap-1.5">
                      <Swatch color={SECTIONS[o.section].color} shape="dot" />
                      {SECTIONS[o.section].label}
                    </span>
                  }
                />
                <Fact
                  k="Awarder type"
                  v={
                    <span>
                      {subclassLabel(o.subclass)}
                      <span className="block text-[11px] text-ink-2">
                        {[o.domicile?.toLowerCase(), o.ownership ? OWNERSHIP[o.ownership] : null, o.govt_pct !== null ? `govt holding ${o.govt_pct}%` : null, o.class_source ? `from ${o.class_source.replace(/_/g, " ")}` : null]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </span>
                  }
                />
                <Fact k="First filed" v={<span className="tnum">{istDateTime(o.first_disseminated_at)}</span>} />
                <Fact
                  k="Exchanges"
                  v={
                    <span>
                      {[o.on_bse ? "BSE" : null, o.on_nse ? "NSE" : null].filter(Boolean).join(" + ")}
                      {o.has_xbrl ? " + XBRL" : ""}
                      {o.exchange_lag_s !== null && <span className="block text-[11px] text-ink-2">{lag(o.exchange_lag_s)}</span>}
                    </span>
                  }
                />
                {o.materiality_pct !== null && <Fact k="Materiality" v={`${pct(o.materiality_pct)} of market cap`} />}
                {o.period_months !== null && <Fact k="Execution period" v={`${o.period_months} months`} />}
              </dl>
              {o.nature && (
                <p className="mt-3 rounded-lg bg-hover p-2.5 text-xs text-ink">
                  <span className="text-ink-2">Nature: </span>
                  {o.nature}
                </p>
              )}
              {o.needs_review && (
                <div className="mt-3 rounded-lg border border-[color:var(--status-warning)] p-2.5 text-xs">
                  <div className="mb-1 flex items-center gap-1.5 font-medium text-ink">
                    <svg aria-hidden width="12" height="12" viewBox="0 0 10 10">
                      <path d="M5 1 9.5 9h-9z" fill="var(--status-warning)" />
                    </svg>
                    Needs review: not counted in accepted totals
                  </div>
                  <ul className="list-disc pl-5 text-ink-2">
                    {o.review_reasons.map((r) => (
                      <li key={r}>{reasonLabel(r)}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            <Section title="Awarded by">
              <p className="text-sm text-ink">
                {o.awarder_undisclosed ? <span className="italic text-ink-2">Not named in the filing</span> : (o.awarder_name ?? "–")}
              </p>
              {o.awarder_descriptor && <p className="text-xs text-ink-2">Described as: {o.awarder_descriptor}</p>}
              {o.awarder_unit && <p className="text-xs text-ink-2">Unit: {o.awarder_unit}</p>}
              {o.end_client && (
                <p className="text-xs text-ink-2">
                  End client: {o.end_client}
                  {o.end_client_ownership ? ` (${OWNERSHIP[o.end_client_ownership] ?? o.end_client_ownership})` : ""}
                </p>
              )}
              {o.awarder ? (
                <div className="mt-2 rounded-lg border border-line p-2.5 text-xs">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium text-ink">{o.awarder.name}</span>
                    <Pill tone={o.awarder.verified ? "neutral" : "warn"}>{o.awarder.verified ? "registry: verified" : "registry: unverified"}</Pill>
                  </div>
                  <p className="mt-1 text-ink-2">
                    Matched by {o.awarder.match.method}
                    {o.awarder.match.alias ? ` on “${o.awarder.match.alias}”` : ""}
                    {o.awarder.parents.length ? ` · under ${o.awarder.parents.join(" › ")}` : ""}
                  </p>
                  {o.awarder.holdings.length > 0 && (
                    <table className="mt-2 w-full">
                      <caption className="mb-1 text-left text-ink-2">Shareholdings (effective-dated)</caption>
                      <thead>
                        <tr className="text-left text-ink-2">
                          <th className="py-1 font-medium">Holder</th>
                          <th className="py-1 text-right font-medium">%</th>
                          <th className="py-1 pl-3 font-medium">From</th>
                          <th className="py-1 font-medium">Source</th>
                        </tr>
                      </thead>
                      <tbody>
                        {o.awarder.holdings.map((h, i) => (
                          <tr key={i} className="border-t border-line/60">
                            <td className="py-1 text-ink">{h.holder}</td>
                            <td className="tnum py-1 text-right text-ink">{h.pct}</td>
                            <td className="tnum py-1 pl-3 text-ink-2">{h.start ?? "–"}</td>
                            <td className="py-1 text-ink-2">
                              {h.source ? (
                                /^https?:\/\//.test(h.source) ? (
                                  <a href={h.source} target="_blank" rel="noopener noreferrer" className="underline-offset-2 hover:underline">
                                    source ↗
                                  </a>
                                ) : (
                                  h.source
                                )
                              ) : (
                                "–"
                              )}
                              {!h.verified && " (unverified)"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              ) : (
                o.awarder_match?.ownership_path === undefined && (
                  <p className="mt-2 text-xs text-ink-2">Not in the awarder registry; the class comes from {o.class_source ? o.class_source.replace(/_/g, " ") : "rules"}.</p>
                )
              )}
              {o.awarder_match?.ownership_path && o.awarder_match.ownership_path.length > 0 && (
                <ul className="mt-2 list-disc pl-5 text-[11px] text-ink-2">
                  {o.awarder_match.ownership_path.map((p, i) => (
                    <li key={i}>{p}</li>
                  ))}
                </ul>
              )}
            </Section>

            <Section title={`Filings (${o.filings.length})`}>
              <ul className="space-y-2">
                {o.filings.map((f) => (
                  <FilingRow key={`${f.exchange}:${f.exch_id}:${f.item_index}`} f={f} />
                ))}
              </ul>
              {o.nse_listing && o.nse_listing.rows.length > 0 && (
                <div className="mt-3 text-xs">
                  <p className="text-ink-2">
                    Also listed in NSE's daily announcements file
                    {o.nse_listing.match === "unique" ? ", as the company's only order filing that day" : ", among several order filings by the company that day"} (the
                    file has no document link):
                  </p>
                  <ul className="mt-1 list-disc pl-5 text-ink">
                    {o.nse_listing.rows.map((r, i) => (
                      <li key={i}>
                        {r.subject}
                        {r.description ? ` · ${r.description}` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {o.possible_duplicates.length > 0 && (
                <p className="mt-3 text-xs text-ink-2">
                  {o.possible_duplicates.length} possible duplicate{o.possible_duplicates.length > 1 ? "s" : ""} kept separate pending review.
                </p>
              )}
            </Section>

            {o.evidence && (
              <Section title="Evidence">
                {o.evidence.value && o.evidence.value.length > 0 && (
                  <div className="mb-3">
                    <h4 className="mb-1 text-xs font-medium text-ink">Value</h4>
                    <EvidenceList items={o.evidence.value} />
                  </div>
                )}
                {o.evidence.awarder && o.evidence.awarder.length > 0 && (
                  <div>
                    <h4 className="mb-1 text-xs font-medium text-ink">Awarder</h4>
                    <EvidenceList items={o.evidence.awarder} />
                  </div>
                )}
              </Section>
            )}
          </>
        )}
      </div>
    </div>
  );
}
