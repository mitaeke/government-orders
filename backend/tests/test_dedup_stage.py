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
         tier="order", company=None, is_xbrl=False, day=DAY, at=True, line=0):
    a = Announcement(exchange=exchange, source=source, exch_id=exch_id, company_id=company.id,
                     company_name=company.name, subject=subject, headline=subject, tier=tier,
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
    co = Company(name="Oswal Pumps Limited", mcap_cr=7000.0)
    other = Company(name="Texmaco Rail & Engineering Limited", mcap_cr=6000.0)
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
