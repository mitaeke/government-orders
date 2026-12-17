"""Resumable historical backfill (``govorders backfill --from 2024-01-01``).

The range is walked oldest first, in chunks of ``chunk_days`` calendar days.  Each chunk runs:

1. **capture**: the BSE broad sweep of every calendar day, downloading the attachments of the
   chosen triage tiers, and for every weekday the NSE PR bundle (announcement history, prices,
   market caps) and the BSE bhavcopy (prices of BSE-only companies);
2. **ingest** of the chunk's day files and **load** of its market files;
3. **extract** of the filings this pipeline version has not processed yet.

After a chunk the cursor ``backfill:cursor`` (in ``ingest_state``) records the last finished day,
so an interrupted run continues where it stopped.  Each step is idempotent on its own as well:
complete BSE days are read back from the corpus, known attachments are not downloaded again,
ingest upserts by exchange id and extract skips processed filings.  Re-running a finished range
therefore costs only local work.

The cursor advances only past chunks whose BSE days were all listed completely.  A day whose
listing failed stops the walk, so the next run retries it instead of leaving a silent hole.
A disk budget (``max_bytes``, on the corpus) and a free-space floor (``min_free_bytes``, on its
volume) also stop the walk cleanly; re-run with a larger budget to continue.

Awarder resolution and deduplication (with enrichment) run once when the walk ends: both rebuild
from the whole database, so running them per chunk would only repeat work.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from govorders.db.models import IngestState

log = logging.getLogger(__name__)

CURSOR_KEY = "backfill:cursor"
# market data before the first day: 20 sessions for the volume baseline, five for the event study
LOOKBACK_DAYS = 45
ALL_TIERS = ("order", "hint", "generic")
GB = 1024**3


class BackfillStop(Exception):
    """The walk must stop before this chunk (budget, free space, listing failures)."""


@dataclass
class BackfillOptions:
    start: date
    end: date
    chunk_days: int = 7
    tiers: tuple[str, ...] = ALL_TIERS
    max_bytes: int = 0  # corpus budget; 0 = no limit
    min_free_bytes: int = 2 * GB
    bse: bool = True  # BSE announcements and attachments
    nse: bool = True  # NSE announcement history (PR bundles)
    market: bool = True  # prices, index levels and market caps
    extract: bool = True
    finish: bool = True  # resolve + dedup (+ enrich) when the walk ends
    redo: bool = False  # ignore the cursor
    store_tiers: tuple[str, ...] | None = None  # store only BSE announcements of these tiers (None: all)


@dataclass
class BackfillReport:
    chunks_done: int = 0
    chunks_skipped: int = 0
    bse_days: int = 0
    downloads: int = 0
    failures: int = 0
    created: int = 0
    extracted: int = 0
    done_through: str | None = None
    stopped: str | None = None
    finish: dict = field(default_factory=dict)
    seconds: float = 0.0

    def summary(self) -> str:
        parts = [f"chunks={self.chunks_done} skipped={self.chunks_skipped} bse_days={self.bse_days}",
                 f"downloads={self.downloads} failures={self.failures} new_filings={self.created}",
                 f"extracted={self.extracted} through={self.done_through} in {self.seconds / 60:.1f} min"]
        if self.stopped:
            parts.append(f"STOPPED: {self.stopped}")
        return " ".join(parts)


def chunks(start: date, end: date, size: int) -> list[tuple[date, date]]:
    """Consecutive [first, last] day ranges covering start..end, oldest first."""
    if size < 1:
        raise ValueError("chunk size must be at least one day")
    out, d = [], start
    while d <= end:
        last = min(end, d + timedelta(days=size - 1))
        out.append((d, last))
        d = last + timedelta(days=1)
    return out


def days_of(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def corpus_bytes(corpus_dir: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(corpus_dir):
        for name in files:
            with contextlib.suppress(FileNotFoundError):  # removed while walking
                total += os.stat(os.path.join(root, name)).st_size
    return total


def bse_day_complete(corpus_dir: Path, day: date) -> bool:
    path = corpus_dir / "raw" / "bse" / "ann" / f"{day.isoformat()}.json"
    if not path.exists():
        return False
    try:
        return bool(json.loads(path.read_text(encoding="utf-8")).get("complete"))
    except (OSError, ValueError):
        return False


class Backfill:
    def __init__(self, session: Session, corpus_dir: Path, *, capturer=None, client=None,
                 ocr: bool = True, tesseract_cmd: str | None = None, threshold: float = 24.0,
                 progress: Callable[[str], None] | None = None) -> None:
        self.s = session
        self.corpus_dir = Path(corpus_dir)
        self.capturer = capturer
        self.client = client
        self.ocr = ocr
        self.tesseract_cmd = tesseract_cmd
        self.threshold = threshold
        self.progress = progress or log.info
        self._companies = None

    # -- cursor ------------------------------------------------------------------------------------
    def cursor(self) -> dict | None:
        row = self.s.get(IngestState, CURSOR_KEY)
        return dict(row.value) if row is not None and row.value else None

    def _save_cursor(self, opts: BackfillOptions, through: date) -> None:
        row = self.s.get(IngestState, CURSOR_KEY)
        if row is None:
            row = IngestState(key=CURSOR_KEY)
            self.s.add(row)
        prev = dict(row.value or {})
        start = opts.start
        # extend the stored walk only when this run continues it without a gap
        if (self._cursor_applies(prev, opts)
                and opts.start <= date.fromisoformat(prev["through"]) + timedelta(days=1)):
            start = date.fromisoformat(prev["start"])
        row.value = {"start": start.isoformat(), "through": through.isoformat(), "tiers": sorted(opts.tiers),
                     "bse": opts.bse, "nse": opts.nse, "market": opts.market}
        row.updated_at = datetime.now(UTC)
        self.s.commit()

    @staticmethod
    def _cursor_applies(cur: dict, opts: BackfillOptions) -> bool:
        """The stored walk covered this run's days with at least these sources and tiers."""
        try:
            started = date.fromisoformat(cur["start"])
            date.fromisoformat(cur["through"])
        except (KeyError, TypeError, ValueError):
            return False
        if started > opts.start or not set(opts.tiers) <= set(cur.get("tiers") or ()):
            return False
        return all(cur.get(k, False) or not getattr(opts, k) for k in ("bse", "nse", "market"))

    def plan(self, opts: BackfillOptions) -> tuple[list[tuple[date, date]], int]:
        """The chunks still to run, and how many the cursor lets this run skip."""
        all_chunks = chunks(opts.start, opts.end, opts.chunk_days)
        cur = None if opts.redo else self.cursor()
        if cur is None or not self._cursor_applies(cur, opts):
            return all_chunks, 0
        through = date.fromisoformat(cur["through"])
        todo = [c for c in all_chunks if c[1] > through]
        # a chunk that straddles the cursor restarts after it
        todo = [(max(c[0], through + timedelta(days=1)), c[1]) for c in todo]
        return todo, len(all_chunks) - len(todo)

    # -- guards ---------------------------------------------------------------------------------------
    def check_disk(self, opts: BackfillOptions) -> None:
        if opts.max_bytes:
            used = corpus_bytes(self.corpus_dir)
            if used >= opts.max_bytes:
                raise BackfillStop(f"corpus is {used / GB:.1f} GB, at the {opts.max_bytes / GB:.1f} GB budget "
                                   "(raise --max-gb, or narrow --tiers, to continue)")
        if opts.min_free_bytes:
            self.corpus_dir.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(self.corpus_dir).free
            if free < opts.min_free_bytes:
                raise BackfillStop(f"only {free / GB:.1f} GB free on the corpus volume "
                                   f"(floor {opts.min_free_bytes / GB:.1f} GB)")

    # -- steps (overridable in tests) ---------------------------------------------------------------
    def _tiers(self, opts: BackfillOptions):
        from govorders.pipeline.classify.triage import Tier

        return {Tier(t) for t in opts.tiers}

    def capture(self, first: date, last: date, opts: BackfillOptions, rep: BackfillReport) -> None:
        if opts.bse:
            if self.capturer is None or self.capturer.bse is None:
                raise BackfillStop("BSE capture is disabled in the settings (GOVORDERS_ENABLE_BSE)")
            from govorders.sources.http import CircuitOpen

            try:
                st = self.capturer.capture_bse(first, last, download=True, refresh_today=False,
                                               tiers=self._tiers(opts))
            except CircuitOpen as exc:
                raise BackfillStop(f"BSE stopped answering ({exc}); re-run later to continue") from exc
            rep.bse_days += st.days
            rep.downloads += st.downloads
            rep.failures += st.failures
            missing = [d for d in days_of(first, last) if not bse_day_complete(self.corpus_dir, d)]
            if missing:
                raise BackfillStop("BSE listing incomplete for " + ", ".join(d.isoformat() for d in missing)
                                   + "; re-run to retry")
        if opts.nse or opts.market:
            self._market().fetch(first, last, nse=True, bse=opts.market)

    def ingest(self, first: date, last: date, opts: BackfillOptions, rep: BackfillReport) -> None:
        from govorders.capture.corpus import Corpus
        from govorders.ingest import announcements as ia
        from govorders.ingest.companies import CompanyResolver

        if self._companies is None:
            self._companies = CompanyResolver(self.s)
        corpus, days = Corpus(self.corpus_dir), days_of(first, last)
        if opts.bse:
            keep = set(opts.store_tiers) if opts.store_tiers is not None else None
            rep.created += ia.ingest_bse_corpus(self.s, corpus, companies=self._companies, days=days,
                                                tiers=keep).created
        if opts.nse:
            rep.created += ia.ingest_nse_pr_corpus(self.s, corpus, companies=self._companies, days=days).created
        self.s.commit()
        if opts.market:
            self._market().load(first, last)

    def extract(self, first: date, last: date, opts: BackfillOptions, rep: BackfillReport) -> None:
        from govorders.enrich.fx import FxConverter
        from govorders.pipeline.runner import ExtractStage
        from govorders.sources.http import PoliteClient

        stage = ExtractStage(self.s, self.corpus_dir, fx=FxConverter(self.s, self.client or PoliteClient()),
                             ocr=self.ocr, tesseract_cmd=self.tesseract_cmd)
        st = stage.run(tiers=tuple(opts.tiers), days=(first, last))  # this chunk's filings only
        rep.extracted += st.announcements
        self.progress(f"  extract: {st}")

    def finish(self, opts: BackfillOptions, rep: BackfillReport) -> None:
        from govorders.pipeline.dedup.stage import DedupStage
        from govorders.pipeline.resolve.resolver import ResolveStage

        self.progress("resolving awarders ...")
        rep.finish["resolve"] = str(ResolveStage(self.s, threshold=self.threshold).run())
        self.s.commit()
        self.progress("deduplicating and enriching ...")
        rep.finish["dedup"] = DedupStage(self.s).run().as_dict()

    def _market(self):
        from govorders.market.load import MarketData

        return MarketData(self.s, self.corpus_dir, client=self.client, progress=self.progress)

    # -- the walk ------------------------------------------------------------------------------------
    def run(self, opts: BackfillOptions) -> BackfillReport:
        t0 = time.monotonic()
        rep = BackfillReport()
        todo, rep.chunks_skipped = self.plan(opts)
        cur = self.cursor()
        if rep.chunks_skipped:
            self.progress(f"resuming after {cur['through']} ({rep.chunks_skipped} chunk(s) already done)")
            rep.done_through = cur["through"]
        if todo and opts.market and opts.start == todo[0][0]:
            first = opts.start - timedelta(days=LOOKBACK_DAYS)
            self._market_lookback(first, opts.start - timedelta(days=1))
        total_days = sum((b - a).days + 1 for a, b in todo)
        walked = 0
        for i, (first, last) in enumerate(todo, 1):
            started = time.monotonic()
            try:
                self.check_disk(opts)
                self.capture(first, last, opts, rep)
            except BackfillStop as exc:
                rep.stopped = str(exc)
                self.progress(f"stopping before {first}: {exc}")
                break
            self.ingest(first, last, opts, rep)
            if opts.extract:
                self.extract(first, last, opts, rep)
            self._save_cursor(opts, last)
            rep.chunks_done += 1
            rep.done_through = last.isoformat()
            walked += (last - first).days + 1
            self.progress(f"chunk {i}/{len(todo)} {first}..{last} done in {(time.monotonic() - started) / 60:.1f} min"
                          f" ({100 * walked / max(1, total_days):.0f}% of the range)")
        if opts.finish and rep.chunks_done:
            self.finish(opts, rep)
        rep.seconds = time.monotonic() - t0
        return rep

    def _market_lookback(self, first: date, last: date) -> None:
        md = self._market()
        md.fetch(first, last, nse=True, bse=True)
        md.load(first, last)


def parse_tiers(value: str) -> tuple[str, ...]:
    tiers = tuple(t.strip() for t in value.split(",") if t.strip())
    bad = [t for t in tiers if t not in ALL_TIERS]
    if bad or not tiers:
        raise ValueError(f"tiers must be among {', '.join(ALL_TIERS)}; got {value!r}")
    return tiers
