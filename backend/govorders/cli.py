"""Command-line interface: ``govorders <command>``."""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import typer

from govorders.config import get_settings

app = typer.Typer(no_args_is_help=True, add_completion=False, help="OrderWatch India command line.")
capture_app = typer.Typer(no_args_is_help=True, help="Capture raw filings into the local corpus.")
app.add_typer(capture_app, name="capture")


def _setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("urllib3", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    for noisy in ("pdfminer", "pdfplumber"):  # font-descriptor chatter on many real filings
        logging.getLogger(noisy).setLevel(logging.ERROR)


def _parse_day(value: str | None, default: date) -> date:
    return date.fromisoformat(value) if value else default


def _capturer():
    from govorders.capture.corpus import Corpus
    from govorders.capture.runner import Capturer
    from govorders.sources.bse import BseSource
    from govorders.sources.http import PoliteClient
    from govorders.sources.nse import NseSource

    s = get_settings()
    client = PoliteClient(s)
    bse = BseSource(client) if s.enable_bse else None
    nse = NseSource(client, enable_api=s.enable_nse_api) if s.enable_nse else None
    return Capturer(Corpus(s.corpus_dir), bse, nse, progress=typer.echo)


@capture_app.command("bse")
def capture_bse(
    start: str = typer.Option(None, help="First IST day (YYYY-MM-DD); default today."),
    end: str = typer.Option(None, help="Last IST day (YYYY-MM-DD); default today."),
    download: bool = typer.Option(True, help="Download attachments of order-relevant announcements."),
    verbose: bool = False,
) -> None:
    """BSE broad sweep (all categories) for a day range."""
    _setup_logging(verbose)
    from govorders.capture.runner import today_ist

    t = today_ist()
    st = _capturer().capture_bse(_parse_day(start, t), _parse_day(end, t), download=download)
    typer.echo(f"BSE done: {st.summary()}")


@capture_app.command("nse-rss")
def capture_nse_rss(
    download: bool = True,
    from_file: list[str] = typer.Option(None, help="Process saved RSS snapshot(s) instead of fetching."),
    verbose: bool = False,
) -> None:
    """Snapshot NSE's live announcements RSS and download order-relevant PDFs/XBRL."""
    _setup_logging(verbose)
    cap = _capturer()
    if from_file:
        from pathlib import Path

        for f in from_file:
            cap.capture_nse_rss(download=download, raw=Path(f).read_bytes())
    else:
        cap.capture_nse_rss(download=download)


@capture_app.command("nse-pr")
def capture_nse_pr(
    start: str = typer.Option(None, help="First day (YYYY-MM-DD); default 30 days ago."),
    end: str = typer.Option(None, help="Last day (YYYY-MM-DD); default today."),
    verbose: bool = False,
) -> None:
    """Download NSE daily PR bundles (announcement list + market cap file)."""
    _setup_logging(verbose)
    from govorders.capture.runner import today_ist

    t = today_ist()
    _capturer().capture_nse_pr(_parse_day(start, t - timedelta(days=30)), _parse_day(end, t))


@capture_app.command("all")
def capture_all(days: int = 30, download: bool = True, verbose: bool = False) -> None:
    """NSE RSS snapshot, NSE PR bundles and BSE broad sweep for the last ``days`` days."""
    _setup_logging(verbose)
    from govorders.capture.runner import today_ist

    cap = _capturer()
    t = today_ist()
    if cap.nse:
        cap.capture_nse_rss(download=download)
        cap.capture_nse_pr(t - timedelta(days=days), t)
    if cap.bse:
        # newest first, so the most recent (and RSS-overlapping) days land first
        for i in range(days + 1):
            d = t - timedelta(days=i)
            st = cap.capture_bse(d, d, download=download)
            typer.echo(f"BSE {d}: {st.summary()}")


@capture_app.command("watch")
def capture_watch(
    interval: int = typer.Option(300, help="Seconds between polls."),
    hours: float = typer.Option(12.0, help="Stop after this many hours."),
    verbose: bool = False,
) -> None:
    """Poll NSE RSS and today's BSE announcements repeatedly (builds the NSE PDF/XBRL corpus)."""
    _setup_logging(verbose)
    from govorders.capture.runner import today_ist

    cap = _capturer()
    stop_at = time.monotonic() + hours * 3600
    while time.monotonic() < stop_at:
        started = datetime.now()
        try:
            if cap.nse:
                cap.capture_nse_rss()
            if cap.bse:
                t = today_ist()
                st = cap.capture_bse(t, t)
                typer.echo(f"BSE {t}: {st.summary()}")
        except Exception as exc:  # keep watching through transient failures
            typer.echo(f"poll failed: {exc!r}")
        elapsed = (datetime.now() - started).total_seconds()
        time.sleep(max(5.0, interval - elapsed))


# ---------------------------------------------------------------------------------------------
# Database, masters and ingestion
# ---------------------------------------------------------------------------------------------
db_app = typer.Typer(no_args_is_help=True, help="Database management.")
app.add_typer(db_app, name="db")
masters_app = typer.Typer(no_args_is_help=True, help="Company scrip masters (BSE + NSE).")
app.add_typer(masters_app, name="masters")


@db_app.command("init")
def db_init() -> None:
    """Create missing tables (SQLite/dev); use Alembic for upgrades in production."""
    from govorders.db.base import get_engine, init_db

    init_db()
    typer.echo(f"database ready: {get_engine().url.render_as_string(hide_password=True)}")


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Bring the configured database to the current schema (Alembic ``upgrade head``)."""
    from govorders.db.base import get_engine
    from govorders.db.copy import migrate_to_head

    url = get_settings().database_url
    migrate_to_head(url)
    typer.echo(f"schema at head: {get_engine().url.render_as_string(hide_password=True)}")


@db_app.command("copy")
def db_copy(
    to: str = typer.Option(..., "--to", help="Target SQLAlchemy URL (empty database), e.g. "
                           "postgresql+psycopg://user:pass@host/govorders"),
    source: str = typer.Option("", "--from", help="Source URL (default: the configured database)."),
) -> None:
    """Copy every table into an empty database (e.g. development SQLite into Postgres)."""
    from govorders.db.copy import copy_database

    counts = copy_database(source or get_settings().database_url, to, progress=typer.echo)
    typer.echo(f"copied {sum(counts.values())} rows in {len(counts)} tables")


@masters_app.command("fetch")
def masters_fetch(load: bool = True, verbose: bool = False) -> None:
    """Download BSE and NSE scrip masters into the corpus, then load them."""
    _setup_logging(verbose)
    from govorders.ingest.companies import fetch_masters

    cap = _capturer()
    typer.echo(f"fetched: {fetch_masters(cap.corpus, cap.bse, cap.nse)}")
    if load:
        masters_load()


@masters_app.command("load")
def masters_load() -> None:
    """Load the scrip masters saved in the corpus into ``companies``."""
    from govorders.capture.corpus import Corpus
    from govorders.db.base import init_db, session_scope
    from govorders.ingest.companies import load_masters

    init_db()
    with session_scope() as s:
        typer.echo(f"companies: {load_masters(s, Corpus(get_settings().corpus_dir))}")


@app.command("ingest")
def ingest(
    bse: bool = True, nse_rss: bool = True, nse_pr: bool = True, verbose: bool = False,
) -> None:
    """Load captured announcements from the corpus into the database (idempotent)."""
    _setup_logging(verbose)
    from govorders.capture.corpus import Corpus
    from govorders.db.base import init_db, session_scope
    from govorders.ingest import announcements as ia
    from govorders.ingest.companies import CompanyResolver

    init_db()
    corpus = Corpus(get_settings().corpus_dir)
    with session_scope() as s:
        companies = CompanyResolver(s)
        if bse:
            typer.echo(f"BSE: {ia.ingest_bse_corpus(s, corpus, companies=companies)}")
        if nse_rss:  # RSS before PR: PR rows already seen in the RSS are not added again
            typer.echo(f"NSE RSS: {ia.ingest_nse_rss_corpus(s, corpus, companies=companies)}")
        if nse_pr:
            typer.echo(f"NSE PR: {ia.ingest_nse_pr_corpus(s, corpus, companies=companies)}")


@app.command("extract")
def extract(
    tiers: str = typer.Option("order,hint,generic", help="Triage tiers to process."),
    reprocess: bool = typer.Option(False, help="Re-run filings already processed by this pipeline version."),
    limit: int = typer.Option(0, help="Process at most this many announcements (0 = all)."),
    ids: str = typer.Option("", help="Comma-separated announcement ids."),
    ocr: bool = typer.Option(True, help="OCR pages without a text layer (order/hint tiers)."),
    verbose: bool = False,
) -> None:
    """Read documents, classify filings and extract order items."""
    _setup_logging(verbose)
    from govorders.db.base import init_db, session_scope
    from govorders.enrich.fx import FxConverter
    from govorders.pipeline.runner import ExtractStage
    from govorders.sources.http import PoliteClient

    s = get_settings()
    init_db()
    with session_scope() as session:
        stage = ExtractStage(session, s.corpus_dir, fx=FxConverter(session, PoliteClient(s)),
                             ocr=ocr and s.enable_ocr, tesseract_cmd=s.tesseract_cmd)
        st = stage.run(tiers=tuple(t for t in tiers.split(",") if t), reprocess=reprocess, limit=limit or None,
                       ids=[int(x) for x in ids.split(",") if x] or None)
        typer.echo(f"extract: {st}")


@app.command("backfill")
def backfill(
    start: str = typer.Option(..., "--from", help="First IST day (YYYY-MM-DD), e.g. 2024-01-01."),
    end: str = typer.Option("", "--to", help="Last IST day (default: yesterday)."),
    chunk_days: int = typer.Option(7, help="Days per chunk; progress is saved after each chunk."),
    tiers: str = typer.Option("order,hint,generic", help="Triage tiers whose attachments are downloaded and read. "
                              "'generic' (misfiled categories) is about 90% of the disk but finds real orders."),
    max_gb: float = typer.Option(0.0, help="Stop when the corpus reaches this many GB (0 = no limit)."),
    min_free_gb: float = typer.Option(2.0, help="Stop when the corpus volume has less free space than this."),
    bse: bool = typer.Option(True, help="BSE announcements and attachments."),
    nse: bool = typer.Option(True, help="NSE announcement history (daily PR bundles)."),
    market: bool = typer.Option(True, help="Prices, index levels and market caps for the range."),
    extract: bool = typer.Option(True, help="Read the new filings after each chunk."),
    finish: bool = typer.Option(True, help="Resolve awarders and deduplicate when the walk ends."),
    redo: bool = typer.Option(False, help="Ignore the saved progress and walk the whole range again."),
    verbose: bool = False,
) -> None:
    """Capture, ingest and extract a past date range, resumably (oldest first, chunk by chunk)."""
    _setup_logging(verbose)
    from govorders.backfill import GB, Backfill, BackfillOptions, parse_tiers
    from govorders.capture.runner import today_ist
    from govorders.db.base import init_db, session_scope
    from govorders.sources.http import PoliteClient

    s = get_settings()
    d0 = date.fromisoformat(start)
    d1 = _parse_day(end, today_ist() - timedelta(days=1))
    if d1 >= today_ist():
        raise typer.BadParameter("--to must be before today (today's filings are still arriving)")
    if d0 > d1:
        raise typer.BadParameter("--from is after --to")
    try:
        tier_list = parse_tiers(tiers)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    opts = BackfillOptions(start=d0, end=d1, chunk_days=chunk_days, tiers=tier_list, max_bytes=int(max_gb * GB),
                           min_free_bytes=int(min_free_gb * GB), bse=bse, nse=nse, market=market,
                           extract=extract, finish=finish, redo=redo)
    init_db()
    with session_scope() as session:
        job = Backfill(session, s.corpus_dir, capturer=_capturer(), client=PoliteClient(s), ocr=s.enable_ocr,
                       tesseract_cmd=s.tesseract_cmd, threshold=s.govt_threshold_pct, progress=typer.echo)
        rep = job.run(opts)
    typer.echo(f"backfill: {rep.summary()}")
    for k, v in rep.finish.items():
        typer.echo(f"  {k}: {v}")
    if rep.stopped:
        raise typer.Exit(3)


@app.command("history")
def history(
    to: str = typer.Option("", "--to", help="Newest day of the walk (default: the day before this database's first "
                           "BSE day). Fixed by the first run; later runs continue where the walk stopped."),
    floor: str = typer.Option("2015-04-01", help="Oldest day the walk goes back to."),
    minutes: float = typer.Option(240, help="Stop starting new chunks after this long; run again to continue."),
    chunk_days: int = typer.Option(7, help="Days per chunk; progress is saved after each."),
    market: bool = typer.Option(True, help="NSE's daily files around each chunk, for materiality and reaction."),
    verbose: bool = False,
) -> None:
    """Historical orders: read BSE's archive back to --floor, newest days first (the Historical orders tab)."""
    _setup_logging(verbose)
    from sqlalchemy import func, select

    from govorders.db.base import init_db, session_scope
    from govorders.db.models import Announcement
    from govorders.history import HistoryOptions, HistoryWalk
    from govorders.sources.http import PoliteClient

    s = get_settings()
    init_db()
    with session_scope() as session:
        if to:
            newest = date.fromisoformat(to)
        else:
            first = session.scalar(select(func.min(Announcement.ist_date)).where(Announcement.exchange == "BSE"))
            newest = (first or date.today()) - timedelta(days=1)
        opts = HistoryOptions(to=newest, floor=date.fromisoformat(floor), chunk_days=chunk_days,
                              budget_s=minutes * 60, market=market)
        walk = HistoryWalk(session, s.corpus_dir, capturer=_capturer(), client=PoliteClient(s), ocr=s.enable_ocr,
                           tesseract_cmd=s.tesseract_cmd, threshold=s.govt_threshold_pct, progress=typer.echo)
        rep = walk.run(opts)
    typer.echo(rep.summary())
    if rep.stopped and not rep.chunks:
        raise typer.Exit(3)


@app.command("worker")
def worker(
    poll_minutes: int = typer.Option(5, help="Minutes between polls from 07:00 to midnight IST (15 overnight)."),
    once: str = typer.Option("", help="Run one job now and exit: 'poll' or 'nightly' (for cron-style hosting)."),
    max_catchup_days: int = typer.Option(14, help="Days the nightly job catches up after downtime."),
    history_days: int = typer.Option(0, help="Days of history on the first start (default: GOVORDERS_HISTORY_DAYS)."),
    verbose: bool = False,
) -> None:
    """Keep the database current: poll both exchanges, extract, resolve, deduplicate; nightly catch-up.

    On start it first catches up if the last catch-up is more than a day old (or never ran: then it
    fetches the company masters and the history), so a machine that was off loses nothing."""
    _setup_logging(verbose)
    from govorders.db.base import init_db
    from govorders.worker import Worker, WorkerConfig, single_instance

    s = get_settings()
    init_db()
    tiers = tuple(t.strip() for t in s.worker_tiers.split(",") if t.strip()) or ("order", "hint", "generic")
    w = Worker(WorkerConfig(poll_minutes=poll_minutes, max_catchup_days=max_catchup_days,
                            history_days=history_days or s.history_days, tiers=tiers), settings=s)
    if once:
        if once not in ("poll", "nightly"):
            raise typer.BadParameter("--once takes 'poll' or 'nightly'")
        raise typer.Exit(0 if w.run_job(once) else 1)
    try:
        with single_instance(s.var_dir / "worker.lock"):
            sched = w.scheduler()
            for job in sched.get_jobs():
                typer.echo(f"scheduled: {job.name} ({job.trigger})")
            why = w.catchup_due()
            if why:
                typer.echo(f"catching up before the schedule starts: {why}")
                w.run_job("nightly")
            sched.start()
    except RuntimeError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    except (KeyboardInterrupt, SystemExit):
        typer.echo("worker stopped")


@app.command("dashboard-export")
def dashboard_export(
    out: Path = typer.Option(..., help="Folder for orders.json and coverage.json."),
    eval_summary: str = typer.Option("", "--eval", help="The `govorders eval` summary line (hand-check numbers)."),
    previous: Path | None = typer.Option(None, help="Folder with the previous snapshot, to merge this window into."),
    since: str = typer.Option("", help="With --previous: first day this database covers (YYYY-MM-DD)."),
) -> None:
    """Write the shareable dashboard's data files from this database."""
    import json
    from datetime import date as _date

    from govorders.db.base import session_scope
    from govorders.export.dashboard import coverage_rows, merge_rows, order_rows, write_snapshot

    with session_scope() as s:
        rows = order_rows(s)
        coverage = coverage_rows(s, len(rows), eval_summary or None)
    if previous is not None:
        if not since:
            raise typer.BadParameter("--previous needs --since")
        prev = json.loads((previous / "orders.json").read_text())["rows"]
        rows = merge_rows(prev, rows, _date.fromisoformat(since))
        # this database holds only the window: keep the previous whole-corpus counts, update the page's total
        coverage = json.loads((previous / "coverage.json").read_text())["rows"]
        for c in coverage:
            if c["metric"] == "published_orders":
                c["value"] = len(rows)
    typer.echo(json.dumps(write_snapshot(out, rows, coverage)))


@app.command("cloud-run")
def cloud_run(
    job: str = typer.Option("poll", help="'poll' (the catch-up first when it is due), 'nightly', or 'history' "
                            "(the next stretch of BSE's archive, newest first, back to 1 April 2015)."),
    data: Path = typer.Option(..., help="The dashboard's data folder (dashboard/data): read, then rewritten."),
    summary: Path | None = typer.Option(None, help="Append a Markdown report of the run to this file."),
    margin_days: int = typer.Option(8, help="A new database starts this many days before what it publishes."),
    max_history_days: int = typer.Option(30, help="A new database fetches at most this many days."),
    history_minutes: float = typer.Option(240, help="'history': stop starting new chunks after this long."),
    verbose: bool = False,
) -> None:
    """One scheduled run on GitHub Actions: the job, then the dashboard's data files (see docs/GITHUB.md).
    Exits 1 when a job failed; the files are written either way, and say so."""
    _setup_logging(verbose)
    import json

    from govorders.cloud import CloudRun, summary_markdown
    from govorders.db.base import init_db

    init_db()
    status = CloudRun(data, margin_days=margin_days, max_history_days=max_history_days,
                      history_budget_s=history_minutes * 60).run(job)
    typer.echo(json.dumps({k: status[k] for k in ("ok", "orders", "new_orders", "complete_through", "live_from")}))
    if summary is not None:
        with summary.open("a", encoding="utf-8") as fh:
            fh.write(summary_markdown(status))
    raise typer.Exit(0 if status["ok"] else 1)


@app.command("cloud-prune")
def cloud_prune(keep_hours: float = typer.Option(48, help="Keep documents fetched in this many hours.")) -> None:
    """Drop the documents and day files the next runs do not need (before the state is saved)."""
    import json

    from govorders.cloud import prune_corpus

    typer.echo(json.dumps(prune_corpus(get_settings().corpus_dir, keep_hours=keep_hours)))


@app.command("nse-feed-save")
def nse_feed_save(out: Path = typer.Option(..., help="The folder to write the copy into.")) -> None:
    """Save a copy of NSE's live announcements feed, fetched whole (the nse-feed job, twice a day): NSE's feed
    holds only the current day, and the weekly run reads the copies (docs/GITHUB.md)."""
    import json

    from govorders.nsefeed import save_snapshot

    path, n = save_snapshot(_capturer(), out)
    typer.echo(json.dumps({"file": str(path), "filings": n}))


@app.command("site-build")
def site_build(
    bundle: Path = typer.Option(..., help="The app's data (dashboard/data/app/bundle.json, written by cloud-run)."),
    out: Path = typer.Option(..., help="Output folder: site/ for hosting, and the one-file page."),
) -> None:
    """Build the published copy of the dashboard app (frontend/dist-static with its data): a folder for hosting
    and one self-contained file."""
    import json

    from govorders.export.site import build_site

    typer.echo(json.dumps(build_site(bundle, out)))


@app.command("app-data")
def app_data(
    out: Path = typer.Option(..., help="Folder for the store (events, details, filings) and bundle.json."),
    bundle: bool = typer.Option(True, help="Also write bundle.json (the page's data) from this database."),
) -> None:
    """Export this whole database as the dashboard app's data (the store a published copy starts from)."""
    import json

    from govorders.db.base import session_scope
    from govorders.export.appdata import build_bundle, database_store, write_bundle, write_store

    with session_scope() as s:
        store = database_store(s)
        write_store(out, store)
        size = write_bundle(out / "bundle.json", build_bundle(s, store, remap=False)) if bundle else 0
    typer.echo(json.dumps({"events": len(store["events"]), "filings": len(store["filings"]), "bundle_bytes": size}))


@app.command("static-parity")
def static_parity(
    work: Path = typer.Option(Path("var/parity"), help="Folder for the export and the bundled in-browser API."),
    seed: int = typer.Option(7, help="Seed for the random filter combinations."),
) -> None:
    """Ask the API and the published copy's in-browser API the same ~600 questions over this database and
    report every difference (needs frontend/node_modules: npm ci in frontend/)."""
    from govorders.config import get_settings
    from govorders.export.parity import run_parity

    n, problems = run_parity(get_settings().database_url, work=work, seed=seed)
    for p in problems:
        typer.echo(p)
    typer.echo(f"{n} questions, {len(problems)} with differences")
    raise typer.Exit(1 if problems else 0)


@app.command()
def doctor() -> None:
    """Check, from this machine, every source the worker reads (a few polite requests, nothing saved)."""
    import platform
    import ssl
    from datetime import timedelta

    import requests

    from govorders.ingest.companies import BSE_SCRIPS_URL
    from govorders.sources.bse import ANN_PAGE, API_HEADERS, BseSource
    from govorders.sources.http import FetchError, PoliteClient
    from govorders.sources.nse import EQUITY_L_URL, NseSource
    from govorders.worker import today_ist

    st = get_settings()
    typer.echo(f"Python {platform.python_version()}, {ssl.OPENSSL_VERSION}, requests {requests.__version__}")
    day = today_ist() - timedelta(days=1)
    while day.weekday() >= 5:  # the last weekday before today
        day -= timedelta(days=1)
    results: dict[str, bool] = {}

    def check(name: str, fn) -> None:
        try:
            detail = fn()
            results[name] = True
            typer.echo(f"  OK      {name}: {detail}")
        except FetchError as exc:
            results[name] = False
            typer.echo(f"  FAILED  {name}: HTTP {exc.status or '-'} ({exc})"[:220])
        except Exception as exc:  # a report, not a pipeline step: show any failure
            results[name] = False
            typer.echo(f"  FAILED  {name}: {type(exc).__name__}: {exc}"[:220])

    bse = BseSource(PoliteClient(st))
    nse = NseSource(PoliteClient(st))
    typer.echo(f"Checking BSE and NSE as the worker does (filings of {day:%d %b %Y}):")
    check("BSE website", lambda: f"HTTP {bse.client.get(ANN_PAGE).status_code}")
    check("BSE announcements API", lambda: f"{bse.announcements_page(day, day).total} filings that day")
    scrips = {"Group": "", "Scripcode": "", "industry": "", "segment": "Equity", "status": "Active"}
    check("BSE company list API",
          lambda: f"{len(bse.client.get(BSE_SCRIPS_URL, headers=API_HEADERS, params=scrips).json())} companies")
    check("NSE live feed", lambda: f"{nse.rss().count(b'<item>')} filings in the feed now")
    check("NSE daily file", lambda: f"{len(nse.pr_bundle(day) or b'') // 1024} KB")
    check("NSE company list", lambda: f"{nse.client.get(EQUITY_L_URL).content.count(b'\n')} lines")

    if results.get("BSE website") and not results.get("BSE announcements API"):
        typer.echo("\nBSE's website answers this machine, but its data API refuses it (BSE's bot protection).\n"
                   "The worker cannot fetch BSE filings from this network. NSE is unaffected if it says OK above.\n"
                   "To run on NSE alone meanwhile, set GOVORDERS_ENABLE_BSE=false in .env and run\n"
                   "`docker compose up -d` again; try another network to bring BSE back.")
    elif all(results.values()):
        typer.echo("\nAll sources answer: the worker can run here.")
    else:
        typer.echo("\nSome sources failed: see the lines marked FAILED.")


# ---------------------------------------------------------------------------------------------
# Awarder registry and resolution
# ---------------------------------------------------------------------------------------------
registry_app = typer.Typer(no_args_is_help=True, help="Awarder registry (data/awarders/*.yaml).")
app.add_typer(registry_app, name="registry")


@registry_app.command("check")
def registry_check() -> None:
    """Validate the registry files and list aliases shared by unrelated entities."""
    from govorders.pipeline.resolve.matcher import Matcher
    from govorders.pipeline.resolve.registry import RegistryError, load_registry

    try:
        reg = load_registry()
    except RegistryError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    m = Matcher(reg)
    kinds: dict[str, int] = {}
    for e in reg.entries.values():
        kinds[e.kind] = kinds.get(e.kind, 0) + 1
    typer.echo(f"registry {reg.version}: {len(reg.entries)} entries, "
               f"{sum(len(e.holdings) for e in reg.entries.values())} holdings")
    typer.echo("  " + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items())))
    for form, keys in sorted(m.collisions.items()):
        typer.echo(f"  ambiguous alias {form!r}: {', '.join(keys)}")


