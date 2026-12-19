"""NSE's live feed, kept between the weekly runs.

NSE's announcements feed (``Online_announcements.xml``) holds only the current day, and it is where NSE links
its documents from. A weekly run reads it once, so for the other days of the week the orders of companies listed
only on NSE would be seen through NSE's daily list (the PR bundle) alone, which carries no documents: about 8% of
orders, nearly all of them small companies.

A small job (``.github/workflows/nse-feed.yml``) saves the feed twice a day on the repository's ``nse-feed``
release (:func:`save_snapshot`). The weekly run brings the copies back into the corpus's ``raw/nse/saved`` folder
(``.github/scripts/nse-feed.sh restore``) and, before its catch-up, :func:`read_saved` downloads their documents
and loads their filings, oldest first, then drops the copies. The catch-up's NSE daily list then finds the
filings instead of adding copies without a document, and its extraction reads them with the rest of the week.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from govorders.db.models import IngestState

log = logging.getLogger(__name__)

FEED_KEY = "nse:feed"  # {"through": the stamp of the newest copy read}
SAVED_DIR = "nse/saved"  # in the corpus's raw folder: the copies brought back from the release, until read
SNAP_RE = re.compile(r"^Online_announcements_(\d{8}T\d{6}Z)\.xml$")


def snapshot_name(when: datetime | None = None) -> str:
    return f"Online_announcements_{(when or datetime.now(UTC)).strftime('%Y%m%dT%H%M%SZ')}.xml"


def stamp(path: Path) -> str | None:
    m = SNAP_RE.match(path.name)
    return m.group(1) if m else None


def save_snapshot(cap, out_dir: Path, *, when: datetime | None = None) -> tuple[Path, int]:
    """Fetch the live feed whole (a copy cut off mid-item is fetched again, never saved) into ``out_dir``."""
    raw, items = cap._fetch_rss()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / snapshot_name(when)
    path.write_bytes(raw)
    return path, len(items)


@dataclass
class FeedReport:
    snapshots: int = 0
    unreadable: int = 0
    items: int = 0
    downloads: int = 0
    failures: int = 0
    created: int = 0
    first: str | None = None
    last: str | None = None

    def summary(self) -> str:
        if not self.snapshots and not self.unreadable:
            return "No saved copies of NSE's live feed to read (the nse-feed job saves them twice a day)."
        span = f" ({self.first} to {self.last} UTC)" if self.first else ""
        out = (f"NSE's live feed saved between runs: {self.snapshots} copies{span}, {self.items:,} filings, "
               f"{self.created:,} new, {self.downloads:,} documents downloaded")
        if self.failures:
            out += f", {self.failures} failed"
        if self.unreadable:
            out += f"; {self.unreadable} copies did not read"
        return out + "."


def _through(session: Session) -> str | None:
    row = session.get(IngestState, FEED_KEY)
    return (row.value or {}).get("through") if row is not None else None


def _set_through(session: Session, value: str) -> None:
    row = session.get(IngestState, FEED_KEY)
    if row is None:
        row = IngestState(key=FEED_KEY)
        session.add(row)
    row.value = {"through": value}
    row.updated_at = datetime.now(UTC)


def _pretty(st: str) -> str:
    return datetime.strptime(st, "%Y%m%dT%H%M%SZ").strftime("%d %b %H:%M")


def read_saved(session: Session, cap) -> FeedReport:
    """Read the feed copies in the capturer's corpus that are newer than the last one read, oldest first: download
    the documents of their order filings (as a live poll does) and load their filings."""
    from govorders.ingest import announcements as ia
    from govorders.ingest.companies import CompanyResolver
    from govorders.sources.nse import parse_rss

    rep = FeedReport()
    if getattr(cap, "nse", None) is None:
        return rep
    corpus = cap.corpus  # its manifest knows the documents it downloads
    through = _through(session)
    folder = corpus.raw_path(SAVED_DIR)
    snaps = sorted((p for p in folder.glob("*.xml") if stamp(p)), key=lambda p: stamp(p) or "") \
        if folder.exists() else []
    companies = CompanyResolver(session)
    for p in snaps:
        s = stamp(p) or ""
        if through is not None and s <= through:  # read by an earlier run (the release keeps copies 21 days)
            p.unlink()
            continue
        raw = p.read_bytes()
        try:
            items = parse_rss(raw)
        except Exception as exc:  # a copy that does not read must not stop the others
            log.warning("NSE feed copy %s does not read: %s", p.name, exc)
            rep.unreadable += 1
            p.unlink()
            continue
        st = cap.capture_nse_rss(download=True, raw=raw)
        rep.downloads += st.downloads
        rep.failures += st.failures
        ist = ia.ingest_nse_rss(session, items, companies=companies, docs=ia.DocumentIndex(session, corpus))
        rep.snapshots += 1
        rep.items += len(items)
        rep.created += ist.created
        rep.first = rep.first or _pretty(s)
        rep.last = _pretty(s)
        _set_through(session, s)
        session.commit()
        p.unlink()  # read: the saved state does not carry it
    return rep


def mark_read(session: Session, corpus) -> None:
    """After a poll: the live feed it read holds what the copies saved before it held, so they are read too."""
    folder = corpus.raw_path("nse/rss")
    stamps = [s for p in folder.glob("*.xml") if (s := stamp(p))] if folder.exists() else []
    if stamps and (max(stamps) > (_through(session) or "")):
        _set_through(session, max(stamps))
        session.commit()


__all__ = ["FEED_KEY", "SAVED_DIR", "FeedReport", "mark_read", "read_saved", "save_snapshot", "snapshot_name", "stamp"]
