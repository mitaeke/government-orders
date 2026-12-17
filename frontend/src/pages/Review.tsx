import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { AppHeader } from "../components/AppHeader";
import { OrderDetailBody } from "../components/OrderDetail";
import { OrderDrawer } from "../components/OrderDrawer";
import { AwarderForm, btnCls, ExcludeForm, Field, inputCls, primaryBtnCls, StageForm, ValueForm } from "../components/ReviewForms";
import { Pill } from "../components/ui";
import { api, type OrderDetail } from "../lib/api";
import { awarderText, count, cr, day, fxAmount, istDateTime, plural, reasonLabel, STAGES } from "../lib/format";
import {
  ApiError,
  credentials,
  review,
  type ActionResult,
  type AuditEntry,
  type DupPair,
  type FixIn,
  type Override,
  type QueueEvent,
  type QueueFiling,
  type ReviewStats,
} from "../lib/review";
import { useSearchState } from "../lib/router";
import { TabGuide } from "../components/TabGuide";

type Kind = "orders" | "duplicates" | "filings" | "audit";
const PAGE = 50;

// -- shared bits ------------------------------------------------------------------------------------
function useInvalidateAll() {
  const qc = useQueryClient();
  return () => {
    for (const k of ["review-queue", "review-stats", "review-decisions", "review-audit", "order", "orders", "summary", "meta"]) {
      void qc.invalidateQueries({ queryKey: [k] });
    }
  };
}

function valueLine(v: QueueEvent["value"]): string {
  if (!v.basis || v.basis === "undisclosed" || (v.inr_sort === null && !v.amount)) return "Value undisclosed";
  const inr = !v.currency || v.currency === "INR";
  const fx = !inr && v.amount ? ` (${fxAmount(v.currency!, v.amount)})` : "";
  if ((v.basis === "range" || v.basis === "band") && inr && v.amount) {
    const hi = v.amount_high ? `–${cr(Number(v.amount_high) / 1e7)}` : "+";
    return `₹${cr(Number(v.amount) / 1e7)}${hi} Cr (${v.basis})`;
  }
  const main = v.inr_sort !== null ? `₹${cr(v.inr_sort / 1e7)} Cr` : v.amount ? fxAmount(v.currency ?? "INR", v.amount) : "–";
  const approx = v.basis === "approx" ? "≈ " : v.basis === "upto" ? "≤ " : v.basis === "over" ? "> " : "";
  return `${approx}${main}${v.basis === "range" || v.basis === "band" ? ` (${v.basis})` : ""}${fx}`;
}

const DUP_RULES: Record<string, string> = {
  "possible_duplicate:xbrl": "An XBRL form whose value or awarder does not match the PDF",
  "possible_duplicate:same_text": "Same letter text, but a value, awarder or reference differs",
  "possible_duplicate:companion": "A press release that may describe this order",
  possible_duplicate: "Close in time and agree on some keys",
};

function ExchangeBadges({ e }: { e: { on_bse: boolean; on_nse: boolean; has_xbrl: boolean } }) {
  return (
    <span className="inline-flex gap-0.5">
      {e.on_bse && <span className="inline-flex h-4 items-center rounded bg-ink px-1 text-[10px] font-semibold text-surface">BSE</span>}
      {e.on_nse && <span className="inline-flex h-4 items-center rounded bg-ink px-1 text-[10px] font-semibold text-surface">NSE</span>}
      {e.has_xbrl && <span className="inline-flex h-4 items-center rounded border border-line px-1 text-[10px] text-ink-2">XBRL</span>}
    </span>
  );
}

function Notice({ tone = "info", children }: { tone?: "info" | "error" | "ok"; children: ReactNode }) {
  const border = tone === "error" ? "var(--status-critical)" : tone === "ok" ? "var(--status-good)" : "var(--border)";
  return (
    <div role={tone === "error" ? "alert" : "status"} className="rounded-lg border bg-surface p-3 text-sm text-ink" style={{ borderColor: border }}>
      {children}
    </div>
  );
}

function errText(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 401) return "The admin token was not accepted. Unlock review again.";
    if (e.status === 403) return "Review is read-only on this server.";
    return e.message;
  }
  return String(e);
}