@registry_app.command("load")
def registry_load() -> None:
    """Write the registry to the database (upsert by key; removed entries are deleted)."""
    from govorders.db.base import init_db, session_scope
    from govorders.pipeline.resolve.registry import sync_registry

    init_db()
    with session_scope() as session:
        typer.echo(str(sync_registry(session)))


@app.command("resolve")
def resolve(
    ids: str = typer.Option("", help="Comma-separated announcement ids (default: every order item)."),
    verbose: bool = False,
) -> None:
    """Match awarders to the registry and classify them (re-runnable without re-extracting)."""
    _setup_logging(verbose)
    from govorders.db.base import init_db, session_scope
    from govorders.pipeline.resolve.resolver import ResolveStage

    s = get_settings()
    init_db()
    with session_scope() as session:
        stage = ResolveStage(session, threshold=s.govt_threshold_pct)
        typer.echo(str(stage.run(ids=[int(x) for x in ids.split(",") if x] or None)))


@app.command("dedup")
def dedup(verbose: bool = False) -> None:
    """Cluster order items into order events (BSE/NSE twins, re-filings, revisions, XBRL copies)."""
    _setup_logging(verbose)
    import json

    from govorders.db.base import init_db, session_scope
    from govorders.pipeline.dedup.stage import DedupStage

    init_db()
    with session_scope() as session:
        stats = DedupStage(session).run()
        typer.echo(json.dumps(stats.as_dict(), indent=1))


