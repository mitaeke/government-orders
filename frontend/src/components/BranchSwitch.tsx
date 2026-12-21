import type { Branch, Filters } from "../lib/filters";

export const BRANCH_LABELS: Record<Branch, { label: string; title: string }> = {
  government: {
    label: "Government orders + schemes",
    title:
      "Orders from Indian governments, PSUs and companies at least 24% government-held, and any order the filing ties to a government scheme or policy, whoever the buyer",
  },
  company: {
    label: "Company orders",
    title: "Every other order: Indian private buyers and all foreign buyers (foreign governments too). Buyers a filing does not identify are here too.",
  },
  all: { label: "Both", title: "All orders" },
};

/** The order book's two branches (the dashboard's first choice); the sections stay as tabs inside them. */
export function BranchSwitch({ filters, update }: { filters: Filters; update: (p: Partial<Filters>, o?: { push?: boolean }) => void }) {
  const opts: Branch[] = ["government", "company", "all"];
  return (
    <div role="radiogroup" aria-label="Branch" className="inline-flex flex-wrap rounded-lg border border-line bg-surface p-0.5">
      {opts.map((b, i) => (
        <button
          key={b}
          type="button"
          role="radio"
          aria-checked={filters.branch === b}
          title={BRANCH_LABELS[b].title}
          onClick={() => update({ branch: b, tab: "overview", subclass: [], order: null }, { push: true })}
          className={`rounded-md px-3 py-1.5 text-sm ${filters.branch === b ? "bg-ink font-medium text-surface" : "text-ink-2 hover:bg-hover hover:text-ink"}`}
        >
          {b !== "all" && <span className="tnum mr-1 text-[11px] opacity-70">{i + 1}</span>}
          {BRANCH_LABELS[b].label}
        </button>
      ))}
    </div>
  );
}