// -- access -----------------------------------------------------------------------------------------
function useAccess() {
  const [version, setVersion] = useState(0);
  const status = useQuery({ queryKey: ["review-status", version], queryFn: ({ signal }) => review.status(signal), staleTime: 5 * 60_000 });
  return { status: status.data, loading: status.isLoading, refresh: () => setVersion((v) => v + 1) };
}

function AccessBar({ access }: { access: ReturnType<typeof useAccess> }) {
  const [token, setToken] = useState("");
  const [name, setName] = useState(credentials.name());
  const [tried, setTried] = useState(false);
  const s = access.status;
  if (!s) return null;
  if (!s.enabled && (s as { published_copy?: boolean }).published_copy) {
    return (
      <Notice>
        This is the published copy, updated automatically: you can browse what is held back and why, but decisions are made in the full app
        (running it yourself is described in docs/DEPLOY.md).
      </Notice>
    );
  }
  if (!s.enabled) {
    return (
      <Notice>
        Review is read-only on this server: you can browse the queue, but decisions are disabled. Start the API with <code className="text-xs">GOVORDERS_ADMIN_TOKEN</code> set to
        enable them.
      </Notice>
    );
  }
  if (s.authorized) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink">
        <span>
          Reviewing as <strong className="font-medium">{credentials.name() || "admin"}</strong>. Every decision is kept in the audit log and survives reprocessing.
        </span>
        <button
          type="button"
          className={btnCls}
          onClick={() => {
            credentials.set("", credentials.name());
            access.refresh();
          }}
        >
          Lock
        </button>
      </div>
    );
  }
  const submit = (e: FormEvent) => {
    e.preventDefault();
    credentials.set(token.trim(), name.trim());
    setTried(true);
    setToken("");
    access.refresh();
  };
  return (
    <form onSubmit={submit} className="flex flex-wrap items-end gap-3 rounded-lg border border-line bg-surface p-3">
      <p className="w-full text-sm text-ink">Unlock review to record decisions. The token stays in this browser tab only.</p>
      <div className="w-56">
        <Field label="Admin token">{(id) => <input id={id} type="password" autoComplete="current-password" className={inputCls} value={token} onChange={(e) => setToken(e.target.value)} required />}</Field>
      </div>
      <div className="w-48">
        <Field label="Your name (for the audit log)">{(id) => <input id={id} className={inputCls} value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />}</Field>
      </div>
      <button type="submit" className={primaryBtnCls}>
        Unlock
      </button>
      {tried && !s.authorized && <p className="w-full text-xs text-[color:var(--status-critical)]">That token was not accepted.</p>}
    </form>
  );
}

// -- orders queue ---------------------------------------------------------------------------------------
function ReasonPills({ reasons, max = 4 }: { reasons: QueueEvent["reasons"]; max?: number }) {
  const shown = reasons.slice(0, max);
  return (
    <span className="flex flex-wrap gap-1">
      {shown.map((r) => (
        <Pill key={r.code} tone="warn" title={r.code}>
          {r.label}
        </Pill>
      ))}
      {reasons.length > max && <Pill>+{reasons.length - max} more</Pill>}
    </span>
  );
}

