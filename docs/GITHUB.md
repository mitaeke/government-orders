# OrderWatch on GitHub: runs by itself, free, no computer needed

GitHub runs the update on its own servers several times a day. Nothing runs on your laptop, it does
not need Claude, and it costs nothing. Every run fetches the new filings from BSE and NSE, reads them,
merges the copies of each order, and publishes the dashboard.

GitHub's servers can reach both exchanges. This was tested on 14 Dec 2026, when BSE refused a home
laptop: [.github/actions-check/doctor.txt](../.github/actions-check/doctor.txt).

## How it works

Each basic need has a free home on GitHub:

| What it needs | Where it lives | Cost |
|---|---|---|
| A computer that runs on a schedule | GitHub Actions: the **Actions** tab, workflow **OrderWatch update** | Free. A private repository gets 2,000 minutes a month; this uses roughly 600 to 900 |
| Memory between runs (database and recent documents) | The release **Pipeline state** | Free, not counted against any quota |
| The published orders | `dashboard/data/` in this repository. Each change is a commit, so the history of what was published is kept | Free |
| The dashboard page | The release **Dashboard (latest)** as one file, and a web link if GitHub Pages is switched on | Free |
| Knowing when something breaks | GitHub emails you when a run fails, and the page shows when it was last updated and any failure | Free |

The workflow is [.github/workflows/orderwatch.yml](../.github/workflows/orderwatch.yml). Its steps
are:

1. Bring back the previous run's state.
2. Poll both exchanges, or run the nightly catch-up.
3. Publish.
4. Save the state for the next run.

A run that fails still publishes what it has, marks the page with the failure, and shows as failed in
the Actions tab.

## When it runs (India time)

| When | What |
|---|---|
| 09:50, 12:50, 15:50, 18:50 and 21:50, Monday to Friday | **Poll**: today's BSE filings and NSE's live feed, downloads, reading, merging |
| 23:40 every day | **Last poll** of the day (NSE's live feed holds only the current day) |
| 02:10 every day | **Nightly catch-up**: yesterday's BSE filings in full, NSE's history file, prices and market values |

- GitHub may start a scheduled run a few minutes late. At busy times it can skip one; the next run
  catches up.
- A poll takes about 2 to 4 minutes on GitHub, setup included, and a nightly catch-up about 5 to 10. A
  run that brings back the saved state reads only what is new.
- The first run fetched 11 days (3 to 13 Dec 2026) at one request a second. It took 34 minutes on
  14 Dec 2026: 1,031 documents, none failed.

## See the dashboard

**One file, works now.** On the repository's main page, click **Releases** and then **Dashboard
(latest)**, and download `orderwatch-dashboard.html`. It opens in any browser on a phone or
computer, without internet, because the orders are inside the file. It is replaced after every run;
the date at the top says when the data is from.

**A web link to share** needs GitHub Pages. GitHub serves Pages free only for public
repositories. If you are happy for the repository to be public:

1. Make the repository public: **Settings → General → Danger Zone → Change visibility → Public**.
   - Everything in it becomes visible: the code, the published orders and the run history.
   - Nothing secret is stored in it.
   - Public repositories also get unlimited free Actions minutes.
2. Switch Pages on: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. Run it once: **Actions → OrderWatch update → Run workflow**.

The page will be at `https://<your-github-name>.github.io/government-orders/`. That is
https://mitaeke.github.io/government-orders/ for this repository. It updates after every run.

If you would rather keep the repository private, the one file above is the way to share the
dashboard. Send the file itself to the people you want to share it with.

## Everyday use

- **Run it now:** Actions → OrderWatch update → Run workflow. Choose `poll` (the usual run) or
  `nightly` (the catch-up).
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

**The update was off for more than 30 days.** The page lists the days it could not fetch. Someone
with the full app can fill them with `govorders backfill` (README).

## What the GitHub version leaves out

- **The review queue, company and buyer pages, and exports** are part of the full app (docs/DEPLOY.md
  or the README's quick start). The GitHub version publishes only the orders the rules accept.
- **Held orders.** An order whose value or buyer the rules could not confirm from the filing is held
  back. Held orders are counted on the page but not shown, and on GitHub nobody reviews them.
  Typically more than half are held. Most give no value, or name no buyer the rules can confirm, or
  state them only in the letter's text rather than in the disclosure table. The full app's review
  queue is where a person confirms them.
- **Minutes.** On a private repository, each run is a few minutes of GitHub's free 2,000 a month.
  Running much more often would use them up; on a public repository there is no limit.

## For developers

| Part | File |
|---|---|
| Workflow | `.github/workflows/orderwatch.yml` |
| Saving and restoring the state | `.github/scripts/state.sh` |
| Committing the data and uploading the page | `.github/scripts/publish.sh` |
| One run: the job, then the published files | `backend/govorders/cloud.py`, command `govorders cloud-run` |
| The page | `dashboard/site/` (plain HTML and JavaScript, no build tools), built by `govorders site-build` |

The rules a run follows:

- A new database publishes from the day after the snapshot's last complete day (`complete_through`
  in `dashboard/data/status.json`).
- It starts 8 days earlier, so the late copies of an order (BSE and NSE copies come within three
  days, XBRL copies within a week) find the order instead of becoming new ones.
- Orders before that day stay as published.
- The state keeps the database and the documents of the last 48 hours. A filing whose document was
  dropped keeps what it was read as and is not read again.
- A poll reaches each exchange on its own: one exchange failing does not stop the other.

To try a run on your own machine, set `GOVORDERS_VAR_DIR` and `GOVORDERS_CORPUS_DIR` to an empty
folder and run:

```bash
cd backend
uv run govorders cloud-run --job poll --data ../dashboard/data
```

Then build the page:

```bash
uv run govorders site-build --data ../dashboard/data --out ../build
```
