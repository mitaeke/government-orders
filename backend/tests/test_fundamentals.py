"""Annual results from BSE's results data (govorders/fundamentals.py) and an order's size against revenue."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.base import get_engine, init_db
from govorders.db.models import AnnualResult, Company, OrderEvent
from govorders.fundamentals import (
    Fundamentals,
    check,
    code_month,
    parse_consolidated,
    parse_standalone,
    quarter_code,
    reference_year,
    revenue_pct,
    year_code,
)


# Shelter Pharma's standalone results for the year to March 2026 and L&T's consolidated ones, as BSE sent them
# (rows trimmed), in ₹ million
def standalone(revenue="731.3400", other="0.1600", total="731.5000", begin="01-Apr-25", end="31-Mar-26") -> str:
    rows = [("0.1000", "Type", "Audited"), ("0.2000", "Date Begin", begin), ("0.3000", "Date End", end),
            ("1.0000", "Net Sales/Revenue From Operations", revenue), ("2.0000", "Other Income", other),
            ("3.0000", "Total Income", total), ("13.0400", "Net Profit", "90.2700"),
            ("24.0010", "Basic for discontinued & continuing operation", "6.5800")]
    return json.dumps({"table1": [{"type": "Type1_Sh3", "fld_type": t, "fld_desc": d, "Value": v, "Header": "0"}
                                  for t, d, v in rows]})


def consolidated(unit="Amount (Rs. million)", sales="28,58,743.60", end="31-Mar-26") -> str:
    rows = [("Header", "Type", "Audited"), ("Header", "Date Begin", "01-Apr-25"), ("Header", "Date End", end),
            ("ColumnHeader", "Description", unit), ("Data", "Net Sales", sales), ("Data", "Other Income", "57,606.80"),
            ("Data", "Total Income", "29,16,350.40"), ("Data", "Net Profit", "1,89,538.80"),
            ("Data", "EPS after Extraordinary items (in Rs)", "-")]
    return json.dumps([{"Description": d, "Amount": v, "RowType": k} for k, d, v in rows])


EMPTY_SHELL = json.dumps({"table1": [{"fld_desc": "Type", "Value": ""}, {"fld_desc": "Date Begin", "Value": ""},
                                     {"fld_desc": "Date End", "Value": ""}]})


def test_period_codes():
    assert quarter_code(date(2026, 3, 31)) == 129 and year_code(date(2026, 3, 31)) == "129.50"
    assert year_code(date(2025, 12, 31)) == "128.50"  # ABB's year ends in December
    assert quarter_code(date(2017, 3, 31)) == 93 and quarter_code(date(2015, 3, 31)) == 85
    assert code_month("128.50") == 12 and code_month("129.50") == 3 and code_month("131.00") == 9


@pytest.mark.parametrize(
    "day,month,year_end",
    [
        (date(2026, 12, 19), 3, date(2026, 3, 31)),
        (date(2026, 5, 30), 3, date(2026, 3, 31)),  # due 60 days after the year's end: on that day it counts
        (date(2026, 5, 29), 3, date(2025, 3, 31)),  # not yet due: the year before
        (date(2020, 6, 15), 3, date(2019, 3, 31)),  # 2019-20's deadline was extended to 31 July 2020
        (date(2020, 8, 1), 3, date(2020, 3, 31)),
        (date(2026, 2, 10), 12, date(2024, 12, 31)),  # a December year: 2025's results due on 1 March 2026
        (date(2026, 3, 2), 12, date(2025, 12, 31)),
    ],
)
def test_an_order_is_measured_against_the_last_year_whose_results_were_due(day, month, year_end):
    assert reference_year(day, month) == year_end


def test_standalone_and_consolidated_figures():
    f = parse_standalone(standalone())
    assert (f.basis, f.fy_begin, f.fy_end, f.audited) == ("standalone", date(2025, 4, 1), date(2026, 3, 31), True)
    assert (f.revenue, f.other_income, f.total_income, f.net_profit) == (
        Decimal("731.3400"), Decimal("0.1600"), Decimal("731.5000"), Decimal("90.2700"))
    assert check(f, date(2026, 3, 31)) == []
    g = parse_consolidated(consolidated())
    assert g.basis == "consolidated" and g.revenue == Decimal("2858743.60") and check(g, date(2026, 3, 31)) == []
    lakh = parse_consolidated(consolidated(unit="Amount (Rs. Lakhs)", sales="1,000.00"))
    assert lakh.revenue == Decimal("100.000")  # ₹1,000 lakh is ₹100 million
    assert parse_consolidated(consolidated(unit="Amount (USD)")) is None  # a unit it does not know: nothing


def test_nothing_filed_is_nothing():
    assert parse_standalone("") is None and parse_consolidated("   ") is None
    assert parse_standalone(EMPTY_SHELL) is None  # RattanIndia: the rows, but no dates and no figures
    assert parse_standalone(json.dumps(json.dumps({"table1": []}))) is None  # JSON inside a JSON string


def test_figures_that_do_not_add_up_or_are_not_the_year_asked_for_are_not_used():
    assert check(parse_standalone(standalone(total="900.0000")), date(2026, 3, 31)) == [
        "revenue + other income is not total income"]
    assert "the period ends on 2025-03-31, not 2026-03-31" in check(
        parse_standalone(standalone(begin="01-Apr-24", end="31-Mar-25")), date(2026, 3, 31))
    assert any("twelve-month" in p for p in check(parse_standalone(standalone(begin="01-Jan-25")), date(2026, 3, 31)))
    assert "no revenue from operations" in check(parse_standalone(standalone(revenue="-")), date(2026, 3, 31))


class FakeBse:
    """Answers by (scrip, period code, consolidated); counts the calls."""

    def __init__(self, answers: dict, summary: dict | None = None):
        self.answers, self.summary, self.calls = answers, summary or {}, []

    def results_summary(self, scrip):
        self.calls.append(("summary", scrip))
        link = self.summary.get(scrip)
        body = {"resultinS": [{"LFY": f"https://www.bseindia.com/corporates/results.aspx?Code={scrip}&qtr={link}"}]} \
            if link else {"resultinS": [{"LFY": None}]}
        return json.dumps(json.dumps(body))  # as BSE sends it: JSON inside a JSON string

    def results_period(self, scrip, code, *, consolidated):
        self.calls.append((scrip, code, consolidated))
        return self.answers.get((scrip, code, consolidated), "")


@pytest.fixture()
def db(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'f.db'}")
    init_db(eng)
    with Session(eng) as s:
        yield s


def _company(s: Session, name: str, scrip: int, days: list[date], value: int = 50 * 10**7) -> Company:
    c = Company(name=name, bse_scrip=scrip)
    s.add(c)
    s.flush()
    for i, d in enumerate(days):
        s.add(OrderEvent(key=f"{scrip}-{i}", company_id=c.id, company_name=name, ist_date=d, fy="FY27", fy_q="FY27-Q3",
                         needs_review=False, value_basis="exact", value_inr_min=value, value_inr_max=value,
                         value_inr_sort=value, amount=str(value), currency="INR"))
    s.commit()
    return c


def test_the_group_figures_first_then_the_company_own(db):
    shelter = _company(db, "Shelter Pharma Ltd", 543963, [date(2026, 12, 10), date(2025, 9, 1)])
    bse = FakeBse({("543963", "129.50", False): standalone(),
                   ("543963", "125.50", False): standalone("506.6000", "0.0600", "506.6600", "01-Apr-24", "31-Mar-25")},
                  summary={"543963": "129.50"})
    rep = Fundamentals(db, bse).run(3600)
    assert (rep.companies, rep.years, rep.ok, rep.missing) == (1, 2, 2, 0)
    assert bse.calls == [("summary", "543963"), ("543963", "129.50", True), ("543963", "129.50", False),
                         ("543963", "125.50", True), ("543963", "125.50", False)]
    assert shelter.fy_end_month == 3
    rows = {r.fy_end: r for r in db.scalars(select(AnnualResult))}
    assert rows[date(2026, 3, 31)].basis == "standalone" and rows[date(2026, 3, 31)].revenue_inr == 731_340_000
    assert rows[date(2025, 3, 31)].revenue_inr == 506_600_000 and rows[date(2025, 3, 31)].status == "ok"
    # done: nothing is asked again
    bse.calls.clear()
    assert Fundamentals(db, bse).run(3600).years == 0 and bse.calls == []


def test_a_year_with_nothing_filed_is_asked_for_again_after_a_month(db):
    _company(db, "Quiet Ltd", 500001, [date(2026, 12, 10)])
    bse = FakeBse({}, summary={"500001": "129.50"})
    now = datetime(2026, 12, 19, tzinfo=UTC)
    rep = Fundamentals(db, bse, now=lambda: now).run(3600)
    assert rep.missing == 1 and db.scalar(select(AnnualResult.status)) == "missing"
    bse.calls.clear()
    assert Fundamentals(db, bse, now=lambda: now + timedelta(days=10)).run(3600).years == 0
    assert Fundamentals(db, bse, now=lambda: now + timedelta(days=31)).run(3600).years == 1


def test_a_december_year_and_figures_that_do_not_add_up(db):
    abb = _company(db, "ABB India Ltd", 500002, [date(2026, 12, 10)])
    bad = standalone(total="1.0", begin="01-Jan-25", end="31-Dec-25")
    bse = FakeBse({("500002", "128.50", True): consolidated(end="31-Dec-25").replace("01-Apr-25", "01-Jan-25"),
                   ("500002", "128.50", False): bad}, summary={"500002": "128.50"})
    rep = Fundamentals(db, bse).run(3600)
    assert abb.fy_end_month == 12 and rep.ok == 1
    row = db.scalar(select(AnnualResult))
    assert (row.fy_end, row.basis, row.status) == (date(2025, 12, 31), "consolidated", "ok")
    # consolidated not adding up, standalone fine: the standalone figures, with a note
    db.delete(row)
    db.commit()
    bse.answers[("500002", "128.50", True)] = consolidated(end="31-Dec-25", sales="1.00").replace("01-Apr-25",
                                                                                                    "01-Jan-25")
    bse.answers[("500002", "128.50", False)] = standalone(begin="01-Jan-25", end="31-Dec-25")
    Fundamentals(db, bse).run(3600)
    row = db.scalar(select(AnnualResult))
    assert row.basis == "standalone" and row.status == "ok" and "consolidated: revenue + other income" in row.note


def test_the_run_stops_at_its_budget_and_says_what_is_left(db):
    for i in range(3):
        _company(db, f"Co {i}", 500100 + i, [date(2026, 12, 10 - i)])
    t = [0.0]

    def clock():
        t[0] += 40.0  # every look at the clock costs 40 seconds
        return t[0]

    bse = FakeBse({}, summary={str(500100 + i): "129.50" for i in range(3)})
    rep = Fundamentals(db, bse, clock=clock).run(100)
    assert rep.years >= 1 and rep.left >= 1 and "more next run" in rep.summary()


def test_an_order_against_its_company_revenue(db):
    """Shelter Pharma's ₹50 Cr order of 10 Dec 2026 against ₹731.34 million (₹73.13 Cr) of revenue in the year to
    March 2026; an order of May 2026 is measured against the year before, which is not in."""
    from govorders.enrich.stage import EnrichStage

    c = _company(db, "Shelter Pharma Ltd", 543963, [date(2026, 12, 10), date(2026, 5, 15)])
    c.fy_end_month = 3
    db.add(AnnualResult(company_id=c.id, fy_end=date(2026, 3, 31), status="ok", basis="standalone",
                        revenue_inr=731_340_000))
    db.add(AnnualResult(company_id=c.id, fy_end=date(2025, 3, 31), status="unchecked", basis="standalone",
                        revenue_inr=1))
    db.commit()
    EnrichStage(db).run()
    late, early = (db.scalar(select(OrderEvent).where(OrderEvent.key == k)) for k in ("543963-0", "543963-1"))
    assert late.revenue_pct == 68.37 and late.revenue_fy_end == date(2026, 3, 31) and late.revenue_basis == "standalone"
    assert early.revenue_pct is None and early.revenue_inr is None  # an unchecked year is never used
    assert revenue_pct(10, 0) is None and revenue_pct(None, 5) is None


def test_a_run_stops_asking_when_bse_refuses(db):
    """19 Dec 2026: BSE refused the weekly run's machine, and the run asked 329 times in 15 minutes. It now stops
    after five failed calls in a row, and says so."""
    from govorders.sources.http import FetchError

    for i in range(20):
        _company(db, f"Co {i}", 500200 + i, [date(2026, 12, 10)])

    class Refusing(FakeBse):
        def results_summary(self, scrip):
            self.calls.append(("summary", scrip))
            raise FetchError("https://api.bseindia.com/x", "HTTP 403", 403)

    bse = Refusing({})
    rep = Fundamentals(db, bse).run(3600)
    assert len(bse.calls) == 5 and rep.failed == 5 and rep.years == 0
    assert rep.stopped and "5 calls in a row failed" in rep.summary() and rep.left == 20
