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
    for noisy in ("urllib3", "httpx", "pdfminer", "pdfplumber"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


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


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
