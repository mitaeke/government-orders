# Running OrderWatch India on your own machine

> **No computer to keep on?** GitHub can run the update for free on its own servers, and that also
> works when BSE refuses your home network. See [GITHUB.md](GITHUB.md). This guide is for the full
> app, with the review queue, on a machine of your own.

This sets up the full app (dashboard, database and the worker that keeps it current) on a computer
or server that stays on. Once it runs:

- the dashboard is at **http://localhost:8000** on that machine, and at `http://<its address>:8000`
  from other devices on the same network;
- the worker checks BSE and NSE every 5 minutes from 07:00 to midnight IST (every 15 minutes at
  night), reads new filings, and adds new orders within minutes;
- every night it completes the previous day. If the machine was off or asleep, it catches up when it
  is back, so nothing is lost.

## What you need

- **A machine that stays on**, at least during market hours: a desktop PC, a Mac, or a Linux server.
- **Docker**: Docker Desktop on Windows 10/11 or macOS, or Docker Engine on Linux.
- **2 CPU cores, 4 GB of free memory.**
- **Disk:** about 3 GB a month of filings with the default settings, so about 40 GB a year.
  With `GOVORDERS_WORKER_TIERS=order,hint` (see [Settings](#settings)) it is about 0.4 GB a month,
  but a few misfiled orders are missed.
- **A network that BSE and NSE serve.** A home or office broadband connection in India is best. The
  exchanges' websites block many cloud data centres. NSE's main site is often blocked even where BSE
  works, which is why the app reads NSE's live feed and archive site instead.

## Install

### Windows 10 or 11

1. Install **Docker Desktop** from https://www.docker.com/products/docker-desktop/ . Keep "Use WSL 2"
   ticked, and restart the PC if asked.
2. Open Docker Desktop and wait until it says Docker is running. In **Settings → General**, tick
   **Start Docker Desktop when you sign in**, so the app comes back after a restart.
3. Install **Git** from https://git-scm.com/download/win (the defaults are fine).
4. Open **PowerShell** and run these three commands, one at a time. The first asks you to sign in to
   GitHub, because the repository is private.

```powershell
git clone -b claude/festive-brahmagupta-b8neiv https://github.com/mitaeke/government-orders.git
```

```powershell
cd government-orders
```

```powershell
docker compose up -d
```

5. Open **http://localhost:8000** in your browser.

To keep it tracking during market hours, stop the PC from sleeping while it is plugged in:
**Settings → System → Power → Screen and sleep → "When plugged in, put my device to sleep after":
Never**. If it does sleep, the worker catches up when it wakes.

### macOS

1. Install **Docker Desktop** for Mac (Apple chip or Intel) from https://www.docker.com/products/docker-desktop/ .
2. Open it, and in **Settings → General** tick **Start Docker Desktop when you sign in**.
3. In **Terminal**, run the same three commands as for Windows: `git clone …`, `cd government-orders`,
   `docker compose up -d`. If `git` is missing, macOS offers to install it.
4. Open **http://localhost:8000**.

### Linux server (Ubuntu or Debian)

Install Docker Engine with the Compose plugin (https://docs.docker.com/engine/install/), then:

```bash
git clone -b claude/festive-brahmagupta-b8neiv https://github.com/mitaeke/government-orders.git
```

```bash
cd government-orders && docker compose up -d
```

Docker starts on boot and brings the app back by itself.

### The first start

- **Building the app** takes 5–10 minutes the first time.
- **Filling the history** comes next. The worker fetches the company lists and the last 30 days of
  filings, and reads them. This takes one to three hours, depending on the connection. The dashboard
  works from the start, and fills as it goes.
- The **Data health** page shows how far it has got ("History captured") and when each job last ran.

To check that everything is up:

```bash
docker compose ps
```

`api` should say `healthy`, and `db`, `api` and `worker` should say `running` (`migrate` runs once and exits).

## Using it from other devices

- **Same Wi-Fi or office network:** open `http://<machine's IP address>:8000`. On Windows,
  `ipconfig` shows the address (IPv4 Address). If Windows asks whether to allow Docker through the
  firewall, allow it on **private** networks.
- **From anywhere:** do not open port 8000 on your router. Use a private network such as Tailscale
  (https://tailscale.com), installed on the machine and on your phone or laptop. Then open
  `http://<machine name>:8000`.

## Turning on the review queue

Orders whose value or buyer could not be confirmed wait in the **Review queue**. To accept or fix them
from the dashboard, give the app an admin token:

1. Copy `.env.example` to `.env`, in the `government-orders` folder.
2. Set `GOVORDERS_ADMIN_TOKEN=` to a long random string, and keep it private.
3. Apply it:

```bash
docker compose up -d
```

4. On the **Review queue** page, unlock review with the token and your name (kept in the audit log).
   The token stays in that browser tab only.

Without a token set on the server, the queue is read-only.

## Day to day

| To | Run (in the `government-orders` folder) |
|---|---|
| See if it is running | `docker compose ps` |
| Watch the worker | `docker compose logs -f worker` |
| Stop it | `docker compose stop` |
| Start it again | `docker compose up -d` |

The **Data health** page shows the last poll and the last catch-up, with any failures.

## Updating to a new version

```bash
git pull
```

```bash
docker compose up -d --build
```

Database changes are applied automatically when it starts.

## Backups

The database holds everything you can't download again: the orders, and your review decisions. Save
it with:

```bash
docker compose exec -T db pg_dump -U govorders govorders > orderwatch-backup.sql
```

To restore it into a fresh install, start only the database, load the file, then start the rest:

```bash
docker compose up -d db
```

```bash
docker compose exec -T db psql -U govorders govorders < orderwatch-backup.sql
```

```bash
docker compose up -d
```

The downloaded filings are in the `corpus` volume. They can be fetched again, so backing them up is
optional.

## Settings

Put any of these in a `.env` file next to `docker-compose.yml` (copy `.env.example`), then run
`docker compose up -d` again.

| Setting | Default | What it does |
|---|---|---|
| `GOVORDERS_ADMIN_TOKEN` | empty | Turns on the review queue's buttons. |
| `GOVORDERS_HISTORY_DAYS` | `30` | Days of filings fetched on the very first start. Each day adds about 3 minutes. For older history, see "The historical backfill" in the README. |
| `GOVORDERS_WORKER_TIERS` | `order,hint,generic` | Which filings are read. `generic` covers filings under vague subjects, where some orders are misfiled; it takes about 90% of the disk. |
| `GOVORDERS_GOVT_THRESHOLD_PCT` | `24` | Government holding, in %, from which a company counts as government. |
| `POSTGRES_PASSWORD` | `orderwatch-local` | The database password. Only the app's own containers can reach the database; change it on a shared machine. |
| `API_PORT` | `8000` | The dashboard's port on this machine. |

## Troubleshooting

- **The dashboard doesn't open.** Run `docker compose ps`. If `api` isn't `healthy`, run
  `docker compose logs api` and look at the last lines.
- **Data health shows BSE or NSE failures, or the dashboard stays empty.** Run the built-in check,
  which tests every source the worker reads from this machine and says what is blocked:

  ```bash
  docker compose exec worker govorders doctor
  ```

  A `403` from BSE's data API means BSE's bot protection refuses this network or machine (its website
  may still open in a browser). The worker retries on its next run. To keep going on NSE alone
  meanwhile (its live feed carries the filings' documents), put `GOVORDERS_ENABLE_BSE=false` in `.env`
  and run `docker compose up -d` again. Another network (an office line, a phone hotspot) may be
  served; run the check there.
- **The disk is filling up.** Set `GOVORDERS_WORKER_TIERS=order,hint`. Filings already downloaded stay
  in the `corpus` volume.
- **"failed to extract layer … input/output error" during the build.** Update to the current version
  (`git pull`) and run `docker compose up -d --build` again. If it persists, check that the drive
  holding Docker's data has free space (Docker Desktop → Settings → Resources → Advanced shows where it
  is), then restart Docker Desktop.
- **Port 8000 is taken.** Set `API_PORT=8080` (or any free port) and open `http://localhost:8080`.
- **Starting over.** `docker compose down -v` deletes the database and the downloaded filings. Back up
  first if you have review decisions to keep.

## What was tested

On 11 Dec 2026 this exact setup ran end to end with Docker Compose, on a clean database:

- **First start.** The worker fetched the company masters (6,404 BSE and 3,234 NSE listings) and two days
  of history (`GOVORDERS_HISTORY_DAYS=2` for the test): 3,361 new filings, 260 documents, 0 failures.
  It read 498 of them, and the dashboard served the orders.
- **A scheduled poll** at 15:15 IST read NSE's live feed (897 filings) and BSE's listing for the day
  (261 filings), downloaded 93 documents, and added 28 order items within two minutes.
- **A restart** did not repeat the catch-up, because the last one had just succeeded. Catching up after
  a night with the machine off is covered by the test suite.
- **A plain `docker compose up -d` with no image yet** (13 Dec) built the image once and started
  everything. Before that fix, each of the three app services built the same image at once, and
  Docker Desktop on Windows failed while unpacking it ("input/output error").
- **BSE from inside Docker.** The image is based on Debian 13 because BSE's API refused Debian 12's
  older TLS library with a 403. The same request from a Debian 13 container was served.

One step could not run in the test environment: installing Tesseract (OCR) from Debian's package
mirror, which that network blocks. The image was built there with `WITH_OCR=false`. On a normal network
the default build installs it with `apt-get`. If that step ever fails, build with
`docker compose build --build-arg WITH_OCR=false`; scanned filings then wait in the review queue.