function QueueRow({ e, selected, onSelect }: { e: QueueEvent; selected: boolean; onSelect: () => void }) {
  return (
    <li>
      <button
        type="button"
        onClick={onSelect}
        aria-current={selected ? "true" : undefined}
        className={`w-full border-b border-line px-3 py-2.5 text-left hover:bg-hover ${selected ? "bg-hover shadow-[inset_3px_0_0_var(--text-primary)]" : ""}`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="truncate text-sm font-medium text-ink">{e.company_name}</span>
          <span className="flex shrink-0 items-center gap-1.5">
            <ExchangeBadges e={e} />
            <span className="tnum text-[11px] text-ink-2">{day(e.ist_date)}</span>
          </span>
        </div>
        {e.headline && <p className="mt-0.5 line-clamp-2 text-xs text-ink-2">{e.headline}</p>}
        <p className="mt-1 text-xs text-ink">
          <span className="tnum">{valueLine(e.value)}</span>
          <span className="text-ink-2"> · </span>
          <span>{awarderText(e) || "Awarder not found"}</span>
        </p>
        <div className="mt-1.5">
          <ReasonPills reasons={e.reasons} />
        </div>
      </button>
    </li>
  );
}

function DecisionsOnRecord({ orderKey, canWrite, onChanged }: { orderKey: string; canWrite: boolean; onChanged: (r: ActionResult) => void }) {
  const q = useQuery({ queryKey: ["review-decisions", orderKey], queryFn: ({ signal }) => review.decisions(orderKey, signal) });
  const undo = useMutation({
    mutationFn: (x: { kind: "override" | "link"; id: number }) => (x.kind === "override" ? review.undoOverride(x.id) : review.undoLink(x.id)),
    onSuccess: onChanged,
  });
  const d = q.data;
  if (!d || (d.overrides.length === 0 && d.links.length === 0)) return null;
  const groups: Record<string, string> = {
    value: "Value set",
    awarder: "Awarder set",
    stage: "Stage set",
    details: "Details set",
    accept: "Accepted",
    exclude: "Removed",
    decision: "Filing decided",
  };
  const describe = (o: Override): string => {
    const v = o.value as Record<string, unknown>;
    if (o.group === "value") return v.basis === "undisclosed" ? "not disclosed" : `${v.basis} ${v.currency} ${v.amount}${v.amount_high ? `–${v.amount_high}` : ""}`;
    if (o.group === "awarder") return String(v.name ?? v.key ?? (v.undisclosed ? `undisclosed${v.descriptor ? `: ${v.descriptor}` : ""}` : ""));
    if (o.group === "stage") return STAGES[String(v.stage)] ?? String(v.stage);
    if (o.group === "decision") return String(v.decision).replace("_", " ");
    if (o.group === "exclude") return String(v.reason).replace(/_/g, " ");
    return "";
  };
  return (
    <section className="rounded-lg border border-line p-3">
      <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-2">Decisions on record</h3>
      <ul className="space-y-1.5 text-xs">
        {d.overrides.map((o) => (
          <li key={`o${o.id}`} className="flex flex-wrap items-center justify-between gap-2">
            <span className="min-w-0 text-ink">
              <strong className="font-medium">{groups[o.group] ?? o.group}</strong> {describe(o)}
              <span className="text-ink-2">
                {" "}
                · filing {o.announcement_id}
                {o.item_index >= 0 ? ` #${o.item_index}` : ""} · {o.actor ?? "?"}, {istDateTime(o.at)}
                {o.note ? ` · “${o.note}”` : ""}
              </span>
            </span>
            {canWrite && (
              <button type="button" className="text-ink-2 underline-offset-2 hover:underline disabled:opacity-50" disabled={undo.isPending} onClick={() => undo.mutate({ kind: "override", id: o.id })}>
                Undo
              </button>
            )}
          </li>
        ))}
        {d.links.map((l) => (
          <li key={`l${l.id}`} className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-ink">
              <strong className="font-medium">{l.kind === "must" ? "Merged with another order" : "Kept apart from another order"}</strong>
              <span className="text-ink-2">
                {" "}
                · {l.actor ?? "?"}, {istDateTime(l.at)}
              </span>
            </span>
            {canWrite && (
              <button type="button" className="text-ink-2 underline-offset-2 hover:underline disabled:opacity-50" disabled={undo.isPending} onClick={() => undo.mutate({ kind: "link", id: l.id })}>
                Undo
              </button>
            )}
          </li>
        ))}
      </ul>
      {undo.isError && <p className="mt-2 text-xs text-[color:var(--status-critical)]">{errText(undo.error)}</p>}
    </section>
  );
}

type Panel = null | "value" | "awarder" | "stage" | "exclude";

function reasonLabeler(stats?: ReviewStats): (r: string) => string {
  const labels = new Map((stats?.by_reason ?? []).map((x) => [x.family, x.label]));
  return (r: string) => {
    const fam = r.split(":").slice(0, 2).join(":");
    return labels.get(fam) ?? reasonLabel(r);
  };
}

function OrderReview({ orderKey, canWrite, onResult, stats }: { orderKey: string; canWrite: boolean; onResult: (r: ActionResult, verb: string) => void; stats?: ReviewStats }) {
  const q = useQuery({ queryKey: ["order", orderKey, ""], queryFn: ({ signal }) => api.order(orderKey, "", signal) });
  const [panel, setPanel] = useState<Panel>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    setPanel(null);
    setErr(null);
  }, [orderKey]);
  const run = useMutation({
    mutationFn: async (x: { verb: string; fn: () => Promise<ActionResult> }) => ({ r: await x.fn(), verb: x.verb }),
    onSuccess: ({ r, verb }) => {
      setPanel(null);
      setErr(null);
      onResult(r, verb);
    },
    onError: (e) => setErr(errText(e)),
  });
  const o: OrderDetail | undefined = q.data;
  if (q.isError) return <Notice tone="error">Could not load this order: {String(q.error)}</Notice>;
  if (!o) return <p className="p-6 text-sm text-ink-2">Loading…</p>;
  const busy = run.isPending;
  const fix = (verb: string, body: FixIn) => run.mutate({ verb, fn: () => review.fix(orderKey, body) });
  const tab = (id: Exclude<Panel, null>, label: string) => (
    <button type="button" aria-expanded={panel === id} className={`${btnCls} ${panel === id ? "border-ink bg-hover" : ""}`} disabled={!canWrite || busy} onClick={() => setPanel(panel === id ? null : id)}>
      {label}
    </button>
  );
  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-line bg-surface">
        <div className="border-b border-line px-4 py-3">
          <div className="text-xs text-ink-2">{day(o.ist_date)}</div>
          <h2 className="text-base font-semibold text-ink">{o.company_name}</h2>
          {o.headline && <p className="mt-0.5 text-xs text-ink-2">{o.headline}</p>}
          <div className="mt-2 flex flex-wrap gap-3 text-xs">
            {o.filings
              .filter((f) => f.url)
              .map((f) => (
                <a key={`${f.exchange}${f.exch_id}${f.item_index}`} href={f.url!} target="_blank" rel="noopener noreferrer" className="text-[color:var(--series-1)] underline-offset-2 hover:underline">
                  {f.exchange}
                  {f.is_xbrl ? " XBRL" : ""} filing ↗
                </a>
              ))}
          </div>
        </div>
        <div className="space-y-3 px-4 py-3">
          <div className="flex flex-wrap gap-2">
            <button type="button" className={primaryBtnCls} disabled={!canWrite || busy} onClick={() => run.mutate({ verb: "Accepted", fn: () => review.accept(orderKey) })}>
              {busy ? "Saving…" : "Accept as shown"}
            </button>
            {tab("value", "Fix value")}
            {tab("awarder", "Fix awarder")}
            {tab("stage", "Fix stage")}
            {tab("exclude", "Not an order…")}
          </div>
          {!canWrite && <p className="text-xs text-ink-2">Unlock review above to record decisions.</p>}
          {err && <p className="text-xs text-[color:var(--status-critical)]">{err}</p>}
          {panel === "value" && <ValueForm current={o.value} busy={busy} onSubmit={(v, accept, note) => fix("Value saved", { value: v, accept, note: note || undefined })} />}
          {panel === "awarder" && (
            <AwarderForm
              current={{ name: o.awarder_name, undisclosed: o.awarder_undisclosed, descriptor: o.awarder_descriptor, end_client: o.end_client }}
              busy={busy}
              onSubmit={(a, accept, note) => fix("Awarder saved", { awarder: a, accept, note: note || undefined })}
            />
          )}
          {panel === "stage" && <StageForm current={o.stage} busy={busy} onSubmit={(b) => fix("Stage saved", b)} />}
          {panel === "exclude" && <ExcludeForm busy={busy} onSubmit={(reason, note) => run.mutate({ verb: "Removed", fn: () => review.exclude(orderKey, reason, note) })} />}
        </div>
      </div>
      <DecisionsOnRecord orderKey={orderKey} canWrite={canWrite} onChanged={(r) => onResult(r, "Undone")} />
      <div className="rounded-lg border border-line bg-surface">
        <OrderDetailBody o={o} reasons={reasonLabeler(stats)} />
      </div>
    </div>
  );
}

