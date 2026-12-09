"""Command-line interface: ``govorders <command>``."""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta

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


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
