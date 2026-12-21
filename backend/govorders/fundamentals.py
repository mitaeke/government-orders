"""Annual results as BSE keeps them as data: the revenue and profit of each company's financial year, so an
order can be measured against the company's revenue (docs/GUIDE.md).

BSE keeps every listed company's financial results as data, from the XBRL the company files: the figures its
results pages show, consolidated (``Corp_BSEDnBResults_SEBI_Consolidated_Res_ng``) and standalone
(``Corp_detailedResult_Transpose_ng``), in ₹ million, each addressed by a period code. The quarter that ends in
March 2026 is 129, each quarter adds one, and a financial year is its last quarter's code plus .50 ("129.50": the
year to March 2026). Seen back to 2014-15 for standalone results and 2015-16 for consolidated ones.

* **The year an order is measured against** is the last one whose results were due before the order: the year's
  end plus 60 days (SEBI's deadline for annual results; for 2019-20 it was extended to 31 July 2020). Never a
  later year, so an old order is not measured against revenue nobody knew of then.
* **The group's figures** (consolidated) when the company files them, else its own (standalone); which one is
  stored with the figures.
* **Revenue, other income, total income and net profit** (BSE's EPS rows are left out: two calls for one year
  have given different ones).
* **Kept only if the figures add up**: revenue + other income = total income (within 0.5%), a twelve-month
  period ending when asked, revenue above zero. Otherwise the year is stored as "unchecked" and not used; a year
  with nothing filed is stored as "missing". Both are asked for again after 30 days.
"""

from __future__ import annotations

import calendar
import json
import logging
import re
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.models import AnnualResult, Company, OrderEvent

log = logging.getLogger(__name__)

QUARTER_BASE = 7976  # quarter_code(31 Mar 2026) == 129
MILLION = Decimal(1_000_000)
DUE_DAYS = 60
DUE_EXTENDED = {date(2020, 3, 31): date(2020, 7, 31)}  # 2019-20: SEBI extended the deadline (COVID-19)
RETRY_DAYS = 30
MAX_FAILURES = 5  # failed calls in a row (BSE refusing this machine, say): the run stops asking
TOLERANCE = Decimal("0.005")
UNIT = {"million": Decimal(1), "lakh": Decimal("0.1"), "lac": Decimal("0.1"), "crore": Decimal(10)}


# -- periods ------------------------------------------------------------------------------------------------------
def quarter_code(end: date) -> int:
    return end.year * 4 + (end.month - 1) // 3 + 1 - QUARTER_BASE


def year_code(fy_end: date) -> str:
    return f"{quarter_code(fy_end)}.50"


def code_month(code: str) -> int | None:
    """The month a period code's quarter ends in ("128.50": December)."""
    try:
        q = int(float(code))
    except ValueError:
        return None
    return ((q + QUARTER_BASE - 1) % 4 + 1) * 3


def month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def due(fy_end: date) -> date:
    """When the year's results had to be out."""
    return DUE_EXTENDED.get(fy_end, fy_end + timedelta(days=DUE_DAYS))


def reference_year(day: date, fy_end_month: int) -> date:
    """The end of the last financial year whose results were due on or before ``day``."""
    year = day.year
    while (end := month_end(year, fy_end_month)) > day or due(end) > day:
        year -= 1
    return end


# -- the figures ----------------------------------------------------------------------------------------------------
@dataclass
class Figures:
    basis: str  # consolidated | standalone
    fy_begin: date | None = None
    fy_end: date | None = None
    audited: bool | None = None
    revenue: Decimal | None = None  # ₹ million
    other_income: Decimal | None = None
    total_income: Decimal | None = None
    net_profit: Decimal | None = None
    pbt: Decimal | None = None
    pbt_before_exceptional: Decimal | None = None
    finance_costs: Decimal | None = None  # as a positive amount (BSE lists expenses as negative)
    depreciation: Decimal | None = None


def _abs(v: Decimal | None) -> Decimal | None:
    return abs(v) if v is not None else None


def _num(text) -> Decimal | None:
    t = str(text if text is not None else "").replace(",", "").strip()
    if not t or t in ("-", "--", "NA", "N.A."):
        return None
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def _day(text) -> date | None:
    try:
        return datetime.strptime(str(text).strip(), "%d-%b-%y").date()
    except ValueError:
        return None


def _payload(text: str):
    """BSE sends some answers as a JSON string holding JSON."""
    data = json.loads(text)
    return json.loads(data) if isinstance(data, str) else data


_REVENUE = ("net sales/revenue from operations", "revenue from operations", "net sales", "income from operations",
            "net sales/income from operations")


