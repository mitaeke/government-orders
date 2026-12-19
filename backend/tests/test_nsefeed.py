"""NSE's live feed kept between the weekly runs (govorders/nsefeed.py)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.capture.corpus import Corpus
from govorders.capture.runner import Capturer
from govorders.db.base import get_engine, init_db
from govorders.db.models import Announcement, IngestState
from govorders.nsefeed import FEED_KEY, SAVED_DIR, mark_read, read_saved, save_snapshot


def feed(*items: tuple[str, str, str]) -> bytes:
    """A feed with (company, document link, NSE time) items, each an order filing."""
    body = "".join(
        f"<item><title>{co}</title><link>{link}</link><description>{co} has received an order. |SUBJECT: "
        f"Bagging/Receiving of orders/contracts</description><pubDate>{when}</pubDate></item>"
        for co, link, when in items)
    return f'<rss version="2.0"><channel><title>NSE</title>{body}</channel></rss>'.encode()


ALPHA = ("Alpha Ltd", "https://nsearchives.nseindia.com/corporate/ALPHA_14122026100000_order.pdf",
         "14-Dec-2026 10:00:00")
BETA = ("Beta Ltd", "https://nsearchives.nseindia.com/corporate/BETA_14122026170000_order.pdf",
        "14-Dec-2026 17:00:00")
GAMMA = ("Gamma Ltd", "https://nsearchives.nseindia.com/corporate/GAMMA_15122026110000_order.pdf",
         "15-Dec-2026 11:00:00")


class Nse:
    def __init__(self):
        self.downloads: list[str] = []

    def download(self, url):
        self.downloads.append(url)
        return url, b"%PDF-1.4 " + url.encode(), "application/pdf"


@pytest.fixture
def db(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'f.db'}")
    init_db(eng)
    with Session(eng) as s:
        yield s


def _cap(tmp_path) -> tuple[Capturer, Nse]:
    nse = Nse()
    return Capturer(Corpus(tmp_path / "corpus"), None, nse, progress=lambda *_: None), nse


def _save(cap: Capturer, name: str, raw: bytes) -> None:
    folder = cap.corpus.raw_path(SAVED_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(raw)


def test_the_copies_are_read_once_oldest_first_with_their_documents_and_then_dropped(db, tmp_path):
    cap, nse = _cap(tmp_path)
    _save(cap, "Online_announcements_20261214T131700Z.xml", feed(ALPHA))  # 18:47 IST: the day so far
    _save(cap, "Online_announcements_20261214T174700Z.xml", feed(BETA, ALPHA))  # 23:17 IST: the whole day
    _save(cap, "Online_announcements_20261215T131700Z.xml", feed(GAMMA)[:120])  # cut off: does not read
    rep = read_saved(db, cap)
    assert (rep.snapshots, rep.unreadable, rep.items, rep.created) == (2, 1, 3, 2)
    assert nse.downloads == [ALPHA[1], BETA[1]]  # each document once, the earlier copy first
    rows = db.scalars(select(Announcement).where(Announcement.source == "nse_rss")).all()
    assert sorted(a.company_name for a in rows) == ["Alpha Ltd", "Beta Ltd"]
    assert all(a.document_id is not None for a in rows)  # the documents just downloaded are found
    assert not list(cap.corpus.raw_path(SAVED_DIR).glob("*.xml"))  # read copies are not carried in the state
    assert db.get(IngestState, FEED_KEY).value == {"through": "20261214T174700Z"}
    assert "2 copies (14 Dec 13:17 to 14 Dec 17:47 UTC)" in rep.summary() and "1 copies did not read" in rep.summary()

    # the release keeps copies for 21 days: the next run gets the old ones again, and reads only the new
    _save(cap, "Online_announcements_20261214T174700Z.xml", feed(BETA, ALPHA))
    _save(cap, "Online_announcements_20261215T174700Z.xml", feed(GAMMA))
    rep = read_saved(db, cap)
    assert (rep.snapshots, rep.created) == (1, 1) and nse.downloads[-1] == GAMMA[1]
    assert not list(cap.corpus.raw_path(SAVED_DIR).glob("*.xml"))


def test_nothing_saved_says_so(db, tmp_path):
    cap, _nse = _cap(tmp_path)
    rep = read_saved(db, cap)
    assert rep.snapshots == 0 and "No saved copies" in rep.summary()


def test_a_poll_marks_the_copies_saved_before_its_own_as_read(db, tmp_path):
    """The live feed a poll reads holds what the copies saved earlier that day held."""
    cap, nse = _cap(tmp_path)
    live = cap.corpus.raw_path("nse/rss")
    live.mkdir(parents=True)
    (live / "Online_announcements_20261219T032500Z.xml").write_bytes(feed(ALPHA))
    mark_read(db, cap.corpus)
    assert db.get(IngestState, FEED_KEY).value == {"through": "20261219T032500Z"}
    _save(cap, "Online_announcements_20261219T031700Z.xml", feed(ALPHA))  # uploaded while the run was starting
    assert read_saved(db, cap).snapshots == 0 and nse.downloads == []


def test_a_copy_is_the_whole_feed_named_by_its_time(tmp_path):
    class Cap:
        def _fetch_rss(self):
            raw = feed(ALPHA, BETA)
            return raw, [1, 2]

    path, n = save_snapshot(Cap(), tmp_path / "out", when=datetime(2026, 12, 19, 17, 47, 5, tzinfo=UTC))
    assert path.name == "Online_announcements_20261219T174705Z.xml" and n == 2
    assert path.read_bytes() == feed(ALPHA, BETA)


def test_a_weekly_run_reads_the_copies_before_its_catch_up(tmp_path):
    """The run's entry says what the copies brought; a worker without a capturer (tests) has none."""
    from govorders.cloud import CloudRun
    from govorders.config import Settings

    eng = get_engine(f"sqlite:///{tmp_path / 'c.db'}")
    init_db(eng)
    cap, _nse = _cap(tmp_path)
    _save(cap, "Online_announcements_20261214T174700Z.xml", feed(ALPHA))
    settings = Settings(corpus_dir=tmp_path / "corpus", var_dir=tmp_path, db_url=f"sqlite:///{tmp_path / 'c.db'}")
    run = CloudRun(tmp_path / "data", settings=settings, session_factory=lambda: Session(eng))

    class Worker:
        def capturer(self):
            return cap

    entry = run.saved_feed(Worker())
    assert entry["job"] == "nse-feed" and entry["ok"] and "1 copies" in entry["summary"]
    assert run.saved_feed(object()) is None

    class Broken:
        def capturer(self):
            raise RuntimeError("no network")

    entry = run.saved_feed(Broken())
    assert not entry["ok"] and "no network" in entry["summary"]
