"""Historical orders: BSE's archive, walked back from the day before the first day the live data holds to a
floor (1 April 2015 by default: the start of FY 2015-16, just before SEBI's listing rules made order
disclosures a defined category, and before most of today's flagship schemes began), newest day first.  Each
scheduled run adds the next stretch of the past, so the most recent history fills first; the walk ends at the
floor.

Each chunk of days runs the same steps as :mod:`govorders.backfill`, on BSE only:

1. every announcement of each day is listed, and the documents of the filings whose subject or headline names
   an order (triage tiers ``order`` and ``hint``) are downloaded and read.  General updates (tier ``generic``)
   are left out of history: in the live data about 2% of orders came from them, and reading them would make
   the walk about ten times longer;
2. the days are ingested and the new filings read;
3. market data around the chunk: NSE's and BSE's daily files from 45 days before it to 12 days after (open,
   high, low and close, NSE's price-band hits, index levels, and market caps where NSE's files carry them,
   from 2024), kept only for the companies with orders in the chunk, so years of history stay small.

When the market data a walk keeps changes (``MARKET_VERSION``), each run first re-reads the market files of the
days already walked, newest first, with at most ``MARKET_SHARE`` of its time (cursor ``history:market``).  When the
rules that read filings change (``PIPELINE_VERSION``), each run then downloads and reads again the filings of the days
already done, newest first from the live data's last day, until ``REREAD_SHARE`` of its time is spent (cursor
``history:reread``): the cloud keeps documents for two days, so without this a fix would never reach the past.

NSE's documents of past days cannot be fetched (its archive keeps the text of announcements, not the files),
so an order filed only on NSE is not in history.  The cursor (``ingest_state`` key ``history:walk``) records
the oldest day done; a failed listing stops the run before that chunk, and the next run retries it.  A run
stops starting chunks when its time budget is spent, then awarders are resolved and orders deduplicated (and
enriched) once, over the whole database.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import distinct, select
from sqlalchemy.orm import Session

from govorders.db.models import Announcement, IngestState, OrderItem

log = logging.getLogger(__name__)

HISTORY_KEY = "history:walk"
MARKET_KEY = "history:market"
FLOOR = date(2015, 4, 1)
TIERS = ("order", "hint")
MARKET_BEFORE_DAYS = 45  # the volume baseline (20 sessions) and the five sessions before the news
MARKET_AFTER_DAYS = 12  # T0 to T+5, with holidays
# 1: NSE's files only, closes; 2: NSE's and BSE's files (BSE-only companies), open/high/low, price-band hits
MARKET_VERSION = 2
MARKET_BLOCK_DAYS = 28  # days of orders re-read at a time
MARKET_SHARE = 0.4  # of a run's time budget, at most, for re-reading days walked before
REREAD_KEY = "history:reread"
REREAD_BLOCK_DAYS = 7  # days of filings downloaded and read again at a time
REREAD_SHARE = 0.6  # of a run's time budget (counted from its start, the market re-read included), at most
FUND_SHARE = 0.75  # likewise for the annual results the orders need (govorders.fundamentals)
FIN_SHARE = 0.85  # likewise for the companies' TTM and balance sheets from their results (govorders.financials)
FIN_MIN_SHARE = 0.25  # but at least this share of the budget while companies are left (the Order book page needs them)


@dataclass
class HistoryOptions:
    to: date  # the newest day of the walk (fixed when the walk starts)
    floor: date = FLOOR
    chunk_days: int = 7
    budget_s: float = 4 * 3600.0  # stop starting chunks after this long
    tiers: tuple[str, ...] = TIERS
    market: bool = True
    finish: bool = True  # resolve + dedup (+ enrich) when the run ends


@dataclass
class HistoryReport:
    chunks: int = 0
    days: int = 0
    downloads: int = 0
    failures: int = 0
    created: int = 0
    extracted: int = 0
    oldest: str | None = None  # the oldest day the walk has done, after this run
    market_days: int = 0  # days walked before whose market files were read again
    market_done: bool = True  # every day walked has its market data at MARKET_VERSION
    reread_days: int = 0  # days whose filings were downloaded and read again with this version's rules
    reread_filings: int = 0
    reread_done: bool = True  # every filing of the days walked has been read with this version's rules
    fund_years: int = 0  # company-years of annual results read
    fund_left: int = 0  # company-years the orders need that are still to be read
    fund: str | None = None
    fin_companies: int = 0  # companies whose latest financials were read
    fin_left: int = 0
    fin: str | None = None
    complete: bool = False
    stopped: str | None = None
    finish: dict = field(default_factory=dict)
    seconds: float = 0.0

    def summary(self) -> str:
        parts = [f"history: {self.days} days in {self.chunks} chunks back to {self.oldest or '-'}",
                 f"downloads={self.downloads} failures={self.failures} new_filings={self.created} "
                 f"extracted={self.extracted} in {self.seconds / 60:.1f} min"]
        if self.market_days or not self.market_done:
            parts.append(f"market data re-read for {self.market_days} days walked before"
                         + ("" if self.market_done else " (more next run)"))
        if self.reread_days or not self.reread_done:
            parts.append(f"{self.reread_filings} filings of {self.reread_days} days read again with the current rules"
                         + ("" if self.reread_done else " (more next run)"))
        if self.fund:
            parts.append(self.fund)
        if self.fin:
            parts.append(self.fin)
        if self.complete:
            parts.append("the walk is complete")
        if self.stopped:
            parts.append(f"STOPPED: {self.stopped}")
        return "; ".join(parts)


def walk_state(s: Session) -> dict | None:
    row = s.get(IngestState, HISTORY_KEY)
    return dict(row.value) if row is not None and row.value else None


def next_chunk(state: dict | None, opts: HistoryOptions) -> tuple[date, date] | None:
    """The next days to walk, newest first, or None when the walk has reached its floor."""
    floor = date.fromisoformat(state["floor"]) if state else opts.floor
    oldest = date.fromisoformat(state["from"]) if state and state.get("from") else None
    last = (oldest - timedelta(days=1)) if oldest else (date.fromisoformat(state["to"]) if state else opts.to)
    if last < floor:
        return None
    return max(floor, last - timedelta(days=opts.chunk_days - 1)), last


class HistoryWalk:
    def __init__(self, session: Session, corpus_dir: Path, *, capturer=None, client=None, ocr: bool = True,
                 tesseract_cmd: str | None = None, threshold: float = 24.0,
                 progress: Callable[[str], None] | None = None, clock: Callable[[], float] = time.monotonic,
                 backfill=None, market=None) -> None:
        from govorders.backfill import Backfill

        self.s = session
        self.corpus_dir = Path(corpus_dir)
        self.client = client
        self.progress = progress or log.info
        self.clock = clock
        self.bf = backfill or Backfill(session, corpus_dir, capturer=capturer, client=client, ocr=ocr,
                                       tesseract_cmd=tesseract_cmd, threshold=threshold, progress=self.progress)
        self._market = market

    # -- the cursor ---------------------------------------------------------------------------------------
    def state(self) -> dict | None:
        return walk_state(self.s)

    def _save(self, opts: HistoryOptions, oldest: date, *, runs_delta: int = 0) -> dict:
        row = self.s.get(IngestState, HISTORY_KEY)
        if row is None:
            row = IngestState(key=HISTORY_KEY)
            self.s.add(row)
        prev = dict(row.value or {})
        now = datetime.now(UTC).isoformat(timespec="seconds")
        value = {
            "to": prev.get("to") or opts.to.isoformat(),
            "floor": prev.get("floor") or opts.floor.isoformat(),
            "from": oldest.isoformat(),
            "tiers": sorted(prev.get("tiers") or opts.tiers),
            "market": bool(prev.get("market", opts.market)),
            "started_at": prev.get("started_at") or now,
            "updated_at": now,
            "runs": int(prev.get("runs") or 0) + runs_delta,
        }
        value["complete"] = value["from"] <= value["floor"]
        row.value = value
        row.updated_at = datetime.now(UTC)
        self.s.commit()
        return value

    # -- the steps ----------------------------------------------------------------------------------------
    def market(self):
        if self._market is None:
            from govorders.market.load import MarketData

            self._market = MarketData(self.s, self.corpus_dir, client=self.client, progress=self.progress)
        return self._market

    def companies_with_orders(self, first: date, last: date) -> set[int]:
        """Companies with an order read from these days' filings (accepted or held)."""
        q = (select(distinct(OrderItem.company_id)).join(Announcement, Announcement.id == OrderItem.announcement_id)
             .where(Announcement.ist_date >= first, Announcement.ist_date <= last, OrderItem.company_id.is_not(None)))
        return {cid for (cid,) in self.s.execute(q)}

    def chunk(self, first: date, last: date, opts: HistoryOptions, rep: HistoryReport) -> None:
        from govorders.backfill import BackfillOptions, BackfillReport

        bopts = BackfillOptions(start=first, end=last, chunk_days=opts.chunk_days, tiers=tuple(opts.tiers),
                                bse=True, nse=False, market=False, extract=True, finish=False,
                                store_tiers=tuple(opts.tiers))
        brep = BackfillReport()
        self.bf.check_disk(bopts)
        self.bf.capture(first, last, bopts, brep)  # raises BackfillStop when a day's listing is incomplete
        self.bf.ingest(first, last, bopts, brep)
        self.bf.extract(first, last, bopts, brep)
        rep.downloads += brep.downloads
        rep.failures += brep.failures
        rep.created += brep.created
        rep.extracted += brep.extracted
        if opts.market:
            self.market_days(first, last)

    def market_days(self, first: date, last: date) -> None:
        """Both exchanges' daily files around these days, for the companies with orders on them."""
        cids = self.companies_with_orders(first, last)
        if cids:
            lo, hi = first - timedelta(days=MARKET_BEFORE_DAYS), last + timedelta(days=MARKET_AFTER_DAYS)
            md = self.market()
            md.fetch(lo, hi, nse=True, bse=True)
            md.load(lo, hi, companies=cids)

    def market_backfill(self, opts: HistoryOptions, rep: HistoryReport, t0: float, *, newest: date) -> None:
        """Re-read the market files of the days walked before this version of the market data, newest first
        (from ``newest``, the live data's last day included), with at most MARKET_SHARE of the run's time."""
        walk = self.state()
        if not opts.market or not walk or not walk.get("from"):
            return
        row = self.s.get(IngestState, MARKET_KEY)
        st = dict(row.value) if row is not None and row.value else {}
        if st.get("version") != MARKET_VERSION:
            st = {"version": MARKET_VERSION, "next": newest.isoformat(), "until": walk["from"], "done": False}
            self._save_market(st)
        nxt, until = date.fromisoformat(st["next"]), date.fromisoformat(st["until"])
        while not st.get("done") and nxt >= until:
            if self.clock() - t0 > opts.budget_s * MARKET_SHARE:
                break
            first = max(until, nxt - timedelta(days=MARKET_BLOCK_DAYS - 1))
            self.market_days(first, nxt)
            rep.market_days += (nxt - first).days + 1
            nxt = first - timedelta(days=1)
            st["next"] = nxt.isoformat()
            st["done"] = nxt < until
            self._save_market(st)
        rep.market_done = bool(st.get("done"))
        if rep.market_days:
            self.progress(f"history: market data re-read back to {st['next']}"
                          + (" (done)" if st.get("done") else ""))

    def _save_market(self, st: dict, key: str = MARKET_KEY) -> None:
        row = self.s.get(IngestState, key)
        if row is None:
            row = IngestState(key=key)
            self.s.add(row)
        row.value = dict(st)
        row.updated_at = datetime.now(UTC)
        self.s.commit()

    def stale_filings(self, first: date, last: date, tiers: tuple[str, ...]) -> int:
        """Filings of these days read by an earlier version of the reading rules (or never read)."""
        from sqlalchemy import func, or_

        from govorders.pipeline.runner import PIPELINE_VERSION

        return self.s.scalar(select(func.count()).select_from(Announcement).where(
            Announcement.exchange == "BSE", Announcement.ist_date >= first, Announcement.ist_date <= last,
            Announcement.tier.in_(tiers), or_(Announcement.pipeline_version.is_(None),
                                              Announcement.pipeline_version != PIPELINE_VERSION))) or 0

    def reread_backfill(self, opts: HistoryOptions, rep: HistoryReport, t0: float, *, newest: date) -> None:
        """When the reading rules change (``PIPELINE_VERSION``), download and read again the filings of the days
        already done, newest first from ``newest`` (the live data's last day), until REREAD_SHARE of the run's
        budget is spent (cursor ``history:reread``).  A machine that keeps documents for two days could otherwise
        never apply a fix to the past: a filing whose file is gone keeps its earlier reading."""
        from govorders.backfill import BackfillOptions, BackfillReport, BackfillStop
        from govorders.capture.runner import today_ist
        from govorders.pipeline.runner import PIPELINE_VERSION

        walk = self.state()
        if not walk or not walk.get("from"):
            return
        # today's BSE listing is never complete (its capture would stop the re-read at once): from yesterday back
        newest = min(newest, today_ist() - timedelta(days=1))
        row = self.s.get(IngestState, REREAD_KEY)
        st = dict(row.value) if row is not None and row.value else {}
        if st.get("version") != PIPELINE_VERSION:
            st = {"version": PIPELINE_VERSION, "next": newest.isoformat(), "until": walk["from"], "done": False}
            self._save_market(st, REREAD_KEY)
        nxt, until = date.fromisoformat(st["next"]), date.fromisoformat(st["until"])
        tiers = tuple(opts.tiers)
        while not st.get("done") and nxt >= until:
            if self.clock() - t0 > opts.budget_s * REREAD_SHARE:
                break
            first = max(until, nxt - timedelta(days=REREAD_BLOCK_DAYS - 1))
            if self.stale_filings(first, nxt, tiers):
                bopts = BackfillOptions(start=first, end=nxt, chunk_days=REREAD_BLOCK_DAYS, tiers=tiers, bse=True,
                                        nse=False, market=False, extract=True, finish=False, store_tiers=tiers)
                brep = BackfillReport()
                try:
                    self.bf.check_disk(bopts)
                    self.bf.capture(first, nxt, bopts, brep)
                except BackfillStop as exc:
                    self.progress(f"history: reading {first}..{nxt} again stopped: {exc}")
                    break
                self.bf.ingest(first, nxt, bopts, brep)
                self.bf.extract(first, nxt, bopts, brep)
                rep.reread_filings += brep.extracted
                rep.reread_days += (nxt - first).days + 1
            nxt = first - timedelta(days=1)
            st["next"] = nxt.isoformat()
            st["done"] = nxt < until
            self._save_market(st, REREAD_KEY)
        rep.reread_done = bool(st.get("done"))
        if rep.reread_days:
            self.progress(f"history: filings read again back to {st['next']}" + (" (done)" if st.get("done") else ""))

    def fundamentals_backfill(self, opts: HistoryOptions, rep: HistoryReport, t0: float) -> None:
        """The annual results the orders need (govorders.fundamentals), newest orders' companies first, until
        FUND_SHARE of the run's budget is spent (counted from its start)."""
        from govorders.fundamentals import Fundamentals

        bse = getattr(getattr(self.bf, "capturer", None), "bse", None)
        budget = opts.budget_s * FUND_SHARE - (self.clock() - t0)
        if bse is None or budget <= 0:
            return
        fr = Fundamentals(self.s, bse, clock=self.clock).run(budget)
        rep.fund_years, rep.fund_left = fr.years, fr.left
        if fr.years or fr.left:
            rep.fund = fr.summary()
            self.progress(f"history: {fr.summary()}")

    def financials_backfill(self, opts: HistoryOptions, rep: HistoryReport, t0: float) -> None:
        """The companies' latest financials (govorders.financials), newest orders' companies first, until FIN_SHARE
        of the run's budget is spent (counted from its start), and for at least FIN_MIN_SHARE of it while companies
        are left."""
        from govorders.financials import Financials

        bse = getattr(getattr(self.bf, "capturer", None), "bse", None)
        budget = max(opts.budget_s * FIN_SHARE - (self.clock() - t0), opts.budget_s * FIN_MIN_SHARE)
        if bse is None:
            return
        try:
            fr = Financials(self.s, bse, clock=self.clock).run(budget)
        except Exception as exc:  # the walk goes on without them; the run's summary says so
            log.exception("history: the financials could not be read")
            self.s.rollback()
            rep.fin = f"financials could not be read ({type(exc).__name__}: {exc})"[:300]
            return
        rep.fin_companies, rep.fin_left = fr.companies, fr.left
        if fr.companies or fr.left or fr.stopped:
            rep.fin = fr.summary()
            self.progress(f"history: {fr.summary()}")

    # -- the run --------------------------------------------------------------------------------------------
    def run(self, opts: HistoryOptions, *, newest: date | None = None) -> HistoryReport:
        """``newest``: the live data's last day, where re-reading the market data of days walked before starts
        (the days after the walk's own share its windows); the walk's newest day when not given."""
        from govorders.backfill import BackfillStop

        t0 = self.clock()
        rep = HistoryReport()
        state = self.state()
        if state is None:
            self.progress(f"history: a new walk back from {opts.to} to {opts.floor}")
        self.market_backfill(opts, rep, t0, newest=newest or opts.to)
        self.reread_backfill(opts, rep, t0, newest=newest or opts.to)
        self.fundamentals_backfill(opts, rep, t0)
        self.financials_backfill(opts, rep, t0)
        longest = 0.0
        while True:
            nxt = next_chunk(state, opts)
            if nxt is None:
                rep.complete = True
                break
            spent = self.clock() - t0
            if rep.chunks and spent + longest * 1.5 > opts.budget_s:
                self.progress(f"history: time budget spent ({spent / 60:.0f} min); continuing next run")
                break
            first, last = nxt
            started = self.clock()
            try:
                self.chunk(first, last, opts, rep)
            except BackfillStop as exc:
                rep.stopped = str(exc)
                self.progress(f"history: stopping before {first}..{last}: {exc}")
                break
            state = self._save(opts, first)
            rep.chunks += 1
            rep.days += (last - first).days + 1
            took = self.clock() - started
            longest = max(longest, took)
            self.progress(f"history: {first}..{last} done in {took / 60:.1f} min")
        state = self._save(opts, date.fromisoformat(state["from"]), runs_delta=1) if state and state.get("from") \
            else state
        rep.oldest = state.get("from") if state else None
        rep.complete = bool(state and state.get("complete"))
        if opts.finish and (rep.chunks or rep.market_days or rep.reread_days or rep.fund_years or rep.fin_companies):
            from govorders.backfill import BackfillOptions, BackfillReport

            brep = BackfillReport()
            self.bf.finish(BackfillOptions(start=opts.floor, end=opts.to), brep)
            rep.finish = brep.finish
        rep.seconds = self.clock() - t0
        return rep


__all__ = ["FLOOR", "HISTORY_KEY", "MARKET_KEY", "MARKET_VERSION", "REREAD_KEY", "HistoryOptions", "HistoryReport",
           "HistoryWalk", "next_chunk", "walk_state"]
