"""Companies, awarders, reaction, data-health and XLSX endpoints, plus sector/scheme filters."""

import io
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from govorders.api.app import create_app
from govorders.db.base import get_engine, init_db
from govorders.db.models import Announcement, Company, Document, IndexDaily, MarketCap, OrderItem, PriceDaily
from govorders.enrich.stage import EnrichStage
from govorders.pipeline.dedup.stage import DedupStage
from govorders.pipeline.resolve.registry import sync_registry
from govorders.pipeline.resolve.resolver import ResolveStage

DAYS = [d for d in (date(2026, 11, 2) + timedelta(days=i) for i in range(45)) if d.weekday() < 5]


def _ist(d: date, hh: int) -> datetime:
    return datetime(d.year, d.month, d.day, hh, 0, tzinfo=UTC) - timedelta(hours=5, minutes=30)


def _seed(s: Session) -> dict:
    sync_registry(s)
    alpha = Company(name="Alpha Infra Ltd", nse_symbol="ALPHA", mcap_cr=550.0, mcap_as_of=DAYS[-1])
    beta = Company(name="Beta Rail Ltd", bse_scrip=543210, mcap_cr=200.0, mcap_as_of=DAYS[-1])
    s.add_all([alpha, beta])
    s.flush()
    n = 0

    def order(co, day, hh, amount, awarder, nature, body=""):
        nonlocal n
        n += 1
        doc = Document(sha256=f"{n:064d}", ext="pdf", size=1, path=f"{n}.pdf", text_hash=f"t{n}", body_text=body)
        s.add(doc)
        s.flush()
        a = Announcement(exchange="BSE", source="bse_api", exch_id=f"B{n}", company_id=co.id, company_name=co.name,
                         subject="Award of Order", headline=f"{co.name} bags order {n}", tier="order",
                         disseminated_at=_ist(day, hh), ist_date=day, document_id=doc.id, status="processed",
                         decision="order")
        s.add(a)
        s.flush()
        s.add(OrderItem(announcement_id=a.id, item_index=0, company_id=co.id, value_basis="exact", currency="INR",
                        amount=str(amount), value_inr_min=amount, value_inr_max=amount, value_inr_sort=amount,
                        value_level=3, awarder_name=awarder, awarder_raw=awarder, awarder_level=3, stage="LOA",
                        nature=nature, evidence={}))

    order(alpha, DAYS[25], 11, 1_100_000_000, "National Highways Authority of India",
          "Construction of 4-lane highway", "under Bharatmala Pariyojana")
    order(alpha, DAYS[27], 17, 55_000_000, "Acme Developers Private Limited", "Residential towers")
    order(beta, DAYS[26], 10, 400_000_000, "Northern Railway", "Supply of Kavach equipment")
    for d in DAYS:
        s.add(IndexDaily(name="Nifty 500", day=d, close=100.0, prev_close=100.0))
        s.add(PriceDaily(company_id=alpha.id, exchange="NSE", day=d, series="EQ",
                         close=110.0 if d == DAYS[25] else 100.0, prev_close=100.0, volume=1000))
        s.add(PriceDaily(company_id=beta.id, exchange="BSE", day=d, series="X", close=20.0, prev_close=20.0,
                         volume=500))
        s.add(MarketCap(company_id=alpha.id, day=d, mcap_inr=5_500_000_000, shares=55_000_000, source="nse_mcap"))
    s.commit()
    ResolveStage(s, threshold=24.0).run()
    DedupStage(s).run()
    EnrichStage(s).run()
    s.commit()
    return {"alpha": alpha.id, "beta": beta.id}


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    url = f"sqlite:///{tmp_path_factory.mktemp('ins') / 'ins.db'}"
    eng = get_engine(url)
    init_db(eng)
    with Session(eng) as s:
        ids = _seed(s)
    return TestClient(create_app(url)), ids


