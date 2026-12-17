"""DedupStage against a real (temporary) SQLite database: events, members, NSE listings, stable keys."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.base import init_db, make_engine
from govorders.db.models import (
    Announcement,
    Company,
    Document,
    EventRedirect,
    OrderEvent,
    OrderEventMember,
    OrderItem,
)
from govorders.pipeline.dedup.stage import DedupStage, fy_of

T0 = datetime(2026, 12, 4, 4, 59, tzinfo=UTC)
DAY = date(2026, 12, 4)


def _db(tmp_path) -> Session:
    eng = make_engine(f"sqlite:///{tmp_path / 't.db'}")
    init_db(eng)
    return Session(eng)


def _ann(s, *, exchange="BSE", exch_id, minutes=0, doc=None, subject="Award of Order", source="bse_api",
         tier="order", company=None, is_xbrl=False, day=DAY, at=True, line=0, headline=None):
    a = Announcement(exchange=exchange, source=source, exch_id=exch_id, company_id=company.id,
                     company_name=company.name, subject=subject, headline=headline or subject, tier=tier,
                     disseminated_at=T0 + timedelta(minutes=minutes) if at else None, ist_date=day,
                     document_id=doc.id if doc else None, is_xbrl=is_xbrl, status="processed", decision="order",
                     raw={"line": line})
    s.add(a)
    s.flush()
    return a


def _item(s, ann, *, idx=0, amount="2335600000", basis="approx", awarder="Maharashtra State Electricity "
          "Distribution Company Limited", xbrl=False):
    it = OrderItem(announcement_id=ann.id, item_index=idx, company_id=ann.company_id, value_basis=basis,
                   currency="INR", amount=amount, value_inr_min=int(amount), value_inr_max=int(amount),
                   value_inr_sort=int(amount), value_level=3, awarder_name=awarder, awarder_level=3,
                   ownership="GOVERNMENT", domicile="DOMESTIC", subclass="spse", stage="CONTRACT",
                   counts_as_inflow=True, is_xbrl=xbrl, needs_review=False)
    s.add(it)
    s.flush()
    return it


def test_fy():
    assert fy_of(date(2026, 12, 9)) == ("FY27", "FY27-Q3")
    assert fy_of(date(2027, 3, 31)) == ("FY27", "FY27-Q4")
    assert fy_of(date(2026, 4, 1)) == ("FY27", "FY27-Q1")


def test_stage_builds_events_links_nse_history_and_keeps_keys(tmp_path):
    s = _db(tmp_path)
    # the scrip master's market cap, as on the day the masters were fetched (an undated one is not used)
    co = Company(name="Oswal Pumps Limited", mcap_cr=7000.0, mcap_as_of=date(2026, 12, 10))
    other = Company(name="Texmaco Rail & Engineering Limited", mcap_cr=6000.0, mcap_as_of=date(2026, 12, 10))
    s.add_all([co, other])
    s.flush()
    doc = Document(sha256="a" * 64, ext="pdf", size=1, path="x.pdf", text_hash="h1", body_text="w " * 50)
    doc2 = Document(sha256="b" * 64, ext="pdf", size=1, path="y.pdf", text_hash="h2", body_text="v " * 50)
    s.add_all([doc, doc2])
    s.flush()
    # one PDF filed twice on BSE (order + press release categories) and listed on NSE's daily history
    a1 = _ann(s, exch_id="b1", doc=doc, company=co)
    a2 = _ann(s, exch_id="b2", doc=doc, minutes=7, subject="Press Release / Media Release", tier="hint", company=co)
    nse_pr = _ann(s, exchange="NSE", exch_id="pr1", source="nse_pr", company=co, at=False,
                  subject="Awarding of order(s)/contract(s)", line=1114)
    # an unrelated order of another company
    a3 = _ann(s, exch_id="b3", doc=doc2, company=other)
    i1, i2, i3 = _item(s, a1), _item(s, a2), _item(s, a3, amount="31300000", awarder="Eastern Railway")
    s.commit()

    stats = DedupStage(s).run()
    assert (stats.items, stats.events, stats.multi) == (3, 2, 1)
    ev = s.scalars(select(OrderEvent).where(OrderEvent.company_id == co.id)).one()
    assert (ev.n_members, ev.dedup_rule, ev.on_bse, ev.on_nse) == (2, "same_document", True, True)
    assert ev.nse_announcement_id == nse_pr.id and ev.provenance["nse_listing"]["match"] == "unique"
    assert ev.bse_announcement_id == a1.id and ev.first_exchange == "BSE"
    assert ev.fy == "FY27" and ev.materiality_pct == round(233.56 / 7000 * 100, 3)
    roles = {m.item_id: m.role for m in s.scalars(select(OrderEventMember).where(OrderEventMember.event_id == ev.id))}
    assert roles == {i1.id: "primary", i2.id: "twin"}
    assert s.get(OrderItem, i1.id).event_id == ev.id
    key_before = ev.key

    # a re-run gives the same keys and no redirects
    stats = DedupStage(s).run()
    assert stats.redirects == 0
    assert s.scalars(select(OrderEvent.key).where(OrderEvent.company_id == co.id)).one() == key_before

    # an earlier NSE twin appears (same document): the event's key moves and the old key redirects
    n0 = _ann(s, exchange="NSE", exch_id="n0", source="nse_rss", doc=doc, minutes=-3, company=co)
    _item(s, n0)
    s.commit()
    stats = DedupStage(s).run()
    ev = s.scalars(select(OrderEvent).where(OrderEvent.company_id == co.id)).one()
    assert ev.n_members == 3 and ev.first_exchange == "NSE" and ev.exchange_lag_s == -180
    assert ev.key != key_before and stats.redirects == 1
    assert s.get(EventRedirect, key_before).new_key == ev.key
    assert i3.event_id is not None


def _pr(s, company, *, exch_id, subject, headline, tier="order", day=DAY, line=0):
    """A row of NSE's daily announcements file: subject and description, no document, no time."""
    return _ann(s, exchange="NSE", source="nse_pr", exch_id=exch_id, company=company, at=False, subject=subject,
                headline=headline, tier=tier, day=day, line=line)


