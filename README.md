# OrderWatch India

Tracks the **orders won by Indian listed companies**, as disclosed on **BSE and NSE**. It reads the
exchange filings, extracts who gave the order and what it is worth, folds the copies of one order
(BSE, NSE and their XBRL versions) into a single event, classifies the awarder, and serves a
dashboard with order-size filters:

- **Government**: central and state governments, PSUs, statutory bodies, and companies in which
  government entities hold at least 24% (configurable). BIAL, Delhi and Mumbai airports,
  Vodafone Idea, Hindustan Zinc and IGL are examples. These carry a "Govt-linked x%" badge.
- **Other private**: domestic private companies.
- **International**: foreign governments, state-owned companies and private companies.
- **Mixed / unclassified**: baskets of several awarders, and awarders not identified yet.

It is deterministic: no LLM or other AI service reads the filings. The design rule is
**never silently wrong**. Every published field carries its evidence (page, snippet) and an
evidence level. Anything that cannot be corroborated goes to a review queue instead of the totals.

Orders are on two tabs: **Fresh orders** (the 90 days up to the newest order, rolling forward with every
update) and **Historical orders** (everything older, read from BSE's archive back to April 2015, with every
government scheme's orders since it began). **[docs/GUIDE.md](docs/GUIDE.md)** explains every tab, the period
it covers and how far back it goes, and every figure the dashboard works out (materiality, price reaction,
section and government holding, and the rest).

## What is in the box

| Area | What it does |
|---|---|
| Capture | **BSE**: a sweep of *all* announcement categories, because order filings are often misfiled under "Others" or "Press Release", plus the attachments of order-relevant filings. **NSE**: the live announcements RSS (PDF and XBRL links) and the daily PR bundle (the full announcement list). Polite: about one request per second per host. |
| Classification | Order or not (court, tax and GST orders, buy-backs, order-book updates and orders the company *placed* are excluded). Also the stage: LoA, work order, PO, contract, L1, amendment, and so on, with one rule deciding what counts as inflow. |
| Extraction | Regulation 30 annexures (layout-aware tables, including whitespace-aligned columns), narrative text, amounts in words, XBRL facts, Indian and Western number grouping, 44 foreign currencies, L&T's value bands, JV shares, GST basis. OCR (Tesseract, English and Hindi) for scanned pages. |
| Awarders | A registry of 764 entities: ministries, railway zones, CPSEs, state utilities, government-linked companies with effective-dated shareholdings and sources, and foreign state-owned companies. Matching uses aliases, acronyms and fuzzy names, with discriminating tokens that keep MSETCL ≠ MSEDCL and NCR ≠ SCR. CIN codes (GOI, SGC) and a rule cascade classify the rest. Government holdings are looked through. Portfolio stakes (LIC, banks, mutual funds) are excluded unless you turn on the toggle. |
| Deduplication | An explainable rule ladder: same document, same text, XBRL copy, press-release companion, revision, and a filing's total joined to the XBRL copies that list its orders one by one (so the total is counted once). It never merges items from one filing, comparable values that conflict, or unrelated awarders. Each event records which exchange published first and how much later the other followed. |
| Enrichment | FX (ECB rates and currency pegs), sector and scheme tags (Kavach, Jal Jeevan Mission, RDSS…), states and countries. **Materiality**: value against market cap. **Price reaction**: abnormal return against the Nifty 500 (Nifty SME Emerge for SME stocks) on T0 and T+1, the cumulative T0..T+5, and the volume ratio. |
| Order book | Each company's order book, stated by the company (its filings and results releases) or estimated from its disclosed orders, split into existing and new orders by branch (Government + schemes, Company). Each company also gets its last twelve months and balance sheet from its latest results PDF; the columns are anchored on BSE's own quarterly figures and every line is checked. From these come trailing P/E (= price ÷ EPS), market cap ÷ PBT, EV ÷ EBITDA and P/B, and forward P/E and P/B from the order book. The verdict "Does the order book change the fate of the company?" uses adjustable thresholds. |
| Dashboard | Fresh orders and Historical orders (schemes since inception, with each scheme's latest order), each with Overview, Government, International, Other private and Mixed sections. Companies (largest order against market cap, with that market cap's date), Awarders (ownership and sources), Materiality & reaction (scatter plot, event study), each over the fresh, historical or whole period. Review queue, Data health, and a Guide tab; every tab explains itself. Every chart has a table view; dark mode; CSV and Excel export. |
| Operations | A resumable backfill command, a scheduler worker, Docker Compose with Postgres, Alembic migrations, and an evaluation harness. |

## Accuracy

`govorders eval` checks the database against hand-audited orders. It fails on any **silent error**
(an order published with a wrong value, awarder or stage) and on any regression. The current
results and method are in [docs/EVALUATION.md](docs/EVALUATION.md). In short, on five weeks of
filings (8 Nov to 11 Dec 2026):

- **All 286 accepted orders were checked by hand against their filings, and all 286 are published
  as checked.** The 95% upper bound on the silent-error rate is 1.3%.
- **New filings fare worse than that.** On filings the rules had not been fixed against, 2 of 11
  orders (an earlier version) and 2 of 33 (a live run) had a wrong buyer, and 2 more of the 33 were
  in the wrong section. Values and stages were right in all of them. Each defect was fixed with a
  regression test, and a later batch of 9 new orders was all right.
- **Every merge of copies was checked: 61 of 61 right.** No order is counted twice in the default
  view.
- **60% of the orders found wait for a reviewer**, because their value or buyer could not be
  confirmed. Recall, the orders never found, is not measured yet.

How the "never silently wrong" rule works:

- **Evidence levels.** E1 is a heuristic. E2 is a narrative pattern. E3 is a labelled annexure
  field. E4 is a labelled field corroborated by an *independent* source: the amount in words,
  XBRL, or the headline. Identical BSE and NSE PDFs count as one source.
- **Auto-acceptance.** An order is accepted only when all of these hold:
  - its value is at E3 or above, or is explicitly undisclosed;
  - its awarder is at E3 or above, or the awarder's class is, when the name is undisclosed;
  - nothing conflicts;
  - the sanity checks pass (at least ₹1 lakh, at most 3× the company's market cap).
- **Review queue.** Everything else waits there, with its reasons. A reviewer's fix is stored as
  an override that survives reprocessing.
- **XBRL never overrides.** It is typed by hand, so it can corroborate or contradict a value but
  never replace one. A mismatch goes to review, with likely unit slips (lakh against crore)
  named.

## Quick start (one machine, SQLite)

Requirements: Python 3.13 with [uv](https://docs.astral.sh/uv/), Node 22, and `tesseract-ocr`
with `tesseract-ocr-hin` (optional: without OCR, scanned filings go to review).

```bash
cd backend && uv sync
```

```bash
uv run govorders masters fetch
```

```bash
uv run govorders backfill --from 2026-11-01
```

```bash
cd ../frontend && npm ci && npm run build
```

```bash
cd ../backend && uv run govorders serve
```

The dashboard is then on http://127.0.0.1:8000. For frontend development, run `npm run dev`
in `frontend/`; it proxies `/api` to port 8000. To keep the data current, leave
`uv run govorders worker` running (see [Keeping it current](#keeping-it-current)).

## Free, on GitHub (no computer needed)

GitHub can run the whole update on its own servers on a schedule: no laptop, no server, nothing to
pay, and it keeps working without Claude. See **[docs/GITHUB.md](docs/GITHUB.md)**.

- The workflow (`.github/workflows/orderwatch.yml`) runs once a week, on Saturday morning, with a Sunday
  fallback. It catches up on the week's filings, then publishes.
- Every afternoon, until it is done, it also reads about four hours of BSE's archive for the Historical
  orders tab, newest days first, back to 1 April 2015 (about 8–10 daily runs in all).
- Each order is measured against its company's revenue too: the last financial year whose results were out
  before the order, from BSE's own results data (`govorders/fundamentals.py`), read by the daily and weekly runs.
- The **Order book** page (where the site opens) sets each company's order book against what it earns and what
  the market pays for it. It reads each company's results PDF (the last twelve months, the balance sheet, the
  order book it states), checked line by line against BSE's own figures (`govorders/resultspdf.py`,
  `govorders/financials.py`, `govorders/orderbook.py`), in the same runs.
- A second, one-minute workflow (`.github/workflows/nse-feed.yml`) saves NSE's live feed twice a day. The
  feed holds only the current day, and the weekly run reads the copies, so orders of companies listed only
  on NSE are read from their documents too.
- The dashboard is at **https://mitaeke.github.io/government-orders/**.
- The dashboard it publishes is **the same app** as the full one below, with every page and filter.
  It answers its own questions in the browser from the exported data, and a test checks it gives
  the same answers as the full app.
- It is also a single file on the **Dashboard (latest)** release. The published orders are committed to
  `dashboard/data/`.
- The database stays on a release between runs. A run that fails says so on the page, and GitHub
  emails you.
- The review queue is read-only there. To accept or fix held orders, run the full app below.

## Production (Docker Compose, Postgres)

To run it on a machine that stays on, so it tracks both exchanges through the day, follow
**[docs/DEPLOY.md](docs/DEPLOY.md)**: step by step for Windows, macOS and Linux, with access from
other devices, backups, updates and troubleshooting. In short:

```bash
docker compose up -d
```

- That one command starts Postgres, runs the database migrations, and starts the API (with the
  dashboard on http://localhost:8000) and the worker.
- On its first start the worker fetches the company masters and the last 30 days of filings by
  itself (`GOVORDERS_HISTORY_DAYS`). That takes one to three hours; the Data health page shows
  progress.
- Optional settings go in `.env` (see `.env.example`). Without one, the defaults apply and the review
  queue is read-only until you set `GOVORDERS_ADMIN_TOKEN`.
- One image holds the API, the built dashboard, the worker and Tesseract. It is based on Debian 13,
  because BSE's API refuses the TLS handshake of Debian 12's older OpenSSL (403).
- Filings are kept in the `corpus` volume and Postgres data in `pgdata`. Logs are rotated (5 × 10 MB
  per container).
- Base images are build arguments (`PYTHON_IMAGE`, `NODE_IMAGE`), so you can use a mirror.
  `--build-arg WITH_OCR=false` builds without Tesseract; scanned filings then wait in the review queue.

To move a database you built on SQLite into Postgres, run this once against the empty target:

```bash
uv run govorders db copy --to postgresql+psycopg://govorders:PASSWORD@HOST/govorders
```

It creates the schema when the target is empty, copies every table and resets the sequences.

## The historical backfill

`govorders backfill --from 2024-01-01` walks the range oldest first, in chunks of 7 days. For each
chunk it does three things:

- captures the BSE listing of every day, and the NSE PR bundle and market files of every weekday;
- ingests and loads them;
- extracts the new filings.

After each chunk it saves a cursor, so an interrupted run picks up where it stopped. A day whose
BSE listing failed stops the walk, so a gap can't pass unnoticed; re-run the command to retry.
When the walk ends, awarders are resolved and orders deduplicated once.

**Disk and time.** Measured on the November 2026 corpus:

- **Attachments.** Order and hint filings need about 11 MB a day. The "generic" tier (other
  Regulation 30 filings, where misfiled orders hide) adds about 100 MB a day.
- **Why keep the generic tier.** It is 92% of the disk but found 5 of 233 accepted orders,
  including the most material one (TruAlt Bioenergy's ₹3,382 Cr ethanol allocation, filed as a
  "Company Update").
- **Full range estimate.** From 2024-01-01, roughly **120 GB and 3–4 days** with every tier.
  With `--tiers order,hint`, about **12 GB and under a day**.
- **Limits.** `--max-gb` caps the corpus and `--min-free-gb` protects the disk. Both stop the walk
  cleanly, and the next run continues.

**Coverage caveats.**

- NSE's daily bundles carry subjects but no documents. NSE PDFs and XBRL exist only from when the
  live RSS capture starts, so history relies on the BSE copy.
- Order disclosures before July 2025 are less uniform and more often misfiled, and there is no
  XBRL copy to corroborate them. Expect a larger review share for 2024 and early 2025.

## Historical orders (the history walk)

`govorders history` reads BSE's archive **newest days first**, from the day before this database's first BSE
day back to 1 April 2015 (`--floor`), for the Historical orders tab. Each run stops starting new chunks after
`--minutes` (default 240) and saves its progress, so the next run continues where it stopped; on GitHub a
daily run does this until the walk is complete.

- Per chunk of 7 days: every BSE announcement of each day is listed, the filings whose subject or headline
  names an order (tiers `order` and `hint`) are downloaded and read, and only those are stored. NSE's and
  BSE's daily price files around the chunk are loaded for the companies with orders in it:
  - open, high, low and close, and the index, for the reaction;
  - the days a stock hit its price band (NSE's circuit list);
  - market caps where NSE's files carry them (from 2024).

  BSE's files cover companies listed only on BSE. Before 2024 they are read from BSE's older format
  (`EQ_ISINCODE_DDMMYY.zip`).
- When the market data a walk keeps changes (`MARKET_VERSION` in `govorders/history.py`), each run first
  re-reads the market files of the days already walked, newest first, with at most 40% of its time. The
  cursor is `history:market`, and the run's summary says how far it got.
- When the reading rules change (`PIPELINE_VERSION` in `govorders/pipeline/runner.py`), each run then downloads
  and reads again the filings of the days already done, newest first from the latest published day, until 60%
  of its time is spent (cursor `history:reread`). The cloud keeps documents for two days, so without this a fix
  would never reach a filing read before.
- Time: from about 20 seconds per day of archive (2015–2019, 300–500 filings a day) to about a minute
  (results seasons of 2026, up to 3,000 filings a day); the whole walk back to April 2015 is about 30–40 hours.
- BSE serves filings before about 2018 from `CorpAttachment/<year>/<month>/`; the capture tries it for them.
- Before 2023 most filings state an order in a sentence instead of the standard disclosure form. Those whose
  only doubt is that the value or buyer comes from a sentence (filed as an order, at an order-win stage, with
  a value) are shown on the Historical tab as **read from text**, apart from verified ones; the rest are held.

## Keeping it current

`govorders worker` runs two jobs on India time:

- **Poll.** Every 5 minutes from 07:00 to midnight, every 15 minutes overnight. It reads the NSE
  RSS and today's BSE filings (incrementally: newest pages until nothing is new), then ingests and
  extracts. When new orders appear, it resolves them and deduplicates.
- **Nightly catch-up** (02:10). It refreshes the company masters. Then it backfills from the saved
  cursor to yesterday: complete BSE listings, NSE history, prices and market caps. Price-reaction
  windows fill in as the days pass.

A machine that was off or asleep at 02:10 still gets its catch-up: the worker runs it when it
starts, and every hour while the last successful one is more than a day old.

Each run's outcome appears on the **Data health** page. If the worker was down for more than 14
days, the nightly job catches up only that far and logs the `govorders backfill` command that
closes the gap.

## Configuration

All settings are environment variables prefixed `GOVORDERS_` (or a `.env` file in `backend/`):

| Variable | Default | Meaning |
|---|---|---|
| `DB_URL` | SQLite in `var/` | SQLAlchemy URL, e.g. `postgresql+psycopg://…` (install the `postgres` extra) |
| `CORPUS_DIR`, `VAR_DIR` | `corpus/`, `var/` | Captured filings; runtime files |
| `GOVT_THRESHOLD_PCT` | 24 | Government holding at or above which an awarder counts as government-linked. The dashboard can change it per view. |
| `ADMIN_TOKEN` | none | Required for review-queue writes. Reads need no token. |
| `ENABLE_OCR`, `TESSERACT_CMD` | true, `tesseract` | OCR of scanned pages |
| `ENABLE_BSE`, `ENABLE_NSE` | true | Sources. BSE-only operation is supported. |
| `ENABLE_NSE_API` | false | The NSE JSON API. It is blocked from many cloud IPs; enable it only where NSE answers. |
| `MIN_INTERVAL_S` | 1.0 | Minimum seconds between requests to one host |

## Command reference

| Command | Purpose |
|---|---|
| `govorders backfill --from D [--to D]` | Resumable historical capture → ingest → extract, then resolve and dedup |
| `govorders history [--minutes N] [--floor D]` | The history walk: BSE's archive, newest days first, time-boxed and resumable (the Historical orders tab) |
| `govorders worker [--once poll\|nightly]` | Scheduler, or a single job (for cron-style hosting) |
| `govorders capture bse\|nse-rss\|nse-pr\|all\|watch` | Capture only |
| `govorders ingest` · `extract` · `resolve` · `dedup` · `enrich` | Individual pipeline stages. Each is idempotent; `extract --reprocess` re-reads filings. |
| `govorders masters fetch\|load` | BSE and NSE company masters |
| `govorders registry check\|load` | Validate the awarder registry (`backend/govorders/data/awarders/*.yaml`) or load it |
| `govorders market fetch\|load` | Prices, index levels and market caps |
| `govorders db init\|upgrade\|copy` | Create the schema (development), migrate it (Alembic), or copy between databases |
| `govorders financials [--minutes N]` | Read the companies' latest results (TTM, balance sheet, stated order book) from BSE and their results PDFs, newest orders' companies first, then rebuild the order book |
| `govorders eval` | Check against the audited labels (`backend/eval/labels/`) |
| `govorders serve` | The API and the built dashboard |
| `govorders doctor` | Check from this machine that BSE and NSE answer the way the worker needs |
| `govorders cloud-run --job poll\|nightly\|history --data DIR` | One scheduled run on GitHub Actions: the job, then the dashboard's data files (docs/GITHUB.md) |
| `govorders site-build --bundle FILE --out DIR` | The published copy of the dashboard app: a folder for hosting and one self-contained file |
| `govorders app-data --out DIR` | This database as the dashboard app's data (its store and the page's bundle) |
| `govorders static-parity` | Ask the API and the published copy the same ~600 questions; report any difference |
| `govorders dashboard-export --out DIR` | The published orders as JSON files |

## Development

```bash
cd backend && uv run ruff check govorders tests && uv run pytest
```

```bash
cd frontend && npm run build && npm run smoke
```

`npm run smoke` drives every page in both themes with Playwright against a running server.

`GOVORDERS_TEST_PG_URL=postgresql+psycopg://…/empty_db uv run pytest tests/test_migrations.py`
also checks the migrations against Postgres.

Repository layout:

- `backend/govorders/sources`: exchange clients
- `capture`: the raw corpus
- `ingest`: filings into the database
- `pipeline/classify`: order or not, and the stage
- `pipeline/extract`: amounts, labels, entities, layout
- `pipeline/resolve`: registry, matcher, ownership
- `pipeline/dedup`: the rule ladder
- `enrich`: FX, tags, market data
- `review`: the queue and overrides
- `api`: the FastAPI app
- `frontend/`: React, TanStack and ECharts

## Data sources and terms

- **BSE and NSE.** Announcements, attachments, bhavcopies, PR bundles and scrip masters come from
  the exchanges' public websites and archives. That data belongs to the exchanges and is subject
  to their terms of use. This project fetches politely, at about one request per second, with no
  browser automation and no TLS impersonation. It is meant for research and personal use. For
  commercial use or redistribution, license the exchanges' data feeds.
- **Exchange rates.** [Frankfurter](https://frankfurter.dev/), which publishes ECB reference
  rates, plus the published currency pegs for AED, SAR, QAR, OMR and BHD.
- **Registry facts.** Each shareholding in the registry cites its source and has an effective
  date. Entries not yet checked against a source are marked unverified and shown that way.

**Coverage is limited to what companies disclose.** Only material orders outside the normal
course of business have to be disclosed, though many companies disclose others too. Totals are
"disclosed orders", never a company's full order intake.

## Roadmap ideas

- **Order lifecycle:** L1 → LoA → contract → amendment as one thread; matching monthly roll-ups
  to individual orders; linking JV partners across listed companies.
- **Alerts:** watchlists and digests by email, Telegram or webhook, with saved filters.
- **Order-book analytics:** book-to-bill, revenue visibility, dependence on government customers.
- **Government capex view:** awards by ministry or PSU against Budget capex; seasonality.
- **Cross-links:** to CPPP and GeM tenders; funding tags (World Bank, ADB, JICA, EXIM lines of
  credit).
- **Holdings and revenue:** automatic refresh of government holdings from shareholding-pattern
  XBRL; revenue-based materiality from results XBRL.
- **Compliance insights:** which exchange files first, single-exchange filers, late XBRL.
