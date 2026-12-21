# OrderWatch on GitHub: runs by itself, free, no computer needed

GitHub runs the update on its own servers: once a week for new orders, and once a day for history until
BSE's archive has been read back to 2015. Nothing runs on your laptop, it does not need Claude, and it costs
nothing. Every run fetches filings from BSE and NSE, reads them, merges the copies of each order, and
publishes the dashboard. What each tab shows and how each figure is worked out: [docs/GUIDE.md](GUIDE.md).

GitHub's servers can reach both exchanges. This was tested on 14 Dec 2026, when BSE refused a home
laptop: [.github/actions-check/doctor.txt](../.github/actions-check/doctor.txt).

## How it works

Each basic need has a free home on GitHub:

| What it needs | Where it lives | Cost |
|---|---|---|
| A computer that runs on a schedule | GitHub Actions: the **Actions** tab, workflow **OrderWatch update**, once a week, and daily for history until it is complete; workflow **NSE feed copy**, twice a day, about a minute | Free: Actions minutes cost nothing for a public repository |
| Memory between runs (database and recent documents) | The release **Pipeline state** | Free, not counted against any quota |
| The published orders | `dashboard/data/` in this repository. Each change is a commit, so the history of what was published is kept | Free |
| The dashboard page | **https://mitaeke.github.io/government-orders/** (GitHub Pages), and one file on the release **Dashboard (latest)** | Free |
| Knowing when something breaks | GitHub emails you when a run fails, and the page shows when it was last updated and any failure | Free |

The workflow is [.github/workflows/orderwatch.yml](../.github/workflows/orderwatch.yml). Its steps
are:

1. Bring back the previous run's state.
2. Catch up on the days since the last run, then read today's live feeds.
3. Publish.
4. Save the state for the next run.

A run that fails still publishes what it has, marks the page with the failure, and shows as failed in
the Actions tab.

## When it runs (India time)

**Once a week, on Saturday at 08:50 IST.** The run catches up on the week:

- every BSE filing of each day since the last run;
- NSE's daily files, NSE's live feed for the day of the run, and the copies of NSE's live feed saved during
  the week (below);
- prices and market values.

It then reads, merges and publishes the orders. Monday to Friday are complete in it, and the weekend
so far.

- **Sunday at 08:50 IST** is a fallback. GitHub sometimes starts a scheduled run late or skips it; if
  Saturday's update did not happen, Sunday's does it. Otherwise the Sunday run stops at once.
- A weekly run takes about 20 to 40 minutes: a week of BSE documents at one request a second, then
  reading them.
- **NSE's feed, saved twice a day.** NSE's live feed holds only the current day, and that feed is where
  NSE's documents come from. A weekly run alone would see the orders of companies listed only on NSE
  through NSE's daily file, which carries no documents (in the orders published up to 16 Dec 2026 these
  companies had 24 of 295 orders, 8%, mostly small ones). So a second, tiny workflow,
  [.github/workflows/nse-feed.yml](../.github/workflows/nse-feed.yml) (**NSE feed copy** in the Actions
  tab), saves the feed at 18:47 and 23:17 IST every day on the release **nse-feed**, where copies are kept
  for 21 days. It takes about a minute and touches nothing else. The weekly run brings the copies back,
  downloads the documents of their order filings and reads them with the rest of the week, before NSE's
  daily file, which then finds them. Its summary says how many copies it read ("NSE's live feed saved
  between runs: 14 copies …").
  - Filings made on NSE after 23:17 IST are seen in the daily file only (no document), unless the
    company also files on BSE. Companies listed on BSE, alone or on both exchanges, are fully covered.
  - If GitHub skips both copies of a day, that day's NSE-only orders are missed the same way.
  - Started on 19 Dec 2026: NSE-only orders before that come from the few days a live feed was read.
- The first run fetched 11 days (3 to 13 Dec 2026) at one request a second. It took 34 minutes on
  14 Dec 2026: 1,031 documents, none failed.

**Every day at 16:10 IST, until it is done: the history walk.** It reads BSE's archive for the **Historical
orders** tab, newest days first, from the day before the first published day (7 Nov 2026) back to
**1 April 2015**:

- each run reads for about four hours, then publishes, so the most recent history fills first. The first two
  runs read about 300–400 days each (2025–2026 have the most filings); older years go faster, and the whole
  walk takes about 8–10 daily runs;
- it lists every BSE announcement of each day and reads the filings whose subject or headline names an order
  (about 2–10 a day), and loads NSE's and BSE's daily price files around them for the price reaction and the
  market cap. BSE's files cover companies listed only on BSE;
- when the market data it keeps changes, a run first re-reads the market files of the days already walked,
  newest first, with at most 40% of its time. The run's summary says how far it got;
- when the rules that read filings change (a new pipeline version), a run then downloads and reads again the
  filings of the days already done, newest first from the day before the run (today's BSE list is never
  complete), until 60% of its time is
  spent (counted from its start), so a fix reaches the whole history and the published weeks too: the state
  keeps documents for only two days, and a filing whose document is gone otherwise keeps its earlier reading.
  The run's summary says how many filings it read again and whether more are left ("… (more next run)");
- then it reads the annual results its orders need (BSE's results data: each company's revenue for the year an
  order is measured against), newest orders' companies first, until 75% of its time is spent (counted from its
  start), about three seconds a company-year. The weekly run does the same for 15 minutes after its poll, so new
  orders' companies are read even after the walk is done. A year with nothing filed, or figures that do not add
  up, is asked for again after 30 days;