function OrdersQueue({ st, set, stats, canWrite }: { st: State; set: SetState; stats?: ReviewStats; canWrite: boolean }) {
  const [offset, setOffset] = useState(0);
  const [qInput, setQInput] = useState(st.q);
  const [flash, setFlash] = useState<{ tone: "ok" | "info"; text: string } | null>(null);
  const invalidate = useInvalidateAll();
  useEffect(() => setOffset(0), [st.reason, st.q]);
  const q = useQuery({
    queryKey: ["review-queue", "orders", st.reason, st.q, offset],
    queryFn: ({ signal }) => review.queue<QueueEvent>("orders", { reason: st.reason, q: st.q, offset, limit: PAGE }, signal),
    placeholderData: keepPreviousData,
  });
  const items = useMemo(() => q.data?.items ?? [], [q.data]);
  useEffect(() => {
    if (!st.sel && items.length) set({ sel: items[0].key });
  }, [items, st.sel, set]);

  const onResult = (r: ActionResult, verb: string) => {
    const idx = items.findIndex((x) => x.key === st.sel);
    const next = items.find((x, i) => i > idx && x.key !== st.sel) ?? items.find((x) => x.key !== st.sel);
    if (r.key && r.needs_review) {
      setFlash({ tone: "info", text: `${verb}. The order still needs review for the reasons shown.` });
      set({ sel: r.key });
    } else {
      setFlash({ tone: "ok", text: `${verb}. ${r.key ? "The order is now published on the dashboard." : "The order was removed."} (${r.seconds}s)` });
      set({ sel: next?.key ?? "" });
    }
    invalidate();
  };

  const reasons = stats?.by_reason ?? [];
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
      <section aria-label="Orders waiting for review" className="min-w-0 rounded-lg border border-line bg-surface">
        <div className="space-y-2 border-b border-line p-3">
          <div className="grid gap-2 sm:grid-cols-2">
            <Field label="Reason">
              {(id) => (
                <select id={id} className={inputCls} value={st.reason} onChange={(e) => set({ reason: e.target.value, sel: "" })}>
                  <option value="">All reasons ({count(stats?.orders)})</option>
                  {reasons.map((r) => (
                    <option key={r.family} value={r.family}>
                      {r.label} ({count(r.events)})
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                set({ q: qInput.trim(), sel: "" });
              }}
            >
              <Field label="Company or headline">{(id) => <input id={id} type="search" className={inputCls} value={qInput} onChange={(e) => setQInput(e.target.value)} onBlur={() => set({ q: qInput.trim() })} />}</Field>
            </form>
          </div>
          <p className="text-xs text-ink-2" aria-live="polite">
            {q.data ? `${plural(q.data.total, "order")} waiting` : "Loading…"}
            {q.data && q.data.total > PAGE ? ` · ${offset + 1}–${Math.min(offset + PAGE, q.data.total)} shown` : ""}
          </p>
        </div>
        <ul className={`max-h-[70vh] overflow-y-auto ${q.isPlaceholderData ? "opacity-60" : ""}`}>
          {items.map((e) => (
            <QueueRow key={e.key} e={e} selected={e.key === st.sel} onSelect={() => set({ sel: e.key })} />
          ))}
          {q.data && items.length === 0 && <li className="p-6 text-center text-sm text-ink-2">Nothing waiting. Every order with these filters has been reviewed.</li>}
        </ul>
        {q.data && q.data.total > PAGE && (
          <div className="flex justify-between border-t border-line p-2">
            <button type="button" className={btnCls} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
              Previous
            </button>
            <button type="button" className={btnCls} disabled={offset + PAGE >= q.data.total} onClick={() => setOffset(offset + PAGE)}>
              Next
            </button>
          </div>
        )}
      </section>
      <section aria-label="Selected order" className="min-w-0 space-y-3">
        {flash && <Notice tone={flash.tone}>{flash.text}</Notice>}
        {st.sel ? <OrderReview orderKey={st.sel} canWrite={canWrite} onResult={onResult} stats={stats} /> : <p className="p-6 text-sm text-ink-2">Select an order to review it.</p>}
      </section>
    </div>
  );
}

// -- duplicates --------------------------------------------------------------------------------------
function MiniEvent({ e, onOpen }: { e: QueueEvent; onOpen: () => void }) {
  return (
    <div className="min-w-0 rounded-md border border-line p-2.5 text-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="tnum text-ink-2">{day(e.ist_date)}</span>
        <ExchangeBadges e={e} />
      </div>
      <p className="mt-1 line-clamp-2 text-ink">{e.headline}</p>
      <p className="tnum mt-1 text-ink">{valueLine(e.value)}</p>
      <p className="text-ink-2">{awarderText(e) || "Awarder not found"}</p>
      <button type="button" className="mt-1 text-[color:var(--series-1)] underline-offset-2 hover:underline" onClick={onOpen}>
        Details
      </button>
    </div>
  );
}

function DuplicatesQueue({ canWrite }: { canWrite: boolean }) {
  const [open, setOpen] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const invalidate = useInvalidateAll();
  const q = useQuery({ queryKey: ["review-queue", "duplicates"], queryFn: ({ signal }) => review.queue<DupPair>("duplicates", { limit: 200 }, signal) });
  const link = useMutation({
    mutationFn: (x: { a: string; b: string; same: boolean }) => review.link(x.a, x.b, x.same),
    onSuccess: (r, x) => {
      setMsg(x.same ? "Merged into one order." : "Kept as two orders; they will not be flagged again.");
      invalidate();
      void r;
    },
  });
  const pairs = q.data?.items ?? [];
  return (
    <section aria-label="Possible duplicates" className="space-y-3">
      <p className="text-xs text-ink-2">
        Pairs of orders from the same company, close in time, that agree on some keys but not enough to merge automatically. Merging keeps both filings under one order;
        keeping them apart stops the pair being flagged again.
      </p>
      {msg && <Notice tone="ok">{msg}</Notice>}
      {link.isError && <Notice tone="error">{errText(link.error)}</Notice>}
      {q.data && pairs.length === 0 && <Notice>No possible duplicates are waiting.</Notice>}
      <ul className="space-y-3">
        {pairs.map((p) => {
          const pos = Array.isArray((p.features as { positives?: string[] } | null)?.positives) ? (p.features as { positives: string[] }).positives : [];
          return (
            <li key={p.keys.join("~")} className="rounded-lg border border-line bg-surface p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-medium text-ink">{p.a.company_name}</span>
                <span className="text-xs text-ink-2">
                  {DUP_RULES[p.rule ?? ""] ?? (p.rule ?? "").replace(/_/g, " ")}
                  {pos.length ? ` · agree on ${pos.join(", ").replace(/_/g, " ")}` : ""}
                </span>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <MiniEvent e={p.a} onOpen={() => setOpen(p.a.key)} />
                <MiniEvent e={p.b} onOpen={() => setOpen(p.b.key)} />
              </div>
              <div className="mt-2 flex flex-wrap gap-2">
                <button type="button" className={primaryBtnCls} disabled={!canWrite || link.isPending} onClick={() => link.mutate({ a: p.a.key, b: p.b.key, same: true })}>
                  Same order: merge
                </button>
                <button type="button" className={btnCls} disabled={!canWrite || link.isPending} onClick={() => link.mutate({ a: p.a.key, b: p.b.key, same: false })}>
                  Different orders
                </button>
              </div>
            </li>
          );
        })}
      </ul>
      {open && <OrderDrawer orderKey={open} qs="" onClose={() => setOpen(null)} />}
    </section>
  );
}

// -- filings ----------------------------------------------------------------------------------------------
function FilingCard({ f, canWrite, onDone }: { f: QueueFiling; canWrite: boolean; onDone: (text: string) => void }) {
  const [form, setForm] = useState(false);
  const [value, setValue] = useState<FixIn["value"]>(undefined);
  const decide = useMutation({
    mutationFn: (body: Parameters<typeof review.decideFiling>[1]) => review.decideFiling(f.announcement_id, body),
    onSuccess: (r, body) => onDone(body.decision === "not_order" ? "Marked as not an order." : r.needs_review ? "Saved as an order; it still needs review." : "Saved as an order and published."),
  });
  const why = f.reasons.filter((r) => /^(positive|neg|direction|official|order_annexure)/.test(r)).slice(0, 4);
  return (
    <li className="rounded-lg border border-line bg-surface p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-medium text-ink">{f.company_name}</span>
        <span className="flex items-center gap-1.5 text-[11px] text-ink-2">
          <span className="inline-flex h-4 items-center rounded bg-ink px-1 text-[10px] font-semibold text-surface">{f.exchange}</span>
          <span className="tnum">{istDateTime(f.disseminated_at)}</span>
        </span>
      </div>
      <p className="mt-1 text-xs text-ink">{f.subject}</p>
      {f.headline && f.headline !== f.subject && <p className="text-xs text-ink-2">{f.headline}</p>}
      <p className="mt-1 text-[11px] text-ink-2">
        {f.status === "error" ? `The pipeline could not read it: ${f.error ?? "unknown error"}` : "The classifier could not decide whether this is an order."}
        {why.length ? ` Signals: ${why.map((w) => w.replace(/_/g, " ")).join(" · ")}` : ""}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {f.url && (
          <a href={f.url} target="_blank" rel="noopener noreferrer" className={btnCls}>
            Open filing ↗
          </a>
        )}
        <button type="button" className={btnCls} disabled={!canWrite || decide.isPending} onClick={() => decide.mutate({ decision: "not_order" })}>
          Not an order
        </button>
        <button type="button" aria-expanded={form} className={btnCls} disabled={!canWrite || decide.isPending} onClick={() => setForm(!form)}>
          It is an order…
        </button>
      </div>
      {decide.isError && <p className="mt-2 text-xs text-[color:var(--status-critical)]">{errText(decide.error)}</p>}
      {form && (
        <div className="mt-3 space-y-4 border-t border-line pt-3">
          {!value ? (
            <>
              <p className="text-xs text-ink-2">Step 1 of 2: the value.</p>
              <ValueForm busy={false} withAccept={false} onSubmit={(v) => setValue(v)} />
            </>
          ) : (
            <>
              <p className="text-xs text-ink-2">Step 2 of 2: who gave the order. The order is published once both are set.</p>
              <AwarderForm
                busy={decide.isPending}
                withAccept={false}
                onSubmit={(a, _accept, note) => decide.mutate({ decision: "order", value, awarder: a, stage: f.stage && f.stage !== "UNKNOWN" ? { stage: f.stage } : undefined, note: note || undefined })}
              />
            </>
          )}
        </div>
      )}
    </li>
  );
}

function FilingsQueue({ canWrite }: { canWrite: boolean }) {
  const [msg, setMsg] = useState<string | null>(null);
  const invalidate = useInvalidateAll();
  const q = useQuery({ queryKey: ["review-queue", "filings"], queryFn: ({ signal }) => review.queue<QueueFiling>("filings", { limit: 200 }, signal) });
  const items = q.data?.items ?? [];
  return (
    <section aria-label="Undecided filings" className="space-y-3">
      <p className="text-xs text-ink-2">Filings the pipeline could not classify or read, and that produced no order. Decide each one from the filing itself.</p>
      {msg && <Notice tone="ok">{msg}</Notice>}
      {q.data && items.length === 0 && <Notice>No undecided filings are waiting.</Notice>}
      <ul className="space-y-3">
        {items.map((f) => (
          <FilingCard
            key={f.announcement_id}
            f={f}
            canWrite={canWrite}
            onDone={(t) => {
              setMsg(t);
              invalidate();
            }}
          />
        ))}
      </ul>
    </section>
  );
}

// -- audit -----------------------------------------------------------------------------------------------------
const ACTIONS: Record<string, string> = {
  "override:accept": "Accepted",
  "override:value": "Set value",
  "override:awarder": "Set awarder",
  "override:stage": "Set stage",
  "override:details": "Set details",
  "override:exclude": "Removed",
  "override:decision": "Decided filing",
  "link:must": "Merged orders",
  "link:cannot": "Kept orders apart",
};

function AuditLog() {
  const q = useQuery({ queryKey: ["review-audit"], queryFn: ({ signal }) => review.audit(0, signal) });
  const rows: AuditEntry[] = q.data?.items ?? [];
  return (
    <section aria-label="Audit log" className="overflow-x-auto rounded-lg border border-line bg-surface">
      <table className="w-full text-left text-xs">
        <caption className="px-3 py-2 text-left text-ink-2">{q.data ? `${plural(q.data.total, "decision")} on record, newest first` : "Loading…"}</caption>
        <thead>
          <tr className="border-y border-line text-ink-2">
            <th className="px-3 py-1.5 font-medium">When</th>
            <th className="px-3 py-1.5 font-medium">Reviewer</th>
            <th className="px-3 py-1.5 font-medium">Action</th>
            <th className="px-3 py-1.5 font-medium">Target</th>
            <th className="px-3 py-1.5 font-medium">Note</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className="border-b border-line/60">
              <td className="tnum whitespace-nowrap px-3 py-1.5 text-ink-2">{istDateTime(r.at)}</td>
              <td className="px-3 py-1.5 text-ink">{r.actor}</td>
              <td className="px-3 py-1.5 text-ink">{ACTIONS[r.action] ?? r.action.replace(/[:_]/g, " ")}</td>
              <td className="max-w-[320px] truncate px-3 py-1.5 font-mono text-[11px] text-ink-2" title={r.target}>
                {r.target}
              </td>
              <td className="px-3 py-1.5 text-ink-2">{String((r.detail as { note?: string } | null)?.note ?? "")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

// -- page ---------------------------------------------------------------------------------------------------
const DEFAULTS = { kind: "orders", reason: "", q: "", sel: "" };
type State = typeof DEFAULTS;
type SetState = (patch: Partial<State>, push?: boolean) => void;

export function ReviewPage() {
  const [st, set] = useSearchState(DEFAULTS);
  const access = useAccess();
  const stats = useQuery({ queryKey: ["review-stats"], queryFn: ({ signal }) => review.stats(signal) });
  const canWrite = Boolean(access.status?.authorized);
  const s = stats.data;
  const kinds: { id: Kind; label: string; n?: number }[] = [
    { id: "orders", label: "Orders", n: s?.orders },
    { id: "duplicates", label: "Possible duplicates", n: s?.duplicates },
    { id: "filings", label: "Undecided filings", n: s?.filings },
    { id: "audit", label: "Audit log" },
  ];
  const kind = (kinds.some((k) => k.id === st.kind) ? st.kind : "orders") as Kind;
  return (
    <>
      <AppHeader
        page="review"
        subtitle={s ? `${plural(s.orders, "order")} of ${count(s.events_total)} held back from the dashboard until a reviewer checks them` : "Orders held back until a reviewer checks them"}
      >
        <nav className="mx-auto flex max-w-[1400px] gap-1 overflow-x-auto px-4" aria-label="Review queues">
          {kinds.map((k) => {
            const on = kind === k.id;
            return (
              <button
                key={k.id}
                type="button"
                aria-current={on ? "page" : undefined}
                onClick={() => set({ kind: k.id, sel: "", reason: "" }, true)}
                className={`-mb-px inline-flex items-center gap-2 whitespace-nowrap border-b-2 px-3 py-2 text-sm ${on ? "border-ink font-medium text-ink" : "border-transparent text-ink-2 hover:text-ink"}`}
              >
                {k.label}
                {k.n !== undefined && <span className="tnum rounded-full bg-hover px-1.5 text-[11px] text-ink-2">{count(k.n)}</span>}
              </button>
            );
          })}
        </nav>
      </AppHeader>
      <main className="mx-auto max-w-[1400px] space-y-4 px-4 py-4">
        <TabGuide page="review" />
        <AccessBar access={access} />
        {kind === "orders" && <OrdersQueue st={st} set={set} stats={s} canWrite={canWrite} />}
        {kind === "duplicates" && <DuplicatesQueue canWrite={canWrite} />}
        {kind === "filings" && <FilingsQueue canWrite={canWrite} />}
        {kind === "audit" && <AuditLog />}
      </main>
    </>
  );
}
