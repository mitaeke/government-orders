"""NSE corporate announcements via the public archive host.

* **Live**: ``nsearchives.nseindia.com/content/RSS/Online_announcements.xml`` — the current
  day's announcements with subject, description, attachment (PDF or XBRL) and timestamp.
* **History**: the daily "PR" bundle ``archives/equities/bhavcopy/pr/PRddmmyy.zip`` whose
  ``anddmmyyyy.txt`` lists every announcement of the day (no links, no times) and whose
  ``mcapddmmyyyy.csv`` gives issue size and market cap.
* **Optional**: the JSON API on ``www.nseindia.com`` (off by default — it is blocked from
  many cloud networks).

RSS links point at ``nsearchives.nseindia.in``; the ``.com`` archive host serves the same paths.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from defusedxml import ElementTree as DET

from govorders.sources.http import FetchError, PoliteClient

log = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

ARCHIVES = "https://nsearchives.nseindia.com"
RSS_URL = f"{ARCHIVES}/content/RSS/Online_announcements.xml"
PR_URL = f"{ARCHIVES}/archives/equities/bhavcopy/pr/PR{{ddmmyy}}.zip"
EQUITY_L_URL = f"{ARCHIVES}/content/equities/EQUITY_L.csv"
SME_EQUITY_L_URL = f"{ARCHIVES}/emerge/corporates/content/SME_EQUITY_L.csv"
BHAVCOPY_URL = f"{ARCHIVES}/content/cm/BhavCopy_NSE_CM_0_0_0_{{ymd}}_F_0000.csv.zip"
INDEX_CLOSE_URL = f"{ARCHIVES}/content/indices/ind_close_all_{{ddmmyyyy}}.csv"

NSE_WWW = "https://www.nseindia.com"
API_ANNOUNCEMENTS = f"{NSE_WWW}/api/corporate-announcements"


@dataclass(frozen=True)
class RssItem:
    company: str
    link: str
    description: str
    subject: str
    published: datetime | None
    kind: str  # "pdf" | "xbrl" | "other"
    raw: dict


def canonical_link(link: str) -> str:
    """Rewrite ``nsearchives.nseindia.in`` links to the ``.com`` archive host."""
    link = (link or "").strip()
    return re.sub(r"^https?://nsearchives\.nseindia\.in/", f"{ARCHIVES}/", link)


def parse_nse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    v = value.strip()
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y"):
        try:
            return datetime.strptime(v, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def link_kind(link: str) -> str:
    low = link.lower()
    if "/xbrl/" in low or low.endswith(".xml"):
        return "xbrl"
    if low.endswith(".pdf"):
        return "pdf"
    return "other"


def parse_rss(raw: bytes) -> list[RssItem]:
    root = DET.fromstring(raw)
    items: list[RssItem] = []
    for it in root.iter("item"):
        rec = {child.tag: (child.text or "").strip() for child in it}
        desc = rec.get("description", "")
        subject = ""
        if "|SUBJECT:" in desc:
            desc_main, subject = desc.rsplit("|SUBJECT:", 1)
            desc = desc_main.strip()
            subject = subject.strip()
        link = canonical_link(rec.get("link", ""))
        items.append(
            RssItem(
                company=rec.get("title", ""),
                link=link,
                description=desc,
                subject=re.sub(r"\s+", " ", subject),
                published=parse_nse_ts(rec.get("pubDate")),
                kind=link_kind(link),
                raw=rec,
            )
        )
    return items


@dataclass(frozen=True)
class PrAnnouncement:
    company: str
    symbol: str
    subject: str
    description: str
    line_no: int


def parse_an_txt(text: str) -> list[PrAnnouncement]:
    """Parse ``anDDMMYYYY.txt`` from the PR bundle.

    The file is a fixed layout: a company line ``<COMPANY NAME>`` followed by
    ``<SYMBOL> : <subject>`` and ``<SYMBOL> : <description>`` style lines; the exact format
    has varied, so this parser is deliberately tolerant and keeps the raw line number.
    """
    out: list[PrAnnouncement] = []
    lines = [ln.rstrip() for ln in text.splitlines()]
    i = 0
    pat = re.compile(r"^(?P<symbol>[A-Z0-9&\-\.]{1,20})\s*:\s*(?P<rest>.*)$")
    while i < len(lines):
        ln = lines[i].strip()
        if not ln:
            i += 1
            continue
        m = pat.match(ln)
        if m and i + 1 < len(lines):
            # "SYMBOL : subject" then (optionally) "SYMBOL : description"
            sym = m.group("symbol")
            subject = m.group("rest").strip()
            desc = ""
            m2 = pat.match(lines[i + 1].strip()) if i + 1 < len(lines) else None
            if m2 and m2.group("symbol") == sym:
                desc = m2.group("rest").strip()
                i += 1
            company = out_company = ""
            # company name is usually on the previous non-empty line
            j = i - 1 - (1 if desc else 0)
            while j >= 0 and not lines[j].strip():
                j -= 1
            if j >= 0 and not pat.match(lines[j].strip()):
                out_company = lines[j].strip()
            company = out_company
            out.append(PrAnnouncement(company=company, symbol=sym, subject=subject, description=desc, line_no=i + 1))
        i += 1
    return out


class NseSource:
    def __init__(self, client: PoliteClient, *, enable_api: bool = False) -> None:
        self.client = client
        self.enable_api = enable_api
        self._api_warm = False

    def rss(self) -> bytes:
        return self.client.get(RSS_URL, headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"}).content

    def pr_bundle(self, day: date) -> bytes | None:
        try:
            return self.client.get(PR_URL.format(ddmmyy=day.strftime("%d%m%y")), retries=2).content
        except FetchError as exc:
            if exc.status in (404, 403):
                return None
            raise

    @staticmethod
    def pr_members(bundle: bytes) -> dict[str, bytes]:
        with zipfile.ZipFile(io.BytesIO(bundle)) as zf:
            return {name: zf.read(name) for name in zf.namelist()}

    def download(self, url: str) -> tuple[str, bytes, str]:
        url = canonical_link(url)
        resp = self.client.get(url, headers={"Referer": f"{NSE_WWW}/"}, retries=2)
        return url, resp.content, resp.headers.get("content-type", "")

    def equity_list(self, sme: bool = False) -> list[dict]:
        raw = self.client.get(SME_EQUITY_L_URL if sme else EQUITY_L_URL).content
        text = raw.decode("utf-8-sig", errors="replace")
        return [{k.strip(): (v or "").strip() for k, v in row.items() if k} for row in csv.DictReader(io.StringIO(text))]

    # -- optional JSON API ------------------------------------------------------------------
    def api_announcements(self, day_from: date, day_to: date, index: str = "equities") -> list[dict]:
        if not self.enable_api:
            raise RuntimeError("NSE API disabled (GOVORDERS_ENABLE_NSE_API=false)")
        if not self._api_warm:
            self.client.get(NSE_WWW + "/", headers={"Accept": "text/html,*/*;q=0.8"})
            self._api_warm = True
        params = {"index": index, "from_date": day_from.strftime("%d-%m-%Y"), "to_date": day_to.strftime("%d-%m-%Y")}
        resp = self.client.get(API_ANNOUNCEMENTS, params=params, headers={"Accept": "application/json", "Referer": NSE_WWW + "/"})
        data = resp.json()
        return data if isinstance(data, list) else data.get("data", [])
