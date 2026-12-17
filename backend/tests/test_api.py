"""API: filters, sections at query time, keyset pagination, detail with evidence, three-number KPIs."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from govorders.api.app import create_app
from govorders.db.base import get_engine, init_db
from govorders.db.models import Announcement, Company, Document, OrderItem
from govorders.pipeline.dedup.stage import DedupStage

T0 = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)


def _seed(s: Session) -> None:
    cos = [Company(name=n, mcap_cr=5000.0) for n in ("Alpha Infra Ltd", "Beta Power Ltd", "Gamma Tech Ltd")]
    s.add_all(cos)
    s.flush()
    n = 0

    def order(co, *, minutes, amount, basis="exact", amount_high=None, ownership="GOVERNMENT", domicile="DOMESTIC",
              subclass="cpse", govt_pct=None, govt_pct_fi=None, awarder="NTPC Limited", stage="LOA", inflow=True,
              exchanges=("BSE",), review=False, undisclosed=False, related=None):
        nonlocal n
        n += 1
        doc = Document(sha256=f"{n:064d}", ext="pdf", size=1, path=f"{n}.pdf", text_hash=f"t{n}",
                       body_text=f"order {n} " * 30)
        s.add(doc)
        s.flush()
        for k, ex in enumerate(exchanges):
            a = Announcement(exchange=ex, source="bse_api" if ex == "BSE" else "nse_rss", exch_id=f"{ex}{n}",
                             company_id=co.id, company_name=co.name, subject="Award of Order",
                             headline=f"{co.name} receives order {n}", tier="order",
                             disseminated_at=T0 + timedelta(minutes=minutes + 5 * k),
                             ist_date=(T0 + timedelta(minutes=minutes)).date(), document_id=doc.id,
                             attachment_url=f"https://example.invalid/{ex}{n}.pdf", status="processed",
                             decision="order")
            s.add(a)
            s.flush()
            lo = int(amount) if amount else None
            hi = int(amount_high) if amount_high else lo
            s.add(OrderItem(
                announcement_id=a.id, item_index=0, company_id=co.id, value_basis=basis, currency="INR",
                amount=amount, amount_high=amount_high, value_inr_min=lo, value_inr_max=hi,
                value_inr_sort=(lo + hi) // 2 if lo is not None and hi is not None else lo, value_level=3,
                awarder_name=None if undisclosed else awarder, awarder_undisclosed=undisclosed,
                awarder_descriptor="a leading EPC company" if undisclosed else None, awarder_level=3,
                ownership=ownership, domicile=domicile, subclass=subclass, govt_pct=govt_pct, govt_pct_fi=govt_pct_fi,
                stage=stage, counts_as_inflow=inflow, needs_review=review, related_party=related,
                evidence={"value": [{"source": "annexure", "text": f"Rs {amount}", "level": 3}]}))
        s.flush()

    a, b, c = cos
    order(a, minutes=0, amount="1000000000", exchanges=("BSE", "NSE"))  # ₹100 Cr, NTPC, on both
    order(a, minutes=60, amount="250000000", ownership="GOVT_LINKED", subclass="govt_linked", govt_pct=26.0,
          govt_pct_fi=30.0, awarder="Bangalore International Airport Limited")  # BIAL 26 %
    order(b, minutes=120, amount="40000000", ownership="GOVT_LINKED", subclass="govt_linked", govt_pct=22.0,
          govt_pct_fi=27.0, awarder="Some Discom Limited")  # 22 % (27 % with LIC)
    order(b, minutes=180, amount="70000000", ownership="PRIVATE", subclass="private_company", awarder="Tata Steel Ltd")
    order(c, minutes=240, amount="5000000000", ownership="PRIVATE", domicile="INTERNATIONAL",
          subclass="foreign_private", awarder="Acme LLC")
    order(c, minutes=300, amount="100000000000", basis="band", amount_high="150000000000")  # L&T-style band
    order(c, minutes=360, amount=None, basis="undisclosed", ownership="UNKNOWN", domicile="DOMESTIC",
          subclass="unknown", undisclosed=True)
    order(a, minutes=420, amount="5786000000", stage="L1", inflow=False)
    order(b, minutes=480, amount="30000000", review=True)  # in the review queue
    order(b, minutes=540, amount="20000000", related=True)  # related party
    order(c, minutes=600, amount="80000000", awarder=None, ownership="UNKNOWN", subclass="unknown",
          review=True)  # no awarder found: in the review queue
    s.commit()
    DedupStage(s).run()


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    url = f"sqlite:///{tmp_path_factory.mktemp('api') / 'api.db'}"
    eng = get_engine(url)
    init_db(eng)
    with Session(eng) as s:
        _seed(s)
    return TestClient(create_app(url))


def test_health_and_meta(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["events"] == 11 and h["items"] == 12
    m = client.get("/api/meta").json()
    assert {x["id"] for x in m["sections"]} == {"government", "private", "international", "mixed"}
    assert m["defaults"]["threshold"] == 24.0 and m["fys"] == ["FY27"]
    assert [b["id"] for b in m["size_bands"]][:2] == ["lt10", "10-50"]


def test_orders_default_excludes_review_and_related(client):
    r = client.get("/api/orders").json()
    assert r["total"] == 8
    assert all(not x["needs_review"] for x in r["items"])
    both = [x for x in r["items"] if x["on_bse"] and x["on_nse"]]
    assert len(both) == 1 and both[0]["n_members"] == 2 and both[0]["dedup_rule"] == "same_document"
    assert client.get("/api/orders", params={"review": "all", "include_related": True}).json()["total"] == 11


def test_sections_threshold_and_fi_toggle(client):
    def names(**p):
        return {x["awarder_name"] for x in client.get("/api/orders", params={"section": "government", **p}).json()["items"]}

    gov = names()
    assert "Bangalore International Airport Limited" in gov and "Some Discom Limited" not in gov
    assert "Some Discom Limited" in names(include_fi=True)  # 27 % with LIC's portfolio stake
    assert "Bangalore International Airport Limited" not in names(threshold=30)
    bial = next(x for x in client.get("/api/orders", params={"section": "government"}).json()["items"]
                if x["awarder_name"].startswith("Bangalore"))
    assert "govt_linked:26" in bial["badges"]
    intl = client.get("/api/orders", params={"section": "international"}).json()["items"]
    assert [x["awarder_name"] for x in intl] == ["Acme LLC"]
    mixed = client.get("/api/orders", params={"section": "mixed"}).json()["items"]
    assert len(mixed) == 1 and mixed[0]["awarder_undisclosed"]


def test_size_filters(client):
    def total(**p):
        return client.get("/api/orders", params=p).json()["total"]

    assert total(bands="10-50,50-100", include_undisclosed=False) == 1  # ₹25 Cr (₹100 Cr is in 100–500)
    assert total(bands="lt10", include_undisclosed=False) == 2  # ₹4 Cr and ₹7 Cr
    assert total(value_min_cr=1000, include_undisclosed=False) == 1  # only the ₹10,000–15,000 Cr band
    # band values meet a range by overlap, or by their midpoint
    assert total(value_min_cr=14000, include_undisclosed=False) == 1
    assert total(value_min_cr=14000, include_undisclosed=False, band_mode="midpoint") == 0
    assert total(value_min_cr=14000) == 2  # + the undisclosed order


def test_keyset_pagination_by_date_and_value(client):
    seen = []
    cursor = None
    while True:
        r = client.get("/api/orders", params={"limit": 3, **({"cursor": cursor} if cursor else {})}).json()
        seen += [x["key"] for x in r["items"]]
        cursor = r["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 8
    vals = []
    cursor = None
    while True:
        r = client.get("/api/orders", params={"limit": 3, "sort": "value", **({"cursor": cursor} if cursor else {})}).json()
        vals += [x["value"]["inr_sort"] for x in r["items"]]
        cursor = r["next_cursor"]
        if not cursor:
            break
    assert len(vals) == 8 and vals == sorted(vals, key=lambda v: -1 if v is None else v, reverse=True)


def test_detail_has_filings_and_why_merged(client):
    key = next(x["key"] for x in client.get("/api/orders").json()["items"] if x["n_members"] == 2)
    d = client.get(f"/api/orders/{key}").json()
    assert [f["exchange"] for f in d["filings"]] == ["BSE", "NSE"]
    assert d["filings"][1]["rule"] == "same_document" and d["filings"][1]["why"]["same_document"] is True
    assert d["filings"][0]["url"].endswith(".pdf") and d["evidence"]["value"][0]["level"] == 3
    assert d["recipient"] is None  # no subsidiary or JV named as receiving the order
    assert client.get("/api/orders/nope").status_code == 404


def test_summary_three_numbers(client):
    k = client.get("/api/stats/summary").json()["kpi"]
    # disclosed point values: 100 + 25 + 4 + 7 + 500 + 578.6 Cr; the band and the undisclosed are not summed in
    assert k["disclosed_cr"] == pytest.approx(100 + 25 + 4 + 7 + 500 + 578.6)
    assert k["inflow_disclosed_cr"] == pytest.approx(100 + 25 + 4 + 7 + 500)
    assert (k["banded_count"], k["banded_min_cr"], k["banded_max_cr"]) == (1, 10000, 15000)
    assert k["undisclosed_count"] == 1 and k["events"] == 8
    sm = client.get("/api/stats/summary").json()
    secs = {x["section"]: x["events"] for x in sm["sections"]}
    assert secs == {"government": 4, "private": 2, "international": 1, "mixed": 1}
    assert sum(h["events"] for h in sm["size_hist"]) == 8
    assert sm["exchange"]["both"] == 1 and sm["exchange"]["median_lag_s"] == 300


def test_top_awarders_are_named(client):
    sm = client.get("/api/stats/summary", params={"review": "all"}).json()
    names = [a["awarder"] for a in sm["top_awarders"]]
    assert None not in names and "NTPC Limited" in names
    # the item without an awarder still counts everywhere else
    assert sm["kpi"]["events"] == 10


def test_csv_export(client):
    r = client.get("/api/orders.csv", params={"section": "international"})
    assert r.status_code == 200 and r.text.splitlines()[0].startswith("key,ist_date,company_name")
    assert "Acme LLC" in r.text


def test_dates(client):
    assert client.get("/api/orders", params={"date_from": "2026-12-02"}).json()["total"] == 0
    assert client.get("/api/orders", params={"date_to": str(date(2026, 12, 1))}).json()["total"] == 8


def test_a_fresh_window_replaces_its_days_in_the_previous_dashboard_snapshot():
    from datetime import date

    from govorders.export.dashboard import merge_rows

    prev = [{"key": "a", "date": "2026-12-09", "value_cr": 1.0}, {"key": "b", "date": "2026-12-11", "value_cr": 2.0},
            {"key": "c", "date": "2026-12-12", "value_cr": 3.0}]
    fresh = [{"key": "c", "date": "2026-12-12", "value_cr": 3.5}, {"key": "d", "date": "2026-12-13", "value_cr": 4.0}]
    rows = merge_rows(prev, fresh, date(2026, 12, 11))
    assert [(r["key"], r["value_cr"]) for r in rows] == [("d", 4.0), ("c", 3.5), ("a", 1.0)]  # b re-read: gone


def test_the_fresh_window_and_history_in_meta(client):
    m = client.get("/api/meta").json()
    # the 90 days up to the newest order's day (1 Dec 2026 here), whatever today is
    assert m["fresh"] == {"days": 90, "from": "2026-09-03", "through": "2026-12-01"}
    assert m["history"] is None  # this database has no history walk
    assert {"id": "semicon_india", "label": "India Semiconductor Mission", "launched": 2021} in m["schemes"]


def test_schemes_since_inception_list_every_scheme_with_its_latest_order(client):
    r = client.get("/api/schemes").json()
    assert r["fresh"]["from"] == "2026-09-03"
    by = {x["scheme"]: x for x in r["items"]}
    assert set(by) >= {"kavach", "jjm", "semicon_india", "pli"}  # every scheme, also the empty ones
    assert all(x["events"] == 0 and x["last"] is None for x in r["items"])  # nothing here names a scheme
    assert [x["label"] for x in r["items"]] == sorted(x["label"] for x in r["items"])  # empty ones: by name


def test_read_from_text_is_its_own_status(client):
    ok = client.get("/api/orders?limit=500").json()["total"]
    everything = client.get("/api/orders?limit=500&review=all").json()["total"]
    text = client.get("/api/orders?limit=500&review=text").json()
    # the two held orders here have no awarder or are plainly held: not shown as read from text
    assert text["total"] == ok < everything
    assert all(not o["needs_review"] or o["text_only"] for o in text["items"])
    s = client.get("/api/stats/summary?review=text").json()
    assert s["kpi"]["review_events"] == everything - ok  # held for something else: both still held