- then it reads each company's latest financials for the Order book page (`govorders/financials.py`): its
  results filings on BSE, BSE's four quarters to the latest one, and the results PDF (the last twelve months,
  the balance sheet, and the order book the company states there). It works newest orders' companies first,
  until 85% of the run's time is spent (counted from its start), about 10–20 seconds a company. The weekly run
  does the same for 20 minutes after its poll. Until every company with orders is read (a few days from
  21 December 2026; each history run gives it at least an hour while companies are left), this slows the walk
  back through the archive. After that, a company is read again once its
  next quarter's results are due (45 days after a quarter, 60 after the year's last), and weekly while they are
  not out. SME companies (half-yearly results) are skipped and show their last full year. Like the annual
  results, it stops after five refused calls in a row;
- when the walk reaches 2015 it says so in `dashboard/data/status.json` (`"history": {"complete": true}`) and
  the daily schedule does nothing from then on (a run that finds nothing to do stops in seconds);
- it never runs at the weekly update's time, and the two never run together (one waits for the other). The
  Sunday fallback looks at when the last *weekly* update succeeded, so a history run does not stand in for it;
- GitHub sometimes skips a scheduled run or starts it hours late. A second daily schedule (04:10 IST) runs the
  history job only when no history run has made progress in the last 20 hours (`"history": {"last_run": …}`
  in `status.json`), so a skipped day is made up the same night;
- every run checks out the branch as it is when the run starts, not the commit it was triggered on (a run
  that waited behind another starts from the newest data). If the push of its data is still rejected because
  something landed meanwhile, the run puts its data files, which it wrote from the newest saved state, on top
  of the branch's newest commit and pushes again;
- to run it by hand: **Actions** → **OrderWatch update** → **Run workflow** → job `history`.

History is BSE only (NSE keeps the text of past announcements but not their documents) and reads order
filings, not every general update. Before 2023 most filings describe an order in a sentence instead of the
standard form; those orders are shown as **read from text**, never as verified. See docs/GUIDE.md.

## See the dashboard

The published dashboard is **the same app** as the one you run on your own machine, with the same
pages and filters:

- **Fresh orders**: the 90 days up to the newest order, with dates, stage, exchange, status, search,
  sector, scheme, materiality, order size with the slider, the government-holding threshold and the LIC
  and sub-contract switches, the section tabs, charts and the orders table with each order's evidence and
  filing links.
- **Historical orders**: everything older, with every scheme's orders since it began and its most recent
  order.
- **Companies**, **Awarders**, **Materiality & reaction** (each with a Fresh / Historical / All time switch),
  the **Review queue** (read-only), **Data health** and the **Guide**.
