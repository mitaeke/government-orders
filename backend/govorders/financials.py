"""Each company's financials for the order book's valuation (docs/GUIDE.md, "Financials"): the trailing twelve
months' (TTM) profit and loss, and the balance sheet (book value, borrowings, cash), as of its latest results.

* **Which companies.** Those with valued orders and a BSE listing, the newest orders' companies first. A company is
  read once the quarter its latest results are due for (45 days after a quarter's end, 60 after its year's) has
  results stored, and asked again after ``RECHECK_DAYS`` while they are not out yet.
* **What is read.** The company's results filings on BSE (category "Result") of the last ``LISTING_DAYS`` days; the
  newest one with a PDF is the latest results. Its quarter is the last quarter end before it was filed (or the one
  before, for a late filer). BSE's own figures for the four quarters to then (consolidated when the company files
  them, else standalone) are summed: the anchor. The PDF's statements are then read (govorders.resultspdf); its TTM
  lines are kept when its columns give the anchor's revenue and each line passes its check.
* **When the PDF does not read** (a scan without text, garbled figures): the TTM is BSE's four quarters summed, its
  source "bse", and the balance sheet is left empty.
* **Refusals.** After ``MAX_FAILURES`` failed calls in a row, or when BSE stops answering (CircuitOpen), the run stops
  asking; the companies left are counted for the next run.

Each quarter fetched is kept (QuarterlyResult): it anchors the next TTM, and gives each order the TTM revenue known on
its day (govorders.enrich).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from govorders.db.models import Company, CompanyFinancials, OrderEvent, QuarterlyResult
from govorders.fundamentals import (
    MAX_FAILURES,
    MILLION,
    Figures,
    month_end,
    parse_consolidated,
    parse_standalone,
    quarter_code,
)

log = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
# the results PDFs' reader: a company read only in part (BSE's quarters, or no balance sheet) by an older one is read
# again at once
READER = "r2"
LISTING_DAYS = 200  # the results filings looked at: the latest quarter's and the one's before
RECHECK_DAYS = 7  # a company whose latest results are not out (or not read) is asked again a week later
MAX_PDF_BYTES = 40 * 2**20
# a balance sheet stating no unit takes the results statement's when total assets are this many times TTM revenue
# (a unit off by 100× would put them far outside)
BS_FIT = (0.05, 50.0)
PDF_PAGES = 40
FIELDS = ("revenue", "other_income", "pbt", "pbt_before_exceptional", "net_profit", "finance_costs", "depreciation")


# -- quarters --------------------------------------------------------------------------------------------------------
def quarter_end(d: date) -> date:
    """The end of the quarter ``d`` is in."""
    return month_end(d.year, ((d.month - 1) // 3 + 1) * 3)


def previous_quarter(q: date) -> date:
    """The end of the quarter before the one ending on ``q``."""
    return quarter_end(date(q.year, q.month, 1) - timedelta(days=80))


def quarter_before(d: date) -> date:
    """The last quarter end strictly before ``d``."""
    q = quarter_end(d)
    return q if q < d else previous_quarter(q)


def filing_days(q: date, fy_end_month: int) -> int:
    """Days a company has to file a quarter's results: 60 for its year's last quarter, else 45."""
    return 60 if q.month == fy_end_month else 45


def due_quarter(today: date, fy_end_month: int = 3) -> date:
    """The latest quarter whose results had to be out by ``today``."""
    q = quarter_before(today)
    while q + timedelta(days=filing_days(q, fy_end_month)) > today:
        q = previous_quarter(q)
    return q


def known_on(q: date, fy_end_month: int, filed_on: date | None) -> date:
    """The day a quarter's results were out: when BSE has them listed, else the last day the rules allowed."""
    return filed_on or q + timedelta(days=filing_days(q, fy_end_month))


def ttm_known_on(quarters: dict[str, dict[date, QuarterlyResult]], day: date, fy_end_month: int = 3
                 ) -> tuple[int, date, str] | None:
    """The revenue of the last four quarters in a row whose results were out by ``day``, the group's when the
    company has them, else its own: (revenue ₹, the last quarter's end, basis), or None."""
    for basis in ("consolidated", "standalone"):
        qs = {q: r for q, r in (quarters.get(basis) or {}).items() if r.status == "ok" and r.revenue_inr}
        known = [q for q, r in qs.items() if known_on(q, fy_end_month, r.filed_on) <= day]
        if not known:
            continue
        run = [max(known)]
        while len(run) < 4 and previous_quarter(run[-1]) in qs:
            run.append(previous_quarter(run[-1]))
        if len(run) == 4:
            return sum(qs[q].revenue_inr for q in run), run[0], basis
    return None


