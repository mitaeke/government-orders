"""The history walk (BSE's archive, newest days first): chunks, the time budget, the cursor, stops, market data
kept to the companies with orders, and what the cloud run publishes from it."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from govorders.backfill import Backfill, BackfillStop
from govorders.db.base import get_engine, init_db
from govorders.history import HISTORY_KEY, HistoryOptions, HistoryWalk, next_chunk, walk_state

TO = date(2026, 11, 7)


@pytest.fixture()
def session(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'h.db'}")
    init_db(eng)
    with Session(eng) as s:
        yield s


class FakeBackfill(Backfill):
    """Records the chunk steps; ``stop_at`` makes a day's listing fail; each chunk takes ``chunk_s`` of the clock."""

    def __init__(self, session, corpus_dir, clock, *, stop_at: date | None = None, chunk_s: float = 600.0):
        super().__init__(session, corpus_dir, progress=lambda _m: None)
        self.calls: list[tuple] = []
        self.stop_at = stop_at
        self.clock = clock
        self.chunk_s = chunk_s

    def check_disk(self, opts):
        pass

    def capture(self, first, last, opts, rep):
        if self.stop_at is not None and first <= self.stop_at <= last:
            raise BackfillStop(f"BSE listing incomplete for {self.stop_at}")
        assert opts.nse is False and opts.store_tiers == ("order", "hint")
        self.calls.append(("capture", first, last))
        self.clock.t += self.chunk_s

    def ingest(self, first, last, opts, rep):
        self.calls.append(("ingest", first, last))

    def extract(self, first, last, opts, rep):
        self.calls.append(("extract", first, last))

    def finish(self, opts, rep):
        self.calls.append(("finish",))
        rep.finish["dedup"] = {"events": 0}


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _walk(session, tmp_path, **kw):
    clock = Clock()
    bf = FakeBackfill(session, tmp_path / "corpus", clock, **kw)
    return HistoryWalk(session, tmp_path / "corpus", backfill=bf, clock=clock, progress=lambda _m: None), bf


def test_next_chunk_walks_back_from_the_newest_day_to_the_floor():
    opts = HistoryOptions(to=TO, floor=date(2026, 10, 25), chunk_days=7)
    assert next_chunk(None, opts) == (date(2026, 11, 1), TO)
    st = {"to": TO.isoformat(), "floor": "2026-10-25", "from": "2026-11-01"}
    assert next_chunk(st, opts) == (date(2026, 10, 25), date(2026, 10, 31))
    assert next_chunk({**st, "from": "2026-10-28"}, opts) == (date(2026, 10, 25), date(2026, 10, 27))  # stops at the floor
    assert next_chunk({**st, "from": "2026-10-25"}, opts) is None


def test_a_run_walks_back_within_its_budget_and_finishes_once(session, tmp_path):
    walk, bf = _walk(session, tmp_path)  # each chunk takes 10 minutes
    rep = walk.run(HistoryOptions(to=TO, floor=date(2026, 1, 1), budget_s=35 * 60, market=False))
    caps = [c for c in bf.calls if c[0] == "capture"]
    # 3 chunks fit (30 min, and 30 + 1.5 x 10 > 35 stops the 4th); newest first, no gaps
    assert caps == [("capture", TO - timedelta(days=6), TO), ("capture", TO - timedelta(days=13), TO - timedelta(days=7)),
                    ("capture", TO - timedelta(days=20), TO - timedelta(days=14))]
    assert bf.calls[-1] == ("finish",)
    st = walk_state(session)
    assert st["from"] == (TO - timedelta(days=20)).isoformat() and st["to"] == TO.isoformat()
    assert st["floor"] == "2026-01-01" and not st["complete"] and st["runs"] == 1
    assert rep.chunks == 3 and rep.days == 21 and rep.oldest == st["from"] and not rep.complete
    # the next run continues where this one stopped; the walk's newest day stays as it was set
    walk2, bf2 = _walk(session, tmp_path)
    walk2.run(HistoryOptions(to=date(2026, 12, 31), floor=date(2026, 1, 1), budget_s=5 * 60, market=False))
    assert next(c for c in bf2.calls if c[0] == "capture") == ("capture", TO - timedelta(days=27),
                                                                  TO - timedelta(days=21))
    assert walk_state(session)["to"] == TO.isoformat() and walk_state(session)["runs"] == 2