- **CSV and Excel downloads.**

Because GitHub has no server for it, the page answers its own questions in the browser from the data
each run exports. A test asks the full app and the published copy the same 600 questions over the same
database and fails on any difference (`tests/test_static_parity.py`). A line under the title says when
the data was last updated, whether BSE and NSE were reached, and what went wrong if anything did.

The page loads the fresh orders first (`data/bundle.json`, about 2 KB an order). Everything else loads only
when a page needs it, so the page stays quick as history grows back to 2015:

| File | Holds | Loaded when |
|---|---|---|
| `details-fresh.json` | the fresh orders' details (filings, evidence, price path) | an order is opened |
| `prices.json` | each company's price series | a company is opened |
| `history-<year>.json` | that year's older orders that are verified or read from text | a page asks for days of that year (the Historical tab opens on the last 12 months) |
| `history-<year>-held.json` | that year's older orders held for review | a page counts or lists held orders (the summary's "N more await review", the Review queue) |
| `history-details-<year>.json` | the details of that year's older orders | one of them is opened |

Lists of orders are written as columns (field names once), which makes the files about a third smaller. The
parity test answers every question the way the page does: from the main file plus only the files that question
asks for. A file the page forgets to ask for therefore shows up as a difference. The site build warns in the
run's log when `bundle.json` passes 8 MB or any other file 30 MB.

**One file, works now.** On the repository's main page, click **Releases** and then **Dashboard
(latest)**, and download `orderwatch-dashboard.html` (5–10 MB). It opens in any browser on a
phone or computer, without internet, because the app and the fresh orders are inside the file (the
historical orders are on the website only). It is replaced after every run; the line at the top says when
the data is from.

**The web link: https://mitaeke.github.io/government-orders/**. It is live, it updates after every
run, and anyone with the link can open it. It needs the repository to be public, because GitHub serves
Pages free only for public repositories. To set it up again elsewhere:

1. Make the repository public: **Settings → General → Danger Zone → Change visibility → Public**.
   - Everything in it becomes visible: the code, the published orders and the run history.
   - Nothing secret is stored in it.
   - Public repositories also get unlimited free Actions minutes.
2. Switch Pages on: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. Run it once: **Actions → OrderWatch update → Run workflow**.

The page is at `https://<your-github-name>.github.io/<repository>/`.

If you would rather keep the repository private, the one file above is the way to share the
dashboard. Send the file itself to the people you want to share it with.

## Everyday use

- **Run it now:** Actions → OrderWatch update → Run workflow, and leave it on `poll`. It catches
  up on the days since the last run, then reads today's feeds.
- **See what a run did:** open the run in the Actions tab. Its summary lists what it fetched, how many
  orders the dashboard has, and how many are new.
- **What was published, and when:** the history of `dashboard/data/orders.json` (**History** button
  on that file).
- **Change the times:** edit the `cron` lines in `.github/workflows/orderwatch.yml`. They are in UTC;
  India is UTC+5:30.
- **Pause it:** Actions → OrderWatch update → **⋯** → Disable workflow. Enable it the same way. A
  pause of up to 30 days loses nothing: the next run catches up.

## When something goes wrong

GitHub emails the account that set up the schedule (here, `mitaeke`) when a run fails. To make sure
those emails reach you, check **GitHub → Settings → Notifications → System → Actions**: choose
**Only notify for failed workflows**, with email ticked.

**GitHub emails you that a run failed.** Open the run in the Actions tab. The summary says which
part failed. Usually BSE or NSE did not answer for a while. The next run retries by itself, and the
page shows a red note until a run succeeds.

**The page says "Not updated for … hours".** The schedule stopped. Check the Actions tab:

- If the workflow shows as disabled, click **Enable workflow**. GitHub pauses schedules in a public
  repository after 60 days without activity. The data commits count as activity, so this should not
  happen.
- If the free minutes ran out (private repository), the runs resume at the start of the next month.
  The catch-up then fills the gap, up to 30 days back.

