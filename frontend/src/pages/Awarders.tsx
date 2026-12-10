import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { EventList } from "../components/EventList";
import { Pager, ScopedPage, SidePanel, type Scope } from "../components/ScopedPage";
import { ThinSegmentedBar } from "../components/bars";
import { Pill, Segmented, StatTile, Swatch } from "../components/ui";
import { api, type AwarderRow, type UnresolvedAwarder } from "../lib/api";
import { count, cr, crLong, day, OWNERSHIP, plural, SECTION_ORDER, SECTIONS, subclassLabel } from "../lib/format";
import { navigate, useSearchState } from "../lib/router";

const LIMIT = 50;

/** How the government share was worked out (ownership.py). */
const BASIS: Record<string, string> = {
  type: "a government body by type",
  holdings: "from recorded shareholdings",
  kind_default: "by type: no shareholding recorded",
  none: "no ownership data",
};

function govtText(pct: number | null, fi: number | null): string {
  if (pct === null) return "–";
  const base = `${Math.round(pct * 10) / 10}%`;
  return fi !== null && fi > pct ? `${base} (${Math.round(fi * 10) / 10}% with LIC/banks)` : base;
}

function AwarderPanel({ awKey, scope, onClose }: { awKey: string; scope: Scope; onClose: () => void }) {
  const q = useQuery({ queryKey: ["awarder", awKey, scope.qs], queryFn: ({ signal }) => api.awarder(awKey, scope.qs, signal) });
  const a = q.data?.awarder;
  const events = q.data?.events ?? [];
  const disclosed = events.reduce((s, e) => s + (e.value.basis && ["exact", "approx", "computed"].includes(e.value.basis) ? (e.value.cr ?? 0) : 0), 0);
  return (
    <SidePanel
      label="Awarder details"
      title={a?.name ?? "Loading…"}
      sub={
        a ? (
          <span className="inline-flex flex-wrap items-center gap-1.5">
            {[subclassLabel(a.subclass), a.state, a.country && a.country !== "India" ? a.country : null].filter(Boolean).join(" · ")}
            <Pill tone={a.verified ? "neutral" : "warn"}>{a.verified ? "registry: verified" : "registry: unverified"}</Pill>
          </span>
        ) : null
      }
      onClose={onClose}
    >
      {q.isError && <p className="p-5 text-sm text-[color:var(--status-critical)]">Could not load this awarder: {String(q.error)}</p>}
      {a && (
        <div className="space-y-4 px-5 py-4 text-xs">
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
            <StatTile label="Orders" value={count(events.length)} sub={events.length >= 500 ? "latest 500 shown" : undefined} />
            <StatTile label="Disclosed value" value={crLong(disclosed)} />
            <StatTile
              label="Government holding today"
              value={a.govt_pct_today !== null ? `${Math.round(a.govt_pct_today * 10) / 10}%` : a.kind === "company" ? "unknown" : "by type"}
              sub={a.govt_pct_basis ? (BASIS[a.govt_pct_basis] ?? a.govt_pct_basis.replace(/_/g, " ")) : a.ownership ? (OWNERSHIP[a.ownership] ?? a.ownership) : undefined}
            />
          </div>

          {a.govt_pct_path.length > 0 && (
            <section>
              <h3 className="mb-1 font-semibold uppercase tracking-wide text-ink-2">How the government share adds up</h3>
              <ul className="list-disc pl-5 text-ink">
                {a.govt_pct_path.map((p, i) => (
                  <li key={i}>{p}</li>
                ))}
              </ul>
              {a.govt_pct_fi_today !== null && a.govt_pct_today !== null && a.govt_pct_fi_today > a.govt_pct_today && (
                <p className="mt-1 text-ink-2">
                  {Math.round(a.govt_pct_fi_today * 10) / 10}% when LIC, PSU banks and insurers count as government (the dashboard toggle).
                </p>
              )}
              {a.foreign_govt_pct_today ? <p className="mt-1 text-ink-2">Foreign governments hold {a.foreign_govt_pct_today}% (tracked apart).</p> : null}
            </section>
          )}

          {a.holdings.length > 0 && (
            <section>
              <h3 className="mb-1 font-semibold uppercase tracking-wide text-ink-2">Shareholdings (effective-dated)</h3>
              <table className="w-full">
                <thead>
                  <tr className="text-left text-ink-2">
                    <th className="py-1 font-medium">Holder</th>
                    <th className="py-1 text-right font-medium">%</th>
                    <th className="py-1 pl-3 font-medium">From</th>
                    <th className="py-1 font-medium">Until</th>
                    <th className="py-1 font-medium">Source</th>
                  </tr>
                </thead>
                <tbody>
                  {a.holdings.map((h, i) => (
                    <tr key={i} className="border-t border-line/60">
                      <td className="py-1 text-ink">
                        {h.holder}
                        {h.kind ? <span className="text-ink-2"> · {h.kind.replace(/_/g, " ")}</span> : null}
                      </td>
                      <td className="tnum py-1 text-right text-ink">{h.pct}</td>
                      <td className="tnum py-1 pl-3 text-ink-2">{h.start ?? "–"}</td>
                      <td className="tnum py-1 text-ink-2">{h.end ?? "–"}</td>
                      <td className="py-1 text-ink-2">
                        {h.source && /^https?:\/\//.test(h.source) ? (
                          <a href={h.source} target="_blank" rel="noopener noreferrer" className="underline-offset-2 hover:underline">
                            source ↗
                          </a>
                        ) : (
                          (h.source ?? "–")
                        )}
                        {!h.verified && " (unverified)"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}

          <section className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <h3 className="mb-1 font-semibold uppercase tracking-wide text-ink-2">Registry</h3>
              <dl className="space-y-1">
                {a.parents.length > 0 && (
                  <div>
                    <dt className="inline text-ink-2">Part of: </dt>
                    <dd className="inline text-ink">{a.parents.map((p) => p.name).join(" › ")}</dd>
                  </div>
                )}
                {a.cin && (
                  <div>
                    <dt className="inline text-ink-2">CIN: </dt>
                    <dd className="tnum inline text-ink">{a.cin}</dd>
                  </div>
                )}
                <div>
                  <dt className="inline text-ink-2">Kind: </dt>
                  <dd className="inline text-ink">{a.kind.replace(/_/g, " ")}</dd>
                </div>
                {a.source && (
                  <div>
                    <dt className="inline text-ink-2">Source: </dt>
                    <dd className="inline break-all text-ink">
                      {/^https?:\/\//.test(a.source) ? (
                        <a href={a.source} target="_blank" rel="noopener noreferrer" className="underline-offset-2 hover:underline">
                          {a.source} ↗
                        </a>
                      ) : (
                        a.source
                      )}
                    </dd>
                  </div>
                )}
                {a.notes && <p className="text-ink-2">{a.notes}</p>}
              </dl>
            </div>
            <div>
              <h3 className="mb-1 font-semibold uppercase tracking-wide text-ink-2">Known as</h3>
              <p className="text-ink">{a.aliases.length ? a.aliases.join(" · ") : "–"}</p>
              {a.children.length > 0 && (
                <>
                  <h3 className="mb-1 mt-3 font-semibold uppercase tracking-wide text-ink-2">Units and subsidiaries ({a.children.length})</h3>
                  <p className="text-ink">{a.children.map((c) => c.name).join(" · ")}</p>
                </>
              )}
            </div>
          </section>

          <section>
            <h3 className="mb-2 font-semibold uppercase tracking-wide text-ink-2">Orders placed with listed companies</h3>
            <EventList events={events} party="company" onOpen={(key) => scope.update({ order: key }, { push: true })} />
          </section>
        </div>
      )}
    </SidePanel>
  );
}

function RegistryTable({ rows, all, onOpen }: { rows: AwarderRow[]; all: boolean; onOpen: (key: string) => void }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <caption className="sr-only">Awarders in the registry</caption>
        <thead>
          <tr className="border-b border-line text-left text-ink-2">
            <th scope="col" className="py-2 pr-3 font-medium">
              Awarder
            </th>
            <th scope="col" className="py-2 pr-3 font-medium">
              Type
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium" title="Government holding at the order date (look-through); LIC/bank stakes in brackets">
              Govt holding
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Orders
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Disclosed ₹ Cr
            </th>
            {all && (
              <th scope="col" className="py-2 pr-3 font-medium">
                Section
              </th>
            )}
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Companies
            </th>
            <th scope="col" className="py-2 font-medium">
              Last order
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((a) => {
            const parts = SECTION_ORDER.filter((s) => a.by_section?.[s]).map((s) => ({
              key: s,
              value: a.by_section![s]!.events,
              color: SECTIONS[s].color,
              title: `${SECTIONS[s].label}: ${plural(a.by_section![s]!.events, "order")}`,
            }));
            return (
              <tr key={a.awarder_id} className="border-b border-line/60 last:border-0 hover:bg-hover">
                <td className="max-w-[22rem] py-2 pr-3">
                  <button type="button" onClick={() => onOpen(a.key)} className="block max-w-full truncate text-left font-medium text-ink underline-offset-2 hover:underline">
                    {a.name}
                  </button>
                  <span className="text-[11px] text-ink-2">
                    {[a.state, a.country && a.country !== "India" ? a.country : null].filter(Boolean).join(" · ")}
                    {!a.verified && (
                      <span className="ml-1.5">
                        <Pill tone="warn" title="Registry facts not yet checked against a primary source">
                          unverified
                        </Pill>
                      </span>
                    )}
                  </span>
                </td>
                <td className="py-2 pr-3 text-ink-2">{subclassLabel(a.subclass)}</td>
                <td className="tnum py-2 pr-3 text-right text-ink">{govtText(a.govt_pct, a.govt_pct_fi)}</td>
                <td className="tnum py-2 pr-3 text-right text-ink">{count(a.events)}</td>
                <td className="tnum py-2 pr-3 text-right text-ink">{cr(a.disclosed_cr)}</td>
                {all && (
                  <td className="w-24 py-2 pr-3">
                    <ThinSegmentedBar parts={parts} label={parts.map((p) => p.title).join(", ")} />
                  </td>
                )}
                <td className="tnum py-2 pr-3 text-right text-ink">{count(a.companies)}</td>
                <td className="tnum whitespace-nowrap py-2 text-ink-2">{day(a.last_date)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function UnresolvedTable({ rows, onSearch }: { rows: UnresolvedAwarder[]; onSearch: (name: string) => void }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <caption className="sr-only">Awarder names not in the registry</caption>
        <thead>
          <tr className="border-b border-line text-left text-ink-2">
            <th scope="col" className="py-2 pr-3 font-medium">
              Name as filed
            </th>
            <th scope="col" className="py-2 pr-3 font-medium">
              Classed as
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Orders
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Disclosed ₹ Cr
            </th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">
              Companies
            </th>
            <th scope="col" className="py-2 font-medium">
              Last order
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((a) => (
            <tr key={a.name} className="border-b border-line/60 last:border-0 hover:bg-hover">
              <td className="max-w-[26rem] py-2 pr-3">
                <button
                  type="button"
                  onClick={() => onSearch(a.name)}
                  title="Show these orders on the dashboard"
                  className="block max-w-full truncate text-left text-ink underline-offset-2 hover:underline"
                >
                  {a.name}
                </button>
              </td>
              <td className="py-2 pr-3 text-ink-2">
                {a.ownership ? (OWNERSHIP[a.ownership] ?? a.ownership) : "–"}
                {a.class_source ? ` · ${a.class_source.replace(/_/g, " ")}` : ""}
              </td>
              <td className="tnum py-2 pr-3 text-right text-ink">{count(a.events)}</td>
              <td className="tnum py-2 pr-3 text-right text-ink">{cr(a.disclosed_cr)}</td>
              <td className="tnum py-2 pr-3 text-right text-ink">{count(a.companies)}</td>
              <td className="tnum whitespace-nowrap py-2 text-ink-2">{day(a.last_date)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AwardersBody({ scope }: { scope: Scope }) {
  const [st, set] = useSearchState({ aw: "", av: "registry", ap: "0" });
  const resolved = st.av !== "new";
  const offset = Math.max(0, Number(st.ap) || 0);
  const q = useQuery({
    queryKey: ["awarders", scope.qs, resolved, offset],
    queryFn: ({ signal }) => api.awarders(scope.qs, resolved, LIMIT, offset, signal),
    placeholderData: keepPreviousData,
  });
  const all = scope.filters.tab === "overview";
  return (
    <section className="rounded-xl border border-line bg-surface p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="max-w-3xl">
          <h3 className="text-sm font-semibold text-ink">{resolved ? "Awarders in the registry" : "Awarders not in the registry yet"}</h3>
          <p className="text-xs text-ink-2">
            {q.data ? `${plural(q.data.total, resolved ? "awarder" : "name")} under these filters. ` : ""}
            {resolved
              ? "Matched to the registry of government bodies, PSUs, government-linked and major private companies. Click one for its ownership and orders."
              : "Names the filings give that the registry does not know; their class comes from rules (government patterns, company suffixes, CIN codes). These are the candidates for new registry entries. Click a name to see its orders."}
          </p>
          {resolved && all && (
            <p className="mt-1 text-xs text-ink-2">
              {SECTION_ORDER.map((s) => (
                <span key={s} className="mr-3 inline-flex items-center gap-1">
                  <Swatch color={SECTIONS[s].color} />
                  {SECTIONS[s].label}
                </span>
              ))}
            </p>
          )}
        </div>
        <Segmented
          label="Awarder list"
          value={resolved ? "registry" : "new"}
          onChange={(v) => set({ av: v, ap: "0" })}
          options={[
            { id: "registry", label: "In registry" },
            { id: "new", label: "Not in registry yet" },
          ]}
        />
      </div>
      {q.isError && <p className="text-sm text-[color:var(--status-critical)]">Could not load awarders: {String(q.error)}</p>}
      <div className={`transition-opacity ${q.isPlaceholderData ? "opacity-60" : ""}`}>
        {!q.data ? (
          <p className="py-8 text-center text-xs text-ink-2">Loading…</p>
        ) : q.data.items.length === 0 ? (
          <p className="py-8 text-center text-xs text-ink-2">No awarders for these filters</p>
        ) : resolved ? (
          <RegistryTable rows={q.data.items as AwarderRow[]} all={all} onOpen={(key) => set({ aw: key }, true)} />
        ) : (
          <UnresolvedTable
            rows={q.data.items as UnresolvedAwarder[]}
            onSearch={(name) => {
              scope.update({ q: name.slice(0, 100) });
              navigate("dashboard");
            }}
          />
        )}
      </div>
      {q.data && <Pager total={q.data.total} offset={offset} limit={LIMIT} onChange={(o) => set({ ap: String(o) })} />}
      {st.aw && <AwarderPanel awKey={st.aw} scope={scope} onClose={() => set({ aw: "" })} />}
    </section>
  );
}

export function AwardersPage() {
  return (
    <ScopedPage page="awarders" title="Awarders" blurb="Who places the orders: government bodies, PSUs, government-linked and private companies, at home and abroad">
      {(scope) => <AwardersBody scope={scope} />}
    </ScopedPage>
  );
}