def test_the_walk_completes_at_its_floor_and_then_does_nothing(session, tmp_path):
    walk, bf = _walk(session, tmp_path, chunk_s=1)
    rep = walk.run(HistoryOptions(to=TO, floor=TO - timedelta(days=9), budget_s=3600, market=False))
    assert rep.complete and walk_state(session)["complete"] and walk_state(session)["from"] == (TO - timedelta(days=9)).isoformat()
    assert [c for c in bf.calls if c[0] == "capture"][-1] == ("capture", TO - timedelta(days=9), TO - timedelta(days=7))
    walk2, bf2 = _walk(session, tmp_path)
    rep2 = walk2.run(HistoryOptions(to=TO, floor=TO - timedelta(days=9), budget_s=3600, market=False))
    assert rep2.complete and rep2.chunks == 0 and bf2.calls == []  # no chunk, no finish


def test_a_failed_listing_stops_the_run_without_moving_the_cursor(session, tmp_path):
    walk, bf = _walk(session, tmp_path, stop_at=TO - timedelta(days=10))
    rep = walk.run(HistoryOptions(to=TO, floor=date(2026, 1, 1), budget_s=3600, market=False))
    assert rep.chunks == 1 and "incomplete" in rep.stopped
    assert walk_state(session)["from"] == (TO - timedelta(days=6)).isoformat()  # the failed chunk is retried next run
    assert ("finish",) in bf.calls  # what was read is still resolved and deduplicated


def test_market_data_is_kept_to_the_chunks_companies(session, tmp_path):
    from govorders.db.models import Announcement, Company, OrderItem

    co = Company(name="Acme Ltd", bse_scrip="500001")
    session.add(co)
    session.flush()
    a = Announcement(exchange="BSE", source="bse_api", exch_id="1", company_id=co.id, company_name="Acme Ltd",
                     subject="Award of Order", disseminated_at=None, ist_date=TO - timedelta(days=2), tier="order",
                     status="processed")
    session.add(a)
    session.flush()
    session.add(OrderItem(announcement_id=a.id, item_index=0, company_id=co.id))
    session.commit()

    class Market:
        def __init__(self):
            self.calls = []

        def fetch(self, lo, hi, *, nse, bse):
            self.calls.append(("fetch", lo, hi, nse, bse))

        def load(self, lo, hi, *, companies):
            self.calls.append(("load", lo, hi, frozenset(companies)))

    clock = Clock()
    bf = FakeBackfill(session, tmp_path / "corpus", clock)
    md = Market()
    walk = HistoryWalk(session, tmp_path / "corpus", backfill=bf, clock=clock, progress=lambda _m: None, market=md)
    walk.run(HistoryOptions(to=TO, floor=TO - timedelta(days=13), budget_s=3600))
    first, last = TO - timedelta(days=6), TO
    # both exchanges' files (BSE-only companies need BSE's), from 45 days before the chunk to 12 after
    assert md.calls[0] == ("fetch", first - timedelta(days=45), last + timedelta(days=12), True, True)
    assert md.calls[1] == ("load", first - timedelta(days=45), last + timedelta(days=12), frozenset({co.id}))
    assert len(md.calls) == 2  # the older chunk has no orders: no market data for it


