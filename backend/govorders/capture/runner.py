"""Corpus capture: BSE broad sweep, NSE RSS and PR bundles, plus attachments.

Everything is resumable: completed BSE days are not re-fetched, files already in the
manifest are not re-downloaded, and permanent failures (404) are remembered.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from govorders.capture.corpus import Corpus
from govorders.pipeline.classify.triage import Tier, triage_bse_row, triage_nse_item
from govorders.sources.bse import BseSource
from govorders.sources.http import CircuitOpen, FetchError
from govorders.sources.nse import RSS_URL, NseSource, parse_rss

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")

DOWNLOAD_TIERS = {Tier.ORDER, Tier.HINT, Tier.GENERIC}


def today_ist() -> date:
    return datetime.now(IST).date()


def daterange(start: date, end: date) -> Iterable[date]:
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


@dataclass
class CaptureStats:
    days: int = 0
    rows: int = 0
    pages: int = 0
    downloads: int = 0
    skipped_known: int = 0
    failures: int = 0
    tiers: Counter = field(default_factory=Counter)

    def summary(self) -> str:
        return (
            f"days={self.days} rows={self.rows} pages={self.pages} downloads={self.downloads} "
            f"known={self.skipped_known} failures={self.failures} tiers={dict(self.tiers)}"
        )


class Capturer:
    def __init__(
        self,
        corpus: Corpus,
        bse: BseSource | None,
        nse: NseSource | None,
        *,
        progress: Callable[[str], None] | None = None,
    ) -> None:
        self.corpus = corpus
        self.bse = bse
        self.nse = nse
        self.progress = progress or (lambda msg: log.info(msg))

    # -- BSE ---------------------------------------------------------------------------------
    def bse_day(self, day: date, *, refresh: bool = False, incremental: bool = False) -> list[dict]:
        """Return all BSE announcement rows for an IST day (cached in the corpus).

        ``incremental`` (for the day still in progress): keep the cached rows and read pages, newest
        first, only until a page brings nothing new.  The nightly pass lists the whole day again.
        """
        assert self.bse is not None
        rel = f"bse/ann/{day.isoformat()}.json"
        path = self.corpus.raw_path(rel)
        cached: dict = {}
        if path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
            if not refresh and cached.get("complete") and day < today_ist():
                return cached["rows"]
        known = {str(r.get("NEWSID")): r for r in cached.get("rows", [])} if incremental else {}
        rows: dict[str, dict] = dict(known)
        total = 0
        pages = 0
        for _page_no, page in self.bse.iter_pages(day, day):
            pages += 1
            total = max(total, page.total)
            new = 0
            for r in page.rows:
                key = str(r.get("NEWSID"))
                new += key not in rows
                rows[key] = r
            if known and not new:
                break
        out = sorted(rows.values(), key=lambda r: r.get("DT_TM") or "", reverse=True)
        complete = len(out) >= total and day < today_ist()
        self.corpus.write_raw(
            rel,
            json.dumps(
                {"date": day.isoformat(), "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                 "total": total, "pages": pages, "complete": complete, "rows": out},
                ensure_ascii=False,
            ),
        )
        self.progress(f"BSE {day}: {len(out)}/{total} rows in {pages} pages")
        return out

    def capture_bse(self, start: date, end: date, *, download: bool = True, refresh_today: bool = True,
                    tiers: Iterable[Tier] | None = None) -> CaptureStats:
        """List every announcement of each day and download the attachments of ``tiers``."""
        wanted = DOWNLOAD_TIERS if tiers is None else set(tiers)
        st = CaptureStats()
        for day in daterange(start, end):
            try:
                live = day >= today_ist()
                rows = self.bse_day(day, refresh=refresh_today and live, incremental=live)
            except (FetchError, CircuitOpen) as exc:
                self.progress(f"BSE {day}: listing failed: {exc}")
                st.failures += 1
                continue
            st.days += 1
            st.rows += len(rows)
            for row in rows:
                tri = triage_bse_row(row)
                st.tiers[tri.tier.value] += 1
                if not download or tri.tier not in wanted:
                    continue
                self._download_bse(row, tri.tier.value, st)
        return st

    def _download_bse(self, row: dict, tier: str, st: CaptureStats) -> None:
        assert self.bse is not None
        urls = self.bse.attachment_urls(row)
        if not urls:
            return
        if any(self.corpus.has(u) for u in urls):
            st.skipped_known += 1
            return
        if all(self.corpus.failed(u) for u in urls):
            return
        ref = {"exchange": "BSE", "newsid": row.get("NEWSID"), "scrip": row.get("SCRIP_CD"),
               "tier": tier, "dt": row.get("DissemDT") or row.get("DT_TM")}
        try:
            url, content, ctype = self.bse.download_attachment(row)
        except CircuitOpen:
            raise
        except FetchError as exc:
            st.failures += 1
            self.corpus.mark_failed(urls[0], str(exc), source="bse")
            return
        self.corpus.store(url, content, source="bse", kind="attachment", content_type=ctype, ref=ref)
        st.downloads += 1
        if st.downloads % 25 == 0:
            self.progress(f"  downloaded {st.downloads} BSE attachments")

    # -- NSE -----------------------------------------------------------------------------------
    def capture_nse_rss(self, *, download: bool = True, raw: bytes | None = None) -> CaptureStats:
        """Snapshot the live RSS (or process a saved snapshot passed as ``raw``)."""
        assert self.nse is not None
        st = CaptureStats()
        if raw is None:
            raw, items = self._fetch_rss()
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            self.corpus.write_raw(f"nse/rss/Online_announcements_{stamp}.xml", raw)  # only a whole feed is kept
        else:
            items = parse_rss(raw)
        st.rows = len(items)
        for it in items:
            tri = triage_nse_item(it.subject, it.description)
            st.tiers[tri.tier.value] += 1
            if not download or tri.tier not in DOWNLOAD_TIERS or not it.link:
                continue
            if self.corpus.has(it.link):
                st.skipped_known += 1
                continue
            if self.corpus.failed(it.link):
                continue
            ref = {"exchange": "NSE", "company": it.company, "subject": it.subject,
                   "published": it.published.isoformat() if it.published else None, "tier": tri.tier.value}
            try:
                url, content, ctype = self.nse.download(it.link)
            except CircuitOpen:
                raise
            except FetchError as exc:
                st.failures += 1
                self.corpus.mark_failed(it.link, str(exc), source="nse")
                continue
            self.corpus.store(url, content, source="nse", kind=it.kind, content_type=ctype, ref=ref)
            st.downloads += 1
        self.progress(f"NSE RSS: {st.summary()}")
        return st

    rss_pause_s = 5.0  # between fetches of a feed that came back cut off

    def _fetch_rss(self, attempts: int = 3) -> tuple[bytes, list]:
        """The live feed, whole.  NSE sometimes sends it cut off mid-item (seen 14 Dec 2026: the body ended at
        the previous response's length); such a copy is fetched again, and never saved."""
        last: Exception | None = None
        for attempt in range(attempts):
            raw = self.nse.rss()
            try:
                return raw, parse_rss(raw)
            except Exception as exc:  # defusedxml/ElementTree parse errors
                last = exc
                self.progress(f"NSE RSS came back incomplete ({exc}); fetching it again")
                if attempt + 1 < attempts:
                    time.sleep(self.rss_pause_s * (attempt + 1))
        raise FetchError(RSS_URL, f"the feed came back incomplete {attempts} times ({last})")

    def capture_nse_pr(self, start: date, end: date) -> CaptureStats:
        assert self.nse is not None
        st = CaptureStats()
        for day in daterange(start, end):
            if day.weekday() >= 5:
                continue
            rel = f"nse/pr/PR{day.strftime('%d%m%y')}.zip"
            if self.corpus.raw_path(rel).exists():
                continue
            try:
                bundle = self.nse.pr_bundle(day)
            except (FetchError, CircuitOpen) as exc:
                self.progress(f"NSE PR {day}: failed: {exc}")
                st.failures += 1
                continue
            if bundle is None:
                self.progress(f"NSE PR {day}: not available (holiday?)")
                continue
            self.corpus.write_raw(rel, bundle)
            st.days += 1
            st.downloads += 1
        self.progress(f"NSE PR: {st.summary()}")
        return st
