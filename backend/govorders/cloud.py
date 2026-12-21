"""OrderWatch on GitHub Actions: the pipeline runs on GitHub's servers, so it needs no server, no laptop and
no paid plan (``.github/workflows/orderwatch.yml``; docs/GITHUB.md explains it for people).

Each run of the workflow:

1. brings back the previous run's *state* (this SQLite database and the last two days of documents) from
   the repository's ``pipeline-state`` release.  With none (the first run, or the release was deleted) the
   database starts empty and :func:`plan_fresh` decides which days it fetches;
2. ``govorders cloud-run`` (:class:`CloudRun`) polls both exchanges or runs the nightly catch-up, exactly as
   the always-on worker does, then writes the published orders to ``dashboard/data`` (committed to the
   repository: the durable record of what was published) with ``status.json``, which says how the run went;
3. ``govorders site-build`` makes the web page from those files;
4. the state goes back to the release, pruned to what the next runs need (:func:`prune_corpus`).

The published snapshot and the database cover different spans: orders filed before ``live_from`` are kept
as the snapshot already has them (a database that starts over cannot fetch NSE's documents of past days
again), orders from ``live_from`` on come from this database (:func:`merge_snapshot`).
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from govorders.db.models import IngestState

log = logging.getLogger(__name__)

COVERAGE_KEY = "cloud:coverage"
# A new database starts this many days before the first orders it publishes: an order's BSE and NSE copies
# come within three days and its XBRL copies within a week, so every copy of those orders is in it.
MARGIN_DAYS = 8
MAX_HISTORY_DAYS = 30  # at most this many days are fetched again when the database starts over
KEEP_HOURS = 48  # documents kept between runs: what the polls and the catch-up may read again
KEEP_FAILED_DAYS = 7  # downloads that failed for good are not retried within this time
# raw day files (BSE listings, NSE bundles, bhavcopies) of days older than this are dropped however new the file:
# the catch-up reaches back 30 days and the market lookback 45 more; older ones are the history walk's
KEEP_RAW_DAYS = 90
_RAW_DAY = (re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.json$"),
            re.compile(r"^(?:PR|EQ_ISINCODE_)(\d{2})(\d{2})(\d{2})\.zip$"),  # NSE's bundle, BSE's pre-2024 bhavcopy
            re.compile(r"_(\d{4})(\d{2})(\d{2})\.csv$"))


def _raw_day(name: str) -> date | None:
    """The day a raw day file is for, from its name (None for other files)."""
    try:
        if m := _RAW_DAY[0].match(name):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _RAW_DAY[1].match(name):
            return date(2000 + int(m[3]), int(m[2]), int(m[1]))
        if m := _RAW_DAY[2].search(name):
            return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
    return None


FUND_MINUTES = 15  # a weekly run's time for the annual results the orders need (the history runs do the rest)
FIN_MINUTES = 20  # likewise for the companies' TTM and balance sheets (govorders.financials), new orders' first
REBUILD_ENTRY = {"job": "rebuild", "ok": True, "seconds": None,
                 "summary": "Orders rebuilt once with this version's rules (new fields reach every order)."}


def read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def plan_fresh(previous: dict | None, today: date, *, margin_days: int = MARGIN_DAYS,
               max_days: int = MAX_HISTORY_DAYS) -> tuple[date, date, list[dict]]:
    """For a database that starts empty: (first day it fetches, first day it publishes, gaps).

    It publishes from the day after the last day the snapshot holds whole (``complete_through`` in its
    status), so nothing published is fetched again without need; at most ``max_days`` back.  Days between
    that and an older snapshot's end cannot be filled by this run and are returned as a gap, which the
    page shows."""
    yesterday = today - timedelta(days=1)
    floor = yesterday - timedelta(days=max_days - 1)
    through = (previous or {}).get("complete_through")
    gaps: list[dict] = []
    if through:
        live_from = date.fromisoformat(through) + timedelta(days=1)
        if live_from < floor:
            gaps.append({"from": live_from.isoformat(), "to": (floor - timedelta(days=1)).isoformat()})
            live_from = floor
        live_from = min(live_from, today)
    else:
        live_from = floor
    return live_from - timedelta(days=margin_days), live_from, gaps


_NSE_DOC = re.compile(r"nseindia\.(?:com|in)/corporate/(.+)$")


def filing_id(url: str | None) -> str | None:
    """What names one filing in a link, or None for a link that names none (a company's announcements page,
    the link when no document is known).  BSE serves a document under AttachLive while it is new and under
    AttachHis later, so a BSE filing is its file name; an NSE filing is its path, on either NSE host."""
    if not url:
        return None
    if "/xml-data/corpfiling/" in url:
        return "bse:" + url.rsplit("/", 1)[-1]
    m = _NSE_DOC.search(url)
    return "nse:" + m.group(1) if m else None


def filing_urls(r: dict) -> set[str]:
    """The filings an order was made from, as :func:`filing_id` names them."""
    return {f for f in (filing_id(r.get("bse_url")), filing_id(r.get("nse_url"))) if f}


def merge_snapshot(previous: list[dict], fresh: list[dict], *, live_from: date, complete_through: date | None,
                   seen: Callable[[set[str]], set[str]]) -> list[dict]:
    """The published orders after this run.

    * Before ``live_from``: as the previous snapshot has them (this database does not hold those days).
    * From ``live_from`` on: this database's orders, except one that shares a filing with an order kept from
      before ``live_from`` (a late copy of an order published earlier: it is that order, not a new one).
    * A published order from ``live_from`` on that this database does not have (by key or by filing) goes
      only when this database has read every filing it was made from and decided otherwise. One made from
      a filing this database never read stays: NSE's documents of past days cannot be fetched again, and a
      database still catching up has not read them yet. ``seen(ids)`` says which filings it has read.
    """
    lf = live_from.isoformat()
    archive = [r for r in previous if r["date"] < lf]
    archived = {u for r in archive for u in filing_urls(r)}
    live = [r for r in fresh if r["date"] >= lf and not (filing_urls(r) & archived)]
    keys = {r["key"] for r in live}
    urls = {u for r in live for u in filing_urls(r)}
    candidates = [r for r in previous if r["date"] >= lf and r["key"] not in keys and not (filing_urls(r) & urls)]
    read = seen({u for r in candidates for u in filing_urls(r)})
    ct = complete_through.isoformat() if complete_through else ""

    def stays(r: dict) -> bool:
        own = filing_urls(r)
        if own:
            return bool(own - read)  # made from a filing this database has not read
        return r["date"] > ct  # no filing link to check: kept until this database holds that day whole

    carried = [r for r in candidates if stays(r)]
    rows = archive + live + carried
    rows.sort(key=lambda r: (r["date"], r["company"] or "", r["key"]), reverse=True)
    return rows


def _filed_on(rec: dict) -> str | None:
    """The IST day a stored document's filing was disseminated (BSE's ``dt`` and NSE's ``published`` are
    India time), or None when the manifest line does not say."""
    ref = rec.get("ref") or {}
    for k in ("dt", "published"):
        v = ref.get(k)
        if isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v):
            return v[:10]
    return None


def prune_corpus(root: Path, *, keep_hours: float = KEEP_HOURS, keep_failed_days: float = KEEP_FAILED_DAYS,
                 keep_raw_days: int = KEEP_RAW_DAYS, now: datetime | None = None) -> dict:
    """Keep what the next runs need and drop the rest (their results are in the database):

    * documents fetched in the last ``keep_hours`` of filings from today or yesterday (India time), the
      days a poll reads again (and their manifest lines); a first run's history is read once, in that run;
    * failed downloads of the last ``keep_failed_days``, so they are not retried at once;
    * raw day files (BSE listings, NSE bundles, market files) written in the last ``keep_hours`` for days in the
      last ``keep_raw_days`` (the history walk's old days go however new their files), the newest NSE
      live-feed snapshot, and the company masters.

    A filing whose document was dropped keeps what it was read as (``ExtractStage`` does not re-read it)."""
    from govorders.worker import IST

    now = now or datetime.now(UTC)
    cut = now - timedelta(hours=keep_hours)
    cut_failed = now - timedelta(days=keep_failed_days)
    oldest_day = (now.astimezone(IST).date() - timedelta(days=1)).isoformat()
    root = Path(root)
    out = {"manifest_kept": 0, "manifest_dropped": 0, "files_deleted": 0, "raw_deleted": 0, "bytes_freed": 0}
    manifest = root / "manifest.jsonl"
    keep_paths: set[str] = set()
    if manifest.exists():
        kept_lines = []
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            try:
                when = datetime.fromisoformat(rec.get("fetched_at") or "")
            except ValueError:
                when = None
            if when is not None and when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            failed = rec.get("kind") == "failed"
            limit = cut_failed if failed else cut
            filed = None if failed else _filed_on(rec)
            if when is not None and when >= limit and (filed is None or filed >= oldest_day):
                kept_lines.append(line)
                if rec.get("path"):
                    keep_paths.add(rec["path"])
            else:
                out["manifest_dropped"] += 1
        out["manifest_kept"] = len(kept_lines)
        tmp = manifest.with_suffix(".jsonl.tmp")
        tmp.write_text("".join(f"{ln}\n" for ln in kept_lines), encoding="utf-8")
        tmp.replace(manifest)
    files = root / "files"
    if files.exists():
        for p in files.rglob("*"):
            if p.is_file() and str(p.relative_to(root)) not in keep_paths:
                out["bytes_freed"] += p.stat().st_size
                p.unlink()
                out["files_deleted"] += 1
    raw = root / "raw"
    if raw.exists():
        snaps = sorted((raw / "nse" / "rss").glob("*.xml")) if (raw / "nse" / "rss").exists() else []
        newest = snaps[-1] if snaps else None
        oldest_raw = now.astimezone(IST).date() - timedelta(days=keep_raw_days)
        for p in raw.rglob("*"):
            if not p.is_file() or p == newest or p.relative_to(raw).parts[0] == "masters":
                continue
            day = _raw_day(p.name)
            if datetime.fromtimestamp(p.stat().st_mtime, UTC) < cut or (day is not None and day < oldest_raw):
                out["bytes_freed"] += p.stat().st_size
                p.unlink()
                out["raw_deleted"] += 1
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        if not any(d.iterdir()):
            d.rmdir()
    return out


def write_data(out: Path, rows: list[dict], coverage: list[dict], status: dict) -> None:
    """The dashboard's data files, written so that a run changes only the lines that changed (one order per
    line, keys in a fixed order): the repository's history then shows what each run published."""
    out.mkdir(parents=True, exist_ok=True)

    def rows_json(items: list[dict]) -> str:
        body = ",\n".join(json.dumps(r, ensure_ascii=False, allow_nan=False) for r in items)
        return '{"rows": [\n' + body + ("\n" if body else "") + "]}\n"

    for name, text in (("orders.json", rows_json(rows)), ("coverage.json", rows_json(coverage)),
                       ("status.json", json.dumps(status, ensure_ascii=False, indent=1, allow_nan=False) + "\n")):
        tmp = out / f".{name}.tmp"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(out / name)


