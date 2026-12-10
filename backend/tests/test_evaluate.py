"""The label check: silent errors, held items, missing items and regressed corrections."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy.orm import Session

from govorders.db.base import get_engine, init_db
from govorders.db.models import Announcement, Company, OrderItem
from govorders.evaluate import evaluate

LABELS = """
version: 1
items:
  - {exchange: BSE, exch_id: "a1", item: 0, stage: LOA, counts_as_inflow: true,
     awarder: {name: "NTPC Limited"}, class: {domicile: DOMESTIC, ownership: GOVERNMENT, subclass: cpse},
     value: {basis: exact, currency: INR, amount: "1000000000", inr_min: 1000000000, inr_max: 1000000000},
     verdict: confirmed}
  - {exchange: BSE, exch_id: "a2", item: 0, stage: PO, awarder: {undisclosed: true, descriptor: "a Middle-East client"},
     value: {basis: exact, currency: USD, amount: "1000000", inr_min: 92000000, inr_max: 92000000}, verdict: confirmed}
  - {exchange: BSE, exch_id: "a3", item: 0, stage: LOA, awarder: {name: "NHAI"},
     value: {basis: approx, currency: INR, amount: "50000000", inr_min: 50000000, inr_max: 50000000}, verdict: corrected}
  - {exchange: NSE, exch_id: "gone", item: 0, stage: LOA, awarder: {name: "X"}, value: {basis: undisclosed}}
corrections:
  - {exchange: BSE, exch_id: "loan", decision: not_order, note: "a loan facility"}
  - {exchange: BSE, exch_id: "fee", decision: order, value: undisclosed_in_filing, note: "fee the company pays"}
