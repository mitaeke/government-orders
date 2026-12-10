// A small path router: each page has a path; query strings hold the page's own state.
import { useCallback, useEffect, useState } from "react";
import { DEFAULTS } from "./filters";

export type Page = "dashboard" | "companies" | "awarders" | "reaction" | "review" | "health";

export const PAGES: { id: Page; path: string; label: string }[] = [
  { id: "dashboard", path: "/", label: "Dashboard" },
  { id: "companies", path: "/companies", label: "Companies" },
  { id: "awarders", path: "/awarders", label: "Awarders" },
  { id: "reaction", path: "/reaction", label: "Materiality & reaction" },
  { id: "review", path: "/review", label: "Review queue" },
  { id: "health", path: "/health", label: "Data health" },
];

/** Pages scoped by the same order filters (dates, size, section…). */
const SHARED: Page[] = ["dashboard", "companies", "awarders", "reaction"];

const NAV_EVENT = "ow:navigate";
const LAST_SEARCH = "ow-last-search:";

export function pageOf(pathname: string): Page {
  const p = pathname.replace(/\/+$/, "") || "/";
  return PAGES.find((x) => x.path === p)?.id ?? "dashboard";
}

export function usePage(): Page {
  const [page, setPage] = useState<Page>(() => pageOf(window.location.pathname));
  useEffect(() => {
    const on = () => setPage(pageOf(window.location.pathname));
    window.addEventListener("popstate", on);
    window.addEventListener(NAV_EVENT, on);
    return () => {
      window.removeEventListener("popstate", on);
      window.removeEventListener(NAV_EVENT, on);
    };
  }, []);
  return page;
}

/** Go to a page.  Each page gets back the query string it had when it was left (its filters). */
export function navigate(page: Page, search?: string) {
  const here = pageOf(window.location.pathname);
  try {
    sessionStorage.setItem(LAST_SEARCH + here, window.location.search);
  } catch {
    /* storage unavailable: the page opens with its defaults */
  }
  let qs = search;
  if (qs === undefined) {
    try {
      qs = sessionStorage.getItem(LAST_SEARCH + page) ?? "";
    } catch {
      qs = "";
    }
    // pages that share the order filters carry them over; each keeps its own view state
    if (SHARED.includes(here) && SHARED.includes(page)) {
      const target = new URLSearchParams(qs);
      const cur = new URLSearchParams(window.location.search);
      for (const k of Object.keys(DEFAULTS)) {
        target.delete(k);
        const v = cur.get(k);
        if (v !== null && k !== "order") target.set(k, v);
      }
      qs = target.toString();
    }
  }
  const path = PAGES.find((x) => x.id === page)?.path ?? "/";
  window.history.pushState(null, "", `${path}${qs && !qs.startsWith("?") ? `?${qs}` : qs}`);
  window.dispatchEvent(new Event(NAV_EVENT));
  window.scrollTo(0, 0);
}

/** URL-backed state for one page: a flat record of strings (empty string = absent). */
export function useSearchState<T extends Record<string, string>>(defaults: T): [T, (patch: Partial<T>, push?: boolean) => void] {
  const read = (): T => {
    const p = new URLSearchParams(window.location.search);
    const out: Record<string, string> = { ...defaults };
    for (const k of Object.keys(defaults)) {
      const v = p.get(k);
      if (v !== null) out[k] = v;
    }
    return out as T;
  };
  const [state, setState] = useState<T>(read);
  useEffect(() => {
    const on = () => setState(read());
    window.addEventListener("popstate", on);
    return () => window.removeEventListener("popstate", on);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const update = useCallback((patch: Partial<T>, push = false) => {
    setState((prev) => {
      const next = { ...prev, ...patch } as T;
      // keep keys that are not this hook's (the page's shared filters live in the same query string)
      const p = new URLSearchParams(window.location.search);
      for (const k of Object.keys(defaults)) p.delete(k);
      for (const [k, v] of Object.entries(next)) if (v && v !== defaults[k]) p.set(k, v);
      const qs = p.toString();
      const url = `${window.location.pathname}${qs ? `?${qs}` : ""}`;
      if (push) window.history.pushState(null, "", url);
      else window.history.replaceState(null, "", url);
      return next;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return [state, update];
}