# -- the report ------------------------------------------------------------------------------------------------------
@dataclass
class FinReport:
    companies: int = 0
    read: int = 0  # TTM read from the PDF
    bse: int = 0  # TTM from BSE's quarters only
    balance_sheets: int = 0
    missing: int = 0  # nothing out yet (or no quarters on BSE: a half-yearly filer)
    failed: int = 0
    left: int = 0
    stopped: str | None = None
    seconds: float = 0.0

    def summary(self) -> str:
        parts = [f"financials: {self.companies} companies read"]
        if self.companies:
            parts.append(f"{self.read} TTM from results PDFs, {self.bse} from BSE's quarters only, "
                         f"{self.balance_sheets} balance sheets, {self.missing} with nothing to read yet")
        if self.failed:
            parts.append(f"{self.failed} failed")
        if self.left:
            parts.append(f"{self.left} more to come")
        out = "; ".join(parts)
        return out + (f"; stopped: {self.stopped}" if self.stopped else "")


def _inr(v: Decimal | None) -> int | None:
    return int(v.to_integral_value()) if v is not None else None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class Financials:
    """Read the companies' latest financials, newest orders' companies first, within a time budget."""

    def __init__(self, session: Session, bse, *, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC), pdf_reader=None) -> None:
        self.s = session
        self.bse = bse
        self.clock = clock
        self.now = now
        self._read_pdf = pdf_reader

    # -- what is due --------------------------------------------------------------------------------------------
    def plan(self) -> list[Company]:
        last = dict(self.s.execute(
            select(OrderEvent.company_id, func.max(OrderEvent.ist_date)).where(
                OrderEvent.company_id.is_not(None), OrderEvent.value_inr_sort.is_not(None))
            .group_by(OrderEvent.company_id)).all())
        cos = list(self.s.scalars(select(Company).where(Company.id.in_(list(last)), Company.bse_scrip.is_not(None))))
        cos.sort(key=lambda c: (last[c.id], c.id), reverse=True)
        latest: dict[int, CompanyFinancials] = {}
        for row in self.s.scalars(select(CompanyFinancials).order_by(CompanyFinancials.period_end)):
            latest[row.company_id] = row
        today = self.now().date()
        stale = self.now() - timedelta(days=RECHECK_DAYS)
        out = []
        for c in cos:
            if c.listing_status == "delisted" or c.is_sme:  # SME companies file half-yearly: BSE has no quarters
                continue
            row = latest.get(c.id)
            outdated = row is not None and row.status in ("bse", "partial") and row.reader != READER
            if row is not None and not outdated and row.fetched_at is not None and _aware(row.fetched_at) > stale:
                continue  # asked this week
            if row is not None and not outdated and row.status != "missing" \
                    and row.period_end >= due_quarter(today, c.fy_end_month or 3):
                continue  # up to date
            out.append(c)
        return out

    # -- BSE's quarters -----------------------------------------------------------------------------------------
    def quarters(self, c: Company, end: date, basis: str, n: int = 4) -> list[QuarterlyResult]:
        """The ``n`` quarters to ``end``, stored ones reused; a quarter BSE does not have is stored as missing."""
        have = {(r.period_end): r for r in self.s.scalars(select(QuarterlyResult).where(
            QuarterlyResult.company_id == c.id, QuarterlyResult.basis == basis))}
        out = []
        q = end
        for _ in range(n):
            row = have.get(q)
            if row is None or row.status != "ok":
                row = self._fetch_quarter(c, q, basis, row)
            out.append(row)
            if row.status != "ok":
                break  # an anchor needs all four
            q = previous_quarter(q)
        return out

    def _fetch_quarter(self, c: Company, q: date, basis: str, row: QuarterlyResult | None) -> QuarterlyResult:
        consolidated = basis == "consolidated"
        text = self.bse.results_period(str(c.bse_scrip), f"{quarter_code(q)}.00", consolidated=consolidated)
        f: Figures | None = (parse_consolidated if consolidated else parse_standalone)(text)
        if row is None:
            row = QuarterlyResult(company_id=c.id, basis=basis, period_end=q)
            self.s.add(row)
        row.fetched_at = self.now()
        ok = f is not None and f.revenue is not None and f.fy_end == q
        row.status = "ok" if ok else "missing"
        for k in FIELDS:
            v = getattr(f, k) if ok else None
            setattr(row, f"{k}_inr", int((v * MILLION).to_integral_value()) if v is not None else None)
        return row

    def anchor(self, c: Company, end: date):
        """BSE's four quarters to ``end`` summed (consolidated when filed, else standalone), or None."""
        from govorders.resultspdf import Anchor

        for basis in ("consolidated", "standalone"):
            # a fifth quarter: the TTM of the orders between the quarter's end and its results' day
            qs = self.quarters(c, end, basis, n=5)[:4]
            if len(qs) == 4 and all(q.status == "ok" for q in qs):
                def total(k: str, qs: list[QuarterlyResult] = qs) -> Decimal | None:
                    vs = [getattr(q, f"{k}_inr") for q in qs]
                    return None if any(v is None for v in vs) else Decimal(sum(vs))
                return Anchor(period_end=end, basis=basis, revenue=total("revenue") or Decimal(0), pbt=total("pbt"),
                              pbt_before_exceptional=total("pbt_before_exceptional"),
                              net_profit=total("net_profit"), finance_costs=total("finance_costs"),
                              depreciation=total("depreciation"),
                              quarter_revenues=tuple(Decimal(q.revenue_inr or 0) for q in qs))
        return None

    # -- the results filing -------------------------------------------------------------------------------------
    def filings(self, c: Company) -> list[dict]:
        """The company's results filings with a document, newest first."""
        today = self.now().date()
        page = self.bse.announcements_page(today - timedelta(days=LISTING_DAYS), today, 1, category="Result",
                                           scrip=str(c.bse_scrip))
        rows = [r for r in page.rows if (r.get("ATTACHMENTNAME") or "").lower().endswith(".pdf")
                and "result" in (r.get("SUBCATNAME") or r.get("CATEGORYNAME") or "result").lower()]
        rows.sort(key=lambda r: _filed(r) or datetime.min.replace(tzinfo=UTC), reverse=True)
        return rows

    def read_company(self, c: Company) -> CompanyFinancials:
        """Read and store the company's latest financials; returns the stored row."""
        from govorders.resultspdf import balance_sheet, read_ttm, ttm_columns, unit_confirmed

        fy_month = c.fy_end_month or 3
        filings = self.filings(c)
        newest = filings[0] if filings else None
        filed = _filed(newest) if newest else None
        ends = [quarter_before(filed.date())] if filed else []
        if ends:
            ends.append(previous_quarter(ends[0]))
        else:
            ends = [due_quarter(self.now().date(), fy_month)]
        anchor = None
        for end in ends:
            anchor = self.anchor(c, end)
            if anchor is not None:
                break
        period = anchor.period_end if anchor else ends[0]
        self._filed_on(c, filings)
        row = self.s.scalar(select(CompanyFinancials).where(CompanyFinancials.company_id == c.id,
                                                            CompanyFinancials.period_end == period))
        if row is None:
            row = CompanyFinancials(company_id=c.id, period_end=period, status="missing")
            self.s.add(row)
        row.fetched_at, row.reader = self.now(), READER
        problems: list[str] = []
        if anchor is None:
            row.status = "missing"
            row.problems = ["BSE has no four quarters of results to this quarter (a half-yearly filer, or not out)"]
            return row
        sts = []
        if newest is not None:
            row.attachment, row.filed_at = (newest.get("ATTACHMENTNAME") or "")[:200], filed
            try:
                content = self._download(newest)
            except ValueError as exc:
                problems.append(str(exc))
                content = None
            if content is not None:
                sts = self._statements(content, problems)
                self._stated_book(c, content, row.attachment, period)
        # the anchor's basis; a statement whose page does not say is the anchor's when its columns give the anchor's
        # revenue to the rounding (the group's and the company's own revenue differ)
        sts = [st for st in sts if st.basis in (anchor.basis, None)]
        pl_seen = any(st.kind == "pl" for st in sts)
        year_end = period.month == fy_month
        ttms = []
        for st in (st for st in sts if st.kind == "pl"):
            cols = ttm_columns(st, anchor, year_end=year_end)
            if cols is not None:
                ttms.append((st, read_ttm(st, cols, anchor)))
        best = max(ttms, key=lambda t: (len(t[1].checked), st_said(t[0]), -len(t[1].problems)), default=None)
        if best is not None and best[0].basis is None:
            best[0].basis = anchor.basis
        matched = best[0] if best is not None else None
        # a balance sheet whose page does not say: the anchor's only beside the statement it matched
        sts = [st for st in sts if st.basis == anchor.basis or (
            st.kind == "bs" and matched is not None and st.page in (matched.page, matched.page + 1))]
        if best is not None:
            st, t = best
            row.ttm_source, row.unit = "pdf", st.unit
            lines = {k: _inr(v) for k, v in t.lines.items()}
            row.ttm_checked = t.checked
            problems += t.problems
            pages = [st.page]
        else:
            if pl_seen:
                problems.append("the results PDF's columns do not give BSE's TTM revenue (a garbled or missing figure)")
            elif newest is None:
                problems.append("no results PDF on BSE")
            elif not problems:
                problems.append("no statement of results read in the PDF (a scan without text?)")
            row.ttm_source, row.unit = "bse", None
            lines = {"revenue": _inr(anchor.revenue), "pbt": _inr(anchor.pbt),
                     "pbt_before_exceptional": _inr(anchor.pbt_before_exceptional), "pat": _inr(anchor.net_profit),
                     "finance_costs": _inr(anchor.finance_costs), "depreciation": _inr(anchor.depreciation)}
            if anchor.basis == "standalone":
                lines["pat_owners"] = lines["pat"]  # a company's own profit is all its owners'
            row.ttm_checked = []
            pages = []
        row.ttm_basis = anchor.basis
        for k in ("revenue", "other_income", "pbt", "pbt_before_exceptional", "pat", "pat_owners", "finance_costs",
                  "depreciation"):
            setattr(row, f"{k}_inr", lines.get(k))
        # the balance sheet: of the same basis, in the unit of a results statement BSE's figures confirm
        row.bs_basis = row.book_value_inr = row.borrowings_inr = row.cash_inr = row.total_assets_inr = None
        row.bs_notes = None
        unit = row.unit or next((st.unit for st in sts if st.kind == "pl" and unit_confirmed(st, anchor)), None)
        for st in (st for st in sts if st.kind == "bs"):
            if unit is None:
                problems.append("the balance sheet's unit is not confirmed (no results statement agrees with BSE's "
                                "figures)")
                break
            inherited = st.unit is None
            if inherited:
                st.unit = unit  # the page states none: the results statement's, if its totals fit (below)
            elif st.unit != unit:
                problems.append(f"the balance sheet's unit ({st.unit}) is not the results statement's ({unit})")
                continue
            b = balance_sheet(st)
            if not b.ok:
                problems += [f"balance sheet: {p}" for p in b.problems]
                continue
            if inherited and not (b.total_assets and anchor.revenue
                                  and BS_FIT[0] <= b.total_assets / anchor.revenue <= BS_FIT[1]):
                problems.append("balance sheet: it states no unit, and its totals do not fit the results statement's")
                continue
            if inherited:
                b.notes.append("its unit taken from the results statement (the balance sheet states none)")
            row.unit = unit
            row.bs_basis, row.book_value_inr = st.basis or anchor.basis, _inr(b.book_value)
            row.total_assets_inr = _inr(b.total_assets)
            row.borrowings_inr, row.cash_inr = _inr(b.borrowings), _inr(b.cash)
            row.bs_notes = b.notes or None
            problems += [f"balance sheet: {p}" for p in b.problems]
            pages.append(st.page)
            break
        row.pages = ", ".join(str(p) for p in pages) or None
        row.problems = [p for p in problems if p] or None
        bs_months = {fy_month, (fy_month + 5) % 12 + 1}  # the half-year's and the year's ends
        row.status = "bse" if row.ttm_source == "bse" else \
            "read" if row.book_value_inr is not None or period.month not in bs_months else "partial"
        return row

    def _filed_on(self, c: Company, filings: list[dict]) -> None:
        """Each quarter's results day from the listing (the first results filing after its end), so an order is
        measured only against results out by its day."""
        first: dict[date, date] = {}
        for f in filings:
            ts = _filed(f)
            if ts is not None:
                day = ts.astimezone(IST).date()
                q = quarter_before(day)
                first[q] = min(first.get(q, day), day)
        if not first:
            return
        for r in self.s.scalars(select(QuarterlyResult).where(QuarterlyResult.company_id == c.id,
                                                              QuarterlyResult.period_end.in_(list(first)))):
            r.filed_on = first[r.period_end]

    def _stated_book(self, c: Company, content: bytes, attachment: str | None, period: date) -> None:
        """The order book the results filing states ("order book of ₹7,07,850 crore as on September 30, 2026"),
        kept as the company's statement (govorders.orderbook); undated, it is the quarter's."""
        from govorders.db.models import OrderBookStatement
        from govorders.orderbook import find_stated
        from govorders.pipeline.pdftext.reader import plain_text
        from govorders.pipeline.twins import body_text

        text = plain_text(content, PDF_PAGES)
        found = find_stated(body_text(text)) if text else []
        if any(st.basis == "consolidated" for st in found):
            found = [st for st in found if st.basis != "standalone"]
        self.s.query(OrderBookStatement).filter(OrderBookStatement.company_id == c.id,
                                                OrderBookStatement.source == "results",
                                                OrderBookStatement.attachment == attachment).delete()
        filed = self.now().date()
        for st in found[:3]:  # the first statements: the release's headline
            as_on = st.as_on if st.as_on is not None and st.as_on <= filed else period
            self.s.add(OrderBookStatement(company_id=c.id, as_on=as_on, value_inr=st.value_inr, kind=st.kind,
                                          source="results", filed_on=filed, attachment=attachment, text=st.text))

    def _download(self, filing: dict) -> bytes:
        _url, content, _ctype = self.bse.download_attachment(filing)
        if len(content) > MAX_PDF_BYTES:
            raise ValueError(f"the results PDF is too large to read ({len(content) // 2**20} MB)")
        if not content[:1024].lstrip().startswith(b"%PDF"):
            raise ValueError("the results filing is not a PDF")
        return content

    def _statements(self, content: bytes, problems: list[str]):
        from govorders.pipeline.pdftext.reader import read_pdf
        from govorders.resultspdf import document_statements

        reader = self._read_pdf or (lambda b: read_pdf(b, ocr=False, max_pages=PDF_PAGES, tables=False,
                                                       pages=statement_page))
        try:
            doc = reader(content)
        except Exception as exc:  # pdfminer raises many kinds; the filing is then not read
            problems.append(f"the results PDF could not be read ({type(exc).__name__})")
            return []
        return document_statements(doc.pages)

    # -- the run ----------------------------------------------------------------------------------------------------
    def run(self, budget_s: float) -> FinReport:
        from govorders.sources.http import CircuitOpen, FetchError

        t0 = self.clock()
        rep = FinReport()
        in_a_row = 0
        for c in self.plan():
            if rep.stopped or self.clock() - t0 > budget_s:
                rep.left += 1
                continue
            try:
                row = self.read_company(c)
            except CircuitOpen as exc:
                self.s.rollback()
                rep.stopped, rep.left = f"BSE is not answering ({exc})", rep.left + 1
                continue
            except (FetchError, ValueError) as exc:  # a refusal or a broken answer: this company again next time
                self.s.rollback()
                log.info("financials of %s: %s", c.bse_scrip, exc)
                rep.failed += 1
                rep.left += 1
                in_a_row += 1
                if in_a_row >= MAX_FAILURES:
                    rep.stopped = f"{in_a_row} calls in a row failed, the last: {exc}"
                continue
            in_a_row = 0
            rep.companies += 1
            if row.status == "missing":
                rep.missing += 1
            elif row.ttm_source == "pdf":
                rep.read += 1
            else:
                rep.bse += 1
            if row.book_value_inr is not None:
                rep.balance_sheets += 1
            self.s.commit()
        self.s.commit()
        rep.seconds = round(self.clock() - t0, 1)
        log.info("%s", rep.summary())
        return rep