# ---------------------------------------------------------------------------------------------
# Market data and enrichment
# ---------------------------------------------------------------------------------------------
market_app = typer.Typer(no_args_is_help=True, help="End-of-day prices, index levels and market caps.")
app.add_typer(market_app, name="market")


@market_app.command("fetch")
def market_fetch(
    start: str = typer.Option("", "--from", help="First day (YYYY-MM-DD; default: 60 days ago)."),
    end: str = typer.Option("", "--to", help="Last day (default: today)."),
    nse: bool = True, bse: bool = True, load: bool = True, verbose: bool = False,
) -> None:
    """Download the NSE PR bundles and BSE bhavcopies not cached yet, then load them."""
    _setup_logging(verbose)
    from govorders.db.base import init_db, session_scope
    from govorders.market.load import MarketData
    from govorders.sources.http import PoliteClient

    s = get_settings()
    t = date.today()
    d0, d1 = _parse_day(start, t - timedelta(days=60)), _parse_day(end, t)
    init_db()
    with session_scope() as session:
        md = MarketData(session, s.corpus_dir, client=PoliteClient(s), progress=typer.echo)
        md.fetch(d0, d1, nse=nse, bse=bse)
        if load:
            md.load(d0, d1)


@market_app.command("load")
def market_load(
    start: str = typer.Option("", "--from", help="First day (default: 60 days ago)."),
    end: str = typer.Option("", "--to", help="Last day (default: today)."),
) -> None:
    """Load cached market files into the database (replaces those days' rows)."""
    from govorders.db.base import init_db, session_scope
    from govorders.market.load import MarketData

    t = date.today()
    init_db()
    with session_scope() as session:
        MarketData(session, get_settings().corpus_dir, progress=typer.echo).load(
            _parse_day(start, t - timedelta(days=60)), _parse_day(end, t))