def test_nse_subjects_that_name_an_xbrl_filing():
    from govorders.sources.nse import subject_is_xbrl

    assert subject_is_xbrl("Bagging/Receiving of orders/contracts (Sub-para 4-Para B)")
    assert subject_is_xbrl("Awarding of order(s)/contract(s)-(Sub-para 4-Para B)")
    assert subject_is_xbrl("Trading Window-XBRL")
    assert not subject_is_xbrl("Bagging/Receiving of orders/contracts")
    assert not subject_is_xbrl("Press Release")


def test_a_specific_nse_row_must_agree_with_the_order(tmp_path):
    s = _db(tmp_path)
    jv, wagons = Company(name="Kaynes Technology India Limited"), Company(name="Jupiter Wagons Limited")
    s.add_all([jv, wagons])
    s.flush()
    # a results release that mentions the order book is not the company's joint-venture filing …
    a1 = _ann(s, exch_id="b1", company=jv, subject="Announcement under Regulation 30 (LODR)-Joint Venture",
              headline="Execution of Joint Venture")
    it = _item(s, a1, amount="0", basis="undisclosed", awarder=None)
    it.amount = it.value_inr_min = it.value_inr_max = it.value_inr_sort = None
    _pr(s, jv, exch_id="p1", subject="Press Release", tier="hint", headline=(
        'Kaynes Technology India Limited has informed the Exchange regarding a press release titled "Kaynes '
        'Delivers H1 FY27: Rs 18,987 million Revenue with 18% YoY growth and Order book crosses INR 100,000+ '
        'million".'))
    # … but a press-release title that states the order's value is its NSE copy
    a2 = _ann(s, exch_id="b2", company=wagons, subject="Press Release / Media Release", tier="hint",
              headline="Please find enclosed a copy of the Press Release to be issued by the Company.")
    _item(s, a2, amount="1280000000", basis="over", awarder="JSW (South) Rail Logistics Private Limited")
    p2 = _pr(s, wagons, exch_id="p2", subject="Press Release", tier="hint", headline=(
        'Jupiter Wagons Limited has informed the Exchange regarding a press release titled "Jupiter Wagons '
        'secures repeat order worth over INR 128 crore from JSW (South) Rail Logistics".'))
    s.commit()

    DedupStage(s).run()
    e1 = s.scalars(select(OrderEvent).where(OrderEvent.company_id == jv.id)).one()
    assert not e1.on_nse and "nse_listing" not in (e1.provenance or {})
    e2 = s.scalars(select(OrderEvent).where(OrderEvent.company_id == wagons.id)).one()
    assert e2.on_nse and e2.nse_announcement_id == p2.id and e2.provenance["nse_listing"]["match"] == "agrees"


def test_nse_rows_serve_one_event_and_para_b_rows_are_xbrl(tmp_path):
    s = _db(tmp_path)
    co = Company(name="Highway Infrastructure Limited")
    s.add(co)
    s.flush()
    nxt = DAY + timedelta(days=1)
    a1 = _ann(s, exch_id="b1", company=co, headline="Receipt of order from NHAI")
    a2 = _ann(s, exch_id="b2", company=co, day=nxt, minutes=24 * 60, headline="Receipt of order from DMRC")
    _item(s, a1, amount="3400777777", awarder="National Highways Authority of India")
    _item(s, a2, amount="1200000000", awarder="Delhi Metro Rail Corporation Limited")
    bare = "Highway Infrastructure Limited has informed the Exchange about Bagging/Receiving of orders/contracts"
    p_pdf = _pr(s, co, exch_id="p1", day=nxt, line=5, subject="Bagging/Receiving of orders/contracts",
                headline=bare)
    p_xbrl = _pr(s, co, exch_id="p2", day=nxt, line=9,
                 subject="Bagging/Receiving of orders/contracts (Sub-para 4-Para B)",
                 headline=bare + " (Sub-para 4-Para B)")
    s.commit()

    DedupStage(s).run()
    e1, e2 = s.scalars(select(OrderEvent).where(OrderEvent.company_id == co.id).order_by(OrderEvent.ist_date)).all()
    # the next day's lines are that day's own order's, not a late copy of the first
    assert not e1.on_nse and not e1.has_xbrl
    assert e2.on_nse and e2.has_xbrl and e2.nse_announcement_id == p_pdf.id
    assert e2.provenance["nse_listing"]["announcements"] == [p_pdf.id, p_xbrl.id]


