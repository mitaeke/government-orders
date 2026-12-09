import { useEffect, useState } from "react";

export type ThemeChoice = "light" | "dark";

/** Resolved colour roles for canvas charts (ECharts cannot read CSS variables itself). */
export interface ChartColors {
  surface: string;
  ink: string;
  ink2: string;
  grid: string;
  baseline: string;
  series: [string, string, string, string];
  seq: string[]; // 100 → 700
  dark: boolean;
}

function read(): ChartColors {
  const cs = getComputedStyle(document.documentElement);
  const v = (n: string) => cs.getPropertyValue(n).trim();
  const dark = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === "dark"
    : window.matchMedia("(prefers-color-scheme: dark)").matches;
  return {
    surface: v("--surface-1"),
    ink: v("--text-primary"),
    ink2: v("--text-secondary"),
    grid: v("--grid"),
    baseline: v("--baseline"),
    series: [v("--series-1"), v("--series-2"), v("--series-3"), v("--series-4")],
    seq: ["--seq-100", "--seq-200", "--seq-300", "--seq-400", "--seq-500", "--seq-600", "--seq-700"].map(v),
    dark,
  };
}

const listeners = new Set<() => void>();

// Repaint charts on any change of the theme attribute, not only through setTheme.
if (typeof MutationObserver !== "undefined") {
  new MutationObserver(() => listeners.forEach((l) => l())).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-theme"],
  });
}

export function currentTheme(): ThemeChoice {
  const t = document.documentElement.dataset.theme;
  if (t === "dark" || t === "light") return t;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function setTheme(t: ThemeChoice) {
  try {
    localStorage.setItem("ow-theme", t);
  } catch {
    /* private mode */
  }
  document.documentElement.dataset.theme = t; // the observer above notifies the charts
}

/** Chart colours, re-read whenever the theme toggle or the OS scheme changes. */
export function useChartColors(): ChartColors {
  const [c, setC] = useState<ChartColors>(read);
  useEffect(() => {
    const on = () => setC(read());
    listeners.add(on);
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    mq.addEventListener("change", on);
    return () => {
      listeners.delete(on);
      mq.removeEventListener("change", on);
    };
  }, []);
  return c;
}

export function useTheme(): [ThemeChoice, (t: ThemeChoice) => void] {
  const [t, setT] = useState<ThemeChoice>(currentTheme);
  useEffect(() => {
    const on = () => setT(currentTheme());
    listeners.add(on);
    return () => {
      listeners.delete(on);
    };
  }, []);
  return [t, setTheme];
}