@app.command("enrich")
def enrich(verbose: bool = False) -> None:
    """Recompute sector/scheme tags, materiality and price reaction for every order event."""
    _setup_logging(verbose)
    import json

    from govorders.db.base import init_db, session_scope
    from govorders.enrich.stage import EnrichStage

    init_db()
    with session_scope() as session:
        typer.echo(json.dumps(EnrichStage(session).run().as_dict(), indent=1, default=str))


@app.command("financials")
def financials(minutes: float = typer.Option(20.0, help="time budget"), verbose: bool = False) -> None:
    """Read the companies' latest TTM and balance sheets from BSE and their results PDFs (newest orders' companies
    first), then measure the orders again."""
    _setup_logging(verbose)
    from govorders.db.base import init_db, session_scope
    from govorders.enrich.stage import EnrichStage
    from govorders.financials import Financials
    from govorders.sources.bse import BseSource
    from govorders.sources.http import PoliteClient

    init_db()
    with session_scope() as session:
        rep = Financials(session, BseSource(PoliteClient(get_settings()))).run(minutes * 60)
        typer.echo(rep.summary())
        if rep.companies:
            EnrichStage(session).run()


@app.command("eval")
def eval_labels(
    labels: list[str] = typer.Argument(None, help="Label files (default: eval/labels/*.yaml)."),
    show_held: bool = typer.Option(False, help="List the labelled orders the pipeline holds for review."),
) -> None:
    """Check the database against hand-audited labels; fails on any silent error or regression."""
    from pathlib import Path

    from govorders.db.base import init_db, session_scope
    from govorders.evaluate import evaluate

    paths = [Path(p) for p in labels] if labels else sorted(
        (Path(__file__).resolve().parents[1] / "eval" / "labels").glob("*.yaml"))
    if not paths:
        typer.echo("no label files found", err=True)
        raise typer.Exit(2)
    init_db()
    failed = False
    with session_scope() as session:
        for p in paths:
            rep = evaluate(session, p)
            if rep.absent:
                typer.echo(f"{p.name}: skipped, none of its {rep.labels} filings is in this database")
                continue
            typer.echo(f"{p.name}: {rep.summary()}")
            for key, diffs in rep.silent_errors:
                typer.echo(f"  SILENT ERROR {key}\n    " + "\n    ".join(diffs))
            for key, why in rep.regressions:
                typer.echo(f"  REGRESSION {key}: {why}")
            for key in rep.missing:
                typer.echo(f"  missing {key}")
            if show_held:
                for key, reasons in rep.held:
                    typer.echo(f"  held {key}: {', '.join(reasons)}")
            failed |= not rep.ok
    if failed:
        raise typer.Exit(1)


@app.command("serve")
def serve(host: str = "127.0.0.1", port: int = 8000, static: str = typer.Option(
        "", help="Directory of the built dashboard (default: ../frontend/dist when present)")) -> None:
    """Run the API (and the built dashboard, when present)."""
    from pathlib import Path

    import uvicorn

    from govorders.api.app import create_app

    static_dir = Path(static) if static else Path(__file__).resolve().parents[2] / "frontend" / "dist"
    uvicorn.run(create_app(static_dir=static_dir if static_dir.is_dir() else None), host=host, port=port)


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
