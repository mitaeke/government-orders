import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import type { OrderValue } from "../lib/api";
import { OWNERSHIP, STAGES, SUBCLASS, subclassLabel } from "../lib/format";
import { review, type AwarderIn, type FixIn, type RegistryHit, type ValueIn } from "../lib/review";

export const inputCls =
  "w-full rounded-md border border-line bg-surface px-2 py-1.5 text-sm text-ink placeholder:text-ink-2/70 disabled:opacity-60";
export const btnCls = "rounded-md border border-line px-3 py-1.5 text-sm text-ink hover:bg-hover disabled:cursor-not-allowed disabled:opacity-50";
export const primaryBtnCls =
  "rounded-md bg-ink px-3 py-1.5 text-sm font-medium text-surface hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50";

export function Field({ label, hint, children }: { label: string; hint?: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="mb-1 block text-[11px] font-medium text-ink-2">
        {label}
      </label>
      {children(id)}
      {hint && <p className="mt-0.5 text-[11px] text-ink-2">{hint}</p>}
    </div>
  );
}

const BASES: [string, string][] = [
  ["exact", "Exact"],
  ["approx", "Approximate"],
  ["range", "Range"],
  ["band", "Band (e.g. L&T “large”)"],
  ["upto", "Up to"],
  ["over", "Over"],
  ["undisclosed", "Not disclosed"],
];
const UNITS: [string, string][] = [
  ["crore", "crore"],
  ["lakh", "lakh"],
  ["million", "million"],
  ["billion", "billion"],
  ["thousand", "thousand"],
  ["units", "as written (units)"],
];
const UNIT_FACTOR: Record<string, number> = { units: 1, thousand: 1e3, lakh: 1e5, million: 1e6, crore: 1e7, billion: 1e9 };
const CURRENCIES = ["INR", "USD", "EUR", "GBP", "AED", "SAR", "QAR", "OMR", "KWD", "BHD", "JPY", "AUD", "SGD", "CNY", "BDT", "LKR", "NPR", "KES"];

function scaled(amount: string | null, unit: string): string {
  if (!amount) return "";
  const n = Number(amount) / (UNIT_FACTOR[unit] ?? 1);
  return Number.isFinite(n) ? String(Number(n.toFixed(6))) : "";
}

function CommonTail({ accept, setAccept, note, setNote, busy, submit, acceptLabel = "Also confirm the rest of the order (accept)" }: {
  accept: boolean | null;
  setAccept: (v: boolean) => void;
  note: string;
  setNote: (v: string) => void;
  busy: boolean;
  submit: string;
  acceptLabel?: string;
}) {
  return (
    <>
      <Field label="Note (optional, kept in the audit log)">
        {(id) => <input id={id} className={inputCls} value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} placeholder="e.g. annexure page 2 says ₹46.50 crore" />}
      </Field>
      <div className="flex flex-wrap items-center justify-between gap-3">
        {accept !== null ? (
          <label className="inline-flex items-center gap-2 text-xs text-ink">
            <input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} />
            {acceptLabel}
          </label>
        ) : (
          <span />
        )}
        <button type="submit" className={primaryBtnCls} disabled={busy}>
          {busy ? "Saving…" : submit}
        </button>
      </div>
    </>
  );
}