def _figures(basis: str, rows: list[tuple[str, str]], scale: Decimal) -> Figures | None:
    by: dict[str, str] = {}
    for desc, value in rows:
        by.setdefault(desc.strip().lower(), value)

    def money(*names: str) -> Decimal | None:
        for n in names:
            v = _num(by.get(n))
            if v is not None:
                return v * scale
        return None

    kind = (by.get("type") or "").strip().lower()
    f = Figures(basis=basis, fy_begin=_day(by.get("date begin")), fy_end=_day(by.get("date end")),
                audited=(kind == "audited") if kind else None, revenue=money(*_REVENUE),
                other_income=money("other income"), total_income=money("total income"), net_profit=money("net profit"),
                pbt=money("profit (+)/ loss (-) from ordinary activities before tax", "profit before tax"),
                pbt_before_exceptional=money("profit after interest but before exceptional items"),
                finance_costs=_abs(money("finance costs", "interest")),
                depreciation=_abs(money("depreciation and amortisation expense", "depreciation")))
    # an answer with the rows but no dates and no figures: nothing filed
    return f if f.fy_end or f.revenue is not None or f.total_income is not None else None


def parse_standalone(text: str) -> Figures | None:
    """``Corp_detailedResult_Transpose_ng``: {"table1": [{"fld_desc", "Value"}, …]} in ₹ million."""
    if not text or not text.strip():
        return None
    rows = (_payload(text) or {}).get("table1") or []
    if not rows:
        return None
    return _figures("standalone", [(r.get("fld_desc") or "", r.get("Value")) for r in rows], Decimal(1))


def parse_consolidated(text: str) -> Figures | None:
    """``Corp_BSEDnBResults_SEBI_Consolidated_Res_ng``: [{"Description", "Amount", "RowType"}, …] with its unit in
    the column header ("Amount (Rs. million)")."""
    if not text or not text.strip():
        return None
    rows = _payload(text) or []
    if not isinstance(rows, list) or not rows:
        return None
    head = next((r.get("Amount") or "" for r in rows if r.get("RowType") == "ColumnHeader"), "")
    unit = next((m for m in UNIT if re.search(rf"\b{m}", head, re.I)), None)
    if unit is None:  # a unit this reader does not know: nothing rather than a figure off by a factor
        return None
    return _figures("consolidated", [(r.get("Description") or "", r.get("Amount")) for r in rows], UNIT[unit])


def check(f: Figures, want_end: date) -> list[str]:
    """What keeps these figures from being used (empty: they can be)."""
    out: list[str] = []
    if f.revenue is None or f.revenue <= 0:
        out.append("no revenue from operations")
    if f.fy_end != want_end:
        out.append(f"the period ends on {f.fy_end}, not {want_end}")
    if f.fy_begin and f.fy_end and not 350 <= (f.fy_end - f.fy_begin).days <= 380:
        out.append(f"not a twelve-month period ({f.fy_begin} to {f.fy_end})")
    if f.revenue is not None and f.total_income is not None and f.total_income > 0:
        gap = abs(f.revenue + (f.other_income or 0) - f.total_income)
        if gap > TOLERANCE * f.total_income:
            out.append("revenue + other income is not total income")
    return out


def _inr(v: Decimal | None) -> int | None:
    return int((v * MILLION).to_integral_value()) if v is not None else None


# -- fetching ---------------------------------------------------------------------------------------------------------
@dataclass
class FundReport:
    companies: int = 0
    years: int = 0
    ok: int = 0
    missing: int = 0
    unchecked: int = 0
    failed: int = 0
    left: int = 0
    stopped: str | None = None
    seconds: float = 0.0

    def summary(self) -> str:
        if not self.years and not self.left and not self.stopped:
            return "Annual results: every year the orders need is in."
        out = (f"Annual results of {self.companies:,} companies: {self.years:,} years read ({self.ok:,} used, "
               f"{self.missing:,} not filed, {self.unchecked:,} not adding up")
        if self.failed:
            out += f", {self.failed:,} failed"
        out += ")"
        if self.stopped:
            out += f"; stopped: {self.stopped}"
        return out + (f"; {self.left:,} more next run." if self.left else ".")


