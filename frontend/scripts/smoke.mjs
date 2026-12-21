// Smoke test of the built dashboard against a running API:
//   node scripts/smoke.mjs [base-url] [--shots <dir>]
// Visits every section in light and dark mode, opens the evidence drawer, and drives the size,
// threshold, financial-investor and table-view controls, then the review queue's tabs, the sector
// filter across pages, the companies, awarders, reaction and data-health pages and the exports. Fails on any
// console error, page error,
// failed API call or missing element. Needs Playwright with Chromium (`npm i -D playwright` and
// `npx playwright install chromium` where it is not already installed).
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const args = process.argv.slice(2);
const shotsAt = args.indexOf("--shots");
const shots = shotsAt >= 0 ? args[shotsAt + 1] : null;
const base = (args.find((a, i) => !a.startsWith("--") && i !== shotsAt + 1) || "http://127.0.0.1:8000").replace(/\/$/, "");
if (shots) mkdirSync(shots, { recursive: true });

const TABS = ["overview", "government", "private", "international", "mixed"];
const problems = [];
const fail = (msg) => problems.push(msg);

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
page.on("console", (m) => m.type() === "error" && fail(`console: ${m.text()}`));
page.on("pageerror", (e) => fail(`page error: ${e.message}`));
page.on("response", (r) => r.url().includes("/api/") && r.status() >= 400 && fail(`HTTP ${r.status()} ${r.url()}`));

async function open(qs, theme) {
  await page.goto(`${base}/orders?${qs}`, { waitUntil: "networkidle" });
  await page.evaluate((t) => localStorage.setItem("ow-theme", t), theme);
  await page.reload({ waitUntil: "networkidle" });
}

async function expectVisible(locator, what) {
  try {
    await locator.first().waitFor({ state: "visible", timeout: 8000 });
    return true;
  } catch {
    fail(`not visible: ${what}`);
    return false;
  }
}

const rows = () => page.locator('tbody tr[aria-label^="Open order"]');

// a control must refetch the summary, and the dimmed "refetching" state must clear afterwards
// (waitForLoadState would return at once: the page has long finished loading)
async function act(what, fn) {
  const refetch = page.waitForResponse((r) => r.url().includes("/api/stats/summary"), { timeout: 10000 });
  await fn();
  await refetch.catch(() => fail(`${what}: no summary refetch`));
  await page
    .waitForFunction(() => !document.querySelector(".opacity-60"), null, { timeout: 10000 })
    .catch(() => fail(`${what}: still dimmed after the refetch`));
}

for (const theme of ["light", "dark"]) {
  for (const tab of TABS) {
    await open(tab === "overview" ? "" : `tab=${tab}`, theme);
    const where = `${tab} (${theme})`;
    await expectVisible(page.getByText("Order inflow: disclosed value"), `KPI tiles on ${where}`);
    await expectVisible(page.getByText(/^Orders per (day|week|month)$/), `trend on ${where}`);
    if ((await page.locator("canvas").count()) === 0) fail(`no chart canvas on ${where}`);
    if ((await rows().count()) === 0 && !(await page.getByText("No orders match").count())) fail(`no table rows on ${where}`);
    if (shots) await page.screenshot({ path: `${shots}/${tab}-${theme}.png`, fullPage: true });
  }
}

// evidence drawer: opens from a row, shows the filings, closes on Escape
await open("", "light");
await rows().first().click();
const drawer = page.getByRole("dialog", { name: "Order details" });
if (await expectVisible(drawer, "order drawer")) {
  await expectVisible(drawer.getByText(/^Filings \(\d+\)$/), "filings in the drawer");
  if (!page.url().includes("order=")) fail("drawer state not in the URL");
  if (shots) await page.screenshot({ path: `${shots}/drawer.png` });
  await page.keyboard.press("Escape");
  await drawer.waitFor({ state: "hidden", timeout: 5000 }).catch(() => fail("drawer did not close on Escape"));
}

