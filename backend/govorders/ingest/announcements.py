"""Load captured announcements (BSE day files, NSE RSS snapshots, NSE PR bundles) into the database.

Idempotent: announcements are keyed by ``(exchange, exch_id)`` and documents by sha256, so the
same corpus can be ingested any number of times.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.capture.corpus import Corpus
from govorders.db.models import Announcement, Document
from govorders.ingest.companies import CompanyResolver
from govorders.pipeline.classify.triage import triage_bse_row, triage_nse_item
from govorders.sources.bse import BseSource, parse_bse_ts
from govorders.sources.nse import NseSource, PrAnnouncement, RssItem, parse_an_txt, parse_rss, subject_is_xbrl

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")


@dataclass
class IngestStats:
    created: int = 0
    existing: int = 0
    documents: int = 0
    linked_listing: int = 0
    by_tier: Counter = field(default_factory=Counter)

    def __str__(self) -> str:
        return (f"created={self.created} existing={self.existing} documents={self.documents} "
                f"pr_matched_rss={self.linked_listing} tiers={dict(self.by_tier)}")


_BR = re.compile(r"<\s*br\s*/?\s*>", re.I)


def clean_bse_text(s: str | None) -> str:
    """BSE escapes apostrophes as two single quotes ("company''s"), pads with spaces and breaks headlines with
    "<BR>" tags (a tag left in would run a sentence into the next: an awarder "PGCIL.<BR> Please take ...")."""
    return re.sub(r"\s+", " ", _BR.sub(" ", (s or "").replace("''", "'"))).strip()


def bse_subject(newssub: str, scrip: object) -> str:
    """Strip the "<Company> - <scrip> - " prefix BSE puts in front of the subject."""
    s = clean_bse_text(newssub)
    parts = s.split(" - ")
    code = str(scrip or "").strip()
    for i, p in enumerate(parts[:3]):
        if code and p.strip() == code:
            return " - ".join(parts[i + 1:]).strip() or s
    return s


def subject_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower().replace("-xbrl", " xbrl")).strip()


class DocumentIndex:
    """Get-or-create :class:`Document` rows for corpus blobs."""

    def __init__(self, session: Session, corpus: Corpus) -> None:
        self.session = session
        self.corpus = corpus
        self._cache: dict[str, Document] = {}

    def for_url(self, url: str | None) -> Document | None:
        if not url:
            return None
        entry = self.corpus.get(url)
        if entry is None:
            return None
        doc = self._cache.get(entry.sha256)
        if doc is None:
            doc = self.session.scalar(select(Document).where(Document.sha256 == entry.sha256))
            if doc is None:
                doc = Document(sha256=entry.sha256, ext=entry.ext, size=entry.size, path=entry.path)
                self.session.add(doc)
                self.session.flush()
            self._cache[entry.sha256] = doc
        return doc


def _existing_ids(session: Session, exchange: str, ids: list[str]) -> dict[str, Announcement]:
    out: dict[str, Announcement] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for a in session.scalars(select(Announcement).where(Announcement.exchange == exchange,
                                                            Announcement.exch_id.in_(chunk))):
            out[a.exch_id] = a
    return out


# ---------------------------------------------------------------------------------------------
# BSE
# ---------------------------------------------------------------------------------------------
def ingest_bse_rows(session: Session, rows: list[dict], *, companies: CompanyResolver, docs: DocumentIndex,
                    source: str = "bse_api", tiers: set[str] | None = None) -> IngestStats:
    """Store BSE's announcement rows (all of them, or only those of ``tiers``: the history walk keeps only the
    filings it reads, so years of BSE's other announcements do not fill the database)."""
    st = IngestStats()
    existing = _existing_ids(session, "BSE", [str(r.get("NEWSID")) for r in rows])
    for r in rows:
        exch_id = str(r.get("NEWSID") or "").strip()
        if not exch_id:
            continue
        tri = triage_bse_row(r)
        st.by_tier[tri.tier.value] += 1
        if tiers is not None and tri.tier.value not in tiers:
            continue
        urls = BseSource.attachment_urls(r)
        url = next((u for u in urls if docs.corpus.has(u)), urls[0] if urls else None)
        a = existing.get(exch_id)
        if a is not None:
            st.existing += 1
            if a.document_id is None and (doc := docs.for_url(url)) is not None:
                a.document_id = doc.id
                a.attachment_url = url
                st.documents += 1
            continue
        dissem = parse_bse_ts(r.get("DissemDT") or r.get("NEWS_DT") or r.get("DT_TM"))
        if dissem is None:
            continue
        company = companies.for_bse(r.get("SCRIP_CD"), clean_bse_text(r.get("SLONGNAME")))
        headline = clean_bse_text(" ".join(x for x in (r.get("HEADLINE"), r.get("MORE")) if x))
        doc = docs.for_url(url)
        a = Announcement(
            exchange="BSE", source=source, exch_id=exch_id, company_id=company.id,
            company_name=clean_bse_text(r.get("SLONGNAME")), scrip=str(r.get("SCRIP_CD") or "") or None,
            subject=bse_subject(r.get("NEWSSUB") or "", r.get("SCRIP_CD")), headline=headline,
            category=clean_bse_text(r.get("CATEGORYNAME")) or None,
            subcategory=clean_bse_text(r.get("SUBCATNAME")) or None,
            disseminated_at=dissem, submitted_at=parse_bse_ts(r.get("News_submission_dt")),
            ist_date=dissem.astimezone(IST).date(), attachment_url=url,
            attachment_kind=("pdf" if (url or "").lower().endswith(".pdf") else ("other" if url else None)),
            is_xbrl=False, tier=tri.tier.value, document_id=doc.id if doc else None, raw=r,
        )
        session.add(a)
        st.created += 1
        if doc:
            st.documents += 1
    session.flush()
    return st


