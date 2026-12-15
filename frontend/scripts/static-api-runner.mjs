// Runs the dashboard's in-browser API (src/static/server.ts, bundled by esbuild) under Node for the parity test:
//   node static-api-runner.mjs <server.mjs> <bundle.json> <requests.json>
// requests.json is a list of [method, url]; prints one JSON line: [{status, body}].
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [serverPath, bundlePath, requestsPath] = process.argv.slice(2);
const { createApi, HttpError } = await import(pathToFileURL(serverPath).href);
const api = createApi(JSON.parse(readFileSync(bundlePath, "utf8")));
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