// size band chip: filters, is pressed, and lives in the URL
const chip = page.getByRole("group", { name: "Order size bands" }).getByRole("button").first();
await act("size chip", () => chip.click());
if ((await chip.getAttribute("aria-pressed")) !== "true") fail("size chip not pressed after click");
if (!page.url().includes("bands=")) fail("size band not in the URL");

// government threshold and the financial-investor toggle
await act("threshold", () =>
  page.getByRole("combobox").filter({ has: page.locator('option[value="51"]') }).first().selectOption("51"));
if (!page.url().includes("threshold=51")) fail("threshold not in the URL");
await act("FI toggle", () => page.getByText("Count LIC / bank / insurer stakes as government").click());
if (!page.url().includes("include_fi=1")) fail("FI toggle not in the URL");

// every chart has a table view
await page.getByRole("button", { name: "Table" }).first().click();
await expectVisible(page.locator("table").first(), "table view of a chart");
if (shots) await page.screenshot({ path: `${shots}/filtered.png`, fullPage: true });

// review queue (read-only checks: they hold on a server without an admin token)
await page.goto(`${base}/review`, { waitUntil: "networkidle" });
await expectVisible(page.getByRole("navigation", { name: "Review queues" }), "review queue tabs");
const queue = page.getByRole("region", { name: "Orders waiting for review" });
if (await expectVisible(queue, "orders waiting for review")) {
  await expectVisible(queue.getByText(/(orders?|Nothing) waiting|Nothing waiting/), "review count");
  if ((await queue.getByRole("listitem").count()) > 0) {
    await expectVisible(page.getByRole("region", { name: "Selected order" }).getByRole("heading", { level: 2 }), "selected order");
    await expectVisible(page.getByRole("button", { name: "Accept as shown" }), "accept button");
  }
}
if (shots) await page.screenshot({ path: `${shots}/review.png`, fullPage: true });
await page.getByRole("button", { name: /^Possible duplicates/ }).click();
await expectVisible(page.getByRole("region", { name: "Possible duplicates" }), "duplicates queue");
await page.getByRole("button", { name: /^Audit log/ }).click();
await expectVisible(page.getByRole("region", { name: "Audit log" }), "audit log");
await page.getByRole("link", { name: "New orders" }).click();
await expectVisible(page.getByText("Order inflow: disclosed value"), "dashboard after leaving the review queue");

// sector card filters every view, and the filter travels to the other pages
await open("", "light");
const sectorBtn = page.getByRole("figure").filter({ hasText: /^Sectors/ }).getByRole("button", { name: /: ₹/ }).first();
if (await expectVisible(sectorBtn, "a sector bar")) {
  await act("sector bar", () => sectorBtn.click());
  if (!page.url().includes("sectors=")) fail("sector filter not in the URL");
  await page.getByRole("link", { name: "Companies" }).click();
  await page.waitForLoadState("networkidle");
  if (!page.url().includes("sectors=")) fail("sector filter did not travel to the Companies page");
  await page.getByRole("button", { name: "Reset filters" }).click().catch(() => fail("no reset on the Companies page"));
}

// the order book (the landing page): the verdict thresholds, the table, a company's valuation
await page.goto(`${base}/`, { waitUntil: "networkidle" });
await expectVisible(page.getByRole("heading", { name: "Does the order book change the fate of the company?" }), "order book thresholds");
if ((await page.locator("tbody tr").count()) > 0) {
  await page.locator("tbody tr button").first().click();
  const obPanel = page.getByRole("dialog", { name: "Company details" });
  if (await expectVisible(obPanel, "company panel from the order book")) {
    await expectVisible(obPanel.getByText("Order book and valuation"), "the company's order book and valuation");
    if (shots) await page.screenshot({ path: `${shots}/orderbook-company.png` });
    await page.keyboard.press("Escape");
  }
}
for (const b of ["Government orders + schemes", "Company orders"]) {
  await page.getByRole("radio", { name: b }).click();
  await page.waitForLoadState("networkidle");
  if (!page.url().includes("branch=")) fail(`branch ${b} not in the URL`);
}
if (shots) await page.screenshot({ path: `${shots}/orderbook.png`, fullPage: true });

