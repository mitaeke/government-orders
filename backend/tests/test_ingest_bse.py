"""Ingesting BSE's announcement rows: the nameless "ghost" copies BSE lists under a code 400000 lower."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.capture.corpus import Corpus
from govorders.db.base import init_db, make_engine
from govorders.db.models import Announcement, Company, Document, OrderEvent, OrderItem
from govorders.ingest import announcements as ia
from govorders.ingest.companies import CompanyResolver
from govorders.pipeline.dedup.stage import DedupStage


@pytest.fixture()
def session(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'i.db'}")
    init_db(eng)
    with Session(eng) as s:
        yield s


def _nbcc(s: Session) -> Company:
    c = Company(name="NBCC (India) Limited", name_norm="nbcc india", bse_scrip=534309, source="master")
    s.add(c)
    s.flush()
    return c


def _row(newsid: str, code: str, name: str, subject: str, attachment: str) -> dict:
    return {"NEWSID": newsid, "SCRIP_CD": code, "SLONGNAME": name, "NEWSSUB": f"{name} - {code} - {subject}",
            "CATEGORYNAME": "Company Update", "SUBCATNAME": "Award of Order / Receipt of Order",
            "DT_TM": "2025-06-10T11:41:25", "ATTACHMENTNAME": attachment}


def test_bse_ghost_code_is_the_company_code_less_400000_with_no_name():
    assert ia.bse_ghost_code({"SCRIP_CD": 134309, "SLONGNAME": " "}) == 534309
    assert ia.bse_ghost_code({"SCRIP_CD": "100183", "SLONGNAME": ""}) == 500183
    assert ia.bse_ghost_code({"SCRIP_CD": "134309", "SLONGNAME": "Some Name Ltd"}) is None  # a named row is real
    assert ia.bse_ghost_code({"SCRIP_CD": "534309", "SLONGNAME": ""}) is None
    assert ia.bse_ghost_code({"SCRIP_CD": "x", "SLONGNAME": ""}) is None


def test_a_ghost_copy_of_a_listed_filing_is_left_out_and_a_lone_one_goes_to_its_company(session, tmp_path):
    """BSE listed NBCC's work orders twice: under 534309 and, nameless, under 134309 (same attachment).  The copy is
    left out; a ghost row whose filing is not listed under the real code is kept, under the real company."""
    nbcc = _nbcc(session)
    rows = [_row("r1", "534309", "NBCC (India) Ltd", "Intimation Of Work Order Received", "a.pdf"),
            _row("g1", "134309", " ", "Intimation Of Work Order Received", "a.pdf"),
            _row("g2", "134309", "", "Award of Order", "b.pdf")]
    docs = ia.DocumentIndex(session, Corpus(tmp_path / "c"))
    st = ia.ingest_bse_rows(session, rows, companies=CompanyResolver(session), docs=docs)
    assert (st.created, st.ghosts) == (2, 1)
    anns = {a.exch_id: a for a in session.scalars(select(Announcement))}
    assert sorted(anns) == ["g2", "r1"]
    g2 = anns["g2"]
    assert (g2.company_id, g2.scrip, g2.company_name, g2.subject) == (nbcc.id, "534309", "NBCC (India) Limited",
                                                                     "Award of Order")
    assert session.scalar(select(Company).where(Company.name == "(unknown)")) is None


T0 = datetime(2025, 6, 10, 6, 11, 25, tzinfo=UTC)


def _ann(s, exch_id, company, *, doc=None, url=None, scrip=None, name=None):
    a = Announcement(exchange="BSE", source="bse_api", exch_id=exch_id, company_id=company.id,
                     company_name=company.name if name is None else name, scrip=scrip or str(company.bse_scrip),
                     subject="Intimation Of Work Order", headline="As per attached intimation", tier="order",
                     disseminated_at=T0, ist_date=date(2025, 6, 10), document_id=doc.id if doc else None,
                     attachment_url=url, status="processed", decision="order")
    s.add(a)
    s.flush()
    it = OrderItem(announcement_id=a.id, item_index=0, company_id=company.id, value_basis="exact", currency="INR",
                   amount="505400000", value_inr_min=505400000, value_inr_max=505400000, value_inr_sort=505400000,
                   value_level=3, awarder_name="Indian Institute of Technology Delhi", awarder_level=3,
                   ownership="GOVERNMENT", domicile="DOMESTIC", subclass="central_govt", stage="WORK_ORDER",
                   counts_as_inflow=True, is_xbrl=False, needs_review=False)
    s.add(it)
    s.flush()
    return a


def test_ghost_companies_stored_before_are_folded_into_the_real_company(session):
    """Before the fix each ghost copy made an "(unknown)" company and an order counted twice.  Dedup first deletes a
    copy whose document is stored under the real company, moves any other copy to it, and drops the placeholder."""
    nbcc = _nbcc(session)
    ghost = Company(name="(unknown)", name_norm="", bse_scrip=134309, source="announcement")
    session.add(ghost)
    d1 = Document(sha256="1" * 64, ext="pdf", size=1, path="files/a.pdf")
    d2 = Document(sha256="2" * 64, ext="pdf", size=1, path="files/b.pdf")
    session.add_all([d1, d2])
    session.flush()
    _ann(session, "r1", nbcc, doc=d1, url="https://x/a.pdf")
    _ann(session, "g1", ghost, doc=d1, url="https://x/a.pdf", scrip="134309", name="")
    _ann(session, "g2", ghost, doc=d2, url="https://x/b.pdf", scrip="134309", name="")
    session.commit()

    st = DedupStage(session).run(enrich=False)
    assert st.ghosts == {"companies": 1, "deleted": 1, "moved": 1}
    anns = {a.exch_id: a for a in session.scalars(select(Announcement))}
    assert sorted(anns) == ["g2", "r1"]
    assert (anns["g2"].company_id, anns["g2"].scrip, anns["g2"].company_name) == (nbcc.id, "534309",
                                                                                 "NBCC (India) Limited")
    assert session.scalar(select(Company).where(Company.bse_scrip == 134309)) is None
    assert {it.company_id for it in session.scalars(select(OrderItem))} == {nbcc.id}
    events = list(session.scalars(select(OrderEvent)))
    assert len(events) == 2 and {e.company_id for e in events} == {nbcc.id}

    assert DedupStage(session).run(enrich=False).ghosts is None  # nothing left to fold


def test_delisted_scrips_are_companies_too_with_their_status(session):
    """BSE's master is read for delisted scrips as well, so history keeps the companies that left (no market cap
    of "0.00"); a company still listed on NSE stays active."""
    from govorders.ingest.companies import parse_bse_scrips, parse_nse_equity_csv, upsert_companies

    bse = parse_bse_scrips([
        {"SCRIP_CD": "500004", "Issuer_Name": "Torrent Power AEC Limited", "Status": "Delisted", "GROUP": "B",
         "ISIN_NUMBER": "INE424A01014", "scrip_id": "TPAEC", "Mktcap": "0.00"},
        {"SCRIP_CD": "500002", "Issuer_Name": "ABB India Limited", "Status": "Delisted", "GROUP": "A",
         "ISIN_NUMBER": "INE117A01022", "scrip_id": "ABB", "Mktcap": "0.00"},
    ])
    nse = parse_nse_equity_csv(b"SYMBOL,NAME OF COMPANY,ISIN NUMBER\nABB,ABB India Limited,INE117A01022\n")
    upsert_companies(session, bse, nse)
    by_name = {c.name: c for c in session.scalars(select(Company))}
    tp = by_name["Torrent Power AEC Limited"]
    assert (tp.listing_status, tp.mcap_cr, tp.bse_scrip) == ("delisted", None, 500004)
    assert by_name["ABB India Limited"].listing_status == "active"
