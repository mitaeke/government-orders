"""Order threads (govorders.pipeline.lifecycle): one order disclosed in several filings counts once."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from govorders.db.base import init_db, make_engine
from govorders.db.models import Company, OrderEvent
from govorders.pipeline.lifecycle import link_threads, referred_dates


@pytest.fixture()
def session(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'l.db'}")
    init_db(eng)
    with Session(eng) as s:
        yield s


_N = iter(range(10_000))


def ev(s, co, day, stage, cr, *, buyer="National Highways Authority of India", headline="", held=False):
    n = next(_N)
    inflow = stage in ("LOA", "LOI", "WORK_ORDER", "PO", "CONTRACT", "ADDITIONAL")
    e = OrderEvent(key=f"k{n:04d}", company_id=co.id, company_name=co.name, ist_date=day, fy="FY27", fy_q="FY27-Q1",
                   headline=headline, first_disseminated_at=datetime(day.year, day.month, day.day, 6, n % 60, tzinfo=UTC),
                   on_bse=True, on_nse=False, has_xbrl=False, n_members=1, stage=stage, counts_as_inflow=inflow,
                   needs_review=held, awarder_name=buyer, awarder_undisclosed=False, value_basis="exact",
                   currency="INR", amount=str(int(cr * 1e7)), value_inr_min=int(cr * 1e7), value_inr_max=int(cr * 1e7),
                   value_inr_sort=int(cr * 1e7))
    s.add(e)
    s.flush()
    return e


def company(s, name="Acme Infra Ltd"):
    c = Company(name=name, source="master")
    s.add(c)
    s.flush()
    return c


D = date(2026, 3, 11)


def test_l1_then_award_then_contract_is_one_order_counted_on_the_award(session):
    co = company(session)
    l1 = ev(session, co, D, "L1", 521)
    loa = ev(session, co, D + timedelta(days=30), "LOA", 521.4)  # within 2%
    agreement = ev(session, co, D + timedelta(days=90), "CONTRACT", 521)
    st = link_threads(session)
    assert st.threads == 1 and st.follow_ups == 1
    assert {e.thread_key for e in (l1, loa, agreement)} == {l1.key}
    assert (l1.thread_role, loa.thread_role, agreement.thread_role) == ("precursor", "counted", "follow_up")
    assert (loa.counts_as_inflow, agreement.counts_as_inflow) == (True, False)
    assert agreement.first_disclosure == D


def test_repeat_orders_of_the_same_size_stay_separate(session):
    """Aura Diamond's ₹14 Cr orders from the same buyer in January, April and June are three orders."""
    co = company(session, "Aura Diamond Ltd")
    a = ev(session, co, D, "CONTRACT", 14, buyer="Aura Diamond Exports")
    b = ev(session, co, D + timedelta(days=86), "CONTRACT", 14, buyer="Aura Diamond Exports")
    link_threads(session)
    assert a.thread_key is None and b.thread_key is None and a.counts_as_inflow and b.counts_as_inflow


def test_a_filing_that_refers_back_to_the_award_is_the_same_order(session):
    """Highway Infrastructure: "in reference to our intimation dated September 2" with the same LoA value."""
    co = company(session)
    first = ev(session, co, date(2025, 9, 2), "LOA", 69.78)
    again = ev(session, co, date(2025, 9, 10), "LOA", 69.78,
               headline="Further to our intimation dated September 2, 2025, we inform that the LoA has been accepted")
    st = link_threads(session)
    assert st.by_rule == {"refers_back": 1}
    assert again.thread_key == first.key and again.thread_role == "follow_up" and not again.counts_as_inflow
    # an additional order that refers back brings its own value
    extra = ev(session, co, date(2025, 9, 20), "ADDITIONAL", 69.78,
               headline="Further to our intimation dated September 2, 2025, an additional order was received")
    link_threads(session)
    assert extra.thread_key is None and extra.counts_as_inflow


def test_a_revised_announcement_and_the_counted_filing_when_the_first_is_held(session):
    co = company(session, "GHV Infra")
    held = ev(session, co, date(2025, 3, 24), "WORK_ORDER", 191, buyer="GHV India Pvt. Ltd", held=True)
    revised = ev(session, co, date(2025, 4, 3), "WORK_ORDER", 191, buyer="GHV India Pvt. Ltd",
                 headline="Please find attached revised announcement with additional details")
    link_threads(session)
    assert revised.thread_key == held.key
    # the value counts on the filing that is published, not on the one held for review
    assert (held.thread_role, revised.thread_role) == ("follow_up", "counted") and revised.counts_as_inflow


def test_a_cancellation_takes_its_order_out_of_inflow(session):
    co = company(session, "RailTel")
    order = ev(session, co, date(2026, 3, 7), "LOA", 26.73, buyer="South East Central Railway")
    other = ev(session, co, date(2026, 4, 1), "LOA", 40, buyer="South East Central Railway")
    cancel = ev(session, co, date(2026, 5, 21), "TERMINATION", 26.73, buyer="South East Central Railway",
                headline="Cancellation of Work Order")
    st = link_threads(session)
    assert st.cancelled == 1
    assert (order.thread_role, order.counts_as_inflow, cancel.thread_role) == ("cancelled", False, "cancellation")
    assert other.counts_as_inflow and other.thread_role is None


def test_threads_are_rebuilt_from_scratch(session):
    co = company(session)
    a = ev(session, co, D, "L1", 100)
    b = ev(session, co, D + timedelta(days=10), "LOA", 100)
    link_threads(session)
    b.awarder_name = "Someone Else Entirely Ltd"
    link_threads(session)
    assert a.thread_key is None and b.thread_key is None


def test_dates_cited_by_a_back_reference():
    d = date(2026, 10, 8)
    assert referred_dates("In continuation to our intimation dated August 17th, 2026, we are pleased", d) == [
        date(2026, 8, 17)]
    assert referred_dates("in continuation to our intimation dated 17.08.2026 regarding L1", d) == [date(2026, 8, 17)]
    assert referred_dates("Further to our letter dated September 2, we inform", date(2026, 1, 5)) == [date(2025, 9, 2)]
    assert referred_dates("The order dated 2 September was received", d) == []  # no back-reference
