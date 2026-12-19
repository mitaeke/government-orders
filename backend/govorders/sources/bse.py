"""BSE corporate announcements, attachments and market files.

Access pattern (verified 2026-12-08): BSE's announcement API sits behind Akamai; it answers
JSON to a normal browser session — i.e. after the announcements page has been visited and
with the usual ``Referer``/``Origin`` headers.  Without the warm-up it returns 403.

The *broad sweep* (all categories) is the primary mode: order filings appear under many
categories (e.g. L&T files under "Others / None"), and the official
"Award of Order / Receipt of Order" sub-category also contains non-orders.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from govorders.sources.http import FetchError, PoliteClient

log = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

BSE_WWW = "https://www.bseindia.com"
BSE_API = "https://api.bseindia.com/BseIndiaAPI/api"
ANN_PAGE = f"{BSE_WWW}/corporates/ann.html"
ANN_ENDPOINT = f"{BSE_API}/AnnSubCategoryGetData/w"
ATTACH_LIVE = f"{BSE_WWW}/xml-data/corpfiling/AttachLive/"
ATTACH_HIS = f"{BSE_WWW}/xml-data/corpfiling/AttachHis/"
# older filings (PDFFLAG 2, e.g. 2017) are kept by the month they were filed: CorpAttachment/2017/6/<file>
ATTACH_CORP = f"{BSE_WWW}/xml-data/corpfiling/CorpAttachment/"
RSS_URL = f"{BSE_WWW}/data/xml/announcements.xml"
BHAVCOPY_URL = f"{BSE_WWW}/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{{ymd}}_F_0000.CSV"
# the bhavcopy before UDiFF (2024): a zip named by the day as DDMMYY
BHAVCOPY_OLD_URL = f"{BSE_WWW}/download/BhavCopy/Equity/EQ_ISINCODE_{{dmy}}.zip"

# financial results as data (govorders.fundamentals): the latest periods of a company, and one period's figures
RESULTS_SUMMARY = f"{BSE_API}/TabResults_PAR/w"
RESULTS_STANDALONE = f"{BSE_API}/Corp_detailedResult_Transpose_ng/w"
RESULTS_CONSOLIDATED = f"{BSE_API}/Corp_BSEDnBResults_SEBI_Consolidated_Res_ng/w"

ORDER_CATEGORY = "Company Update"
ORDER_SUBCATEGORY = "Award of Order / Receipt of Order"

API_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Referer": f"{BSE_WWW}/",
    "Origin": BSE_WWW,
}

PAGE_SIZE = 50


@dataclass(frozen=True)
class BsePage:
    rows: list[dict]
    total: int
    raw: bytes


def parse_bse_ts(value: str | None) -> datetime | None:
    """Parse BSE timestamps such as ``2026-12-08T16:28:36.67`` (IST, naive) to aware IST."""
    if not value:
        return None
    v = value.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(v, fmt)
        except ValueError:
            # BSE sometimes sends 1-2 digit fractions; normalise to microseconds.
            if "." in v and fmt.endswith("%f"):
                head, frac = v.split(".", 1)
                try:
                    dt = datetime.strptime(f"{head}.{frac[:6].ljust(6, '0')}", fmt)
                except ValueError:
                    continue
            else:
                continue
        return dt.replace(tzinfo=IST)
    return None


class BseSource:
    def __init__(self, client: PoliteClient) -> None:
        self.client = client
        self._warmed_at: float | None = None

    # -- session ---------------------------------------------------------------------------
    def warm_up(self, force: bool = False) -> None:
        if not force and self._warmed_at is not None and time.monotonic() - self._warmed_at < 20 * 60:
            return
        self.client.get(ANN_PAGE, headers={"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"})
        self._warmed_at = time.monotonic()

    # -- announcements -----------------------------------------------------------------------
    def announcements_page(
        self,
        day_from: date,
        day_to: date,
        page: int = 1,
        *,
        category: str = "-1",
        subcategory: str = "-1",
        scrip: str = "",
    ) -> BsePage:
        self.warm_up()
        params = {
            "pageno": page,
            "strCat": category,
            "strPrevDate": day_from.strftime("%Y%m%d"),
            "strScrip": scrip,
            "strSearch": "P",
            "strToDate": day_to.strftime("%Y%m%d"),
            "strType": "C",
            "subcategory": subcategory,
        }
        try:
            resp = self.client.get(ANN_ENDPOINT, params=params, headers=API_HEADERS)
        except FetchError as exc:
            if exc.status == 403:  # session expired — warm up once and retry
                self.warm_up(force=True)
                resp = self.client.get(ANN_ENDPOINT, params=params, headers=API_HEADERS)
            else:
                raise
        data = resp.json()
        rows = data.get("Table") or []
        total_rows = data.get("Table1") or [{}]
        total = int(total_rows[0].get("ROWCNT") or 0) if total_rows else 0
        return BsePage(rows=rows, total=total, raw=resp.content)

    def iter_pages(
        self,
        day_from: date,
        day_to: date,
        *,
        category: str = "-1",
        subcategory: str = "-1",
        max_pages: int = 400,
    ) -> Iterator[tuple[int, BsePage]]:
        page = 1
        seen = 0
        while page <= max_pages:
            p = self.announcements_page(day_from, day_to, page, category=category, subcategory=subcategory)
            yield page, p
            seen += len(p.rows)
            if not p.rows or seen >= p.total or len(p.rows) < PAGE_SIZE:
                break
            page += 1

    # -- financial results ------------------------------------------------------------------------
    def _api_text(self, url: str, params: dict) -> str:
        """An API answer as text, from a warmed-up session (warmed again once if it has expired)."""
        self.warm_up()
        try:
            resp = self.client.get(url, params=params, headers=API_HEADERS, retries=2)
        except FetchError as exc:
            if exc.status != 403:
                raise
            self.warm_up(force=True)
            resp = self.client.get(url, params=params, headers=API_HEADERS, retries=2)
        return resp.text

    def results_summary(self, scrip: str) -> str:
        """The company's latest results (its last year and quarters, with their period codes)."""
        return self._api_text(RESULTS_SUMMARY, {"scripcode": scrip, "tabtype": "RESULTS"})

    def results_period(self, scrip: str, code: str, *, consolidated: bool) -> str:
        """One period's results (``code``: "129.50" for the year to March 2026), consolidated or standalone; an
        empty answer when the company filed none of that kind."""
        if consolidated:
            return self._api_text(RESULTS_CONSOLIDATED, {"type1": "c", "strtype": code, "strscripcd": scrip,
                                                         "strscripname": "", "strresultType": "", "action": "show"})
        return self._api_text(RESULTS_STANDALONE, {"Scrip_cd": scrip, "Qtr": code})

    # -- attachments ----------------------------------------------------------------------------
    @staticmethod
    def attachment_urls(row: dict) -> list[str]:
        """Where the filing's document may be, most likely first: AttachLive while it is new, AttachHis later,
        and CorpAttachment/<year>/<month>/ for older filings (PDFFLAG 2), by the month of the filing (the
        dissemination's, then the submission's when it differs)."""
        name = (row.get("ATTACHMENTNAME") or "").strip()
        if not name:
            return []
        flag = str(row.get("PDFFLAG", "0")).strip()
        live, his = ATTACH_LIVE + name, ATTACH_HIS + name
        if flag == "2":
            months: list[str] = []
            for k in ("NEWS_DT", "DissemDT", "DT_TM", "News_submission_dt"):
                ts = parse_bse_ts(row.get(k))
                if ts is not None and (m := f"{ts.year}/{ts.month}/") not in months:
                    months.append(m)
            return [ATTACH_CORP + m + name for m in months] + [his, live]
        return [his, live] if flag == "1" else [live, his]

    def download_attachment(self, row: dict) -> tuple[str, bytes, str]:
        last: FetchError | None = None
        for url in self.attachment_urls(row):
            try:
                resp = self.client.get(url, headers={"Referer": f"{BSE_WWW}/"}, retries=2)
            except FetchError as exc:
                last = exc
                if exc.status in (404, 403, 410):
                    continue
                raise
            return url, resp.content, resp.headers.get("content-type", "")
        raise last or FetchError(str(row.get("ATTACHMENTNAME")), "no attachment")

    # -- misc ------------------------------------------------------------------------------------
    def rss(self) -> bytes:
        return self.client.get(RSS_URL).content

    def bhavcopy(self, day: date) -> bytes:
        return self.client.get(BHAVCOPY_URL.format(ymd=day.strftime("%Y%m%d"))).content

    def bhavcopy_old(self, day: date) -> bytes:
        return self.client.get(BHAVCOPY_OLD_URL.format(dmy=day.strftime("%d%m%y")),
                               headers={"Referer": f"{BSE_WWW}/"}).content


def announcement_url(row: dict) -> str:
    """Public page for an announcement (used for 'view on BSE' links)."""
    news_id = row.get("NEWSID", "")
    scrip = row.get("SCRIP_CD", "")
    return f"{BSE_WWW}/stock-share-price/x/y/{scrip}/corp-announcements/?newsid={news_id}"
