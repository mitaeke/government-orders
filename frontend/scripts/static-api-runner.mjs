// Runs the dashboard's in-browser API (src/static/server.ts, bundled by esbuild) under Node for the parity test:
//   node static-api-runner.mjs <server.mjs> <bundle.json> <requests.json> [<folder of the split files>]
// requests.json is a list of [method, url]; prints one JSON line: [{status, body}]. With the folder, bundle.json is
// the website's main file, and every question is answered as the page answers it: from a fresh copy of that file,
// with only the files the API asks for (filesFor) added from the folder, so a file it forgets to ask for shows.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

const [serverPath, bundlePath, requestsPath, splitDir] = process.argv.slice(2);
const { createApi, HttpError } = await import(pathToFileURL(serverPath).href);
const bundleText = readFileSync(bundlePath, "utf8");
const whole = splitDir ? null : createApi(JSON.parse(bundleText));
const cache = new Map();
const file = (name) => cache.get(name) ?? cache.set(name, readFileSync(join(splitDir, name), "utf8")).get(name);

function apiFor(method, url) {
  if (whole) return whole;
  const api = createApi(JSON.parse(bundleText));
  for (let round = 0; round < 4; round++) {
    const names = api.filesFor(method, url);
    if (!names.length) break;
    for (const name of names) api.addFile(name, JSON.parse(file(name)));
  }
  return api;
}

const out = [];
for (const [method, url] of JSON.parse(readFileSync(requestsPath, "utf8"))) {
  try {
    const api = apiFor(method, url);
    out.push({ status: 200, body: api.handle(method, url) });
  } catch (e) {
    if (e instanceof HttpError) out.push({ status: e.status, body: { detail: e.detail } });
    else out.push({ status: 500, body: { detail: String(e && e.stack || e) } });
  }
}
process.stdout.write(JSON.stringify(out));