def test_bare_lines_are_shared_out_only_when_there_are_enough(tmp_path):
    s = _db(tmp_path)
    co = Company(name="Refex Industries Limited")
    s.add(co)
    s.flush()
    a1 = _ann(s, exch_id="b1", company=co, headline="Refex bags a slab wise rate contract for transportation of pond ash")
    a2 = _ann(s, exch_id="b2", company=co, minutes=30, headline="Refex bags a contract for fly ash utilisation")
    _item(s, a1, amount="278700000", awarder=None)
    _item(s, a2, amount="150000000", awarder=None)
    p1 = _pr(s, co, exch_id="p1", line=1, subject="Bagging/Receiving of orders/contracts",
             headline="Refex Industries Limited bags a slab-wise rate contract for transportation of pond ash")
    _pr(s, co, exch_id="p2", line=2, subject="Bagging/Receiving of orders/contracts (Sub-para 4-Para B)",
        headline="REFEX INDUSTRIES LIMITED has informed the Exchange about Bagging/Receiving of orders/contracts")
    s.commit()

    DedupStage(s).run()
    pond, fly = s.scalars(select(OrderEvent).where(OrderEvent.company_id == co.id)
                          .order_by(OrderEvent.first_disseminated_at)).all()
    # the line that repeats the pond-ash filing's wording is that order's; the one bare XBRL line
    # cannot say which of the two orders it is, so it goes to neither
    assert pond.on_nse and pond.nse_announcement_id == p1.id and pond.provenance["nse_listing"]["match"] == "agrees"
    assert pond.provenance["nse_listing"]["announcements"] == [p1.id] and not pond.has_xbrl
    assert not fly.on_nse


def test_one_filing_with_two_orders_shares_its_nse_copy(tmp_path):
    s = _db(tmp_path)
    co, solar = Company(name="Newgen Software Technologies Limited"), Company(name="Solarworld Energy Solutions Limited")
    s.add_all([co, solar])
    s.flush()
    a = _ann(s, exch_id="b1", company=co, subject="Announcement under Regulation 30 (LODR) - Bagging/receiving "
             "of order(s) or contract(s)", headline="Enclosed disclosure of two material orders")
    _item(s, a, idx=0, amount="174600000", awarder=None)
    _item(s, a, idx=1, amount="51000000", awarder=None)
    bare = "Newgen Software Technologies Limited has informed the Exchange about Bagging/Receiving of orders/contracts"
    p1 = _pr(s, co, exch_id="p1", line=1, subject="Bagging/Receiving of orders/contracts", headline=bare)
    # a plant-commissioning notice filed under a general subject does not compete with the purchase order
    # for the day's one NSE order line
    c1 = _ann(s, exch_id="b2", company=solar, subject="Announcement Under Regulation 30 Of SEBI LODR",
              headline="Commercial Operation of 45 MW (AC) Solar Power Project")
    c2 = _ann(s, exch_id="b3", company=solar, minutes=20, subject="Announcement under Regulation 30 (LODR) - "
              "Bagging/receiving of order(s) or contract(s)", headline="Receipt of Purchase order for batteries")
    _item(s, c1, amount="0", basis="undisclosed", awarder=None)
    _item(s, c2, amount="4720000", awarder=None)
    p2 = _pr(s, solar, exch_id="p2", line=3, subject="Bagging/Receiving of orders/contracts",
             headline="Solarworld Energy Solutions Limited has informed the Exchange about Bagging/Receiving of "
                      "orders/contracts")
    s.commit()

    DedupStage(s).run()
    evs = s.scalars(select(OrderEvent).where(OrderEvent.company_id == co.id)).all()
    assert len(evs) == 2 and all(e.on_nse and e.nse_announcement_id == p1.id for e in evs)
    assert {e.provenance["nse_listing"]["match"] for e in evs} == {"unique"}
    commissioning, po = s.scalars(select(OrderEvent).where(OrderEvent.company_id == solar.id)
                                  .order_by(OrderEvent.first_disseminated_at)).all()
    assert not commissioning.on_nse
    assert po.on_nse and po.provenance["nse_listing"] == {"announcements": [p2.id], "match": "same_day_multiple"}
