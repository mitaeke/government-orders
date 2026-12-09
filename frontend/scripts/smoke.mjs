// Smoke test of the built dashboard against a running API:
//   node scripts/smoke.mjs [base-url] [--shots <dir>]
// Visits every section in light and dark mode, opens the evidence drawer, and drives the size,
// threshold, financial-investor and table-view controls. Fails on any console error, page error,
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
  await page.goto(`${base}/?${qs}`, { waitUntil: "networkidle" });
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

await browser.close();
if (problems.length) {
  console.error(`smoke: ${problems.length} problem(s)\n  ` + problems.join("\n  "));
  process.exit(1);
}
console.log(`smoke: ok (${TABS.length} sections x 2 themes, drawer, size, threshold, FI toggle, table view)`);