def test_sector_and_scheme_filters(ctx):
    c, _ = ctx
    meta = c.get("/api/meta").json()
    assert {"id": "railways", "label": "Railways"} in meta["sectors"]
    assert any(x["id"] == "kavach" for x in meta["schemes"])
    names = lambda **p: sorted(o["company_name"] for o in c.get("/api/orders", params=p).json()["items"])  # noqa: E731
    assert names(sector="railways") == ["Beta Rail Ltd"]
    assert names(sector="roads,railways") == ["Alpha Infra Ltd", "Beta Rail Ltd"]
    assert names(scheme="bharatmala") == ["Alpha Infra Ltd"]
    # ₹110 Cr on a ₹550 Cr company (NSE market cap) = 20 %; ₹40 Cr on Beta's ₹200 Cr (BSE close x shares
    # implied by the scrip master) = 20 %; Alpha's ₹5.5 Cr order = 1 %
    assert names(materiality_min=10) == ["Alpha Infra Ltd", "Beta Rail Ltd"]
    assert names(materiality_max=5) == ["Alpha Infra Ltd"]
    summ = c.get("/api/stats/summary").json()
    assert {r["sector"] for r in summ["by_sector"]} >= {"roads", "railways", "buildings"}
    assert {r["scheme"] for r in summ["by_scheme"]} == {"bharatmala", "kavach"}


def test_detail_has_market_and_tags(ctx):
    c, _ = ctx
    key = next(o["key"] for o in c.get("/api/orders", params={"scheme": "bharatmala"}).json()["items"])
    d = c.get(f"/api/orders/{key}").json()
    assert d["market"]["mcap_source"] == "nse_mcap" and d["market"]["ar_t0"] == pytest.approx(0.10)
    assert d["materiality_pct"] == 20.0
    assert d["sectors"][0]["key"] == "roads" and d["sectors"][0]["evidence"]
    assert d["schemes"] == [{"key": "bharatmala", "label": "Bharatmala Pariyojana",
                             "evidence": ["body: Bharatmala"]}]


def test_companies(ctx):
    c, ids = ctx
    lst = c.get("/api/companies").json()
    assert lst["total"] == 2
    top = lst["items"][0]
    assert top["company_name"] == "Alpha Infra Ltd" and top["events"] == 2 and top["disclosed_cr"] == 115.5
    assert top["by_section"]
    d = c.get(f"/api/companies/{ids['alpha']}").json()
    assert d["company"]["nse_symbol"] == "ALPHA" and d["company"]["mcap_cr"] == 550.0
    assert len(d["events"]) == 2 and d["prices"]["exchange"] == "NSE" and len(d["prices"]["rows"]) == len(DAYS)
    assert c.get("/api/companies/999999").status_code == 404


def test_awarders(ctx):
    c, _ = ctx
    lst = c.get("/api/awarders").json()
    keys = {x["key"] for x in lst["items"]}
    assert "nhai" in keys
    d = c.get("/api/awarders/nhai").json()
    assert d["awarder"]["name"].startswith("National Highways Authority")
    assert d["awarder"]["govt_pct_today"] == 100.0 and len(d["events"]) == 1
    unresolved = c.get("/api/awarders", params={"resolved": "false"}).json()
    assert all(x["name"] for x in unresolved["items"])
    assert c.get("/api/awarders/no-such-key").status_code == 404


def test_reaction_and_event_study(ctx):
    c, _ = ctx
    r = c.get("/api/stats/reaction").json()
    assert r["summary"]["with_reaction"] == 3
    alpha = next(p for p in r["points"] if p["materiality_pct"] == 20.0)
    assert alpha["bucket"] == "ge20" and alpha["ar_t0"] == pytest.approx(0.10)
    allp = next(b for b in r["event_study"] if b["bucket"] == "all")
    assert [p["k"] for p in allp["path"]] == list(range(-5, 6))


def test_data_health(ctx):
    c, _ = ctx
    h = c.get("/api/health/data").json()
    assert sum(d["bse"] for d in h["coverage"]) == 3
    assert h["market"]["days"] == len(DAYS) and h["dedup"]["events"] == 3
    assert "orders" in h["review"]