/** The order's value as it should read.  Amounts are entered with a unit (₹ crore by default). */
export function ValueForm({ current, busy, onSubmit, withAccept = true }: {
  current?: OrderValue | null;
  busy: boolean;
  onSubmit: (v: ValueIn, accept: boolean, note: string) => void;
  withAccept?: boolean;
}) {
  const cur0 = current?.currency ?? "INR";
  const unit0 = cur0 === "INR" ? "crore" : "million";
  const [basis, setBasis] = useState(current?.basis && BASES.some((b) => b[0] === current.basis) ? current.basis : "exact");
  const [currency, setCurrency] = useState(cur0);
  const [unit, setUnit] = useState(unit0);
  const [amount, setAmount] = useState(scaled(current?.amount ?? null, unit0));
  const [high, setHigh] = useState(scaled(current?.amount_high ?? null, unit0));
  const [gst, setGst] = useState(current?.gst ?? "");
  const [inrStated, setInrStated] = useState(scaled(current?.amount_inr_stated ?? null, "crore"));
  const [reason, setReason] = useState(current?.undisclosed_reason ?? "");
  const [accept, setAccept] = useState(true);
  const [note, setNote] = useState("");
  const undisclosed = basis === "undisclosed";
  const ranged = basis === "range" || basis === "band";

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const v: ValueIn = undisclosed
      ? { basis, undisclosed_reason: reason || undefined }
      : {
          basis,
          currency: currency.trim().toUpperCase(),
          unit,
          amount: amount.trim(),
          ...(ranged ? { amount_high: high.trim() } : {}),
          gst: gst || null,
          ...(currency.toUpperCase() !== "INR" && inrStated.trim() ? { amount_inr_stated: inrStated.trim(), inr_stated_unit: "crore" } : {}),
        };
    onSubmit(v, withAccept && accept, note);
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Field label="Basis">
          {(id) => (
            <select id={id} className={inputCls} value={basis} onChange={(e) => setBasis(e.target.value)}>
              {BASES.map(([k, l]) => (
                <option key={k} value={k}>
                  {l}
                </option>
              ))}
            </select>
          )}
        </Field>
        {!undisclosed && (
          <>
            <Field label="Currency">
              {(id) => (
                <>
                  <input id={id} className={inputCls} list={`${id}-cur`} value={currency} onChange={(e) => setCurrency(e.target.value)} maxLength={3} required />
                  <datalist id={`${id}-cur`}>
                    {CURRENCIES.map((c) => (
                      <option key={c} value={c} />
                    ))}
                  </datalist>
                </>
              )}
            </Field>
            <Field label={ranged ? "From" : "Amount"}>
              {(id) => <input id={id} className={`${inputCls} tnum`} inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} required />}
            </Field>
            <Field label="Unit">
              {(id) => (
                <select id={id} className={inputCls} value={unit} onChange={(e) => setUnit(e.target.value)}>
                  {UNITS.map(([k, l]) => (
                    <option key={k} value={k}>
                      {l}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          </>
        )}
      </div>
      {!undisclosed && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {ranged && (
            <Field label="To">
              {(id) => <input id={id} className={`${inputCls} tnum`} inputMode="decimal" value={high} onChange={(e) => setHigh(e.target.value)} required />}
            </Field>
          )}
          <Field label="GST">
            {(id) => (
              <select id={id} className={inputCls} value={gst} onChange={(e) => setGst(e.target.value)}>
                <option value="">Not stated</option>
                <option value="incl">Including GST</option>
                <option value="excl">Excluding GST</option>
                <option value="plus">Plus GST</option>
              </select>
            )}
          </Field>
          {currency.toUpperCase() !== "INR" && (
            <Field label="₹ crore as the filing states it" hint="Optional: used instead of an exchange rate">
              {(id) => <input id={id} className={`${inputCls} tnum`} inputMode="decimal" value={inrStated} onChange={(e) => setInrStated(e.target.value)} />}
            </Field>
          )}
        </div>
      )}
      {undisclosed && (
        <Field label="Why it is not disclosed (optional)">
          {(id) => <input id={id} className={inputCls} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. confidentiality agreement with the client" />}
        </Field>
      )}
      <CommonTail accept={withAccept ? accept : null} setAccept={setAccept} note={note} setNote={setNote} busy={busy} submit="Save value" />
    </form>
  );
}

function useDebounced<T>(v: T, ms: number): T {
  const [d, setD] = useState(v);
  useEffect(() => {
    const t = setTimeout(() => setD(v), ms);
    return () => clearTimeout(t);
  }, [v, ms]);
  return d;
}

function hitClass(h: RegistryHit): string {
  return [subclassLabel(h.subclass), h.domicile === "INTERNATIONAL" ? h.country : h.state, h.govt_pct !== null ? `govt ${h.govt_pct}%` : null].filter(Boolean).join(" · ");
}

/** Who gave the order: a registry entry, a name the registry lacks (with its class), or undisclosed. */
export function AwarderForm({ current, busy, onSubmit, withAccept = true }: {
  current?: { name: string | null; undisclosed: boolean; descriptor: string | null; end_client: string | null };
  busy: boolean;
  onSubmit: (a: AwarderIn, accept: boolean, note: string) => void;
  withAccept?: boolean;
}) {
  const [mode, setMode] = useState<"registry" | "name" | "undisclosed">(current?.undisclosed ? "undisclosed" : "registry");
  const [q, setQ] = useState(current?.name ?? "");
  const [hit, setHit] = useState<RegistryHit | null>(null);
  const [name, setName] = useState(current?.name ?? "");
  const [unit, setUnit] = useState("");
  const [descriptor, setDescriptor] = useState(current?.descriptor ?? "");
  const [domicile, setDomicile] = useState("DOMESTIC");
  const [ownership, setOwnership] = useState("");
  const [subclass, setSubclass] = useState("");
  const [govtPct, setGovtPct] = useState("");
  const [endClient, setEndClient] = useState(current?.end_client ?? "");
  const [accept, setAccept] = useState(true);
  const [note, setNote] = useState("");
  const dq = useDebounced(q.trim(), 250);
  const hits = useQuery({
    queryKey: ["registry-search", dq],
    queryFn: ({ signal }) => review.awarders(dq, signal),
    enabled: mode === "registry" && dq.length >= 2,
    staleTime: 5 * 60_000,
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const cls = ownership ? { domicile, ownership, ...(subclass ? { subclass } : {}), ...(govtPct ? { govt_pct: Number(govtPct) } : {}) } : undefined;
    let a: AwarderIn;
    if (mode === "registry") {
      if (!hit) return;
      a = { key: hit.key, name: hit.name, unit: unit || undefined };
    } else if (mode === "name") {
      a = { name: name.trim(), unit: unit || undefined, ...(cls ? { class: cls } : {}) };
    } else {
      a = { undisclosed: true, descriptor: descriptor.trim() || undefined, ...(cls ? { class: cls } : {}) };
    }
    a.end_client = endClient.trim() || undefined;
    onSubmit(a, withAccept && accept, note);
  };

  const modes: [typeof mode, string][] = [
    ["registry", "In the registry"],
    ["name", "Name not in the registry"],
    ["undisclosed", "Not named in the filing"],
  ];
  return (
    <form onSubmit={submit} className="space-y-3">
      <div role="radiogroup" aria-label="Awarder" className="flex flex-wrap gap-1">
        {modes.map(([m, l]) => (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={mode === m}
            onClick={() => setMode(m)}
            className={`rounded-md border px-2.5 py-1 text-xs ${mode === m ? "border-ink bg-ink text-surface" : "border-line text-ink hover:bg-hover"}`}
          >
            {l}
          </button>
        ))}
      </div>
      {mode === "registry" && (
        <div className="space-y-2">
          <Field label="Search the awarder registry" hint="Name, alias or acronym: NHAI, Central Railway, MSEDCL…">
            {(id) => (
              <input
                id={id}
                className={inputCls}
                value={q}
                onChange={(e) => {
                  setQ(e.target.value);
                  setHit(null);
                }}
                autoComplete="off"
              />
            )}
          </Field>
          {hit ? (
            <div className="flex items-start justify-between gap-2 rounded-md border border-ink p-2 text-xs">
              <div>
                <div className="font-medium text-ink">{hit.name}</div>
                <div className="text-ink-2">{hitClass(hit)}</div>
              </div>
              <button type="button" className="text-ink-2 underline-offset-2 hover:underline" onClick={() => setHit(null)}>
                Change
              </button>
            </div>
          ) : (
            dq.length >= 2 && (
              <ul className="max-h-56 overflow-y-auto rounded-md border border-line" aria-label="Registry matches">
                {hits.isFetching && !hits.data && <li className="p-2 text-xs text-ink-2">Searching…</li>}
                {hits.data?.items.length === 0 && <li className="p-2 text-xs text-ink-2">No registry entry matches. Use “Name not in the registry”.</li>}
                {hits.data?.items.map((h) => (
                  <li key={h.key}>
                    <button type="button" onClick={() => setHit(h)} className="w-full border-b border-line/60 px-2 py-1.5 text-left text-xs last:border-0 hover:bg-hover">
                      <span className="font-medium text-ink">{h.name}</span>
                      <span className="block text-ink-2">{hitClass(h)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )
          )}
          <Field label="Office or unit (optional)" hint="e.g. Koradi Thermal Power Station, Bhopal Division">
            {(id) => <input id={id} className={inputCls} value={unit} onChange={(e) => setUnit(e.target.value)} />}
          </Field>
        </div>
      )}
      {mode === "name" && (
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Name as it should read">
            {(id) => <input id={id} className={inputCls} value={name} onChange={(e) => setName(e.target.value)} required />}
          </Field>
          <Field label="Office or unit (optional)">
            {(id) => <input id={id} className={inputCls} value={unit} onChange={(e) => setUnit(e.target.value)} />}
          </Field>
        </div>
      )}
      {mode === "undisclosed" && (
        <Field label="How the filing describes it" hint="e.g. “a leading Maharatna PSU”, “a Middle East client”">
          {(id) => <input id={id} className={inputCls} value={descriptor} onChange={(e) => setDescriptor(e.target.value)} />}
        </Field>
      )}
      {mode !== "registry" && (
        <fieldset className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <legend className="col-span-full mb-1 text-[11px] font-medium text-ink-2">Class {mode === "name" ? "(leave ownership empty to let the rules decide)" : "(optional)"}</legend>
          <Field label="Domicile">
            {(id) => (
              <select id={id} className={inputCls} value={domicile} onChange={(e) => setDomicile(e.target.value)}>
                <option value="DOMESTIC">India</option>
                <option value="INTERNATIONAL">Abroad</option>
                <option value="UNKNOWN">Unknown</option>
              </select>
            )}
          </Field>
          <Field label="Ownership">
            {(id) => (
              <select id={id} className={inputCls} value={ownership} onChange={(e) => setOwnership(e.target.value)}>
                <option value="">Let the rules decide</option>
                {Object.entries(OWNERSHIP).map(([k, l]) => (
                  <option key={k} value={k}>
                    {l}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Type">
            {(id) => (
              <select id={id} className={inputCls} value={subclass} onChange={(e) => setSubclass(e.target.value)} disabled={!ownership}>
                <option value="">Default for the ownership</option>
                {Object.entries(SUBCLASS).map(([k, l]) => (
                  <option key={k} value={k}>
                    {l}
                  </option>
                ))}
              </select>
            )}
          </Field>
          <Field label="Govt holding %">
            {(id) => (
              <input id={id} className={`${inputCls} tnum`} inputMode="decimal" value={govtPct} onChange={(e) => setGovtPct(e.target.value)} disabled={ownership !== "GOVT_LINKED"} placeholder="e.g. 26" />
            )}
          </Field>
        </fieldset>
      )}
      <Field label="End client (optional)" hint="For sub-contracts: whose project it is, e.g. NHAI">
        {(id) => <input id={id} className={inputCls} value={endClient} onChange={(e) => setEndClient(e.target.value)} />}
      </Field>
      <CommonTail accept={withAccept ? accept : null} setAccept={setAccept} note={note} setNote={setNote} busy={busy || (mode === "registry" && !hit)} submit="Save awarder" />
    </form>
  );
}

export function StageForm({ current, busy, onSubmit }: { current: string | null; busy: boolean; onSubmit: (b: FixIn) => void }) {
  const [stage, setStage] = useState(current ?? "WORK_ORDER");
  const [accept, setAccept] = useState(true);
  const [note, setNote] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit({ stage: { stage }, accept, note: note || undefined });
      }}
      className="space-y-3"
    >
      <Field label="Stage" hint="Letters of award, work orders, POs and contracts count as order inflow; L1, MoUs, rate contracts and order-book updates do not.">
        {(id) => (
          <select id={id} className={inputCls} value={stage} onChange={(e) => setStage(e.target.value)}>
            {Object.entries(STAGES).map(([k, l]) => (
              <option key={k} value={k}>
                {l}
              </option>
            ))}
          </select>
        )}
      </Field>
      <CommonTail accept={accept} setAccept={setAccept} note={note} setNote={setNote} busy={busy} submit="Save stage" />
    </form>
  );
}

export const EXCLUDE: [string, string][] = [
  ["not_order", "Not an order the company received"],
  ["outbound", "An order the company placed on someone else"],
  ["duplicate_line", "Repeats another order in the same filing"],
  ["total_row", "A total of other orders"],
  ["other", "Other (say why in the note)"],
];

export function ExcludeForm({ busy, onSubmit }: { busy: boolean; onSubmit: (reason: string, note: string) => void }) {
  const [reason, setReason] = useState("not_order");
  const [note, setNote] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit(reason, note);
      }}
      className="space-y-3"
    >
      <fieldset className="space-y-1">
        <legend className="mb-1 text-[11px] font-medium text-ink-2">Why it should not be counted</legend>
        {EXCLUDE.map(([k, l]) => (
          <label key={k} className="flex items-center gap-2 text-sm text-ink">
            <input type="radio" name="exclude-reason" value={k} checked={reason === k} onChange={() => setReason(k)} />
            {l}
          </label>
        ))}
      </fieldset>
      <CommonTail accept={null} setAccept={() => undefined} note={note} setNote={setNote} busy={busy} submit="Remove from orders" />
    </form>
  );
}
