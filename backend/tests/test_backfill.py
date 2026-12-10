"""The resumable backfill: chunking, the saved cursor, the stop conditions and tier-filtered capture."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from govorders.backfill import CURSOR_KEY, Backfill, BackfillOptions, BackfillStop, chunks, parse_tiers
from govorders.capture.corpus import Corpus
from govorders.capture.runner import Capturer, CaptureStats
from govorders.db.base import get_engine, init_db
from govorders.db.models import IngestState
from govorders.pipeline.classify.triage import Tier

D = date(2024, 1, 1)


@pytest.fixture()
def session(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'bf.db'}")
    init_db(eng)
    with Session(eng) as s:
        yield s


class Recorder(Backfill):
    """Records the steps instead of fetching; ``stop_at`` makes capture refuse that chunk."""

    def __init__(self, session, corpus_dir, stop_at: date | None = None):
        super().__init__(session, corpus_dir, progress=lambda _m: None)
        self.calls: list[tuple] = []
        self.stop_at = stop_at

    def capture(self, first, last, opts, rep):
        if self.stop_at is not None and first <= self.stop_at <= last:
            raise BackfillStop(f"listing failed for {self.stop_at}")
        self.calls.append(("capture", first, last))

    def ingest(self, first, last, opts, rep):
        self.calls.append(("ingest", first, last))

    def extract(self, first, last, opts, rep):
        self.calls.append(("extract", first, last))

    def finish(self, opts, rep):
        self.calls.append(("finish",))

    def _market_lookback(self, first, last):
        self.calls.append(("lookback", first, last))


def _opts(**kw) -> BackfillOptions:
    base = dict(start=D, end=D + timedelta(days=20), chunk_days=7, min_free_bytes=0, market=False)
    base.update(kw)
    return BackfillOptions(**base)


def test_chunks_cover_the_range_oldest_first_without_gaps():
    cs = chunks(D, D + timedelta(days=15), 7)
    assert cs == [(D, D + timedelta(days=6)), (D + timedelta(days=7), D + timedelta(days=13)),
                  (D + timedelta(days=14), D + timedelta(days=15))]
    assert chunks(D, D, 7) == [(D, D)]
    with pytest.raises(ValueError):
        chunks(D, D, 0)


def test_parse_tiers():
    assert parse_tiers("order, hint") == ("order", "hint")
    for bad in ("", "order,skip"):
        with pytest.raises(ValueError):
            parse_tiers(bad)


def test_a_run_walks_every_chunk_saves_progress_and_finishes_once(session, tmp_path):
    job = Recorder(session, tmp_path / "corpus")
    rep = job.run(_opts())
    assert rep.chunks_done == 3 and rep.stopped is None
    assert [c[0] for c in job.calls] == ["capture", "ingest", "extract"] * 3 + ["finish"]
    assert [c[1] for c in job.calls if c[0] == "extract"] == [D, D + timedelta(days=7), D + timedelta(days=14)]
    cur = session.get(IngestState, CURSOR_KEY).value
    assert cur["start"] == "2024-01-01" and cur["through"] == "2024-01-21"


def test_an_interrupted_walk_resumes_after_the_last_finished_chunk(session, tmp_path):
    first = Recorder(session, tmp_path / "corpus", stop_at=D + timedelta(days=15))
    rep = first.run(_opts())
    assert rep.chunks_done == 2 and "listing failed" in rep.stopped
    assert session.get(IngestState, CURSOR_KEY).value["through"] == "2024-01-14"
    assert ("finish",) in first.calls  # what was ingested is still resolved and deduplicated

    again = Recorder(session, tmp_path / "corpus")
    rep = again.run(_opts())
    assert rep.chunks_skipped == 2 and rep.chunks_done == 1
    assert again.calls[0] == ("capture", D + timedelta(days=14), D + timedelta(days=20))
    assert session.get(IngestState, CURSOR_KEY).value["start"] == "2024-01-01"


def test_a_chunk_straddling_the_cursor_restarts_after_it(session, tmp_path):
    Recorder(session, tmp_path / "corpus").run(_opts(end=D + timedelta(days=9), chunk_days=5))
    job = Recorder(session, tmp_path / "corpus")
    job.run(_opts(chunk_days=7))  # chunk 2 (days 8-14) straddles the cursor (day 10)
    assert job.calls[0] == ("capture", D + timedelta(days=10), D + timedelta(days=13))


def test_the_cursor_does_not_apply_to_an_earlier_start_new_tiers_or_redo(session, tmp_path):
    base = {"tiers": ("order", "hint")}
    for kw in ({"start": D - timedelta(days=7)}, {"tiers": ("order", "hint", "generic")}, {"redo": True}):
        session.query(IngestState).delete()
        Recorder(session, tmp_path / "corpus").run(_opts(**base))  # the stored walk: order and hint, from D
        job = Recorder(session, tmp_path / "corpus")
        rep = job.run(_opts(**{**base, **kw}))
        assert rep.chunks_skipped == 0, kw
        assert job.calls[0][1] == kw.get("start", D), kw


def test_a_run_after_a_gap_does_not_claim_the_gap(session, tmp_path):
    Recorder(session, tmp_path / "corpus").run(_opts(end=D + timedelta(days=6)))
    later = D + timedelta(days=30)
    Recorder(session, tmp_path / "corpus").run(_opts(start=later, end=later + timedelta(days=6)))
    cur = session.get(IngestState, CURSOR_KEY).value
    assert cur["start"] == later.isoformat()  # days 8-29 were never walked


def test_the_disk_budget_stops_the_walk_before_capturing(session, tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "blob.pdf").write_bytes(b"x" * 4096)
    job = Recorder(session, corpus)
    rep = job.run(_opts(max_bytes=1024))
    assert rep.chunks_done == 0 and "budget" in rep.stopped
    assert job.calls == [] and session.get(IngestState, CURSOR_KEY) is None


def test_market_history_before_the_first_day_is_loaded_once(session, tmp_path):
    job = Recorder(session, tmp_path / "corpus")
    job.run(_opts(market=True))
    assert job.calls[0] == ("lookback", D - timedelta(days=45), D - timedelta(days=1))
    again = Recorder(session, tmp_path / "corpus")
    again.run(_opts(market=True, end=D + timedelta(days=27)))  # resumed: no second lookback
    assert all(c[0] != "lookback" for c in again.calls)


# -- the real capture step ---------------------------------------------------------------------------
class FakeBse:
    def __init__(self):
        self.downloaded: list[str] = []

    @staticmethod
    def attachment_urls(row):
        return [f"https://example.test/{row['ATTACHMENTNAME']}"]

    def download_attachment(self, row):
        self.downloaded.append(row["ATTACHMENTNAME"])
        return self.attachment_urls(row)[0], b"%PDF-1.4 test", "application/pdf"


ROWS = [
    {"NEWSID": "1", "ATTACHMENTNAME": "order.pdf", "CATEGORYNAME": "Company Update",
     "SUBCATNAME": "Award of Order / Receipt of Order",
     "NEWSSUB": "Announcement under Regulation 30 (LODR)-Bagging/Receiving of orders/contracts"},
    {"NEWSID": "2", "ATTACHMENTNAME": "press.pdf", "CATEGORYNAME": "Company Update",
     "SUBCATNAME": "Press Release / Media Release", "HEADLINE": "As enclosed.",
     "NEWSSUB": "Announcement under Regulation 30 (LODR)-Press Release / Media Release"},
]


def _cached_day(corpus: Corpus, day: date, *, complete: bool = True) -> None:
    corpus.write_raw(f"bse/ann/{day.isoformat()}.json", json.dumps(
        {"date": day.isoformat(), "total": len(ROWS), "pages": 1, "complete": complete, "rows": ROWS}))


def test_capture_downloads_only_the_requested_tiers(tmp_path):
    corpus = Corpus(tmp_path / "corpus")
    _cached_day(corpus, D)
    bse = FakeBse()
    st = Capturer(corpus, bse, None, progress=lambda _m: None).capture_bse(D, D, tiers={Tier.ORDER})
    assert bse.downloaded == ["order.pdf"] and st.downloads == 1
    Capturer(corpus, bse, None, progress=lambda _m: None).capture_bse(D, D)  # default: every download tier
    assert bse.downloaded == ["order.pdf", "press.pdf"]


def test_an_incomplete_bse_day_stops_the_walk_without_advancing(session, tmp_path):
    corpus = Corpus(tmp_path / "corpus")

    class Cap:
        bse = object()

        def capture_bse(self, first, last, **kw):  # lists both days; the second comes back short
            _cached_day(corpus, first)
            _cached_day(corpus, last, complete=False)
            return CaptureStats(days=2)

    class NoFurther(Backfill):
        def ingest(self, *a):
            raise AssertionError("an incomplete chunk must not be ingested")

    job = NoFurther(session, Path(tmp_path / "corpus"), capturer=Cap(), progress=lambda _m: None)
    rep = job.run(_opts(end=D + timedelta(days=1), nse=False))
    assert rep.chunks_done == 0 and "2024-01-02" in rep.stopped and "2024-01-01" not in rep.stopped
    assert session.get(IngestState, CURSOR_KEY) is None
