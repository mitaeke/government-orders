import type { ReactNode } from "react";
import type { Evidence, Filing, Market, OrderDetail, Tag } from "../lib/api";
import {
  cr,
  day,
  fxAmount,
  istDateTime,
  lag,
  MARKET_FLAGS,
  monthLabel,
  MCAP_SOURCES,
  OWNERSHIP,
  pct,
  reasonLabel,
  SECTIONS,
  signedPct,
  STAGES,
  subclassLabel,
  valueText,
} from "../lib/format";
import { Pill, Swatch } from "./ui";

/** what this filing is in its order's thread (govorders/pipeline/lifecycle.py) */
const THREAD_ROLES: Record<string, string> = {
  counted: "This filing is the order: its value counts once, here, though other filings disclose it too.",
  precursor: "An earlier step of an order awarded later (L1 or letter of intent); the award counts.",
  follow_up: "A later filing of an order already disclosed: its value is counted on that filing, not again.",
  first: "The first of several filings of one order (no award yet).",
  cancelled: "Cancelled since: a later filing cancels this order, so its value is not counted as inflow.",
  cancellation: "This filing cancels an order disclosed earlier.",
};

const RULES: Record<string, string> = {
  same_document: "Same document on both exchanges (identical file)",
  same_text: "Same letter text once the exchange address block is removed",
  xbrl_copy: "Structured XBRL copy of the same order (value and awarder agree)",
  cross_exchange_keys: "Separate BSE and NSE filings whose value, awarder and references match",
  revision: "Revised filing; its fields override the earlier one",
  press_release_companion: "Press release accompanying the order filing",
  xbrl_parts: "XBRL copies listing one by one the orders this filing gives as a single total (counted once)",
  reviewer_must: "Merged by a reviewer",
};