def test_xlsx_export(ctx):
    from openpyxl import load_workbook

    c, _ = ctx
    res = c.get("/api/orders.xlsx", params={"sector": "roads"})
    assert res.status_code == 200 and res.headers["content-type"].startswith("application/vnd.openxml")
    ws = load_workbook(io.BytesIO(res.content))["Orders"]
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][0] == "Date (IST)" and len(rows) == 2 and rows[1][1] == "Alpha Infra Ltd"
    assert rows[1][16] == "Roads & Highways"


def test_data_health_shows_what_stored_states_say(tmp_path):
    from govorders.db.models import IngestState

    url = f"sqlite:///{tmp_path / 'states.db'}"
    eng = get_engine(url)
    init_db(eng)
    now = datetime.now(UTC)
    with Session(eng) as s:
        s.add_all([
            IngestState(key="backfill:cursor", value={"start": "2026-11-08", "through": "2026-12-08"}, updated_at=now),
            IngestState(key="market:missing_days", value={"NSE": ["2026-11-10", "2026-11-24"], "BSE": ["2026-11-10"]},
                        updated_at=now),
            IngestState(key="registry_version", value={"version": "abc", "entries": 759}, updated_at=now),
            IngestState(key="worker:poll", value={"job": "poll", "ok": True, "summary": "done"}, updated_at=now),
        ])
        s.commit()
    h = TestClient(create_app(url)).get("/api/health/data").json()
    info = {x["key"]: x["info"] for x in h["sources"]}
    assert info == {"backfill:cursor": {"start": "2026-11-08", "through": "2026-12-08"},
                    "market:missing_days": {"days": 2}, "registry_version": {"entries": 759}}
    assert [j["job"] for j in h["jobs"]] == ["poll"]  # worker runs are listed as jobs, not as sources


def test_the_two_branches(ctx, tmp_path):
    """Government: government buyers (at the threshold) and any order under a government scheme, whoever the buyer;
    Company: every other order."""
    c, _ = ctx
    names = lambda **p: sorted(o["awarder_name"] for o in c.get("/api/orders", params=p).json()["items"])  # noqa: E731
    assert names(branch="government") == ["National Highways Authority of India", "Northern Railway"]
    assert names(branch="company") == ["Acme Developers Private Limited"]
    assert c.get("/api/orders", params={"branch": "state"}).status_code == 422
    # a private buyer's order under a government scheme is a Government order
    url = f"sqlite:///{tmp_path / 'b.db'}"
    eng = get_engine(url)
    init_db(eng)
    with Session(eng) as s:
        sync_registry(s)
        co = Company(name="Gamma Roads Ltd", bse_scrip=543299)
        s.add(co)
        s.flush()
        doc = Document(sha256="9" * 64, ext="pdf", size=1, path="g.pdf", text_hash="g",
                       body_text="EPC works for a stretch under Bharatmala Pariyojana")
        s.add(doc)
        s.flush()
        a = Announcement(exchange="BSE", source="bse_api", exch_id="G1", company_id=co.id, company_name=co.name,
                         subject="Award of Order", headline="Gamma bags an EPC order", tier="order",
                         disseminated_at=_ist(DAYS[5], 11), ist_date=DAYS[5], document_id=doc.id, status="processed",
                         decision="order")
        s.add(a)
        s.flush()
        s.add(OrderItem(announcement_id=a.id, item_index=0, company_id=co.id, value_basis="exact", currency="INR",
                        amount="500000000", value_inr_min=500_000_000, value_inr_max=500_000_000,
                        value_inr_sort=500_000_000, value_level=3, awarder_name="Acme Highways Private Limited",
                        awarder_raw="Acme Highways Private Limited", awarder_level=3, stage="LOA",
                        nature="EPC works for a highway stretch", evidence={}))
        s.commit()
        ResolveStage(s, threshold=24.0).run()
        DedupStage(s).run()
        EnrichStage(s).run()
        s.commit()
    g = TestClient(create_app(url))
    gov = g.get("/api/orders", params={"branch": "government"}).json()["items"]
    assert [(o["awarder_name"], o["section"]) for o in gov] == [("Acme Highways Private Limited", "private")]
    assert g.get("/api/orders", params={"branch": "company"}).json()["items"] == []
