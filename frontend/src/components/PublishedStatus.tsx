// The published copy's own line in the header: when the scheduled update last ran, whether it reached BSE and
// NSE, and what went wrong if anything did (a failed run, an update that stopped, days that could not be
// fetched). The full app needs none of this: its own server is the one updating it.
import { useQuery } from "@tanstack/react-query";
import { bundleStatus, EMBEDDED, STATIC } from "../static/client";

interface Status {
  updated_at?: string;
  ok?: boolean;
  runs?: { job: string; ok: boolean; summary: string }[];
  sources?: Record<string, { ok: boolean; detail: string }> | null;
  gaps?: { from: string; to: string }[];
  run_url?: string | null;
  /** how often the schedule runs (168 for weekly) */
  every_hours?: number | null;
  /** when each job last succeeded: the poll is the one that fetches new orders */
  last_ok?: { poll?: string | null; nightly?: string | null } | null;
  complete_through?: string | null;
  history?: { from?: string | null; complete?: boolean } | null;
}

/** An update is overdue two days after the next one was due (GitHub can start a run late or skip one). */
const staleAfter = (st: Status) => (st.every_hours ?? 24) + 48;
const ist = new Intl.DateTimeFormat("en-IN", { timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
const day = new Intl.DateTimeFormat("en-IN", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" });
const fmtDay = (iso: string) => day.format(new Date(`${iso}T00:00:00Z`));

function Alert({ kind, children }: { kind: "warning" | "critical"; children: React.ReactNode }) {
  return (
    <p role={kind === "critical" ? "alert" : "status"} className={`mt-1 flex items-start gap-1.5 rounded-md border px-2 py-1 text-xs text-ink ${kind === "critical" ? "border-[color:var(--status-critical)]" : "border-[color:var(--status-warning)]"}`}>
      <svg aria-hidden width="12" height="12" viewBox="0 0 10 10" className="mt-0.5 shrink-0"><path d="M5 1 9.5 9h-9z" fill={`var(--status-${kind})`} /></svg>
      <span>{children}</span>
    </p>
  );
}

export function PublishedStatus() {
  const q = useQuery({ queryKey: ["published-status"], queryFn: bundleStatus, enabled: STATIC, staleTime: Infinity });
  const st = (q.data ?? null) as Status | null;
  if (!STATIC || !st?.updated_at) return null;
  // new orders come from the weekly update; the daily history runs also rewrite the status, so the age that
  // matters is that of the last successful weekly fetch
  const fetched = st.last_ok?.poll ?? st.last_ok?.nightly ?? null;
  const updated = new Date(fetched ?? st.updated_at);
  const hours = (Date.now() - updated.getTime()) / 36e5;
  const runs = st.run_url ? st.run_url.replace(/\/runs\/\d+$/, "") : null;
  const failed = Object.values(st.sources ?? {}).filter((s) => !s.ok).map((s) => s.detail);
  const failedText = failed.length ? failed.join(" ") : (st.runs ?? []).filter((r) => !r.ok).map((r) => r.summary).join(" ");
  return (
    <div className="text-[11px] leading-4 text-ink-2">
      <p>
        {EMBEDDED ? "Downloaded copy of the data as of " : "Updated automatically · new orders fetched "}
        {ist.format(updated)} IST
        {st.complete_through ? ` (complete through ${fmtDay(st.complete_through)})` : ""}
        {Object.entries(st.sources ?? {}).map(([name, s]) => (
          <span key={name} className={s.ok ? "" : "font-medium text-[color:var(--status-critical)]"} title={s.detail}>
            {" · "}{name.toUpperCase()} {s.ok ? "✓ reached" : "✕ not reached"}
          </span>
        ))}
        {st.history?.from ? ` · history read back to ${fmtDay(st.history.from)}${st.history.complete ? " (complete)" : ""}` : ""}
      </p>
      {!EMBEDDED && hours > staleAfter(st) && (
        <Alert kind="warning">
          Not updated for {hours >= 48 ? `${Math.floor(hours / 24)} days` : `${Math.floor(hours)} hours`}: the scheduled update may have stopped.
          {runs && <> <a className="underline" href={runs} target="_blank" rel="noopener noreferrer">See the update runs</a></>}
        </Alert>
      )}
      {st.ok === false && (
        <Alert kind="critical">
          The last update did not finish cleanly. {failedText.slice(0, 280)}{failedText.length > 280 ? "…" : ""} The orders shown are as of the last good update; the next run tries again.
          {st.run_url && <> <a className="underline" href={st.run_url} target="_blank" rel="noopener noreferrer">Details</a></>}
        </Alert>
      )}
      {(st.gaps ?? []).map((g) => (
        <Alert key={g.from} kind="warning">No orders for {fmtDay(g.from)} to {fmtDay(g.to)}: the update was not running then, and it looks back only 30 days.</Alert>
      ))}
    </div>
  );
}
