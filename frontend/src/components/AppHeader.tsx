import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { count } from "../lib/format";
import { review } from "../lib/review";
import { navigate, pageHref, PAGES, type Page } from "../lib/router";
import { useTheme } from "../lib/theme";
import { PublishedStatus } from "./PublishedStatus";

function ThemeToggle() {
  const [theme, setTheme] = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button
      type="button"
      onClick={() => setTheme(next)}
      className="rounded-md border border-line px-2.5 py-1 text-xs text-ink hover:bg-hover"
      aria-label={`Switch to ${next} mode`}
    >
      {theme === "dark" ? "Light mode" : "Dark mode"}
    </button>
  );
}

/** The app bar: name, pages, theme.  ``children`` is the page's own second row (e.g. section tabs). */
export function AppHeader({ page, subtitle, children }: { page: Page; subtitle?: ReactNode; children?: ReactNode }) {
  const stats = useQuery({ queryKey: ["review-stats"], queryFn: ({ signal }) => review.stats(signal), staleTime: 60_000 });
  const pending = stats.data ? stats.data.orders + stats.data.duplicates + stats.data.filings : undefined;
  return (
    <header className="border-b border-line bg-surface">
      <div className="mx-auto flex max-w-[1400px] flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="min-w-0">
          <h1 className="text-lg font-semibold text-ink">OrderWatch India</h1>
          {subtitle && <p className="text-xs text-ink-2">{subtitle}</p>}
          <PublishedStatus />
        </div>
        <div className="flex items-center gap-3">
          <nav aria-label="Pages" className="flex items-center gap-1">
            {PAGES.map((p) => {
              const on = p.id === page;
              return (
                <a
                  key={p.id}
                  href={pageHref(p.id)}
                  aria-current={on ? "page" : undefined}
                  onClick={(e) => {
                    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
                    e.preventDefault();
                    if (!on) navigate(p.id);
                  }}
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-sm ${on ? "bg-hover font-medium text-ink" : "text-ink-2 hover:text-ink"}`}
                >
                  {p.label}
                  {p.id === "review" && pending !== undefined && pending > 0 && (
                    <span className="tnum rounded-full border border-line px-1.5 text-[11px] text-ink-2" aria-label={`${pending} waiting`}>
                      {count(pending)}
                    </span>
                  )}
                </a>
              );
            })}
          </nav>
          <ThemeToggle />
        </div>
      </div>
      {children}
    </header>
  );
}
