"""Scheduler worker (``govorders worker``): keeps the database current without a person.

Two jobs, on India time:

* **poll**: every ``poll_minutes`` from 07:00 to midnight, every 15 minutes overnight.  It snapshots
  the NSE live RSS and sweeps today's BSE announcements (downloading the attachments of order-relevant
  filings), ingests the new rows, extracts the filings of today and yesterday that this pipeline
  version has not read yet and, when that produced order items, resolves the new awarders and
  re-clusters the order events (with enrichment).
* **nightly** (02:10): the catch-up.  It refreshes the scrip masters (new listings); then a
  backfill from the day after the saved backfill cursor to yesterday completes the BSE listings
  the polls saw while they were still filling, adds the NSE history (PR bundles) and the day's
  market files, extracts what is new, and resolves and deduplicates everything once.
  Price-reaction windows (T+1 to T+5) fill in as the days pass, because every deduplication
  recomputes the enrichment.  A worker that was down for longer than ``max_catchup_days`` catches
  up only that far and says which ``govorders backfill`` closes the gap.

A machine that is off or asleep at 02:10 still gets its catch-up: the worker runs it when it starts
and every hour while the last successful one is more than a day old.  On the first start (no saved
cursor) the catch-up fetches ``history_days`` of history, and the company masters with it.

One job runs at a time (a single worker thread; missed runs are coalesced, so a slow job never builds
a queue).  Each run's outcome is kept in ``ingest_state['worker:<job>']`` for the Data health page.
A lock file in the var directory stops a second worker from starting.
"""

from __future__ import annotations

import contextlib
import logging
import time
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from govorders.db.models import IngestState

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
JOB_KEY = "worker:{}"


@dataclass
class WorkerConfig:
    poll_minutes: int = 5
    nightly_hour: int = 2
    nightly_minute: int = 10
    max_catchup_days: int = 14
    history_days: int = 30  # history fetched on the first start, when nothing has been captured yet
    stale_after_hours: int = 26  # a catch-up older than this runs again at once
    tiers: tuple[str, ...] = ("order", "hint", "generic")


def brief(exc: BaseException) -> str:
    """A short reason for the page and the run summary (the log keeps the whole error)."""
    status = getattr(exc, "status", None)
    if status:
        return f"was refused (HTTP {status})" if status in (401, 403) else f"answered with an error (HTTP {status})"
    low = f"{type(exc).__name__}: {exc}".lower()
    if "circuit" in low:
        return "stopped answering"
    if "timed out" in low or "timeout" in low:
        return "did not answer in time"
    if any(w in low for w in ("connection", "proxy", "name or service", "resolve", "unreachable", "reset", "ssl")):
        return "could not be reached"
    return f"failed ({type(exc).__name__}: {str(exc)[:120]})"


def today_ist() -> date:
    return datetime.now(IST).date()


def record(session: Session, job: str, *, started: datetime, ok: bool, summary: str, error: str | None,
           sources: dict | None = None) -> None:
    """Keep the last outcome of a job, with run and failure counts (and, for a poll, each exchange's)."""
    key = JOB_KEY.format(job)
    row = session.get(IngestState, key)
    if row is None:
        row = IngestState(key=key, value={})
        session.add(row)
    prev = dict(row.value or {})
    finished = datetime.now(UTC)
    value = {
        "job": job, "ok": ok, "started": started.isoformat(timespec="seconds"),
        "finished": finished.isoformat(timespec="seconds"), "seconds": round((finished - started).total_seconds(), 1),
        "summary": summary[:2000], "runs": int(prev.get("runs", 0)) + 1,
        "failures": int(prev.get("failures", 0)) + (0 if ok else 1),
        "last_ok": finished.isoformat(timespec="seconds") if ok else prev.get("last_ok"),
        "last_error": (error or "")[:4000] if not ok else prev.get("last_error"),
    }
    if sources is not None:
        value["sources"] = sources
    row.value = value
    row.updated_at = finished
    session.commit()