// companies: list, then a company's panel with its price chart and orders
await page.goto(`${base}/companies`, { waitUntil: "networkidle" });
await expectVisible(page.getByText("Listed companies winning orders"), "companies list");
await page.locator("tbody tr button").first().click();
const coPanel = page.getByRole("dialog", { name: "Company details" });
if (await expectVisible(coPanel, "company panel")) {
  await expectVisible(coPanel.getByText("Orders", { exact: true }).first(), "company orders");
  if ((await coPanel.locator("canvas").count()) === 0 && !(await coPanel.getByText("No prices loaded").count())) fail("no price chart in the company panel");
  if (shots) await page.screenshot({ path: `${shots}/company.png` });
  // an order opens over the panel; closing it returns to the company
  await coPanel.locator("tbody button").first().click();
  if (await expectVisible(page.getByRole("dialog", { name: "Order details" }), "order drawer from a company")) {
    await page.keyboard.press("Escape");
    await expectVisible(coPanel, "company panel after closing the order");
  }
}

// awarders: registry list and panel, then the names not in the registry yet
await page.goto(`${base}/awarders`, { waitUntil: "networkidle" });
await expectVisible(page.getByText("Awarders in the registry"), "awarders list");
await page.locator("tbody tr button").first().click();
const awPanel = page.getByRole("dialog", { name: "Awarder details" });
if (await expectVisible(awPanel, "awarder panel")) {
  await expectVisible(awPanel.getByText("Government holding today"), "awarder ownership");
  if (shots) await page.screenshot({ path: `${shots}/awarder.png` });
  await awPanel.getByRole("button", { name: "Close", exact: true }).click();
}
await page.getByRole("radio", { name: "Not in registry yet" }).click();
await expectVisible(page.getByText("Awarders not in the registry yet"), "unresolved awarder names");

// materiality and reaction: tiles, scatter, event study (chart and table), bucket filter
for (const theme of ["light", "dark"]) {
  await page.goto(`${base}/reaction`, { waitUntil: "networkidle" });
  await page.evaluate((t) => localStorage.setItem("ow-theme", t), theme);
  await page.reload({ waitUntil: "networkidle" });
  await expectVisible(page.getByText("Orders with a price reaction"), `reaction tiles (${theme})`);
  if ((await page.locator("canvas").count()) < 2) fail(`reaction charts missing (${theme})`);
  if (shots) await page.screenshot({ path: `${shots}/reaction-${theme}.png`, fullPage: true });
}
await page.evaluate(() => localStorage.setItem("ow-theme", "light"));
await page.getByRole("radio", { name: "T0 only" }).click();
await page.getByRole("radio", { name: "Table" }).click();
await expectVisible(page.getByRole("table", { name: /by materiality/ }), "event study table");
const bucket = page.getByRole("button", { name: "≥ 20%" });
if (await expectVisible(bucket, "materiality bucket")) {
  await bucket.click();
  await page.waitForLoadState("networkidle");
  if (!page.url().includes("materiality_min=20")) fail("materiality bucket not in the URL");
}

// data health
await page.goto(`${base}/health`, { waitUntil: "networkidle" });
await expectVisible(page.getByText("Capture by day"), "coverage table");
await expectVisible(page.getByText("Why orders wait for review"), "review reasons");
if (shots) await page.screenshot({ path: `${shots}/health.png`, fullPage: true });

// exports answer with the right type
for (const [path, type] of [
  ["/api/orders.csv?limit=5", "text/csv"],
  ["/api/orders.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
]) {
  const r = await page.request.get(`${base}${path}`);
  if (!r.ok() || !(r.headers()["content-type"] ?? "").startsWith(type)) fail(`export ${path}: HTTP ${r.status()} ${r.headers()["content-type"]}`);
}

await browser.close();
if (problems.length) {
  console.error(`smoke: ${problems.length} problem(s)\n  ` + problems.join("\n  "));
  process.exit(1);
}
console.log(
  `smoke: ok (${TABS.length} sections x 2 themes, drawer, size, threshold, FI toggle, table view, review queue, sector filter across pages, companies, awarders, reaction x 2 themes, data health, exports)`,
);
