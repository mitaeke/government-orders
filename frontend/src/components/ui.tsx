import { useCallback, useRef, useState, type FocusEvent, type PointerEvent, type ReactNode } from "react";

/** A chart card: title, subtitle, a table-view toggle (the accessible twin of the chart). */
export function ChartCard(props: {
  title: string;
  subtitle?: ReactNode;
  table?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  dim?: boolean;
  className?: string;
}) {
  const [asTable, setAsTable] = useState(false);
  return (
    <figure className={`rounded-xl border border-line bg-surface p-4 ${props.className ?? ""}`}>
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <figcaption className="text-sm font-semibold text-ink">{props.title}</figcaption>
          {props.subtitle && <div className="mt-0.5 text-xs text-ink-2">{props.subtitle}</div>}
        </div>
        <div className="flex items-center gap-2">
          {props.actions}
          {props.table && (
            <button
              type="button"
              className="rounded-md border border-line px-2 py-0.5 text-xs text-ink-2 hover:bg-hover"
              aria-pressed={asTable}
              onClick={() => setAsTable((v) => !v)}
            >
              {asTable ? "Chart" : "Table"}
            </button>
          )}
        </div>
      </div>
      <div className={`transition-opacity ${props.dim ? "opacity-60" : ""}`}>{asTable ? props.table : props.children}</div>
    </figure>
  );
}

export interface Column {
  label: string;
  align?: "left" | "right";
}

/** Plain table used as every chart's table view. Values arrive as text (rendered as text nodes). */
export function DataTable({ columns, rows, caption }: { columns: Column[]; rows: (string | number)[][]; caption?: string }) {
  return (
    <div className="max-h-96 overflow-auto">
      <table className="w-full text-xs">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead className="sticky top-0 bg-surface">
          <tr className="border-b border-line text-ink-2">
            {columns.map((c) => (
              <th key={c.label} scope="col" className={`px-2 py-1.5 font-medium ${c.align === "right" ? "text-right" : "text-left"}`}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-line/60 last:border-0">
              {r.map((cell, j) => (
                <td key={j} className={`px-2 py-1.5 ${columns[j]?.align === "right" ? "tnum text-right" : "text-left"}`}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={columns.length} className="px-2 py-4 text-center text-ink-2">
                No rows
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

/** Floating tooltip for HTML charts: follows the pointer, or anchors to a focused element. */
export function useTooltip() {
  const host = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<{ x: number; y: number; content: ReactNode } | null>(null);

  const place = useCallback((clientX: number, clientY: number, content: ReactNode) => {
    const box = host.current?.getBoundingClientRect();
    if (!box) return;
    setTip({ x: clientX - box.left, y: clientY - box.top, content });
  }, []);

  const bind = useCallback(
    (content: ReactNode) => ({
      onPointerMove: (e: PointerEvent) => place(e.clientX, e.clientY, content),
      onPointerLeave: () => setTip(null),
      onFocus: (e: FocusEvent<HTMLElement>) => {
        const r = e.currentTarget.getBoundingClientRect();
        place(r.left + r.width / 2, r.top, content);
      },
      onBlur: () => setTip(null),
    }),
    [place],
  );

  const node = tip ? (
    <div
      role="tooltip"
      className="pointer-events-none absolute z-20 max-w-xs rounded-lg border border-line bg-surface px-3 py-2 text-xs shadow-lg"
      style={{
        left: tip.x,
        top: tip.y,
        transform: `translate(${(host.current?.clientWidth ?? 0) - tip.x < 240 ? "calc(-100% - 12px)" : "12px"}, calc(-100% - 8px))`,
      }}
    >
      {tip.content}
    </div>
  ) : null;

  return { host, bind, node };
}

/** Tooltip body: the value leads (strong), the label follows; a short line key carries identity. */
export function TipRow({ color, value, label }: { color?: string; value: ReactNode; label: ReactNode }) {
  return (
    <div className="flex items-baseline gap-2 py-0.5">
      {color && <span aria-hidden className="inline-block h-0.5 w-3 shrink-0 translate-y-[-3px] rounded" style={{ background: color }} />}
      <span className="tnum font-semibold text-ink">{value}</span>
      <span className="text-ink-2">{label}</span>
    </div>
  );
}

export function StatTile(props: { label: string; value: ReactNode; sub?: ReactNode; hero?: boolean; title?: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-line bg-surface p-4" title={props.title}>
      <div className="text-xs text-ink-2">{props.label}</div>
      <div className={`mt-1 font-semibold text-ink ${props.hero ? "text-5xl leading-tight tracking-tight" : "text-2xl"}`}>{props.value}</div>
      {props.sub && <div className="mt-1 text-xs text-ink-2">{props.sub}</div>}
    </div>
  );
}

export function Pill({ children, tone = "neutral", title }: { children: ReactNode; tone?: "neutral" | "accent" | "warn"; title?: string }) {
  const cls =
    tone === "accent"
      ? "border-[color:var(--series-1)] text-ink"
      : tone === "warn"
        ? "border-[color:var(--status-warning)] text-ink"
        : "border-line text-ink-2";
  return (
    <span title={title} className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-1.5 py-px text-[11px] leading-4 ${cls}`}>
      {tone === "warn" && (
        <svg aria-hidden width="10" height="10" viewBox="0 0 10 10">
          <path d="M5 1 9.5 9h-9z" fill="var(--status-warning)" />
        </svg>
      )}
      {children}
    </span>
  );
}

export function Swatch({ color, shape = "rect" }: { color: string; shape?: "rect" | "dot" | "line" }) {
  if (shape === "line") return <span aria-hidden className="inline-block h-0.5 w-3 shrink-0 rounded" style={{ background: color }} />;
  return <span aria-hidden className={`inline-block h-2.5 w-2.5 shrink-0 ${shape === "dot" ? "rounded-full" : "rounded-sm"}`} style={{ background: color }} />;
}

export function Toggle({ checked, onChange, label, hint }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint?: string }) {
  return (
    <label className="inline-flex cursor-pointer select-none items-center gap-2 text-xs text-ink" title={hint}>
      <span className="relative inline-flex h-4 w-7 items-center">
        <input type="checkbox" className="peer sr-only" checked={checked} onChange={(e) => onChange(e.target.checked)} />
        <span className="absolute inset-0 rounded-full bg-baseline transition-colors peer-checked:bg-accent peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent" />
        <span className="absolute left-0.5 h-3 w-3 rounded-full bg-surface transition-transform peer-checked:translate-x-3" />
      </span>
      {label}
    </label>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { id: T; label: string; title?: string }[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-lg border border-line bg-surface p-0.5">
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          role="radio"
          aria-checked={value === o.id}
          title={o.title}
          onClick={() => onChange(o.id)}
          className={`rounded-md px-2.5 py-1 text-xs ${value === o.id ? "bg-ink text-surface" : "text-ink-2 hover:bg-hover"}`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
