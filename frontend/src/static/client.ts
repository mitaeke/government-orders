// The published copy's side of the app: built with `npm run build:static` (VITE_STATIC=1), it answers the API
// requests in the browser (./server.ts) from the exported data: data/bundle.json next to the page, or the copy
// embedded in the page itself (the one-file download).
import { ordersCsv, ordersXlsx } from "./files";
import { createApi, HttpError, type Bundle, type StaticApi } from "./server";

export const STATIC = import.meta.env.VITE_STATIC === "1";
/** The one-file download carries its data inside (a snapshot, not a page that updates). */
export const EMBEDDED = STATIC && typeof document !== "undefined" && Boolean(document.getElementById("ow-bundle"));

let loaded: Promise<StaticApi> | null = null;

async function loadBundle(): Promise<Bundle> {
  const embedded = document.getElementById("ow-bundle");
  if (embedded?.textContent?.trim()) return JSON.parse(embedded.textContent) as Bundle;
  const r = await fetch(new URL("data/bundle.json", document.baseURI), { cache: "no-cache" });
  if (!r.ok) throw new Error(`The data could not be loaded (HTTP ${r.status}).`);
  return (await r.json()) as Bundle;
}

export function staticApi(): Promise<StaticApi> {
  if (!loaded) loaded = loadBundle().then(createApi);
  return loaded;
}

/** The status of the scheduled update that made this copy (when and how it ran), if the bundle has one. */
export async function bundleStatus(): Promise<Record<string, unknown> | null> {
  return (await staticApi()).b.status;
}

/** One API request answered here. Errors carry the HTTP status the server would have answered with. */
export async function staticRequest(method: string, path: string): Promise<{ status: number; body: unknown }> {
  const api = await staticApi();
  try {
    return { status: 200, body: api.handle(method, path) };
  } catch (e) {
    if (e instanceof HttpError) return { status: e.status, body: { detail: e.detail } };
    throw e;
  }
}

// -- downloads ----------------------------------------------------------------------------------------------------
const DOWNLOAD = "#ow-download=";

/** The link for a download in the published copy (a click on it is handled by installDownloads). */
export function downloadHref(kind: "csv" | "xlsx", query: string): string {
  return `${DOWNLOAD}${kind}&${query}`;
}

function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export function installDownloads() {
  document.addEventListener("click", (ev) => {
    const a = (ev.target as Element | null)?.closest?.("a");
    const href = a?.getAttribute("href") ?? "";
    if (!href.startsWith(DOWNLOAD)) return;
    ev.preventDefault();
    const [kind, ...rest] = href.slice(DOWNLOAD.length).split("&");
    const p = new URLSearchParams(rest.join("&"));
    void staticApi().then((api) => {
      const rows = api.exportRows(p);
      if (kind === "csv") save("orders.csv", new Blob([ordersCsv(rows)], { type: "text/csv" }));
      else {
        const labels = Object.fromEntries(((api.b.meta.sectors as { id: string; label: string }[]) ?? []).map((s) => [s.id, s.label]));
        const bytes = ordersXlsx(rows, api.filtersOf(p), labels);
        save("orders.xlsx", new Blob([bytes as BlobPart], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }));
      }
    });
  });
}
