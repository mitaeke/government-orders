"""The scheduler worker: catch-up dates, job bookkeeping, incremental BSE listing, schedule and lock."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from govorders.capture.corpus import Corpus
from govorders.capture.runner import Capturer, today_ist
from govorders.config import Settings
from govorders.db.base import get_engine, init_db
from govorders.db.models import IngestState
from govorders.sources.bse import BsePage
from govorders.worker import Worker, WorkerConfig, catchup_start, single_instance

Y = date(2026, 12, 9)


def test_catchup_starts_after_the_cursor_and_caps_long_gaps():
    assert catchup_start(None, Y, 14) == (Y - timedelta(days=1), None)
    assert catchup_start({"through": "2026-12-06"}, Y, 14) == (date(2026, 12, 7), None)
    assert catchup_start({"through": Y.isoformat()}, Y, 14) == (Y, None)
    start, warning = catchup_start({"through": "2026-10-01"}, Y, 14)
    assert start == date(2026, 11, 26)
    assert "govorders backfill --from 2026-10-02 --to 2026-11-25" in warning


@pytest.fixture()
def worker(tmp_path):
    url = f"sqlite:///{tmp_path / 'w.db'}"
    eng = get_engine(url)
    init_db(eng)
    settings = Settings(corpus_dir=tmp_path / "corpus", var_dir=tmp_path, db_url=url, enable_ocr=False)

    class NoSources:
        bse = None
        nse = None

    return Worker(WorkerConfig(), session_factory=lambda: Session(eng), capturer_factory=NoSources,
                  settings=settings), eng


def test_a_job_records_its_outcome_and_failures_never_escape(worker, monkeypatch):
    w, eng = worker
    assert w.run_job("poll")  # nothing to fetch: ingest and extract find nothing, no dedup
    with Session(eng) as s:
        st = s.get(IngestState, "worker:poll").value
    assert st["ok"] and st["runs"] == 1 and "0 new filings" in st["summary"] and "events" not in st["summary"]

    def boom():
        raise ConnectionError("BSE unreachable")

    monkeypatch.setattr(w, "poll", boom)
    assert w.run_job("poll") is False
    with Session(eng) as s:
        st = s.get(IngestState, "worker:poll").value
    assert not st["ok"] and st["runs"] == 2 and st["failures"] == 1
    assert "ConnectionError" in st["summary"] and "BSE unreachable" in st["last_error"]
    assert st["last_ok"] is not None  # the earlier success is kept


def test_the_schedule_polls_by_day_and_night_and_catches_up_nightly(worker):
    w, _ = worker
    jobs = {j.id: j for j in w.scheduler().get_jobs()}
    assert set(jobs) == {"poll_day", "poll_night", "nightly"}
    assert "*/5" in str(jobs["poll_day"].trigger) and "7-23" in str(jobs["poll_day"].trigger)
    assert "hour='2'" in str(jobs["nightly"].trigger) and "Asia/Kolkata" in str(jobs["nightly"].trigger.timezone)


def test_a_second_worker_does_not_start(tmp_path):
    with single_instance(tmp_path / "worker.lock"), pytest.raises(RuntimeError, match="another worker"), \
            single_instance(tmp_path / "worker.lock"):
        pass


# -- today's BSE listing is read incrementally ---------------------------------------------------------
class PagedBse:
    def __init__(self, pages: list[list[str]]):
        self.pages = pages
        self.requested = 0

    def iter_pages(self, d0, d1):
        total = sum(len(p) for p in self.pages)
        for i, ids in enumerate(self.pages, 1):
            self.requested += 1
            yield i, BsePage(rows=[{"NEWSID": x, "DT_TM": f"2026-12-10T10:00:{int(x):02d}"} for x in ids], total=total, raw=b"")


def test_today_is_listed_newest_first_until_a_page_brings_nothing_new(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    t = today_ist()
    corpus.write_raw(f"bse/ann/{t.isoformat()}.json", json.dumps(
        {"date": t.isoformat(), "total": 3, "pages": 1, "complete": False,
         "rows": [{"NEWSID": x, "DT_TM": f"2026-12-10T10:00:{int(x):02d}"} for x in ("3", "2", "1")]}))
    bse = PagedBse([["5", "4", "3"], ["2", "1"], ["0"]])
    rows = Capturer(corpus, bse, None, progress=lambda _m: None).bse_day(t, refresh=True, incremental=True)
    assert bse.requested == 2  # the second page held only known rows
    assert [r["NEWSID"] for r in rows] == ["5", "4", "3", "2", "1"]

    full = PagedBse([["5", "4", "3"], ["2", "1"], ["0"]])
    rows = Capturer(corpus, full, None, progress=lambda _m: None).bse_day(t, refresh=True)
    assert full.requested == 3 and len(rows) == 6  # a full listing reads every page