def catchup_start(cursor: dict | None, yesterday: date, max_days: int,
                  history_days: int = 2) -> tuple[date, str | None]:
    """First day the nightly catch-up walks, and a warning when an older gap is left for a backfill.
    With no cursor (a first start) it walks ``history_days`` back."""
    floor = yesterday - timedelta(days=max_days - 1)
    if not cursor or not cursor.get("through"):
        return yesterday - timedelta(days=max(1, history_days) - 1), None
    nxt = date.fromisoformat(cursor["through"]) + timedelta(days=1)
    if nxt > yesterday:
        return yesterday, None  # caught up: refresh yesterday (its listing may have been partial)
    if nxt < floor:
        return floor, (f"the backfill cursor stops at {cursor['through']}; catching up from {floor} only. "
                       f"Run: govorders backfill --from {nxt} --to {floor - timedelta(days=1)}")
    return nxt, None


class Worker:
    def __init__(self, cfg: WorkerConfig | None = None, *, session_factory: Callable[[], Session] | None = None,
                 capturer_factory: Callable[[], object] | None = None, corpus_dir: Path | None = None,
                 settings=None) -> None:
        from govorders.config import get_settings

        self.cfg = cfg or WorkerConfig()
        self.settings = settings or get_settings()
        self.corpus_dir = Path(corpus_dir or self.settings.corpus_dir)
        self._session_factory = session_factory
        self._capturer_factory = capturer_factory
        self.sources: dict | None = None  # the last poll's outcome per exchange

    # -- plumbing ---------------------------------------------------------------------------------------
    @contextlib.contextmanager
    def session(self) -> Iterator[Session]:
        if self._session_factory is not None:
            s = self._session_factory()
        else:
            from govorders.db.base import session_factory

            s = session_factory()()
        try:
            yield s
        finally:
            s.close()

    def capturer(self):
        if self._capturer_factory is not None:
            return self._capturer_factory()
        from govorders.capture.corpus import Corpus
        from govorders.capture.runner import Capturer
        from govorders.sources.bse import BseSource
        from govorders.sources.http import PoliteClient
        from govorders.sources.nse import NseSource

        st = self.settings
        client = PoliteClient(st)
        bse = BseSource(client) if st.enable_bse else None
        nse = NseSource(client, enable_api=st.enable_nse_api) if st.enable_nse else None
        return Capturer(Corpus(self.corpus_dir), bse, nse, progress=log.info)

    def run_job(self, job: str) -> bool:
        """Run one job and record its outcome; never raises (the scheduler keeps going)."""
        started = datetime.now(UTC)
        fn = {"poll": self.poll, "nightly": self.nightly}[job]
        self.sources = None
        try:
            summary, ok, error = fn(), True, None
        except Exception as exc:
            log.exception("worker job %s failed", job)
            summary, ok, error = f"failed: {type(exc).__name__}: {exc}", False, traceback.format_exc()
        try:
            with self.session() as s:
                record(s, job, started=started, ok=ok, summary=summary, error=error, sources=self.sources)
        except Exception:  # bookkeeping must not take the worker down either
            log.exception("could not record the outcome of %s", job)
        log.info("worker %s: %s", job, summary)
        return ok

    # -- jobs -------------------------------------------------------------------------------------------
    def poll(self) -> str:
        from govorders.capture.corpus import Corpus
        from govorders.ingest import announcements as ia
        from govorders.ingest.companies import CompanyResolver
        from govorders.sources.nse import parse_rss

        t = today_ist()
        cap = self.capturer()
        parts: list[str] = []
        failed: list[str] = []
        self.sources = {}  # per exchange: did this poll reach it (kept with the job's outcome)

        def source(name: str, ok: bool, detail: str) -> None:
            self.sources[name] = {"ok": ok, "detail": detail}
            (parts if ok else failed).append(detail)

        # each exchange on its own: one that does not answer must not stop the other
        if getattr(cap, "nse", None) is not None:
            try:
                st = cap.capture_nse_rss()
                source("nse", True, f"NSE: {st.rows:,} in the feed, {st.downloads:,} documents downloaded"
                       + (f", {st.failures} failed" if st.failures else "") + ".")
            except Exception as exc:
                log.warning("NSE live feed failed: %s", exc)
                source("nse", False, f"NSE: the live feed {brief(exc)}.")
        if getattr(cap, "bse", None) is not None:
            try:
                st = cap.capture_bse(t, t)
                if st.failures and not st.days:
                    source("bse", False, "BSE: today's list of filings could not be fetched.")
                else:
                    source("bse", True, f"BSE: {st.rows:,} filings today, {st.downloads:,} documents downloaded.")
            except Exception as exc:
                log.warning("BSE listing failed: %s", exc)
                source("bse", False, f"BSE: today's list of filings {brief(exc)}.")
        corpus = Corpus(self.corpus_dir)
        with self.session() as s:
            companies = CompanyResolver(s)
            created = ia.ingest_bse_corpus(s, corpus, companies=companies, days=[t - timedelta(days=1), t]).created
            # the newest snapshot holds the whole current day; one that does not read (a copy saved before
            # cut-off feeds were refused) gives way to the one before it
            for snap in sorted(corpus.raw_path("nse/rss").glob("*.xml"), reverse=True)[:3]:
                try:
                    items = parse_rss(snap.read_bytes())
                except Exception as exc:
                    log.warning("NSE feed snapshot %s does not read (%s); trying the one before", snap.name, exc)
                    continue
                created += ia.ingest_nse_rss(s, items, companies=companies, docs=ia.DocumentIndex(s, corpus)).created
                break
            s.commit()
            parts.append(f"{created:,} new filings.")
            items = self.extract(s, t - timedelta(days=1), t, parts)
            if items:
                self.resolve_and_dedup(s, parts)
        if failed:  # what did arrive is in; the job still counts as failed, so the failure shows
            raise RuntimeError(" ".join(failed + parts))
        return " ".join(parts)

    def nightly(self) -> str:
        from govorders.backfill import Backfill, BackfillOptions

        yesterday = today_ist() - timedelta(days=1)
        cap = self.capturer()
        masters = self.refresh_masters(cap)
        with self.session() as s:
            job = Backfill(s, self.corpus_dir, capturer=cap, ocr=self.settings.enable_ocr,
                           tesseract_cmd=self.settings.tesseract_cmd, threshold=self.settings.govt_threshold_pct,
                           progress=log.info)
            start, warning = catchup_start(job.cursor(), yesterday, self.cfg.max_catchup_days, self.cfg.history_days)
            if warning:
                log.warning(warning)
            # with BSE switched off (GOVORDERS_ENABLE_BSE=false, e.g. a network BSE's API refuses) the
            # catch-up still brings NSE's history files, market data, extraction and deduplication
            rep = job.run(BackfillOptions(start=start, end=yesterday, tiers=self.cfg.tiers,
                                          bse=getattr(cap, "bse", None) is not None))
        out = f"masters[{masters}] {start}..{yesterday}: {rep.summary()}"
        if warning:
            out += f" | {warning}"
        if rep.stopped:
            raise RuntimeError(out)
        return out

    def refresh_masters(self, cap) -> str:
        """Today's scrip masters (new listings, renamed symbols); a failure keeps yesterday's copy."""
        from govorders.capture.corpus import Corpus
        from govorders.ingest.companies import fetch_masters, load_masters

        if getattr(cap, "bse", None) is None and getattr(cap, "nse", None) is None:
            return "skipped"
        try:
            fetched = fetch_masters(Corpus(self.corpus_dir), cap.bse, cap.nse)
            with self.session() as s:
                loaded = load_masters(s, Corpus(self.corpus_dir))
                s.commit()
        except Exception as exc:  # the catch-up still runs with the companies already known
            log.warning("scrip masters not refreshed: %s", exc)
            return f"not refreshed: {type(exc).__name__}"
        return f"fetched={fetched} loaded={loaded}"

    def catchup_due(self) -> str | None:
        """Why the catch-up should run now (never ran, or its last success is more than a day old), or None."""
        with self.session() as s:
            row = s.get(IngestState, JOB_KEY.format("nightly"))
            last_ok = (row.value or {}).get("last_ok") if row is not None else None
        if not last_ok:
            return "no catch-up has succeeded yet"
        age = datetime.now(UTC) - datetime.fromisoformat(last_ok)
        if age > timedelta(hours=self.cfg.stale_after_hours):
            return f"the last catch-up succeeded {age.total_seconds() / 3600:.0f} hours ago"
        return None

    def catch_up_if_due(self) -> bool | None:
        """Run the nightly catch-up now if it is due (the machine was off or asleep at 02:10, or it failed)."""
        why = self.catchup_due()
        if why is None:
            return None
        log.info("catch-up due: %s", why)
        return self.run_job("nightly")

    # -- shared steps -----------------------------------------------------------------------------------
    def extract(self, s: Session, first: date, last: date, parts: list[str]) -> int:
        from govorders.enrich.fx import FxConverter
        from govorders.pipeline.runner import ExtractStage
        from govorders.sources.http import PoliteClient

        stage = ExtractStage(s, self.corpus_dir, fx=FxConverter(s, PoliteClient(self.settings)),
                             ocr=self.settings.enable_ocr, tesseract_cmd=self.settings.tesseract_cmd)
        st = stage.run(tiers=self.cfg.tiers, days=(first, last))
        parts.append(f"Read {st.announcements:,} filings: {st.items:,} order items"
                     + (f", {st.errors} failed" if st.errors else "") + ".")
        return st.items

    def resolve_and_dedup(self, s: Session, parts: list[str]) -> None:
        from govorders.pipeline.dedup.stage import DedupStage
        from govorders.pipeline.resolve.resolver import ResolveStage

        ResolveStage(s, threshold=self.settings.govt_threshold_pct).run()
        s.commit()
        st = DedupStage(s).run()
        parts.append(f"{st.events:,} order events after deduplication.")

    # -- scheduling -------------------------------------------------------------------------------------
    def scheduler(self):
        from apscheduler.executors.pool import ThreadPoolExecutor
        from apscheduler.schedulers.blocking import BlockingScheduler
        from apscheduler.triggers.cron import CronTrigger

        sched = BlockingScheduler(timezone=IST, executors={"default": ThreadPoolExecutor(1)},
                                  job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 900})
        m = max(1, min(59, self.cfg.poll_minutes))
        sched.add_job(self.run_job, CronTrigger(minute=f"*/{m}", hour="7-23", timezone=IST), args=["poll"],
                      id="poll_day", name="poll (day)")
        sched.add_job(self.run_job, CronTrigger(minute="*/15", hour="0-6", timezone=IST), args=["poll"],
                      id="poll_night", name="poll (night)")
        sched.add_job(self.run_job, CronTrigger(hour=self.cfg.nightly_hour, minute=self.cfg.nightly_minute,
                                                timezone=IST), args=["nightly"], id="nightly", name="nightly")
        # a machine that was off or asleep at the nightly time catches up within the hour
        sched.add_job(self.catch_up_if_due, CronTrigger(minute=40, timezone=IST), id="catchup_check",
                      name="catch-up check (hourly)")
        return sched


@contextlib.contextmanager
def single_instance(lock_path: Path) -> Iterator[None]:
    """Hold an exclusive lock for the worker's lifetime (POSIX); refuse to start a second worker."""
    import fcntl

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(f"another worker holds {lock_path}") from exc
        fh.write(f"{time.time():.0f}\n")
        fh.flush()
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)