def test_market_load_for_some_companies_leaves_the_others_rows(session, tmp_path):
    from govorders.db.models import Company, PriceDaily
    from govorders.market.files import DayFiles, PriceRow
    from govorders.market.load import MarketData, MarketStats

    a, b = Company(name="A Ltd", nse_symbol="AAA"), Company(name="B Ltd", nse_symbol="BBB")
    session.add_all([a, b])
    session.flush()
    day = date(2019, 9, 12)
    md = MarketData(session, tmp_path)
    nse_map = {"AAA": a.id, "BBB": b.id}
    f = DayFiles(day=day)
    f.prices = [PriceRow(exchange="NSE", key=k, isin=None, series="EQ", day=day, close=10.0, prev_close=9.0,
                         volume=1, turnover=1.0) for k in ("AAA", "BBB")]
    md._store(f, "NSE", nse_map, {}, MarketStats())
    f.prices = [PriceRow(exchange="NSE", key="AAA", isin=None, series="EQ", day=day, close=11.0, prev_close=10.0,
                         volume=1, turnover=1.0)]
    md._store(f, "NSE", {"AAA": a.id}, {}, MarketStats(), {a.id})
    rows = {r.company_id: r.close for r in session.query(PriceDaily)}
    assert rows == {a.id: 11.0, b.id: 10.0}


def test_old_nse_index_names_are_todays():
    from govorders.market.files import parse_nse_pr

    pd = (b"MKT,SERIES,SYMBOL,SECURITY,PREV_CL_PR,OPEN_PRICE,HIGH_PRICE,LOW_PRICE,CLOSE_PRICE,NET_TRDVAL,NET_TRDQTY\n"
          b"Y, , ,CNX 500,6500.0,,,,6504.5,,\n")
    f = parse_nse_pr(date(2015, 9, 10), {"Pd100915.csv": pd})
    assert [(i.name, i.close) for i in f.indices] == [("Nifty 500", 6504.5)]


def test_history_keeps_only_order_filings(session, tmp_path):
    """A history day stores the filings it reads, not every BSE announcement of the day."""
    from govorders.capture.corpus import Corpus
    from govorders.db.models import Announcement
    from govorders.ingest import announcements as ia
    from govorders.ingest.companies import CompanyResolver

    rows = [{"NEWSID": "1", "SCRIP_CD": "500001", "SLONGNAME": "Acme Ltd", "NEWSSUB": "Acme Ltd - 500001 - Award of Order",
             "CATEGORYNAME": "Company Update", "SUBCATNAME": "Award of Order / Receipt of Order",
             "DT_TM": "2019-09-12T10:00:00", "ATTACHMENTNAME": "a.pdf"},
            {"NEWSID": "2", "SCRIP_CD": "500001", "SLONGNAME": "Acme Ltd", "NEWSSUB": "Acme Ltd - 500001 - Board Meeting Intimation",
             "CATEGORYNAME": "Board Meeting", "DT_TM": "2019-09-12T11:00:00", "ATTACHMENTNAME": "b.pdf"}]
    docs = ia.DocumentIndex(session, Corpus(tmp_path / "c"))
    st = ia.ingest_bse_rows(session, rows, companies=CompanyResolver(session), docs=docs, tiers={"order", "hint"})
    assert st.created == 1 and [a.exch_id for a in session.query(Announcement)] == ["1"]


def test_an_old_filing_is_fetched_from_the_month_folder():
    from govorders.sources.bse import ATTACH_CORP, BseSource

    row = {"ATTACHMENTNAME": "x.pdf", "PDFFLAG": 2, "NEWS_DT": "2017-06-30T23:59:00", "DissemDT": "2017-07-01T00:00:05"}
    assert BseSource.attachment_urls(row)[:2] == [ATTACH_CORP + "2017/6/x.pdf", ATTACH_CORP + "2017/7/x.pdf"]
    assert BseSource.attachment_urls({"ATTACHMENTNAME": "y.pdf", "PDFFLAG": 0})[0].endswith("AttachLive/y.pdf")


def test_the_walk_state_key_is_its_own():
    # the nightly catch-up's cursor (backfill:cursor) and the history walk's are separate
    from govorders.backfill import CURSOR_KEY
    from govorders.history import MARKET_KEY

    assert len({HISTORY_KEY, CURSOR_KEY, MARKET_KEY}) == 3