const ROLES: Record<string, string> = {
  primary: "Primary",
  xbrl: "XBRL copy",
  xbrl_part: "XBRL copy of one order in the total",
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

export function Section({ title, children }: { title: string; children: ReactNode }) {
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

export function EvidenceList({ items }: { items: Evidence[] }) {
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

export function FilingRow({ f }: { f: Filing }) {
  const positives = Array.isArray(f.why?.positives) ? (f.why!.positives as string[]) : [];
  const partsSum = typeof f.why?.parts_sum === "number" ? (f.why.parts_sum as number) : null;
  const partsTotal = typeof f.why?.parts_total === "number" ? (f.why.parts_total as number) : null;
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
          {f.rule === "xbrl_parts" && partsSum !== null && partsTotal !== null
            ? ` (the XBRL amounts add up to ₹${cr(partsSum / 1e7)} Cr; the filing's total is ₹${cr(partsTotal / 1e7)} Cr)`
            : positives.length ? ` (agree on ${positives.join(", ").replace(/_/g, " ")})` : ""}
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

/** How the stock moved around the news, against its benchmark. */
const NEWS_TIMING: Record<string, string> = {
  pre_open: "before the 09:15 open",
  market_hours: "during market hours",
  after_close: "after the 15:30 close",
  closed_day: "on a day the market was shut",
};

/** Facts worth checking about an order, stated as facts (the enrich stage's caution codes). */
const CAUTION: Record<string, string> = {
  revenue_2x: "The order is at least twice the company's revenue in the year it is measured against.",
  buyer_unknown: "The filing does not name the buyer, say what kind of buyer it is, or where it is.",
  runup: "The stock beat the market by 20% or more in the ten sessions before the news.",
  burst: "Five or more orders in 30 days that together come to at least a year's revenue.",
  sme_first_foreign: "An SME company's first order from abroad in the data.",
};

function OrderRecord({ o }: { o: OrderDetail }) {
  const r = o.record;
  if (!r || r.prior_orders === null) return null;
  const parts: string[] = [];
  if (r.x_median !== null) parts.push(`${r.x_median.toFixed(1)}× its median order of the three years before`);
  if (r.prior_orders === 0) parts.push("its first order in the data");
  else if (r.prior_bigger === null) parts.push(`its largest of ${r.prior_orders + 1} orders in the data`);
  else parts.push(`its largest since ${day(r.prior_bigger)}`);
  if (r.nth_from_buyer !== null && r.nth_from_buyer > 1) parts.push(`order no. ${r.nth_from_buyer} from this buyer`);
  return <Fact k="Its record" v={parts.join("; ")} />;
}

export function MarketReaction({ m, materiality }: { m: Market; materiality: number | null }) {
  const path = m.path ?? [];
  return (
    <div className="text-xs">
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-4">
        <Fact k="Abnormal return, T0" v={<span className="tnum">{signedPct(m.ar_t0)}</span>} />
        <Fact k="T+1" v={<span className="tnum">{signedPct(m.ar_t1)}</span>} />
        <Fact k="Cumulative, T0 to T+5" v={<span className="tnum">{m.complete ? signedPct(m.car_0_5) : "pending"}</span>} />
        <Fact k="Volume on T0" v={<span className="tnum">{m.vol_ratio !== null ? `${m.vol_ratio.toFixed(1)}× usual` : "–"}</span>} />
        {m.news_timing && <Fact k="News out" v={NEWS_TIMING[m.news_timing] ?? m.news_timing} />}
        {m.gap_t0 != null && (
          <Fact
            k="Gap at open, T0"
            v={
              <span className="tnum" title="T0's open against the previous close; in brackets, less the index's own gap">
                {signedPct(m.gap_t0)}
                {m.gap_ar_t0 != null ? ` (${signedPct(m.gap_ar_t0)} vs index)` : ""}
              </span>
            }
          />
        )}
        {m.runup_10 != null && (
          <Fact
            k="Run-up before the news"
            v={<span className="tnum" title="Abnormal returns of the ten sessions before T0, added up">{signedPct(m.runup_10)}</span>}
          />
        )}
        {m.turnover_cr != null && (
          <Fact
            k="Traded a session"
            v={<span className="tnum" title="Median value traded in the 20 sessions before T0">₹{cr(m.turnover_cr)} Cr</span>}
          />
        )}
      </dl>
      {m.circuit_t0 && (
        <p className="mt-2 text-[11px] leading-4 text-ink">
          {m.circuit_t0 === "upper"
            ? "The stock hit its upper price band (circuit) on T0: few sellers, so buying at that price was hardly possible."
            : "The stock hit its lower price band (circuit) on T0: few buyers at that price."}
        </p>
      )}
      <p className="mt-2 text-[11px] leading-4 text-ink-2">
        T0 = {day(m.t0)} ({m.exchange}), against {m.benchmark ?? "the index"}.
        {m.mcap_cr !== null && (
          <>
            {" "}
            Market cap ₹{cr(m.mcap_cr)} Cr{m.mcap_as_of ? ` as on ${day(m.mcap_as_of)}` : ""} ({MCAP_SOURCES[m.mcap_source ?? ""] ?? m.mcap_source})
            {materiality !== null ? `, so the order is ${pct(materiality)} of it.` : "."}
            {m.mcap_as_of && m.ref_day && m.mcap_as_of > m.ref_day
              ? ` That figure is from after the news: none from before it (the close of ${day(m.ref_day)}) was loaded.`
              : ""}
          </>
        )}
      </p>
      {m.flags.length > 0 && (
        <ul className="mt-2 flex flex-wrap gap-1.5">
          {m.flags.map((f) => (
            <li key={f}>
              <Pill tone={f === "window_incomplete" ? "neutral" : "warn"}>{MARKET_FLAGS[f] ?? f.replace(/_/g, " ")}</Pill>
            </li>
          ))}
        </ul>
      )}
      {path.length > 0 && (
        <details className="mt-2">
          <summary className="cursor-pointer text-[11px] text-ink-2 hover:text-ink">Day by day</summary>
          <table className="mt-1 w-full">
            <thead>
              <tr className="text-left text-ink-2">
                <th className="py-1 font-medium">Session</th>
                <th className="py-1 font-medium">Date</th>
                <th className="py-1 text-right font-medium">Stock</th>
                <th className="py-1 text-right font-medium">Index</th>
                <th className="py-1 text-right font-medium">Abnormal</th>
              </tr>
            </thead>
            <tbody>
              {path.map(([k, d, r, b, ar]) => (
                <tr key={k} className={`border-t border-line/60 ${k === 0 ? "font-medium" : ""}`}>
                  <td className="tnum py-1 text-ink">{k === 0 ? "T0" : k > 0 ? `T+${k}` : `T${k}`}</td>
                  <td className="tnum py-1 text-ink-2">{day(d)}</td>
                  <td className="tnum py-1 text-right text-ink">{signedPct(r)}</td>
                  <td className="tnum py-1 text-right text-ink-2">{signedPct(b)}</td>
                  <td className="tnum py-1 text-right text-ink">{signedPct(ar)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </div>
  );
}

function TagList({ title, tags }: { title: string; tags: Tag[] }) {
  return (
    <div>
      <h4 className="mb-1 text-[11px] text-ink-2">{title}</h4>
      <ul className="space-y-1.5">
        {tags.map((t, i) => (
          <li key={t.key} className="text-xs">
            <span className="font-medium text-ink">{t.label}</span>
            {i === 0 && title === "Sector" && tags.length > 1 && <span className="text-ink-2"> (primary)</span>}
            {t.evidence.length > 0 && <span className="block text-[11px] text-ink-2">{t.evidence.slice(0, 4).join(" · ")}</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Everything known about one order: value, stage, section, awarder, its filings and the evidence. */
export function OrderDetailBody({ o, reasons }: { o: OrderDetail; reasons?: (r: string) => string }) {
  const label = reasons ?? reasonLabel;
  return (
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
          {o.thread && (
            <Fact
              k="One order, several filings"
              v={
                <span>
                  {THREAD_ROLES[o.thread.role ?? ""] ?? "Part of one order disclosed in several filings."}
                  {o.thread.first_disclosure && (
                    <span className="block text-[11px] text-ink-2">first disclosed {day(o.thread.first_disclosure)}</span>
                  )}
                </span>
              }
            />
          )}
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
          {o.recipient && (
            <Fact
              k="Received by"
              v={
                <span>
                  {o.recipient}
                  <span className="block text-[11px] text-ink-2">named in the filing as the company's subsidiary, joint venture or unit</span>
                </span>
              }
            />
          )}
          {o.materiality_pct !== null && <Fact k="Materiality" v={`${pct(o.materiality_pct)} of market cap`} />}
          {o.revenue_pct != null && o.revenue && (
            <Fact
              k="Against revenue"
              v={
                <span>
                  {pct(o.revenue_pct)} of a year's revenue
                  <span className="block text-[11px] text-ink-2">
                    ₹{cr(o.revenue.cr)} Cr in the year to {o.revenue.fy_end ? monthLabel(o.revenue.fy_end) : "–"},{" "}
                    {o.revenue.basis === "consolidated" ? "the group's (consolidated)" : "the company's own (standalone)"}: the
                    last year whose results were out before this order
                  </span>
                </span>
              }
            />
          )}
          {o.period_months !== null && <Fact k="Execution period" v={`${o.period_months} months`} />}
          <OrderRecord o={o} />
        </dl>
        {o.caution && o.caution.length > 0 && (
          <div className="mt-3 rounded-lg border border-[color:var(--status-warning)]/40 p-2.5 text-xs">
            <p className="font-medium text-ink">Worth checking</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4 text-ink">
              {o.caution.map((c) => (
                <li key={c}>{CAUTION[c] ?? c}</li>
              ))}
            </ul>
          </div>
        )}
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
              {o.text_only
                ? "Read from text, not verified: its value or buyer comes only from the filing's sentences"
                : "Needs review: not counted in accepted totals"}
            </div>
            <ul className="list-disc pl-5 text-ink-2">
              {o.review_reasons.map((r) => (
                <li key={r}>{label(r)}</li>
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
        {o.awarder_unit && <p className="text-xs text-ink-2">Unit or place: {o.awarder_unit}</p>}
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

      {((o.sectors && o.sectors.length > 0) || (o.schemes && o.schemes.length > 0)) && (
        <Section title="Sector and scheme">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {o.sectors && o.sectors.length > 0 && <TagList title="Sector" tags={o.sectors} />}
            {o.schemes && o.schemes.length > 0 && <TagList title="Government scheme" tags={o.schemes} />}
          </div>
          <p className="mt-2 text-[11px] text-ink-2">Tagged by keyword rules on the order's nature, headline, awarder and letter text; the matches are listed.</p>
        </Section>
      )}

      {o.market && (
        <Section title="Price reaction">
          <MarketReaction m={o.market} materiality={o.materiality_pct} />
        </Section>
      )}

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
              {o.nse_listing.match === "unique"
                ? ", as the company's only order filing that day"
                : o.nse_listing.match === "agrees"
                  ? ", in a line whose description matches this order"
                  : ", among several order filings by the company that day"}{" "}
              (the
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
  );
}