class Fundamentals:
    """Fetch the annual results the orders need, newest orders' companies first, within a time budget."""

    def __init__(self, session: Session, bse, *, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.s = session
        self.bse = bse
        self.clock = clock
        self.now = now

    def plan(self) -> list[tuple[Company, list[date]]]:
        """Companies with valued orders and the order dates, newest first."""
        dates: dict[int, list[date]] = defaultdict(list)
        for cid, day in self.s.execute(select(OrderEvent.company_id, OrderEvent.ist_date).where(
                OrderEvent.company_id.is_not(None), OrderEvent.value_inr_sort.is_not(None))):
            dates[cid].append(day)
        cos = {c.id: c for c in self.s.scalars(select(Company).where(Company.id.in_(list(dates)),
                                                                     Company.bse_scrip.is_not(None)))}
        order = sorted(cos, key=lambda cid: max(dates[cid]), reverse=True)
        return [(cos[cid], sorted(set(dates[cid]), reverse=True)) for cid in order]

    def _fy_month(self, c: Company) -> int:
        """The month the company's year ends, from its latest results (March when it has none)."""
        if c.fy_end_month:
            return c.fy_end_month
        month = 3
        text = self.bse.results_summary(str(c.bse_scrip))  # a refused call is the run's failure, not March
        try:
            data = _payload(text)
            link = ((data or {}).get("resultinS") or [{}])[0].get("LFY") or ""
            m = re.search(r"qtr=(\d+\.\d+)", link)
            month = (code_month(m.group(1)) if m else None) or 3
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            log.info("results summary of %s: %s", c.bse_scrip, exc)  # March, India's year, but not stored as known
            return 3
        c.fy_end_month = month
        return month

    def _due_years(self, c: Company, days: list[date]) -> list[date]:
        month = self._fy_month(c)
        years = sorted({reference_year(d, month) for d in days}, reverse=True)
        have = {r.fy_end: r for r in self.s.scalars(select(AnnualResult).where(AnnualResult.company_id == c.id))}
        stale = self.now() - timedelta(days=RETRY_DAYS)
        out = []
        for y in years:
            r = have.get(y)
            if r is None or (r.status != "ok" and (r.fetched_at is None or _aware(r.fetched_at) < stale)):
                out.append(y)
        return out

    def fetch_year(self, c: Company, fy_end: date) -> str:
        """Fetch and store one year (consolidated first, then standalone); returns its status."""
        scrip, code = str(c.bse_scrip), year_code(fy_end)
        notes: list[str] = []
        chosen: Figures | None = None
        for consolidated in (True, False):
            parse = parse_consolidated if consolidated else parse_standalone
            f = parse(self.bse.results_period(scrip, code, consolidated=consolidated))
            if f is None:
                continue
            problems = check(f, fy_end)
            if not problems:
                chosen = f
                break
            notes.append(f"{f.basis}: {'; '.join(problems)}")
            chosen = chosen or f
        row = self.s.scalar(select(AnnualResult).where(AnnualResult.company_id == c.id, AnnualResult.fy_end == fy_end))
        if row is None:
            row = AnnualResult(company_id=c.id, fy_end=fy_end)
            self.s.add(row)
        row.period_code, row.fetched_at = code, self.now()
        if chosen is None:
            row.status, row.basis, row.note = "missing", None, "no results filed for this year"
            row.revenue_inr = row.other_income_inr = row.total_income_inr = row.net_profit_inr = None
            row.audited = row.fy_begin = None
            return row.status
        row.status = "unchecked" if notes and check(chosen, fy_end) else "ok"
        row.basis, row.fy_begin, row.audited = chosen.basis, chosen.fy_begin, chosen.audited
        row.revenue_inr, row.other_income_inr = _inr(chosen.revenue), _inr(chosen.other_income)
        row.total_income_inr, row.net_profit_inr = _inr(chosen.total_income), _inr(chosen.net_profit)
        row.note = "; ".join(notes)[:300] or None
        return row.status

    def run(self, budget_s: float) -> FundReport:
        from govorders.sources.http import CircuitOpen, FetchError

        t0 = self.clock()
        rep = FundReport()
        in_a_row = 0
        for c, days in self.plan():
            if rep.stopped or self.clock() - t0 > budget_s:
                rep.left += len(self._due_years(c, days)) if c.fy_end_month else 1
                continue
            try:
                years = self._due_years(c, days)
            except CircuitOpen as exc:
                rep.stopped, rep.left = f"BSE is not answering ({exc})", rep.left + 1
                continue
            except FetchError as exc:
                rep.failed += 1
                in_a_row += 1
                rep.left += 1
                if in_a_row >= MAX_FAILURES:
                    rep.stopped = f"{in_a_row} calls in a row failed, the last: {exc}"
                continue
            if not years:
                continue
            rep.companies += 1
            for y in years:
                if rep.stopped or self.clock() - t0 > budget_s:
                    rep.left += 1
                    continue
                try:
                    status = self.fetch_year(c, y)
                except CircuitOpen as exc:
                    rep.stopped, rep.left = f"BSE is not answering ({exc})", rep.left + 1
                    continue
                except (FetchError, ValueError) as exc:  # a broken answer: this year again next time
                    log.info("annual results of %s for %s: %s", c.bse_scrip, y, exc)
                    rep.failed += 1
                    in_a_row += 1
                    if in_a_row >= MAX_FAILURES:
                        rep.stopped = f"{in_a_row} calls in a row failed, the last: {exc}"
                    continue
                in_a_row = 0
                rep.years += 1
                setattr(rep, status, getattr(rep, status) + 1)
            self.s.commit()
        self.s.commit()
        rep.seconds = round(self.clock() - t0, 1)
        log.info("fundamentals: %s", rep.summary())
        return rep


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# -- an order against its company's revenue ---------------------------------------------------------------------------
def revenue_for(session: Session) -> dict[tuple[int, date], AnnualResult]:
    return {(r.company_id, r.fy_end): r for r in session.scalars(select(AnnualResult).where(
        AnnualResult.status == "ok"))}


def revenue_pct(value_inr: float | int | None, revenue_inr: int | None) -> float | None:
    if not value_inr or not revenue_inr or revenue_inr <= 0:
        return None
    return round(float(value_inr) / revenue_inr * 100, 2)


__all__ = ["AnnualResult", "Figures", "FundReport", "Fundamentals", "check", "code_month", "due", "month_end",
           "parse_consolidated", "parse_standalone", "quarter_code", "reference_year", "revenue_for", "revenue_pct",
           "year_code"]