"""


def _ann(s, co, exch_id, decision="order"):
    a = Announcement(exchange="BSE", source="bse_api", exch_id=exch_id, company_id=co.id, company_name=co.name,
                     subject="Award of Order", tier="order", disseminated_at=datetime(2026, 12, 1, tzinfo=UTC),
                     ist_date=date(2026, 12, 1), status="processed", decision=decision)
    s.add(a)
    s.flush()
    return a


def _item(s, a, **kw):
    base = dict(announcement_id=a.id, item_index=0, company_id=a.company_id, stage="LOA", counts_as_inflow=True,
                awarder_name="NTPC Limited", awarder_undisclosed=False, domicile="DOMESTIC", ownership="GOVERNMENT",
                subclass="cpse", value_basis="exact", currency="INR", amount="1000000000",
                value_inr_min=1000000000, value_inr_max=1000000000, needs_review=False)
    base.update(kw)
    s.add(OrderItem(**base))


@pytest.fixture
def session(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'e.db'}")
    init_db(eng)
    with Session(eng) as s:
        co = Company(name="Alpha Ltd")
        s.add(co)
        s.flush()
        s.info["co"] = co
        yield s


@pytest.fixture
def labels(tmp_path):
    p = tmp_path / "labels.yaml"
    p.write_text(LABELS)
    return p


def test_matching_output_is_confirmed(session, labels):
    co = session.info["co"]
    _item(session, _ann(session, co, "a1"))
    # a foreign amount whose rupee value moved within the FX tolerance still matches
    _item(session, _ann(session, co, "a2"), stage="PO", awarder_name=None, awarder_undisclosed=True,
          awarder_descriptor="a Middle-East client", ownership="UNKNOWN", subclass="unknown", currency="USD",
          amount="1000000", value_inr_min=92300000, value_inr_max=92300000)
    _item(session, _ann(session, co, "a3"), awarder_name="NHAI", value_basis="approx", amount="50000000",
          value_inr_min=50000000, value_inr_max=50000000, subclass=None)
    _ann(session, co, "loan", decision="not_order")
    _item(session, _ann(session, co, "fee"), value_basis="undisclosed", amount=None, value_inr_min=None,
          value_inr_max=None, needs_review=True, review_reasons=["value:missing"])
    session.flush()
    rep = evaluate(session, labels)
    assert rep.ok and rep.confirmed == 3 and rep.missing == ["NSE gone [0] "] and not rep.held


def test_published_differences_are_silent_errors_and_held_items_are_not(session, labels):
    co = session.info["co"]
    _item(session, _ann(session, co, "a1"), amount="100000000", value_inr_min=100000000, value_inr_max=100000000)
    _item(session, _ann(session, co, "a2"), stage="PO", awarder_name=None, awarder_undisclosed=True,
          awarder_descriptor="a Middle-East client", currency="USD", amount="1000000",
          value_inr_min=82000000, value_inr_max=82000000)  # a stale FX rate: beyond the tolerance
    _item(session, _ann(session, co, "a3"), awarder_name="NHAI", value_basis="exact", amount="50000000",
          value_inr_min=50000000, value_inr_max=50000000, needs_review=True, review_reasons=["awarder:unresolved"])
    session.flush()
    rep = evaluate(session, labels)
    errs = dict(rep.silent_errors)
    assert set(errs) == {"BSE a1 [0] ", "BSE a2 [0] "}
    assert any(d.startswith("amount:") for d in errs["BSE a1 [0] "])
    assert any(d.startswith("inr_min:") for d in errs["BSE a2 [0] "])
    assert [k for k, _ in rep.held] == ["BSE a3 [0] "]  # in review: held, never a silent error
    assert not rep.ok


def test_corrections_regress_when_the_wrong_answer_is_published_again(session, labels):
    co = session.info["co"]
    _item(session, _ann(session, co, "loan"))  # the loan is published as an order again
    _item(session, _ann(session, co, "fee"), amount="1925000", value_inr_min=1925000, value_inr_max=1925000)
    session.flush()
    rep = evaluate(session, labels)
    assert sorted(k for k, _ in rep.regressions) == ["BSE fee ", "BSE loan "]
    assert not rep.ok


def test_a_label_may_list_the_stages_a_filing_names(session, tmp_path):
    """One instrument called "work order" in the subject and "letter of intent" in the text: either is right,
    anything else is still a silent error."""
    p = tmp_path / "labels.yaml"
    p.write_text(
        "items:\n"
        "  - {exchange: BSE, exch_id: m1, item: 0, stage: [LOA, LOI, WORK_ORDER], awarder: {name: NHAI},\n"
        "     value: {basis: exact, currency: INR, amount: '50000000', inr_min: 50000000, inr_max: 50000000}}\n"
        "  - {exchange: BSE, exch_id: m2, item: 0, stage: [LOA, LOI], awarder: {name: NHAI},\n"
        "     value: {basis: exact, currency: INR, amount: '50000000', inr_min: 50000000, inr_max: 50000000}}\n")
    co = session.info["co"]
    common = dict(awarder_name="NHAI", value_basis="exact", amount="50000000", value_inr_min=50000000,
                  value_inr_max=50000000, domicile=None, ownership=None, subclass=None)
    _item(session, _ann(session, co, "m1"), stage="WORK_ORDER", **common)
    _item(session, _ann(session, co, "m2"), stage="PO", **common)
    session.flush()
    rep = evaluate(session, p)
    assert rep.confirmed == 1
    assert [k for k, _ in rep.silent_errors] == ["BSE m2 [0] "]
    assert "label one of" in rep.silent_errors[0][1][0]


def test_wilson_interval_bounds_a_zero_error_rate():
    from govorders.evaluate import wilson

    lo, hi = wilson(0, 231)
    assert lo == 0.0 and 0.0163 < hi < 0.0164  # 0 of 231: the true rate is below 1.6% with 95% confidence
    lo, hi = wilson(5, 100)
    assert 0.021 < lo < 0.022 and 0.111 < hi < 0.113
    assert wilson(0, 0) == (0.0, 0.0)