def run_url() -> str | None:
    server, repo, run = (os.environ.get(k) for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    return f"{server}/{repo}/actions/runs/{run}" if server and repo and run else None


class CloudRun:
    """One scheduled run: the job, then the published files."""

    def __init__(self, data_dir: Path, *, settings=None, session_factory: Callable[[], Session] | None = None,
                 worker_factory: Callable[..., object] | None = None, today: date | None = None,
                 margin_days: int = MARGIN_DAYS, max_history_days: int = MAX_HISTORY_DAYS,
                 history_budget_s: float = 4 * 3600.0, history_factory: Callable[..., object] | None = None) -> None:
        from govorders.config import get_settings

        self.data_dir = Path(data_dir)
        self.margin_days, self.max_history_days = margin_days, max_history_days
        self.settings = settings or get_settings()
        self._session_factory = session_factory
        self._worker_factory = worker_factory
        self._history_factory = history_factory
        self.history_budget_s = history_budget_s
        self._today = today

    @contextmanager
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

    def today(self) -> date:
        from govorders.worker import today_ist

        return self._today or today_ist()

    # -- the database's span -------------------------------------------------------------------------
    def coverage(self, previous: dict | None) -> tuple[dict, bool]:
        """This database's span (kept in it); for an empty database, planned now from the snapshot."""
        with self.session() as s:
            row = s.get(IngestState, COVERAGE_KEY)
            if row is not None and row.value:
                return dict(row.value), False
            history_from, live_from, gaps = plan_fresh(previous, self.today(), margin_days=self.margin_days,
                                                       max_days=self.max_history_days)
            value = {"database_from": history_from.isoformat(), "live_from": live_from.isoformat(),
                     "gaps": gaps, "created": datetime.now(UTC).isoformat(timespec="seconds")}
            s.add(IngestState(key=COVERAGE_KEY, value=value, updated_at=datetime.now(UTC)))
            s.commit()
            return value, True

    def add_gap(self, gap: dict) -> None:
        """Record days nothing can fetch any more (a gap that grows while the catch-up keeps failing is
        widened, not repeated)."""
        with self.session() as s:
            row = s.get(IngestState, COVERAGE_KEY)
            value = dict(row.value)
            gaps = [g for g in value.get("gaps", []) if g["from"] != gap["from"]]
            value["gaps"] = sorted([*gaps, gap], key=lambda g: g["from"])
            row.value = value
            s.commit()

    def worker(self, cov: dict):
        from govorders.worker import Worker, WorkerConfig

        yesterday = self.today() - timedelta(days=1)
        history_days = max(1, (yesterday - date.fromisoformat(cov["database_from"])).days + 1)
        tiers = tuple(t.strip() for t in self.settings.worker_tiers.split(",") if t.strip())
        cfg = WorkerConfig(history_days=history_days, max_catchup_days=self.max_history_days,
                           tiers=tiers or ("order", "hint", "generic"))
        if self._worker_factory is not None:
            return self._worker_factory(cfg)
        return Worker(cfg, settings=self.settings, session_factory=self._session_factory)

    def catchup_behind(self) -> bool:
        """The days the catch-up made whole stop short of yesterday. Its own rule (the last success more than a
        day old) suits a machine that runs every night; a weekly run that comes within a day of another run (one
        a push started) would otherwise leave the days between for the next week."""
        from govorders.backfill import CURSOR_KEY

        with self.session() as s:
            row = s.get(IngestState, CURSOR_KEY)
            through = (row.value or {}).get("through") if row is not None else None
        return bool(through) and date.fromisoformat(through) < self.today() - timedelta(days=1)

    def catchup_gap(self) -> dict | None:
        """Days the catch-up can no longer reach (the update was off for longer than it looks back)."""
        from govorders.backfill import CURSOR_KEY

        with self.session() as s:
            row = s.get(IngestState, CURSOR_KEY)
            through = (row.value or {}).get("through") if row is not None else None
        if not through:
            return None
        floor = self.today() - timedelta(days=self.max_history_days)
        nxt = date.fromisoformat(through) + timedelta(days=1)
        if nxt < floor:
            return {"from": nxt.isoformat(), "to": (floor - timedelta(days=1)).isoformat()}
        return None

    # -- the run ---------------------------------------------------------------------------------------
    def run(self, job: str = "poll") -> dict:
        """Run ``job`` ('poll': the catch-up first when it is due, then a poll; 'nightly': the catch-up;
        'history': the next stretch of the history walk), then write the published files.  Returns the status
        written to ``status.json``."""
        if job not in ("poll", "nightly", "history"):
            raise ValueError("job is 'poll', 'nightly' or 'history'")
        previous = read_json(self.data_dir / "status.json") or {}
        cov, fresh = self.coverage(previous)
        if fresh:
            log.info("new database: fetching from %s, publishing from %s", cov["database_from"], cov["live_from"])
        if job == "history":
            extra = [self.history(previous, cov)]
            if self.refresh_events():  # the walk's own finish already rebuilt them when it read anything
                extra.append(dict(REBUILD_ENTRY))
            return self.publish(previous, [], extra=extra)
        w = self.worker(cov)
        gap = self.catchup_gap()
        if gap:
            log.warning("the update was off too long: %s to %s cannot be fetched by the catch-up",
                        gap["from"], gap["to"])
            self.add_gap(gap)
        runs: list[str] = []
        # NSE's feed saved between runs: read before the catch-up, whose NSE daily list then finds its filings
        extra = [e for e in (self.saved_feed(w),) if e is not None]
        if job == "nightly" or w.catchup_due() or self.catchup_behind():
            runs.append("nightly")
            w.run_job("nightly")
        if job == "poll":
            runs.append("poll")
            w.run_job("poll")
            self.feed_read()
        if self.refresh_events():
            extra.append(dict(REBUILD_ENTRY))
        extra += [e for e in (self.fundamentals(w),) if e is not None]
        extra += [e for e in (self.financials(w),) if e is not None]
        return self.publish(previous, runs, extra=extra)

    def fundamentals(self, w) -> dict | None:
        """The annual results the orders need (govorders.fundamentals) within FUND_MINUTES, then the orders'
        size against revenue again: the run's entry, or None when this run cannot reach BSE."""
        import time

        from govorders.enrich.stage import EnrichStage
        from govorders.fundamentals import Fundamentals

        bse = getattr(w.capturer(), "bse", None) if hasattr(w, "capturer") else None
        if bse is None:
            return None
        t0 = time.monotonic()
        try:
            with self.session() as s:
                rep = Fundamentals(s, bse).run(FUND_MINUTES * 60)
                if rep.years:
                    EnrichStage(s).run()
                    s.commit()
        except Exception as exc:  # the orders are published without it; the page shows the failure
            log.exception("the annual results could not be read")
            return {"job": "fundamentals", "ok": False, "seconds": round(time.monotonic() - t0, 1),
                    "summary": f"Annual results could not be read ({type(exc).__name__}: {exc})"[:400]}
        return {"job": "fundamentals", "ok": True, "seconds": round(time.monotonic() - t0, 1),
                "summary": rep.summary()}

    def financials(self, w) -> dict | None:
        """The companies' latest TTM and balance sheets (govorders.financials) within FIN_MINUTES, new orders'
        companies first, then the orders and companies measured again: the run's entry, or None when this run cannot
        reach BSE."""
        import time

        from govorders.enrich.stage import EnrichStage
        from govorders.financials import Financials

        bse = getattr(w.capturer(), "bse", None) if hasattr(w, "capturer") else None
        if bse is None:
            return None
        t0 = time.monotonic()
        try:
            with self.session() as s:
                rep = Financials(s, bse).run(FIN_MINUTES * 60)
                if rep.companies:
                    EnrichStage(s).run()
                    s.commit()
        except Exception as exc:  # the orders are published without it; the page shows the failure
            log.exception("the financials could not be read")
            return {"job": "financials", "ok": False, "seconds": round(time.monotonic() - t0, 1),
                    "summary": f"Financials could not be read ({type(exc).__name__}: {exc})"[:400]}
        return {"job": "financials", "ok": True, "seconds": round(time.monotonic() - t0, 1),
                "summary": rep.summary()}

    def saved_feed(self, w) -> dict | None:
        """Read the copies of NSE's live feed that the nse-feed job saved since the last run (govorders.nsefeed):
        the run's entry, or None when this run has no capturer to read them with."""
        import time

        from govorders.nsefeed import read_saved

        if not hasattr(w, "capturer"):
            return None
        t0 = time.monotonic()
        try:
            with self.session() as s:
                rep = read_saved(s, w.capturer())
        except Exception as exc:  # the rest of the run goes on; the page shows the failure
            log.exception("the saved copies of NSE's feed could not be read")
            return {"job": "nse-feed", "ok": False, "seconds": round(time.monotonic() - t0, 1),
                    "summary": f"NSE's saved feed could not be read ({type(exc).__name__}: {exc})"[:400]}
        return {"job": "nse-feed", "ok": True, "seconds": round(time.monotonic() - t0, 1), "summary": rep.summary()}

    def feed_read(self) -> None:
        """The poll read the live feed: every copy in the corpus is read (the next run starts after them)."""
        from govorders.capture.corpus import Corpus
        from govorders.nsefeed import mark_read

        try:
            with self.session() as s:
                mark_read(s, Corpus(self.settings.corpus_dir))
        except Exception:  # bookkeeping only: the next run reads a copy again at worst
            log.exception("could not note the NSE feed copies read")

    def refresh_events(self) -> bool:
        """Rebuild the order events once when the code that merges them changed (a new DEDUP_VERSION): a new
        field (read from text, the market cap's date) then reaches every order, not only those a job rebuilt."""
        from sqlalchemy import select

        from govorders.db.models import OrderEvent
        from govorders.pipeline.dedup.stage import DEDUP_VERSION, DedupStage
        from govorders.pipeline.resolve.resolver import ResolveStage

        with self.session() as s:
            ev = s.scalar(select(OrderEvent).limit(1))
            if ev is None or (ev.provenance or {}).get("dedup_version") == DEDUP_VERSION:
                return False
            log.info("events built by dedup %s: rebuilding with %s", (ev.provenance or {}).get("dedup_version"),
                     DEDUP_VERSION)
            ResolveStage(s, threshold=self.settings.govt_threshold_pct).run()
            s.commit()
            DedupStage(s).run()
            s.commit()
        return True

    # -- the history walk ----------------------------------------------------------------------------------
    @staticmethod
    def history_to(previous: dict, cov: dict) -> date:
        """The newest day the history walk covers: the day before the first day the published data holds."""
        first = ((previous.get("archive") or {}).get("from")) or cov["live_from"]
        return date.fromisoformat(min(first, cov["live_from"])) - timedelta(days=1)

    def history(self, previous: dict, cov: dict) -> dict:
        """The next stretch of BSE's archive (govorders.history), within the time budget: the run's entry."""
        import time

        from govorders.history import HistoryOptions, HistoryWalk

        opts = HistoryOptions(to=self.history_to(previous, cov), budget_s=self.history_budget_s)
        t0 = time.monotonic()
        with self.session() as s:
            try:
                if self._history_factory is not None:
                    walk = self._history_factory(s)
                else:
                    from govorders.cli import _capturer
                    from govorders.sources.http import PoliteClient

                    st = self.settings
                    walk = HistoryWalk(s, st.corpus_dir, capturer=_capturer(), client=PoliteClient(st),
                                       ocr=st.enable_ocr, tesseract_cmd=st.tesseract_cmd,
                                       threshold=st.govt_threshold_pct)
                # the market data of the days walked before is re-read from the live data's last day back
                rep = walk.run(opts, newest=self.today())
            except Exception as exc:  # the published files are still written, and say so
                log.exception("the history walk failed")
                return {"job": "history", "ok": False, "seconds": round(time.monotonic() - t0, 1),
                        "summary": f"History walk failed ({type(exc).__name__}: {exc})"[:400]}
        # a stopped walk that did nothing (BSE not answering) is a failure; one that did some chunks is not
        ok = not (rep.stopped and not rep.chunks)
        return {"job": "history", "ok": ok, "seconds": round(rep.seconds, 1), "summary": rep.summary()[:400]}

    def history_status(self) -> dict | None:
        """The history walk's progress and its orders, for status.json and the page."""
        from sqlalchemy import func, select

        from govorders.db.models import OrderEvent
        from govorders.history import walk_state

        with self.session() as s:
            st = walk_state(s)
            if not st or not st.get("from"):
                return {"floor": st.get("floor"), "to": st.get("to"), "from": None, "complete": False,
                        "orders": 0, "last_run": st.get("updated_at")} if st else None
            lo, hi = date.fromisoformat(st["from"]), date.fromisoformat(st["to"])
            rng = (OrderEvent.ist_date >= lo, OrderEvent.ist_date <= hi)
            accepted = s.scalar(select(func.count()).select_from(OrderEvent).where(
                *rng, OrderEvent.needs_review.is_(False))) or 0
            text = s.scalar(select(func.count()).select_from(OrderEvent).where(
                *rng, OrderEvent.text_only.is_(True))) or 0
            held = s.scalar(select(func.count()).select_from(OrderEvent).where(
                *rng, OrderEvent.needs_review.is_(True))) or 0
        # last_run: when a history run last made progress (the workflow's fallback schedule reads it)
        return {"floor": st.get("floor"), "from": st["from"], "to": st["to"], "complete": bool(st.get("complete")),
                "runs": st.get("runs"), "last_run": st.get("updated_at"), "orders": accepted,
                "read_from_text": text, "held": held - text}

    def read_filings(self, ids: set[str]) -> set[str]:
        """Which of these filings (:func:`filing_id`) this database has read successfully.  A filing whose
        last reading failed (a damaged download, a crash) has not been judged, so an order made from it stays."""
        from sqlalchemy import select

        from govorders.db.models import Announcement

        out: set[str] = set()
        with self.session() as s:
            for fid in sorted(ids):  # a handful: the published orders this database does not have
                tail = fid.split(":", 1)[1]
                tail = tail if fid.startswith("bse:") else f"/corporate/{tail}"
                urls = s.scalars(select(Announcement.attachment_url).where(
                    Announcement.attachment_url.endswith(tail, autoescape=True), Announcement.status == "processed"))
                if any(filing_id(u) == fid for u in urls):
                    out.add(fid)
        return out

    def publish(self, previous: dict, runs: list[str], *, extra: list[dict] | None = None) -> dict:
        from govorders.backfill import CURSOR_KEY
        from govorders.export.dashboard import coverage_rows, order_rows
        from govorders.pipeline.runner import PIPELINE_VERSION
        from govorders.worker import JOB_KEY

        with self.session() as s:
            cov = dict(s.get(IngestState, COVERAGE_KEY).value)
            fresh_rows = order_rows(s)
            counts = coverage_rows(s, 0)
            cursor = s.get(IngestState, CURSOR_KEY)
            through = (cursor.value or {}).get("through") if cursor is not None else None
            jobs = {}
            for name in ("poll", "nightly"):
                row = s.get(IngestState, JOB_KEY.format(name))
                jobs[name] = dict(row.value) if row is not None and row.value else {}
        prev_rows = (read_json(self.data_dir / "orders.json") or {}).get("rows", [])
        live_from = date.fromisoformat(cov["live_from"])
        complete = date.fromisoformat(through) if through else None
        rows = merge_snapshot(prev_rows, fresh_rows, live_from=live_from, complete_through=complete,
                              seen=self.read_filings)
        for c in counts:
            if c["metric"] == "published_orders":
                c["value"] = sum(1 for r in rows if r["date"] >= cov["live_from"])
        # the snapshot is whole through the later of: what this database has whole, what it had before
        whole = max(d for d in (through, previous.get("complete_through")) if d) \
            if (through or previous.get("complete_through")) else None
        archive = [r["date"] for r in rows if r["date"] < cov["live_from"]]
        this_run = [{"job": j, "ok": bool(jobs[j].get("ok")), "summary": jobs[j].get("summary", ""),
                     "seconds": jobs[j].get("seconds")} for j in runs] + list(extra or [])
        poll = jobs["poll"]
        prev_keys = {r["key"] for r in prev_rows}
        status = {
            "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "ok": all(r["ok"] for r in this_run),
            "runs": this_run,
            "sources": poll.get("sources") if "poll" in runs else previous.get("sources"),
            "last_ok": {"poll": poll.get("last_ok"), "nightly": jobs["nightly"].get("last_ok")},
            "complete_through": whole,
            "database_from": cov["database_from"],
            "live_from": cov["live_from"],
            "archive": {"from": min(archive), "to": max(archive)} if archive else None,
            "gaps": cov.get("gaps") or [],
            "hand_checked": previous.get("hand_checked"),
            "orders": len(rows),
            "new_orders": sum(1 for r in rows if r["key"] not in prev_keys),
            "pipeline": PIPELINE_VERSION,
            "run_url": run_url(),
            # how often the schedule runs (the page warns when an update is overdue, not merely old)
            "every_hours": int(os.environ["GOVORDERS_UPDATE_EVERY_HOURS"])
            if os.environ.get("GOVORDERS_UPDATE_EVERY_HOURS", "").isdigit() else None,
            "history": self.history_status(),
        }
        try:
            store = self.app_store(rows, live_from)
            status["app"] = {"events": len(store["events"]), "missing_records": store["missing"]}
        except Exception as exc:  # the orders are still published; the page says the app's data failed
            log.exception("the full app's data could not be exported")
            store = None
            status["ok"] = False
            why = f"The dashboard app's data could not be exported ({type(exc).__name__}: {exc})"
            status["runs"].append({"job": "app-data", "ok": False, "seconds": None, "summary": why[:400]})
        write_data(self.data_dir, rows, counts, status)
        if store is not None:
            self.app_bundle(store, status)
        return status

    # -- the full dashboard app's data ------------------------------------------------------------------
    def app_store(self, rows: list[dict], live_from: date) -> dict:
        """The store of the app's data after this run (dashboard/data/app, committed with the orders): this
        database's events from ``live_from`` on, the earlier ones and the carried ones from the previous store,
        on the rule the published orders follow."""
        from govorders.export.appdata import database_store, merge_store, read_store, write_store

        app_dir = self.data_dir / "app"
        previous = read_store(app_dir)
        with self.session() as s:
            live = database_store(s)
        store, missing = merge_store(previous, live, live_from=live_from, published_keys={r["key"] for r in rows})
        if missing:  # a published order without its full record: the page would not show it
            log.warning("%d published orders have no record in the app's data: %s", len(missing), missing[:10])
        write_store(app_dir, store)
        return {**store, "missing": len(missing)}

    def app_bundle(self, store: dict, status: dict) -> Path:
        """Everything the page loads (dashboard/data/app/bundle.json, rebuilt each run, not committed)."""
        from govorders.export.appdata import build_bundle, history_segment, write_bundle

        with self.session() as s:
            bundle = build_bundle(s, store, remap=True, status=status, history=history_segment(s))
        path = self.data_dir / "app" / "bundle.json"
        write_bundle(path, bundle)
        return path


def summary_markdown(status: dict) -> str:
    """The run's outcome for the workflow's summary page."""
    lines = [f"## OrderWatch update: {'OK' if status['ok'] else 'FAILED'}", ""]
    for r in status["runs"]:
        lines.append(f"- **{r['job']}** {'ok' if r['ok'] else 'FAILED'}: {r['summary']}")
    for name, src in (status.get("sources") or {}).items():
        lines.append(f"- {name.upper()}: {'reached' if src.get('ok') else 'NOT reached'} ({src.get('detail', '')})")
    lines += [f"- Orders on the dashboard: {status['orders']:,} ({status['new_orders']:,} new in this run)",
              f"- Complete through: {status.get('complete_through') or '—'}; this database publishes from "
              f"{status['live_from']} (it holds filings from {status['database_from']})"]
    for g in status.get("gaps") or []:
        lines.append(f"- **No data for {g['from']} to {g['to']}** (the update was off for too long)")
    h = status.get("history")
    if h and h.get("from"):
        lines.append(f"- Historical orders: BSE's archive read from {h['from']} to {h['to']}"
                     + (" (complete)" if h.get("complete") else f", going back to {h['floor']}")
                     + f": {h['orders']:,} verified, {h.get('read_from_text', 0):,} read from text, "
                     f"{h.get('held', 0):,} held")
    return "\n".join(lines) + "\n"


__all__ = ["COVERAGE_KEY", "CloudRun", "filing_id", "filing_urls", "merge_snapshot", "plan_fresh", "prune_corpus",
           "read_json", "summary_markdown", "write_data"]