def ingest_bse_corpus(session: Session, corpus: Corpus, *, companies: CompanyResolver,
                      days: list[date] | None = None, tiers: set[str] | None = None) -> IngestStats:
    total = IngestStats()
    docs = DocumentIndex(session, corpus)
    for path in sorted(corpus.raw_path("bse/ann").glob("*.json")):
        day = date.fromisoformat(path.stem)
        if days is not None and day not in days:
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        st = ingest_bse_rows(session, payload.get("rows", []), companies=companies, docs=docs, tiers=tiers)
        log.info("BSE %s: %s", day, st)
        _accumulate(total, st)
    return total


# ---------------------------------------------------------------------------------------------
# NSE live RSS
# ---------------------------------------------------------------------------------------------
def rss_exch_id(it: RssItem) -> str:
    if it.link:
        return it.link.rsplit("/", 1)[-1][:160]
    basis = f"{it.company}|{it.subject}|{it.published.isoformat() if it.published else ''}|{it.description[:200]}"
    return "rss:" + hashlib.sha1(basis.encode()).hexdigest()


def _link_prefix(link: str) -> str | None:
    name = link.rsplit("/", 1)[-1]
    m = re.match(r"([A-Za-z0-9&\-]+?)_\d{8}", name)
    return m.group(1) if m else None


def ingest_nse_rss(session: Session, items: list[RssItem], *, companies: CompanyResolver, docs: DocumentIndex
                   ) -> IngestStats:
    st = IngestStats()
    ids = [rss_exch_id(it) for it in items]
    existing = _existing_ids(session, "NSE", ids)
    for it, exch_id in zip(items, ids, strict=True):
        tri = triage_nse_item(it.subject, it.description)
        st.by_tier[tri.tier.value] += 1
        if exch_id in existing:
            st.existing += 1
            a = existing[exch_id]
            if a.document_id is None and (doc := docs.for_url(it.link)) is not None:
                a.document_id = doc.id
                st.documents += 1
            continue
        if it.published is None:
            continue
        company = companies.for_nse(name=it.company, link_prefix=_link_prefix(it.link) if it.kind == "pdf" else None)
        doc = docs.for_url(it.link)
        a = Announcement(
            exchange="NSE", source="nse_rss", exch_id=exch_id, company_id=company.id, company_name=it.company,
            scrip=company.nse_symbol, subject=it.subject, headline=it.description,
            disseminated_at=it.published, ist_date=it.published.astimezone(IST).date(),
            attachment_url=it.link or None, attachment_kind=it.kind if it.link else None,
            is_xbrl=it.kind == "xbrl", tier=tri.tier.value, document_id=doc.id if doc else None, raw=it.raw,
        )
        session.add(a)
        existing[exch_id] = a
        st.created += 1
        if doc:
            st.documents += 1
    session.flush()
    return st


