"""The order book (govorders/orderbook.py): the company's own stated figure read from its filings' text, the estimate
from its orders, New and Existing by branch, the trailing and forward multiples and the verdict."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.api.app import create_app
from govorders.db.base import get_engine, init_db
from govorders.db.models import (
    Announcement,
    Company,
    CompanyFinancials,
    CompanyMetrics,
    Document,
    MarketCap,
    OrderBookStatement,
    OrderEvent,
)
from govorders.orderbook import (
    BookOrder,
    book_of,
    find_stated,
    periods,
    rebuild,
    remaining,
    valuation,
)

CR = 10**7


# -- the stated order book, as the stored text has it (lowercase words, punctuation dropped) ---------------------------
@pytest.mark.parametrize("text,crore,kind,as_on", [
    ("the net outstanding order book for the company now stands at 5 574 crore with total order inflow for fiscal "
     "2027 of 1 693 crore", 5574, "exact", None),  # "5,574": a group of three digits is not a decimal
    ("our current order book is inr 80 52 crores with gst", 80.52, "exact", None),  # "80.52": two digits last
    ("the company s total outstanding order book as on 16th december 2026 stands at 498 13 crore reflecting",
     498.13, "exact", date(2026, 12, 16)),
    ("the total consolidated order book position of the company as on 1 st december 2026 is rs 1030 cr out of which",
     1030, "exact", date(2026, 12, 1)),
    ("order book of 320 cr as on 30th september 2026 incl 95 cr of royalty orders", 320, "exact",
     date(2026, 9, 30)),
    ("with our outstanding order book crossing 11 000 crore marking an all time high", 11000, "over", None),
    ("the company s outstanding order book now stands at rs 7 481 02 million you are", 748.102, "exact", None),
    ("the total unexecuted order book stands at approximately rs 4700 crores rupees four thousand", 4700, "approx",
     None),
    ("pace digitek limited expands total executable order book to rs 14 520 crore bengaluru", 14520, "exact", None),
    ("the group s consolidated order book as on september 30 2026 was at 853 514 crore reflecting a 15 growth",
     853514, "exact", date(2026, 9, 30)),
])
def test_a_stated_order_book(text, crore, kind, as_on):
    [st] = find_stated(text)
    assert st.value_inr == round(crore * CR) and st.kind == kind and st.as_on == as_on


@pytest.mark.parametrize("text", [
    "this latest award adds to the company s growing order book in maharashtra and reflects msedcl s confidence",
    "the order is valued at 233 56 crore inclusive of gst and strengthens our order book",  # one order's value
    "the company has received a total order book of rs 493 42 crore from gujarat energy transmission corporation",
    "has strengthened its order book with 100 crore in newly secured integrated supply and services contracts",
    "the segment order book stood at 146 700 crore as on june 30 2026 with the international order book",
    "a bluspring subsidiary steag india s order book stands at 5 100 cr with new deals",
    "a healthy order book of approximately rs 400 cr for this segment goodluck has the capability",
    "dci order book at 97 11 crore",  # a project's book
    "black box ended h1 fy27 with an order book of us 1 04 billion up 88 year on year",  # not rupees
    "our order book may not be representative of our future results and our actual income may be less",
    "77 42 cr order book h1 fy27 revenue",  # a slide's figures beside the words, not stated as the book
])
def test_not_a_stated_order_book(text):
    assert find_stated(text) == []


# -- the estimate ------------------------------------------------------------------------------------------------------
AS_OF = date(2026, 12, 18)
WINDOW = AS_OF - timedelta(days=89)


def _o(i, day, cr, months=None, branch="government", company=1):
    return BookOrder(event_id=i, company_id=company, day=day, value_inr=cr * CR, period_months=months, branch=branch)


def test_what_is_left_of_an_order():
    o = _o(1, AS_OF - timedelta(days=365), 100)
    assert remaining(o, AS_OF, 24) == pytest.approx(0.5, abs=0.01)  # a year into a two-year order
    assert remaining(o, AS_OF, 6) == 0.0  # done
    assert remaining(o, AS_OF - timedelta(days=400), 24) == 1.0  # before the order: all of it


def test_execution_periods_stated_then_the_company_median_then_assumed():
    orders = [_o(1, AS_OF, 10, 12), _o(2, AS_OF, 10, 36), _o(3, AS_OF, 10), _o(4, AS_OF, 10, company=2)]
    p, basis = periods(orders)
    assert (p[1], basis[1]) == (12.0, "stated")
    assert (p[3], basis[3]) == (24.0, "median")  # the median of 12 and 36
    assert (p[4], basis[4]) == (24.0, "assumed")


def test_new_and_existing_estimated_by_branch():
    orders = [_o(1, AS_OF - timedelta(days=365), 200, 24), _o(2, AS_OF - timedelta(days=30), 50, 12),
              _o(3, AS_OF - timedelta(days=10), 30, 12, branch="company")]
    p, basis = periods(orders)
    b = book_of(orders, p, basis, as_of=AS_OF, window_start=WINDOW, stated=None)
    assert b.kind == "estimated" and b.existing_date == WINDOW and b.new_since == WINDOW
    assert b.existing == pytest.approx(100 * CR, rel=0.01)  # half of the year-old order is left
    assert (b.new, b.new_count) == (80 * CR, 2)  # the fresh window's orders, whole
    assert b.by_branch["government"]["existing"] == pytest.approx(100 * CR, rel=0.01)
    assert (b.by_branch["government"]["new"], b.by_branch["company"]["new"]) == (50 * CR, 30 * CR)
    assert b.total == pytest.approx(180 * CR, rel=0.01)


def test_a_stated_book_and_the_orders_since_its_date():
    from govorders.orderbook import Stated

    orders = [_o(1, date(2026, 9, 1), 200, 24), _o(2, date(2026, 11, 1), 50, 12),
              _o(3, date(2026, 12, 10), 30, 12, branch="company")]
    p, basis = periods(orders)
    st = Stated(value_inr=1000 * CR, kind="exact", as_on=date(2026, 9, 30), text="")
    b = book_of(orders, p, basis, as_of=AS_OF, window_start=WINDOW, stated=(st, "results"))
    assert (b.kind, b.existing, b.existing_date) == ("stated", 1000 * CR, date(2026, 9, 30))
    assert (b.new, b.new_count, b.new_since) == (80 * CR, 2, date(2026, 9, 30))  # the orders after its date
    assert b.by_branch["government"] == {"existing": None, "new": 50 * CR}  # the stated figure is not split
    assert b.years is None  # how long the whole book runs is not known: the default years


# -- the multiples and the verdict ----------------------------------------------------------------------------------
def test_trailing_and_forward_multiples():
    v = valuation(mcap=1000 * CR, revenue=500 * CR, pbt=80 * CR, pat=60 * CR, ebitda=120 * CR, book_value=400 * CR,
                  borrowings=300 * CR, cash=100 * CR, order_book=2000 * CR, years=2.0)
    assert (v.pe, v.mcap_pbt, v.pb) == (16.67, 12.5, 2.5)
    assert v.ev_inr == 1200 * CR and v.ev_ebitda == 10.0  # EV = market cap + borrowings − cash
    assert v.margin == 0.12 and v.ob_x_revenue == 4.0 and v.ob_x_mcap == 2.0
    assert v.fwd_revenue_inr == 1000 * CR and v.fwd_pat_inr == pytest.approx(120 * CR)  # 2,000 ÷ 2 years × 12%
    assert v.fwd_pe == 8.33 and v.fwd_pb == 1.92  # 1,000 ÷ (400 + 120)
    assert v.verdict == "yes"  # the book is 4× revenue and the forward P/E is half the trailing one


def test_the_verdict_and_its_thresholds():
    kw = dict(mcap=1000 * CR, revenue=500 * CR, pbt=80 * CR, pat=60 * CR, ebitda=None, book_value=None,
              borrowings=None, cash=None, years=2.0)
    assert valuation(order_book=1500 * CR, **kw).verdict == "no"  # 3× revenue: forward P/E 11.1, not ≤ 8.3
    assert valuation(order_book=1500 * CR, pe_ratio=0.7, **kw).verdict == "yes"
    assert valuation(order_book=400 * CR, ob_x=0.5, pe_ratio=10, **kw).verdict == "yes"
    assert valuation(order_book=2000 * CR, years=0.25, **{k: v for k, v in kw.items() if k != "years"}).fwd_pe == \
        valuation(order_book=2000 * CR, years=1.0, **{k: v for k, v in kw.items() if k != "years"}).fwd_pe  # a year
    loss = valuation(order_book=2000 * CR, **{**kw, "pat": -5 * CR})
    assert (loss.pe, loss.fwd_pe, loss.verdict) == (None, None, "insufficient")
    assert loss.missing == ["profit (loss-making)"]
    none = valuation(order_book=None, **kw)
    assert none.verdict == "insufficient" and "order book" in none.missing


# -- the rebuild and the API -----------------------------------------------------------------------------------------
def _event(s, c, key, day, cr, *, ownership="GOVERNMENT", months=None, review=False):
    s.add(OrderEvent(key=key, company_id=c.id, company_name=c.name, ist_date=day, fy="FY27", fy_q="FY27-Q3",
                     needs_review=review, value_basis="exact", value_inr_min=cr * CR, value_inr_max=cr * CR,
                     value_inr_sort=cr * CR, amount=str(cr * CR), currency="INR", domicile="DOMESTIC",
                     ownership=ownership, period_months=months))


def test_the_metrics_of_a_company_and_the_order_book_page(tmp_path):
    url = f"sqlite:///{tmp_path / 'o.db'}"
    eng = get_engine(url)
    init_db(eng)
    with Session(eng) as s:
        a = Company(name="Alpha Infra Ltd", bse_scrip=500100)
        b = Company(name="Beta Systems Ltd", bse_scrip=500200)
        s.add_all([a, b])
        s.flush()
        _event(s, a, "a1", AS_OF - timedelta(days=365), 200, months=24)
        _event(s, a, "a2", AS_OF - timedelta(days=20), 300, months=24)
        _event(s, a, "a3", AS_OF - timedelta(days=5), 100, ownership="PRIVATE", months=12)
        _event(s, a, "a4", AS_OF - timedelta(days=3), 999, review=True)  # held for review: not in the book
        _event(s, b, "b1", AS_OF, 50, ownership="PRIVATE")
        s.add(MarketCap(company_id=a.id, day=AS_OF, mcap_inr=1000 * CR, source="nse_mcap"))
        s.add(CompanyFinancials(company_id=a.id, period_end=date(2026, 9, 30), status="read", ttm_source="pdf",
                                ttm_basis="consolidated", revenue_inr=250 * CR, pbt_inr=40 * CR,
                                pbt_before_exceptional_inr=40 * CR, pat_inr=32 * CR, pat_owners_inr=30 * CR,
                                finance_costs_inr=10 * CR, depreciation_inr=5 * CR, bs_basis="consolidated",
                                book_value_inr=300 * CR, borrowings_inr=200 * CR, cash_inr=50 * CR))
        # Beta states its book in a filing (as the stored text has it)
        doc = Document(sha256="b" * 64, ext="pdf", size=1, path="b.pdf", text_hash="b",
                       body_text="with this order the company s total order book stands at rs 640 crore as on "
                                 "30th november 2026 thank you")
        s.add(doc)
        s.flush()
        s.add(Announcement(exchange="BSE", source="bse_api", exch_id="B1", company_id=b.id, company_name=b.name,
                           subject="Award of Order", tier="order", ist_date=AS_OF - timedelta(days=2),
                           document_id=doc.id, status="processed", decision="order"))
        s.add(CompanyFinancials(company_id=b.id, period_end=date(2026, 9, 30), status="bse", ttm_source="bse",
                                ttm_basis="standalone", revenue_inr=160 * CR, pbt_inr=-2 * CR, pat_inr=-3 * CR,
                                pat_owners_inr=-3 * CR))
        s.commit()
        events = list(s.scalars(select(OrderEvent)))
        stats = rebuild(s, events, fresh_days=90)
        s.commit()
        assert stats["companies"] == 2 and stats["stated"] == 1 and stats["stated_used"] == 1
        ma = s.get(CompanyMetrics, a.id)
        assert (ma.ob_kind, ma.ob_new_count) == ("estimated", 2)
        assert ma.ob_existing_inr == pytest.approx(100 * CR, rel=0.01)  # half of the year-old order
        assert (ma.ob_new_inr, ma.ob_gov_new_inr, ma.ob_co_new_inr) == (400 * CR, 300 * CR, 100 * CR)
        assert ma.pat_inr == 30 * CR and ma.pat_owners  # the owners' share
        assert ma.ebitda_inr == 55 * CR and ma.pe == 33.33 and ma.pb == 3.33
        assert ma.ev_ebitda == 20.91  # (1,000 + 200 − 50) ÷ 55
        assert (ma.n_gov_orders, ma.n_co_orders) == (2, 1)
        held = s.scalar(select(OrderEvent).where(OrderEvent.key == "a4"))
        assert held.ob_remaining_pct is None and held.ob_branch == "government"
        mb = s.get(CompanyMetrics, b.id)
        assert (mb.ob_kind, mb.ob_existing_inr, mb.ob_existing_date) == ("stated", 640 * CR, date(2026, 11, 30))
        assert (mb.ob_new_inr, mb.ob_new_count) == (50 * CR, 1)  # the order after the stated date
        assert mb.verdict == "insufficient" and mb.verdict_missing == ["market cap", "profit (loss-making)"]
        assert s.scalar(select(OrderBookStatement.source)) == "filing"
    c = TestClient(create_app(url))
    page = c.get("/api/orderbook").json()
    assert page["as_of"] == AS_OF.isoformat() and page["thresholds"]["ob_x"] == 1.0
    assert [r["company"]["name"] for r in page["rows"]] == ["Alpha Infra Ltd", "Beta Systems Ltd"]  # "no" first
    row = page["rows"][0]
    assert row["verdict"] == "no" and row["revenue_cr"] == 250.0 and row["ob_total_cr"] == pytest.approx(500, 0.01)
    assert [r["company"]["name"] for r in c.get("/api/orderbook", params={"branch": "government"}).json()["rows"]] \
        == ["Alpha Infra Ltd"]
    assert c.get("/api/orderbook", params={"branch": "state"}).status_code == 422
    detail = c.get(f"/api/companies/{row['company']['id']}").json()
    assert detail["metrics"]["ob_kind"] == "estimated" and detail["metrics"]["pe"] == 33.33
    books = {o["key"]: o["book"] for o in detail["events"]}
    assert books["a1"]["remaining_pct"] == pytest.approx(50, abs=1) and books["a1"]["period_basis"] == "stated"
    assert books["a3"]["branch"] == "company"
