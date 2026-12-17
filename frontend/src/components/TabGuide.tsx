import { useState } from "react";
import { guideFor } from "../lib/guide";
import { navigate, pageHref, type Page } from "../lib/router";

const KEY = "ow-tab-guide-open:";

function readOpen(page: Page): boolean {
  try {
    return localStorage.getItem(KEY + page) === "1";
  } catch {
    return false;
  }
}

/** "About this tab": what the tab covers in one line, and on request its features, its period and the figures it
 *  works out (the Guide tab has them all). */
export function TabGuide({ page, note }: { page: Page; note?: string }) {
  const g = guideFor(page);
  const [open, setOpen] = useState(() => readOpen(page));
  if (!g) return null;
  const toggle = () => {
    const next = !open;
    setOpen(next);
    try {
      localStorage.setItem(KEY + page, next ? "1" : "0");
    } catch {
      /* not remembered */
    }
  };
  return (
    <section aria-label="About this tab" className="rounded-xl border border-line bg-surface px-4 py-3 text-xs leading-5 text-ink-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="min-w-0 flex-1">
          <span className="font-semibold text-ink">About this tab: </span>
          {g.what}
          {note ? ` ${note}` : ""}
        </p>
        <button type="button" onClick={toggle} aria-expanded={open} className="shrink-0 rounded-md border border-line px-2 py-0.5 text-ink hover:bg-hover">
          {open ? "Less" : "What it shows, period, figures"}
        </button>
      </div>
      {open && (
        <div className="mt-2 grid gap-3 md:grid-cols-2">
          {g.features.length > 0 && (
            <div>
              <h3 className="mb-1 font-semibold text-ink">What you can do here</h3>
              <ul className="list-disc space-y-1 pl-4">
                {g.features.map((f) => (
                  <li key={f}>{f}</li>
                ))}
              </ul>
            </div>
          )}
          <div className="space-y-3">
            {g.period.length > 0 && (
              <div>
                <h3 className="mb-1 font-semibold text-ink">Period and how far back</h3>
                <ul className="list-disc space-y-1 pl-4">
                  {g.period.map((f) => (
                    <li key={f}>{f}</li>
                  ))}
                </ul>
              </div>
            )}
            {g.figures && g.figures.length > 0 && (
              <div>
                <h3 className="mb-1 font-semibold text-ink">Figures worked out on this tab</h3>
                <p>
                  {g.figures.join(" · ")}.{" "}
                  <a
                    href={pageHref("guide")}
                    onClick={(e) => {
                      e.preventDefault();
                      navigate("guide");
                    }}
                    className="text-ink underline underline-offset-2"
                  >
                    How each is calculated
                  </a>
                </p>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
