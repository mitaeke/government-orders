"""The GitHub Actions run: what a new database fetches, how its orders join the published snapshot, what the
saved state keeps, what a run publishes (also when it fails), the one-file page, and the safety nets under
them (a pruned document never erases what was read; one exchange failing never stops the other)."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.backfill import CURSOR_KEY
from govorders.cloud import (
    COVERAGE_KEY,
    CloudRun,
    filing_id,
    merge_snapshot,
    plan_fresh,
    prune_corpus,
    summary_markdown,
    write_data,
)
from govorders.config import Settings
from govorders.db.base import get_engine, init_db
from govorders.db.models import Announcement, IngestState
from govorders.enrich.fx import FxConverter
from govorders.export.site import SINGLE_FILE, build_site
from govorders.pipeline.runner import ExtractStage, RunStats
from govorders.review.service import ReviewService
from govorders.worker import Worker, WorkerConfig, record
from tests.test_review import _build, _event_of

TODAY = date(2026, 12, 14)


# -- which days a new database fetches -------------------------------------------------------------------
def test_a_new_database_starts_after_the_snapshot_with_a_margin_for_late_copies():
    history_from, live_from, gaps = plan_fresh({"complete_through": "2026-12-10"}, TODAY)
    assert (history_from, live_from, gaps) == (date(2026, 12, 3), date(2026, 12, 11), [])


def test_without_a_snapshot_it_fetches_thirty_days():
    history_from, live_from, gaps = plan_fresh(None, TODAY)
    assert live_from == date(2026, 11, 14) and history_from == date(2026, 11, 6) and gaps == []


def test_a_snapshot_older_than_thirty_days_leaves_a_gap_that_is_shown():
    _, live_from, gaps = plan_fresh({"complete_through": "2026-10-01"}, TODAY)
    assert live_from == date(2026, 11, 14)
    assert gaps == [{"from": "2026-10-02", "to": "2026-11-13"}]


def test_a_snapshot_complete_through_today_publishes_from_today():
    _, live_from, _ = plan_fresh({"complete_through": "2026-12-14"}, TODAY)
    assert live_from == TODAY


# -- joining the database's orders to the published ones -----------------------------------------------------
def B(x: str) -> str:
    return f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{x}.pdf"


def N(x: str) -> str:
    return f"https://nsearchives.nseindia.com/corporate/{x}.pdf"


def row(key, day, bse="", nse="", company="Co"):
    return {"key": key, "date": day, "company": company, "bse_url": bse, "nse_url": nse, "value_cr": 1.0}


LF = date(2026, 12, 11)
CT = date(2026, 12, 13)


def merge(prev, fresh, *, read=(), ct=CT):
    read_ids = {filing_id(u) for u in read}
    return merge_snapshot(prev, fresh, live_from=LF, complete_through=ct, seen=lambda ids: read_ids & ids)


def test_a_bse_document_moved_from_live_to_his_is_the_same_filing():
    # BSE serves a new document under AttachLive and later under AttachHis: a database that fetched the day
    # again sees the other address (Railtel's Navy order of 11 Dec came out twice before this)
    live = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/4a310a83-22c1-4f8a-851b-2378da081996.pdf"
    his = live.replace("AttachLive", "AttachHis")
    assert filing_id(live) == filing_id(his) == "bse:4a310a83-22c1-4f8a-851b-2378da081996.pdf"
    assert filing_id("https://nsearchives.nseindia.in/corporate/X_1.pdf") == filing_id(N("X_1")) == "nse:X_1.pdf"
    assert filing_id("https://www.nseindia.com/get-quotes/equity?symbol=RAILTEL") is None
    prev = [row("seed-key", "2026-12-11", bse=live, nse=N("RAILTEL_11122026"))]
    fresh = [row("db-key", "2026-12-11", bse=his, nse="https://www.nseindia.com/get-quotes/equity?symbol=RAILTEL")]
    assert [r["key"] for r in merge(prev, fresh)] == ["db-key"]


def test_orders_before_live_from_stay_as_published_and_later_ones_come_from_the_database():
    prev = [row("a", "2026-12-09", bse=B("a")), row("old-b", "2026-12-12", bse=B("b"))]
    fresh = [row("x", "2026-12-08", bse=B("x")), row("b", "2026-12-12", bse=B("b")), row("c", "2026-12-13", nse=N("c"))]
    # x is the database's view of a day it does not publish; old-b is the same filing as b
    assert [r["key"] for r in merge(prev, fresh, read=[B("b")])] == ["c", "b", "a"]


def test_a_late_copy_of_an_order_published_earlier_is_not_a_new_order():
    prev = [row("a", "2026-12-10", bse=B("a"))]  # published before live_from
    fresh = [row("a-nse", "2026-12-11", bse=B("a"), nse=N("a"))]  # the database dated it by a later copy
    assert [r["key"] for r in merge(prev, fresh)] == ["a"]


def test_a_company_page_link_is_not_a_filing():
    page = "https://www.nseindia.com/get-quotes/equity?symbol=DBL"
    prev = [row("a", "2026-12-10", bse=B("a"), nse=page)]
    fresh = [row("b", "2026-12-12", bse=B("b"), nse=page)]  # another order of the same company
    assert [r["key"] for r in merge(prev, fresh)] == ["b", "a"]


def test_an_order_made_from_a_filing_this_database_never_read_stays():
    # NSE's documents of a past day cannot be fetched again: the database rebuilt that day from BSE alone
    prev = [row("nse-only", "2026-12-11", nse=N("v")), row("both", "2026-12-11", bse=B("r"), nse=N("r")),
            row("bse-read", "2026-12-11", bse=B("q"))]
    out = merge(prev, [], read=[B("r"), B("q")])
    # both: its NSE copy was never read here, so the database could not judge it; bse-read was read and
    # is no longer published (held, or not an order under the current rules): it goes
    assert sorted(r["key"] for r in out) == ["both", "nse-only"]


def test_while_the_database_catches_up_published_orders_it_lacks_stay():
    prev = [row("p1", "2026-12-12", bse=B("1")), row("p2", "2026-12-12", bse=B("2")),
            row("p3", "2026-12-13", company="No link")]
    fresh = [row("p2-new-key", "2026-12-12", bse=B("2"))]  # the same filing under the database's key
    out = merge(prev, fresh, ct=date(2026, 12, 5))  # nothing of 12-13 Dec read yet
    assert sorted(r["key"] for r in out) == ["p1", "p2-new-key", "p3"]
    # once it has read them all and holds the days whole, the database decides alone
    out = merge(prev, fresh, read=[B("1"), B("2")], ct=CT)
    assert [r["key"] for r in out] == ["p2-new-key"]


# -- the saved state keeps what the next runs need -----------------------------------------------------------
def test_pruning_keeps_two_days_of_documents_the_newest_feed_snapshot_and_the_masters(tmp_path):
    now = datetime(2026, 12, 14, 6, 0, tzinfo=UTC)
    root = tmp_path / "corpus"

    def blob(name: str, fetched: datetime, kind: str = "attachment", ref: dict | None = None) -> dict:
        p = root / "files" / name[:2] / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"%PDF-1.4 " + name.encode())
        return {"url": f"https://x/{name}", "sha256": name, "size": 10, "ext": "pdf", "ref": ref or {},
                "path": str(p.relative_to(root)), "source": "bse", "kind": kind, "fetched_at": fetched.isoformat()}

    recs = [blob("aa1.pdf", now - timedelta(hours=3), ref={"dt": "2026-12-13T23:35:10.927"}),  # yesterday's filing
            blob("bb2.pdf", now - timedelta(days=4)),
            # fetched an hour ago by a first run's history, but filed on 3 Dec: read once, not needed again
            blob("cc3.pdf", now - timedelta(hours=1), ref={"dt": "2026-12-03T10:00:00"}),
            blob("dd4.pdf", now - timedelta(hours=1), ref={"published": "2026-12-14T11:06:30+05:30"}),
            {"url": "https://x/gone", "sha256": "", "size": 0, "ext": "", "path": "", "source": "bse", "kind": "failed",
             "ref": {"error": "404"}, "fetched_at": (now - timedelta(days=2)).isoformat()},
            {"url": "https://x/old-fail", "sha256": "", "size": 0, "ext": "", "path": "", "source": "bse",
             "kind": "failed", "ref": {"error": "404"}, "fetched_at": (now - timedelta(days=30)).isoformat()}]
    (root / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))

    def raw(rel: str, age: timedelta) -> Path:
        p = root / "raw" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
        t = (now - age).timestamp()
        os.utime(p, (t, t))
        return p

    keep = [raw("bse/ann/2026-12-13.json", timedelta(hours=5)), raw("masters/bse_scrips.json", timedelta(days=9)),
            raw("nse/rss/Online_announcements_20261210T000000Z.xml", timedelta(days=4))]  # the newest snapshot
    drop = [raw("bse/ann/2026-12-01.json", timedelta(days=12)), raw("market/bse/BhavCopy_BSE_CM_20261201.csv",
                                                                      timedelta(days=12)),
            raw("nse/rss/Online_announcements_20261209T000000Z.xml", timedelta(days=5))]
    out = prune_corpus(root, now=now)
    assert all(p.exists() for p in keep) and not any(p.exists() for p in drop)
    assert (root / "files/aa/aa1.pdf").exists() and (root / "files/dd/dd4.pdf").exists()
    assert not (root / "files/bb/bb2.pdf").exists() and not (root / "files/cc/cc3.pdf").exists()
    lines = [json.loads(ln) for ln in (root / "manifest.jsonl").read_text().splitlines()]
    # a recent 404 is remembered
    assert [r["url"] for r in lines] == ["https://x/aa1.pdf", "https://x/dd4.pdf", "https://x/gone"]
    assert out["files_deleted"] == 2 and out["raw_deleted"] == 3 and out["manifest_dropped"] == 3
    assert not (root / "files/bb").exists() and not (root / "files/cc").exists()  # empty folders go too


def test_pruning_drops_the_history_walks_old_day_files_however_new(tmp_path):
    now = datetime(2026, 12, 14, 6, 0, tzinfo=UTC)
    root = tmp_path / "corpus"
    files = {rel: root / "raw" / rel for rel in ("bse/ann/2017-06-13.json", "nse/pr/PR130617.zip",
                                                 "nse/pr/PR111226.zip", "bse/ann/2026-12-13.json")}
    for p in files.values():  # all written a minute ago
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    prune_corpus(root, now=now)
    assert not files["bse/ann/2017-06-13.json"].exists() and not files["nse/pr/PR130617.zip"].exists()
    assert files["nse/pr/PR111226.zip"].exists() and files["bse/ann/2026-12-13.json"].exists()


def test_a_pruned_document_never_erases_what_the_filing_was_read_as(tmp_path):
    url = _build(tmp_path / "corpus")
    with Session(get_engine(url)) as s:
        a = s.scalar(select(Announcement).where(Announcement.exch_id == "B2"))
        assert a.status == "processed" and len(a.items) == 1
        (tmp_path / "corpus" / a.document.path).unlink()
        st = RunStats()
        ExtractStage(s, tmp_path / "corpus", fx=FxConverter(s, offline=True), ocr=False).process(a, st)
        assert st.missing == 1 and len(a.items) == 1 and a.status == "processed"
        assert "not re-read" in a.error


def _ocr_fails(monkeypatch, pages=(1,)):
    """Every PDF read from now on reports that OCR could not run on ``pages``."""
    import govorders.pipeline.runner as runner

    real = runner.read_pdf

    def read(content, **kw):
        d = real(content, **kw)
        d.ocr_failed = list(pages)
        return d

    monkeypatch.setattr(runner, "read_pdf", read)


def test_an_ocr_failure_never_replaces_an_earlier_reading(tmp_path, monkeypatch):
    url = _build(tmp_path / "corpus")
    with Session(get_engine(url)) as s:
        a = s.scalar(select(Announcement).where(Announcement.exch_id == "B2"))
        before = [(it.value_inr_min, it.awarder_name, it.review_reasons) for it in a.items]
        version = a.pipeline_version
        _ocr_fails(monkeypatch, pages=(2,))
        st = RunStats()
        ExtractStage(s, tmp_path / "corpus", fx=FxConverter(s, offline=True), ocr=False).process(a, st)
        s.commit()
        assert st.ocr_kept == 1 and "kept_ocr_failed=1" in str(st)
        assert [(it.value_inr_min, it.awarder_name, it.review_reasons) for it in a.items] == before
        assert a.status == "processed" and a.pipeline_version == version
        assert a.error == "not re-read: OCR failed on page 2; the earlier reading is kept"


def test_a_first_reading_with_an_ocr_failure_is_held_and_read_again_later(tmp_path, monkeypatch):
    url = _build(tmp_path / "corpus")
    with Session(get_engine(url)) as s:
        a = s.scalar(select(Announcement).where(Announcement.exch_id == "B2"))
        first = (a.items[0].value_inr_min, a.items[0].review_reasons)
        assert first[0] and "filing:ocr_failed" not in (first[1] or [])
        a.items.clear()
        a.status, a.pipeline_version = "new", None
        s.commit()
        with monkeypatch.context() as m:
            _ocr_fails(m)
            st = RunStats()
            ExtractStage(s, tmp_path / "corpus", fx=FxConverter(s, offline=True), ocr=False).process(a, st)
            s.commit()
        assert st.ocr_partial == 1 and a.status == "processed" and a.pipeline_version is None
        assert len(a.items) == 1 and a.items[0].needs_review
        assert "filing:ocr_failed" in a.items[0].review_reasons
        assert a.error.startswith("OCR failed on page 1")
        # the next run covering the day reads it again, and a complete reading replaces the held one
        stage = ExtractStage(s, tmp_path / "corpus", fx=FxConverter(s, offline=True), ocr=False)
        assert a in stage.pending(days=(a.ist_date, a.ist_date))
        st = RunStats()
        stage.process(a, st)
        s.commit()
        assert st.ocr_kept == 0 and a.error is None and a.pipeline_version is not None
        assert len(a.items) == 1 and (a.items[0].value_inr_min, a.items[0].review_reasons) == first


def test_a_filing_read_as_not_an_order_with_a_page_missing_goes_to_review(tmp_path, monkeypatch):
    url = _build(tmp_path / "corpus")
    with Session(get_engine(url)) as s:
        a = s.scalar(select(Announcement).where(Announcement.exch_id == "B2"))
        a.items.clear()
        a.status, a.pipeline_version = "new", None
        a.subject, a.headline = "Intimation of Board Meeting", "Board meeting"
        s.commit()
        _ocr_fails(monkeypatch)
        stage = ExtractStage(s, tmp_path / "corpus", fx=FxConverter(s, offline=True), ocr=False)
        monkeypatch.setattr(stage, "_from_pdf", lambda ann, d: (setattr(ann, "decision", "not_order"), [])[1])
        stage.process(a, RunStats())
        s.commit()
        assert a.decision == "review" and a.decision_reasons[-1] == "ocr_failed:page 1" and not a.items


def test_the_reader_marks_pages_whose_ocr_failed(monkeypatch, tmp_path):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    from govorders.pipeline.pdftext import ocr as ocrmod
    from govorders.pipeline.pdftext.reader import read_pdf

    path = tmp_path / "two.pdf"
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawString(72, 760, "We are pleased to inform you that the Company has received a work order worth Rs. 12 Crore.")
    c.showPage()
    c.showPage()  # a page with no text layer, as a scanned page has
    c.save()

    def fail(*_a, **_k):
        raise RuntimeError("tesseract was killed")

    monkeypatch.setattr(ocrmod, "tesseract_path", lambda cmd=None: "/usr/bin/tesseract")
    monkeypatch.setattr(ocrmod, "ocr_page_words", fail)
    d = read_pdf(path.read_bytes(), ocr=True)
    assert d.ocr_failed == [2] and d.ocr_pages == []
    assert "page 2: OCR failed: tesseract was killed" in d.warnings
    assert read_pdf(path.read_bytes(), ocr=False).ocr_failed == []


# -- one exchange failing does not stop the other ------------------------------------------------------------
def test_a_poll_reaches_bse_even_when_nse_fails_and_still_counts_as_failed(tmp_path):
    url = f"sqlite:///{tmp_path / 'w.db'}"
    eng = get_engine(url)
    init_db(eng)
    calls = []

    class Stats:
        rows, downloads, failures, days = 5, 0, 0, 1

    class Cap:
        nse = object()
        bse = object()

        def capture_nse_rss(self):
            raise ConnectionError("NSE down")

        def capture_bse(self, a, b):
            calls.append("bse")
            return Stats()

    settings = Settings(corpus_dir=tmp_path / "corpus", var_dir=tmp_path, db_url=url, enable_ocr=False)
    w = Worker(WorkerConfig(), session_factory=lambda: Session(eng), capturer_factory=Cap, settings=settings)
    assert w.run_job("poll") is False
    assert calls == ["bse"]
    with Session(eng) as s:
        st = s.get(IngestState, "worker:poll").value
    assert not st["ok"] and "NSE: the live feed could not be reached" in st["summary"]
    assert "BSE: 5 filings today" in st["summary"]
    assert st["sources"] == {"nse": {"ok": False, "detail": "NSE: the live feed could not be reached."},
                             "bse": {"ok": True, "detail": "BSE: 5 filings today, 0 documents downloaded."}}


def test_failure_reasons_are_short_and_plain():
    from govorders.sources.http import FetchError
    from govorders.worker import brief

    assert brief(FetchError("https://x", "Forbidden", status=403)) == "was refused (HTTP 403)"
    assert brief(TimeoutError("read timed out")) == "did not answer in time"
    assert brief(ValueError("odd")) == "failed (ValueError: odd)"


# -- a whole run, with the jobs replaced by stand-ins ---------------------------------------------------------
class FakeWorker:
    def __init__(self, eng, *, due: bool, ok: bool, through: str):
        self.eng, self.due, self.ok, self.through, self.ran = eng, due, ok, through, []

    def catchup_due(self):
        return "no catch-up has succeeded yet" if self.due else None

    def run_job(self, job):
        self.ran.append(job)
        with Session(self.eng) as s:
            if job == "nightly":
                s.merge(IngestState(key=CURSOR_KEY, value={"start": "2026-11-21", "through": self.through},
                                    updated_at=datetime.now(UTC)))
                s.commit()
            src = {"bse": {"ok": True, "detail": "BSE ok"}, "nse": {"ok": self.ok, "detail": "NSE"}}
            record(s, job, started=datetime.now(UTC), ok=self.ok or job == "nightly", summary=f"{job} summary",
                   error=None, sources=src if job == "poll" else None)
        return self.ok


@pytest.fixture()
def cloud(tmp_path):
    url = _build(tmp_path / "corpus")  # two orders filed on 1 Dec 2026, one of them on BSE and NSE
    eng = get_engine(url)
    with Session(eng) as s:  # held for review (narrative evidence only) until someone accepts them
        for exch_id in ("B1", "B2"):
            ReviewService(s, actor="test", settings=Settings(db_url=url)).accept(_event_of(s, exch_id).key)
    data = tmp_path / "data"
    seed = [row("archived", "2026-11-20", bse=B("old"), company="Old Co"),
            row("seed-partial", "2026-12-01", bse="https://example.invalid/B1.pdf", company="Seed Co")]
    write_data(data, seed, [], {"complete_through": "2026-11-28", "hand_checked": {"labels": 286}})
    settings = Settings(corpus_dir=tmp_path / "corpus", var_dir=tmp_path, db_url=url, enable_ocr=False)

    def make(**kw):
        fw = FakeWorker(eng, **kw)
        run = CloudRun(data, settings=settings, session_factory=lambda: Session(eng),
                       worker_factory=lambda cfg: fw, today=date(2026, 12, 3))
        return run, fw

    return make, data, eng


def test_a_first_run_catches_up_polls_and_publishes_with_the_archive(cloud):
    make, data, eng = cloud
    run, fw = make(due=True, ok=True, through="2026-12-02")
    status = run.run("poll")
    assert fw.ran == ["nightly", "poll"]
    with Session(eng) as s:
        cov = s.get(IngestState, COVERAGE_KEY).value
    assert cov["live_from"] == "2026-11-29" and cov["database_from"] == "2026-11-21"
    rows = json.loads((data / "orders.json").read_text())["rows"]
    days = [r["date"] for r in rows]
    assert days == ["2026-12-01", "2026-12-01", "2026-11-20"]  # the two orders, then the archive
    assert "seed-partial" not in {r["key"] for r in rows}  # replaced: the database holds 1 Dec whole
    assert status["ok"] and status["complete_through"] == "2026-12-02" and status["orders"] == 3
    assert status["archive"] == {"from": "2026-11-20", "to": "2026-11-20"}
    assert status["hand_checked"] == {"labels": 286} and status["sources"]["bse"]["ok"]
    assert status["new_orders"] == 2 and [r["job"] for r in status["runs"]] == ["nightly", "poll"]
    cov_rows = {c["metric"]: c["value"] for c in json.loads((data / "coverage.json").read_text())["rows"]}
    assert cov_rows["published_orders"] == 2
    # one order per line, so a run's commit shows only what changed
    assert (data / "orders.json").read_text().count("\n") == 5
    assert "OK" in summary_markdown(status)
    # the dashboard app's data: the store (committed) and the page's bundle (rebuilt each run)
    app_events = json.loads((data / "app" / "events.json").read_text())["rows"]
    assert {e["key"] for e in app_events} >= {r["key"] for r in rows if r["date"] >= "2026-11-29"}
    bundle = json.loads((data / "app" / "bundle.json").read_text())
    assert bundle["status"]["orders"] == 3 and len(bundle["events"]) == len(app_events)
    # the archived order has no full record (this test's previous store is empty): counted, not hidden
    assert status["app"] == {"events": len(app_events), "missing_records": 1}


def test_only_a_filing_read_successfully_counts_as_judged(cloud):
    make, _, eng = cloud
    run, _ = make(due=False, ok=True, through="2026-12-02")
    with Session(eng) as s:  # give B1 a BSE document link, as it was fetched once BSE had moved it to AttachHis
        a = s.scalar(select(Announcement).where(Announcement.exch_id == "B1"))
        a.attachment_url = B("b1-doc").replace("AttachLive", "AttachHis")
        s.commit()
    fid = filing_id(B("b1-doc"))  # the published order's link still says AttachLive
    assert run.read_filings({fid, filing_id(B("never"))}) == {fid}
    with Session(eng) as s:
        a = s.scalar(select(Announcement).where(Announcement.exch_id == "B1"))
        a.status = "error"  # its last reading failed: not judged
        s.commit()
    assert run.read_filings({fid}) == set()


def test_the_status_says_how_often_the_schedule_runs(cloud, monkeypatch):
    make, data, _ = cloud
    run, _ = make(due=False, ok=True, through="2026-12-02")
    assert run.run("poll")["every_hours"] is None
    monkeypatch.setenv("GOVORDERS_UPDATE_EVERY_HOURS", "168")  # weekly: the page warns only when overdue
    assert run.run("poll")["every_hours"] == 168
    assert json.loads((data / "status.json").read_text())["every_hours"] == 168


def test_a_failed_poll_still_publishes_and_says_so(cloud):
    make, data, _ = cloud
    run, fw = make(due=False, ok=False, through="2026-12-02")
    status = run.run("poll")
    assert fw.ran == ["poll"] and status["ok"] is False
    assert status["sources"]["nse"]["ok"] is False
    assert json.loads((data / "status.json").read_text())["ok"] is False
    assert "FAILED" in summary_markdown(status)


def test_while_catching_up_the_published_orders_of_later_days_stay(cloud):
    make, data, _ = cloud
    run, _ = make(due=True, ok=True, through="2026-11-25")  # the database has not reached 1 Dec yet
    status = run.run("nightly")
    keys = {r["key"] for r in json.loads((data / "orders.json").read_text())["rows"]}
    assert "seed-partial" in keys and "archived" in keys
    assert status["complete_through"] == "2026-11-28"  # the snapshot's own, until the database passes it


# -- the page ---------------------------------------------------------------------------------------------------
def test_the_page_builds_as_a_folder_and_as_one_file_that_carries_its_data(tmp_path):
    from govorders.export.appdata import from_columnar

    app = tmp_path / "dist-static"
    (app / "assets").mkdir(parents=True)
    (app / "index.html").write_text(
        '<!doctype html><html><head><script type="module" crossorigin src="./assets/index-1.js"></script>'
        '<link rel="stylesheet" crossorigin href="./assets/style-1.css"></head><body><div id="root"></div></body></html>')
    (app / "assets" / "index-1.js").write_text('const s = "</script>"; document.title = "<!--x";')
    (app / "assets" / "style-1.css").write_text("body{color:red}")
    bundle = tmp_path / "bundle.json"
    bundle.write_text(json.dumps({"events": [{"key": "k1", "headline": "</script><script>alert(1)</script>"}]}))
    out = build_site(bundle, tmp_path / "build", app_dir=app)
    site = tmp_path / "build" / "site"
    assert (site / "index.html").exists() and (site / "data" / "bundle.json").exists() and (site / ".nojekyll").exists()
    assert (site / "assets" / "index-1.js").exists()
    html = (tmp_path / "build" / SINGLE_FILE).read_text()
    assert 'src="./assets' not in html and 'href="./assets' not in html and "body{color:red}" in html
    blob = html.split('id="ow-bundle">', 1)[1].split("</script>", 1)[0]
    assert "<" not in blob  # nothing in the data can end the script element
    assert from_columnar(json.loads(blob)["events"])[0]["headline"].startswith("</script>")
    script = html.split('<script type="module">', 1)[1].rsplit("</script>", 1)[0]
    assert "</script" not in script and "<!--" not in script and "<\\/script>" in script
    assert html.index('id="ow-bundle"') < html.index('<script type="module">')  # the data before the app
    assert out["orders"] == 1


# -- NSE's live feed sometimes comes back cut off -------------------------------------------------------------
FEED = (b'<rss version="2.0"><channel><title>NSE</title>'
        b'<item><title>Alpha Ltd</title><link>https://nsearchives.nseindia.com/corporate/ALPHA_1.pdf</link>'
        b'<description>Alpha has received an order. |SUBJECT: Bagging/Receiving of orders/contracts</description>'
        b'<pubDate>14-Dec-2026 10:00:00</pubDate></item></channel></rss>')
CUT = FEED[:150]  # as seen on 14 Dec 2026: the body ended mid-item


def test_a_cut_off_feed_is_fetched_again_and_never_saved(tmp_path):
    from govorders.capture.corpus import Corpus
    from govorders.capture.runner import Capturer
    from govorders.sources.http import FetchError

    class Nse:
        def __init__(self, answers):
            self.answers = list(answers)

        def rss(self):
            return self.answers.pop(0)

        def download(self, url):
            return url, b"%PDF-1.4 x", "application/pdf"

    corpus = Corpus(tmp_path / "corpus")
    cap = Capturer(corpus, None, Nse([CUT, FEED]))
    cap.rss_pause_s = 0
    st = cap.capture_nse_rss()
    snaps = list(corpus.raw_path("nse/rss").glob("*.xml"))
    assert st.rows == 1 and len(snaps) == 1 and snaps[0].read_bytes() == FEED

    cap = Capturer(Corpus(tmp_path / "other"), None, Nse([CUT, CUT, CUT]))
    cap.rss_pause_s = 0
    with pytest.raises(FetchError, match="incomplete 3 times"):
        cap.capture_nse_rss()
    assert not list(Corpus(tmp_path / "other").raw_path("nse/rss").glob("*.xml"))


def test_a_poll_reads_the_newest_feed_snapshot_that_reads(tmp_path):
    url = f"sqlite:///{tmp_path / 'w.db'}"
    eng = get_engine(url)
    init_db(eng)
    rss = tmp_path / "corpus" / "raw" / "nse" / "rss"
    rss.mkdir(parents=True)
    (rss / "Online_announcements_20261214T065745Z.xml").write_bytes(FEED)
    (rss / "Online_announcements_20261214T070139Z.xml").write_bytes(CUT)  # newest, but cut off

    class NoSources:
        bse = None
        nse = None

    settings = Settings(corpus_dir=tmp_path / "corpus", var_dir=tmp_path, db_url=url, enable_ocr=False)
    w = Worker(WorkerConfig(), session_factory=lambda: Session(eng), capturer_factory=NoSources, settings=settings)
    assert w.run_job("poll")
    with Session(eng) as s:
        assert s.scalar(select(Announcement.company_name).where(Announcement.source == "nse_rss")) is not None
        assert "1 new filings" in s.get(IngestState, "worker:poll").value["summary"]


# -- the history walk on the schedule -------------------------------------------------------------------------
def test_a_history_run_publishes_the_walked_orders_in_the_app_and_says_how_far_it_got(cloud):
    from govorders.db.models import OrderEvent
    from govorders.history import HISTORY_KEY, HistoryReport

    make, data, _eng = cloud
    run, _ = make(due=False, ok=True, through="2026-12-02")
    run.run("poll")  # the database's span and the published files exist first
    before = json.loads((data / "orders.json").read_text())["rows"]

    class FakeWalk:
        def __init__(self, s):
            self.s = s

        def run(self, opts, **kw):
            # the newest day of the walk: the day before the published archive's first day (20 Nov)
            assert opts.to == date(2026, 11, 19) and opts.budget_s == run.history_budget_s
            self.s.add(OrderEvent(key="hist-1", company_name="Old Order Co", ist_date=date(2026, 11, 10), fy="FY27",
                                  fy_q="FY27-Q3", needs_review=False, value_basis="exact", value_inr_min=10**9,
                                  value_inr_max=10**9, value_inr_sort=10**9, amount="1000000000", currency="INR"))
            self.s.add(OrderEvent(key="hist-2", company_name="Prose Co", ist_date=date(2026, 11, 12), fy="FY27",
                                  fy_q="FY27-Q3", needs_review=True, text_only=True, review_reasons=["value:level_E2"]))
            self.s.add(IngestState(key=HISTORY_KEY, value={"to": "2026-11-19", "floor": "2015-04-01",
                                                           "from": "2026-11-06", "complete": False, "runs": 1,
                                                           "updated_at": "2026-12-14T14:05:00+00:00"}))
            self.s.commit()
            return HistoryReport(chunks=2, days=14, oldest="2026-11-06", seconds=3600.0)

    run._history_factory = FakeWalk
    status = run.run("history")
    assert [r["job"] for r in status["runs"]] == ["history"] and status["ok"]
    assert status["history"] == {"floor": "2015-04-01", "from": "2026-11-06", "to": "2026-11-19", "complete": False,
                                 "runs": 1, "last_run": "2026-12-14T14:05:00+00:00", "orders": 1,
                                 "read_from_text": 1, "held": 0}
    # the published orders (the committed record of the live tracking) do not change; the app shows history
    assert json.loads((data / "orders.json").read_text())["rows"] == before
    bundle = json.loads((data / "app" / "bundle.json").read_text())
    assert {"hist-1", "hist-2"} <= {e["key"] for e in bundle["events"]}
    assert bundle["meta"]["history"]["from"] == "2026-11-06"
    committed = json.loads((data / "app" / "events.json").read_text())["rows"]
    assert not {"hist-1", "hist-2"} & {e["key"] for e in committed}  # kept in the database, not in git
    assert "Historical orders: BSE's archive read from 2026-11-06 to 2026-11-19" in summary_markdown(status)


def test_a_history_run_that_fails_still_publishes_and_says_so(cloud):
    make, data, _eng = cloud
    run, _ = make(due=False, ok=True, through="2026-12-02")
    run.run("poll")

    class Broken:
        def __init__(self, s):
            pass

        def run(self, opts, **kw):
            raise RuntimeError("BSE said no")

    run._history_factory = Broken
    status = run.run("history")
    assert not status["ok"] and status["runs"][0]["job"] == "history" and "BSE said no" in status["runs"][0]["summary"]
    assert json.loads((data / "status.json").read_text())["ok"] is False


def test_events_built_by_an_older_dedup_are_rebuilt_once(cloud):
    from govorders.db.models import OrderEvent
    from govorders.pipeline.dedup.stage import DEDUP_VERSION

    make, _data, eng = cloud
    run, _ = make(due=False, ok=True, through="2026-12-02")
    run.run("poll")
    with Session(eng) as s:  # as if an older version had built them
        for ev in s.scalars(select(OrderEvent)):
            ev.provenance = {**(ev.provenance or {}), "dedup_version": "d0.9"}
            ev.text_only = None
        s.commit()
    status = run.run("poll")
    assert [r["job"] for r in status["runs"]] == ["poll", "rebuild"]
    with Session(eng) as s:
        evs = list(s.scalars(select(OrderEvent)))
        assert evs and all(ev.provenance["dedup_version"] == DEDUP_VERSION for ev in evs)
        assert all(ev.text_only is not None for ev in evs)
    assert [r["job"] for r in run.run("poll")["runs"]] == ["poll"]  # once


def test_a_run_catches_up_whenever_the_whole_days_stop_short_of_yesterday(cloud):
    """A push started a run on 18 Dec 2026, so the catch-up's last success was less than a day old at the weekly
    run of 19 Dec and 18 Dec would have waited a week: a run catches up whenever yesterday is not whole."""
    make, _data, eng = cloud
    run, fw = make(due=False, ok=True, through="2026-12-02")
    with Session(eng) as s:
        s.merge(IngestState(key=CURSOR_KEY, value={"start": "2026-11-21", "through": "2026-12-01"},
                            updated_at=datetime.now(UTC)))
        s.commit()
    run.run("poll")
    assert fw.ran == ["nightly", "poll"]
    run2, fw2 = make(due=False, ok=True, through="2026-12-02")
    run2.run("poll")  # yesterday is whole now: a poll only
    assert fw2.ran == ["poll"]