def test_market_data_of_days_walked_before_is_read_again_within_its_share_of_the_budget(session, tmp_path,
                                                                                       monkeypatch):
    """A new version of the market data re-reads the days walked before, newest first from the live data's last
    day, with at most MARKET_SHARE of each run; the cursor carries on in the next run, and a version change
    starts it again."""
    import govorders.history as history
    from govorders.db.models import Announcement, Company, IngestState, OrderItem
    from govorders.pipeline.runner import PIPELINE_VERSION

    co = Company(name="Acme Ltd", bse_scrip="500001")
    session.add(co)
    session.flush()
    newest = TO + timedelta(days=40)  # the live data's last day
    until = TO - timedelta(days=99)  # the oldest day walked so far (the walk's floor here: it has nothing left)
    for i, day in enumerate(newest - timedelta(days=k) for k in range(0, 140, 9)):  # an order every 9 days
        a = Announcement(exchange="BSE", source="bse_api", exch_id=f"a{i}", company_id=co.id, company_name="Acme Ltd",
                         subject="Award of Order", ist_date=day, tier="order", status="processed",
                         pipeline_version=PIPELINE_VERSION)  # read with today's rules: nothing to read again
        session.add(a)
        session.flush()
        session.add(OrderItem(announcement_id=a.id, item_index=0, company_id=co.id))
    session.add(IngestState(key=HISTORY_KEY, value={"to": TO.isoformat(), "floor": until.isoformat(),
                                                    "from": until.isoformat(), "complete": True, "runs": 3}))
    session.commit()

    clock = Clock()

    class Market:  # each fetch takes 10 minutes of the clock
        def __init__(self):
            self.calls = []

        def fetch(self, lo, hi, *, nse, bse):
            assert nse and bse
            self.calls.append((lo, hi))
            clock.t += 600

        def load(self, lo, hi, *, companies):
            assert companies == {co.id}

    def run(md):
        bf = FakeBackfill(session, tmp_path / "corpus", clock)
        walk = HistoryWalk(session, tmp_path / "corpus", backfill=bf, clock=clock, progress=lambda _m: None, market=md)
        clock.t = 0.0
        rep = walk.run(HistoryOptions(to=TO, floor=until, budget_s=3600), newest=newest)
        return rep, bf

    md = Market()
    rep, bf = run(md)
    # 40% of an hour: blocks start at 0, 10 and 20 minutes; the fourth would start at 30 > 24
    assert len(md.calls) == 3 and rep.market_days == 3 * history.MARKET_BLOCK_DAYS and not rep.market_done
    first_block = newest - timedelta(days=history.MARKET_BLOCK_DAYS - 1)
    assert md.calls[0] == (first_block - timedelta(days=history.MARKET_BEFORE_DAYS),
                           newest + timedelta(days=history.MARKET_AFTER_DAYS))
    assert ("finish",) in bf.calls  # orders are enriched again with the new data, though no day was walked
    assert "market data re-read for 84 days" in rep.summary() and "(more next run)" in rep.summary()
    st = session.get(IngestState, history.MARKET_KEY).value
    assert st["version"] == history.MARKET_VERSION and st["until"] == until.isoformat() and not st["done"]
    assert st["next"] == (newest - timedelta(days=3 * history.MARKET_BLOCK_DAYS)).isoformat()

    md2 = Market()
    rep, _ = run(md2)  # the next run carries on where it stopped, down to the oldest day walked
    assert md2.calls[0][1] == date.fromisoformat(st["next"]) + timedelta(days=history.MARKET_AFTER_DAYS)
    assert rep.market_done and session.get(IngestState, history.MARKET_KEY).value["done"]

    md3 = Market()
    rep, bf = run(md3)  # done: nothing to read again, nothing to finish
    assert md3.calls == [] and rep.market_days == 0 and ("finish",) not in bf.calls

    monkeypatch.setattr(history, "MARKET_VERSION", history.MARKET_VERSION + 1)
    md4 = Market()
    run(md4)  # a new version starts again from the newest day
    assert md4.calls[0][1] == newest + timedelta(days=history.MARKET_AFTER_DAYS)