def st_said(st) -> int:
    """1 when the statement's page says its basis (preferred over one matched by its figures alone)."""
    return 1 if st.basis is not None else 0


def statement_page(text: str) -> bool:
    """A page that may hold a statement of results or of assets and liabilities (the others are not laid out): its
    text, spaces dropped (a scan's text layer spaces words oddly), names both ends of one."""
    t = re.sub(r"\s+", "", text.lower())
    results = any(w in t for w in ("revenuefromoperations", "incomefromoperations", "netsales")) and \
        any(w in t for w in ("beforetax", "totalexpenses", "totalexpenditure"))
    t = t.replace("&", "and")
    assets = "totalassets" in t and ("equityandliabilities" in t or "assetsandliabilities" in t)
    liabilities = "totalequityandliabilities" in t  # the second page of a balance sheet set over two
    return results or assets or liabilities


def _filed(row: dict | None) -> datetime | None:
    from govorders.sources.bse import parse_bse_ts

    if row is None:
        return None
    for k in ("DissemDT", "NEWS_DT", "DT_TM"):
        ts = parse_bse_ts(row.get(k))
        if ts is not None:
            return ts
    return None


__all__ = ["FinReport", "Financials", "due_quarter", "filing_days", "known_on", "previous_quarter", "quarter_before",
           "quarter_end", "statement_page", "ttm_known_on"]