def ingest_nse_rss_corpus(session: Session, corpus: Corpus, *, companies: CompanyResolver) -> IngestStats:
    total = IngestStats()
    docs = DocumentIndex(session, corpus)
    for path in sorted(corpus.raw_path("nse/rss").glob("*.xml")):
        try:
            items = parse_rss(path.read_bytes())
        except Exception as exc:  # a truncated snapshot must not stop the rest
            log.warning("NSE RSS %s unreadable: %s", path.name, exc)
            continue
        st = ingest_nse_rss(session, items, companies=companies, docs=docs)
        log.info("NSE RSS %s: %s", path.name, st)
        _accumulate(total, st)
    return total


# ---------------------------------------------------------------------------------------------
# NSE daily PR bundle (history: every announcement of a day, without links or times)
# ---------------------------------------------------------------------------------------------
def pr_day_from_name(name: str) -> date | None:
    m = re.match(r"PR(\d{2})(\d{2})(\d{2})\.zip$", name)
    if not m:
        return None
    dd, mm, yy = (int(x) for x in m.groups())
    return date(2000 + yy, mm, dd)


def ingest_nse_pr_rows(session: Session, day: date, rows: list[PrAnnouncement], *, companies: CompanyResolver
                       ) -> IngestStats:
    """Add PR rows that are not already present as RSS announcements of the same company and day."""
    st = IngestStats()
    rss_left: Counter = Counter()
    for a in session.scalars(select(Announcement).where(Announcement.exchange == "NSE",
                                                        Announcement.source == "nse_rss",
                                                        Announcement.ist_date == day)):
        rss_left[(a.company_id, subject_key(a.subject))] += 1
    seen: Counter = Counter()
    keyed: list[tuple[str, PrAnnouncement]] = []
    for r in rows:
        basis = f"{day.isoformat()}|{r.symbol}|{subject_key(r.subject)}|{r.description[:300]}"
        h = hashlib.sha1(basis.encode()).hexdigest()[:20]
        seen[h] += 1
        keyed.append((f"pr:{day.strftime('%Y%m%d')}:{r.symbol}:{h}#{seen[h]}", r))
    existing = _existing_ids(session, "NSE", [k for k, _ in keyed])
    for exch_id, r in keyed:
        tri = triage_nse_item(r.subject, r.description)
        st.by_tier[tri.tier.value] += 1
        if exch_id in existing:
            st.existing += 1
            continue
        company = companies.for_nse(name=r.company, symbol=r.symbol)
        k = (company.id, subject_key(r.subject))
        if rss_left[k] > 0:
            rss_left[k] -= 1
            st.linked_listing += 1
            continue
        session.add(Announcement(
            exchange="NSE", source="nse_pr", exch_id=exch_id, company_id=company.id, company_name=r.company,
            scrip=r.symbol, subject=r.subject, headline=r.description, disseminated_at=None, ist_date=day,
            attachment_url=None, attachment_kind=None, is_xbrl=subject_is_xbrl(r.subject),
            tier=tri.tier.value, raw={"line": r.line_no, "symbol": r.symbol},
        ))
        st.created += 1
    session.flush()
    return st


def ingest_nse_pr_corpus(session: Session, corpus: Corpus, *, companies: CompanyResolver,
                         days: list[date] | None = None) -> IngestStats:
    total = IngestStats()
    for path in sorted(corpus.raw_path("nse/pr").glob("PR*.zip")):
        day = pr_day_from_name(path.name)
        if day is None or (days is not None and day not in days):
            continue
        try:
            members = NseSource.pr_members(path.read_bytes())
        except Exception as exc:
            log.warning("NSE PR %s unreadable: %s", path.name, exc)
            continue
        an = next((v for k, v in members.items() if Path(k).name.lower().startswith("an")
                   and k.lower().endswith(".txt")), None)
        if an is None:
            continue
        rows = parse_an_txt(an.decode("utf-8", errors="replace"))
        st = ingest_nse_pr_rows(session, day, rows, companies=companies)
        log.info("NSE PR %s: %s", day, st)
        _accumulate(total, st)
    return total


def _accumulate(total: IngestStats, st: IngestStats) -> None:
    total.created += st.created
    total.existing += st.existing
    total.documents += st.documents
    total.linked_listing += st.linked_listing
    total.by_tier.update(st.by_tier)