def test_filings_of_days_done_before_are_read_again_when_the_reading_rules_change(session, tmp_path, monkeypatch):
    """A new PIPELINE_VERSION re-reads (downloads, ingests, extracts) the days already done, newest first from the
    live data's last day, skipping days with nothing stale and stopping at REREAD_SHARE of the budget; the cursor
    carries on in the next run, and the next version starts again."""
    import govorders.history as history
    import govorders.pipeline.runner as runner
    from govorders.db.models import Announcement, Company, IngestState

    co = Company(name="Acme Ltd", bse_scrip="500001")
    session.add(co)
    session.flush()
    newest = TO + timedelta(days=40)
    until = TO - timedelta(days=99)
    stale_days = [newest - timedelta(days=k) for k in (0, 8, 15, 22, 29, 36, 43)]  # one stale filing a week
    fresh_day = newest - timedelta(days=60)  # already read with this version: its week is skipped
    for i, day in enumerate([*stale_days, fresh_day]):
        session.add(Announcement(exchange="BSE", source="bse_api", exch_id=f"r{i}", company_id=co.id,
                                 company_name="Acme Ltd", subject="Award of Order", ist_date=day, tier="order",
                                 status="processed", pipeline_version="old" if day != fresh_day else
                                 runner.PIPELINE_VERSION))
    session.add(IngestState(key=HISTORY_KEY, value={"to": TO.isoformat(), "floor": until.isoformat(),
                                                    "from": until.isoformat(), "complete": True, "runs": 3}))
    session.add(IngestState(key=history.MARKET_KEY, value={"version": history.MARKET_VERSION, "next": "2000-01-01",
                                                           "until": until.isoformat(), "done": True}))
    session.commit()

    def run():
        walk, bf = _walk(session, tmp_path)
        walk.clock.t = 0.0
        return walk.run(HistoryOptions(to=TO, floor=until, budget_s=3600), newest=newest), bf

    rep, bf = run()
    captured = [c for c in bf.calls if c[0] == "capture"]
    # 60% of an hour, 10 minutes a week with something stale: weeks start at 0, 10, 20 and 30 minutes
    assert len(captured) == 4 and captured[0] == ("capture", newest - timedelta(days=6), newest)
    assert [c[0] for c in bf.calls[:3]] == ["capture", "ingest", "extract"] and ("finish",) in bf.calls
    assert not rep.reread_done and "(more next run)" in rep.summary() and "read again" in rep.summary()
    st = session.get(IngestState, history.REREAD_KEY).value
    assert st["version"] == runner.PIPELINE_VERSION and st["next"] == (newest - timedelta(days=28)).isoformat()

    for a in session.query(Announcement).filter(Announcement.ist_date > newest - timedelta(days=28)):
        a.pipeline_version = runner.PIPELINE_VERSION  # what the extract step did
    session.commit()
    rep, bf = run()  # carries on; the week of the day already read is skipped without a download
    captured = [c for c in bf.calls if c[0] == "capture"]
    assert captured and all(not (first <= fresh_day <= last) for _c, first, last in captured)
    assert rep.reread_done and session.get(IngestState, history.REREAD_KEY).value["done"]

    rep, bf = run()  # done: nothing read again
    assert not [c for c in bf.calls if c[0] == "capture"] and rep.reread_days == 0

    monkeypatch.setattr(runner, "PIPELINE_VERSION", "next")
    rep, bf = run()  # new rules: from the newest day again
    assert next(c for c in bf.calls if c[0] == "capture") == ("capture", newest - timedelta(days=6), newest)


