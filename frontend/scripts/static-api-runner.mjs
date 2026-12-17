// Runs the dashboard's in-browser API (src/static/server.ts, bundled by esbuild) under Node for the parity test:
//   node static-api-runner.mjs <server.mjs> <bundle.json> <requests.json> [<folder of the split files>]
// requests.json is a list of [method, url]; prints one JSON line: [{status, body}]. With the folder, bundle.json is
// the website's fresh part and the older orders and details are added from their files first (as the page does).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [serverPath, bundlePath, requestsPath, splitDir] = process.argv.slice(2);
const { createApi, HttpError } = await import(pathToFileURL(serverPath).href);
const bundle = JSON.parse(readFileSync(bundlePath, "utf8"));
const api = createApi(bundle);
if (splitDir && bundle.history_parts) {
  api.addHistory(JSON.parse(readFileSync(join(splitDir, bundle.history_parts.events), "utf8")));
  for (const f of Object.values(bundle.history_parts.details)) api.addDetails(JSON.parse(readFileSync(join(splitDir, f), "utf8")));
}
const out = [];
for (const [method, url] of JSON.parse(readFileSync(requestsPath, "utf8"))) {
  try {
    out.push({ status: 200, body: api.handle(method, url) });
  } catch (e) {
    if (e instanceof HttpError) out.push({ status: e.status, body: { detail: e.detail } });
    else out.push({ status: 500, body: { detail: String(e && e.stack || e) } });
  }
}
process.stdout.write(JSON.stringify(out));