**The state release was deleted or is damaged.** Nothing to do. The next run starts a new database
from the published orders:

- It fetches again the days after the last complete day the page has, up to 30 days.
- The orders before that stay as they were published.
- The history walk starts again from the beginning: historical orders live in the database, not in the
  repository (BSE's archive can give them again), so the Historical orders tab fills up again over the next 8–10 daily runs.

**The update was off for more than 30 days.** The page lists the days it could not fetch. Someone
with the full app can fill them with `govorders backfill` (README).

## What the GitHub version leaves out

- **Review decisions.** The Review queue shows what is held back and why, and **Status → All** in the
  filters shows held orders too, but nobody can accept or fix them on GitHub. That takes the full app
  on a machine of your own (docs/DEPLOY.md), with the admin token set.
- **Held orders.** An order whose value or buyer the rules could not confirm from the filing is held
  back. Typically more than half are held. Most give no value, or name no buyer the rules can
  confirm, or state them only in the letter's text rather than in the disclosure table.
- **Minutes.** On a private repository, each run is a few minutes of GitHub's free 2,000 a month.
  Running much more often would use them up; on a public repository there is no limit.

## For developers

| Part | File |
|---|---|
| Workflow | `.github/workflows/orderwatch.yml` |
| Saving and restoring the state | `.github/scripts/state.sh` |
| Committing the data and uploading the page | `.github/scripts/publish.sh` |
| One run: the job, then the published files | `backend/govorders/cloud.py`, command `govorders cloud-run` |
| The app's data: the store (committed in `dashboard/data/app/`) and the page's bundle | `backend/govorders/export/appdata.py` |
| The app in its static mode: the API answered in the browser | `frontend/src/static/` (`npm run build:static`) |
| The history walk (BSE's archive, newest first, time-boxed) | `backend/govorders/history.py`, command `govorders cloud-run --job history` |
| The page: a folder for hosting and one self-contained file | `backend/govorders/export/site.py`, command `govorders site-build` |
| Do the full app and the published copy agree? | `backend/govorders/export/parity.py`, command `govorders static-parity` |

The rules a run follows:

- A new database publishes from the day after the snapshot's last complete day (`complete_through`
  in `dashboard/data/status.json`).
- It starts 8 days earlier, so the late copies of an order (BSE and NSE copies come within three
  days, XBRL copies within a week) find the order instead of becoming new ones.
- Orders before that day stay as published.
- The state keeps the database and the documents of the last 48 hours. A filing whose document was
  dropped keeps what it was read as until the history job reads it again with new rules (above).
- A poll reaches each exchange on its own: one exchange failing does not stop the other.
- A document whose download keeps breaking off (BSE's servers drop a long download now and then) is tried
  three times, then counted as one failed download; the run carries on with the others. Until 18 Dec 2026
  such a broken transfer stopped the whole history run.
- The app's store keeps every order event as a full record, with the same rule: events before
  `live_from` from the previous store, later ones from this database, and published orders this
  database never read (NSE documents of past days) carried over. A published order without a record
  is counted in `status.json` (`app.missing_records`) rather than dropped silently.
- The history walk's orders (the days from the walk's `from` to its `to`, before the published archive)
  come from the database each run and are added to the page's data; they are not committed. Its progress
  is in `status.json` (`history`: the days read, the floor, and the orders verified, read from text and held).
- The saved state drops raw day files (BSE listings, NSE bundles) of days older than 90 days, so the history
  walk's files do not travel from run to run; the documents of old filings are dropped as before.

To try a run on your own machine, set `GOVORDERS_VAR_DIR` and `GOVORDERS_CORPUS_DIR` to an empty
folder and run:

```bash
cd backend
uv run govorders cloud-run --job poll --data ../dashboard/data
```

Then build the app once and the page:

```bash
cd ../frontend && npm ci && npm run build:static && cd ../backend
```

```bash
uv run govorders site-build --bundle ../dashboard/data/app/bundle.json --out ../build
```

To check that the published copy answers exactly as the full app on your own database:

```bash
uv run govorders static-parity
```