def test_filings_are_read_again_from_yesterday_never_today(session, tmp_path, monkeypatch):
    """BSE's listing of the current day is never complete, so a re-read that began on it would stop at once, run
    after run: the re-read starts the day before, whatever day the live data reaches."""
    import govorders.capture.runner as capture_runner
    import govorders.history as history
    from govorders.db.models import Announcement, Company, IngestState

    newest = TO + timedelta(days=10)
    until = TO - timedelta(days=20)
    co = Company(name="Acme Ltd", bse_scrip="500001")
    session.add(co)
    session.flush()
    session.add(Announcement(exchange="BSE", source="bse_api", exch_id="t1", company_id=co.id, company_name="Acme Ltd",
                             subject="Award of Order", ist_date=newest - timedelta(days=2), tier="order",
                             status="processed", pipeline_version="old"))
    session.add(IngestState(key=HISTORY_KEY, value={"to": TO.isoformat(), "floor": until.isoformat(),
                                                    "from": until.isoformat(), "complete": True, "runs": 1}))
    session.add(IngestState(key=history.MARKET_KEY, value={"version": history.MARKET_VERSION, "next": "2000-01-01",
                                                           "until": until.isoformat(), "done": True}))
    session.commit()
    monkeypatch.setattr(capture_runner, "today_ist", lambda: newest)
    walk, bf = _walk(session, tmp_path)
    walk.run(HistoryOptions(to=TO, floor=until, budget_s=3600), newest=newest)
    captured = [c for c in bf.calls if c[0] == "capture"]
    yesterday = newest - timedelta(days=1)
    assert captured[0] == ("capture", yesterday - timedelta(days=history.REREAD_BLOCK_DAYS - 1), yesterday)


def test_the_annual_results_the_orders_need_are_read_in_a_history_run(session, tmp_path):
    """Before walking on, a run reads the annual results its orders need (govorders.fundamentals) within its share
    of the budget, then rebuilds the orders so they are measured against them."""
    import json
    from types import SimpleNamespace

    from sqlalchemy import select

    import govorders.history as history
    from govorders.db.models import AnnualResult, Company, IngestState, OrderEvent

    until = TO - timedelta(days=10)
    session.add(IngestState(key=HISTORY_KEY, value={"to": TO.isoformat(), "floor": until.isoformat(),
                                                    "from": until.isoformat(), "complete": True, "runs": 2}))
    session.add(IngestState(key=history.MARKET_KEY, value={"version": history.MARKET_VERSION, "next": "2000-01-01",
                                                           "until": until.isoformat(), "done": True}))
    c = Company(name="Acme Ltd", bse_scrip=500001)
    session.add(c)
    session.flush()
    session.add(OrderEvent(key="e1", company_id=c.id, company_name="Acme Ltd", ist_date=TO, fy="FY27", fy_q="FY27-Q3",
                           needs_review=False, value_basis="exact", value_inr_min=10**8, value_inr_max=10**8,
                           value_inr_sort=10**8, amount="100000000", currency="INR"))
    session.commit()
    rows = [("Type", "Audited"), ("Date Begin", "01-Apr-25"), ("Date End", "31-Mar-26"),
            ("Net Sales/Revenue From Operations", "1000.00"), ("Other Income", "0.00"), ("Total Income", "1000.00")]
    year = json.dumps({"table1": [{"fld_desc": d, "Value": v} for d, v in rows]})

    class Bse:
        def results_summary(self, scrip):
            return json.dumps({"resultinS": [{"LFY": "https://x/results.aspx?qtr=129.50"}]})

        def results_period(self, scrip, code, *, consolidated):
            return "" if consolidated else year

    walk, bf = _walk(session, tmp_path)
    bf.capturer = SimpleNamespace(bse=Bse())
    rep = walk.run(HistoryOptions(to=TO, floor=until, budget_s=3600))
    assert rep.fund_years == 1 and ("finish",) in bf.calls
    assert "Annual results of 1 companies: 1 years read (1 used" in rep.summary()
    assert session.scalar(select(AnnualResult.revenue_inr)) == 1_000_000_000
