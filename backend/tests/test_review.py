"""Review: overrides survive reprocessing, accept is pinned to what was seen, links steer dedup, and
writes need the admin token."""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.config import Settings, get_settings
from govorders.db.base import get_engine, init_db
from govorders.db.models import (
    Announcement,
    AuditLog,
    Company,
    Document,
    FieldOverride,
    OrderEvent,
    OrderItem,
)
from govorders.enrich.fx import FxConverter
from govorders.pipeline.dedup.stage import DedupStage
from govorders.pipeline.resolve.resolver import ResolveStage
from govorders.pipeline.runner import ExtractStage
from govorders.review.overrides import ReviewError, normalize_value
from govorders.review.queue import review_queue, review_stats
from govorders.review.service import ReviewService

T0 = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)


def _letter(path: Path, body: list[str]) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    y = 800
    for ln in ["ALPHA INFRA LIMITED", "Date: 01.12.2026", "To, BSE Limited / National Stock Exchange of India Limited",
               "Sub: Intimation of receipt of order under Regulation 30 of SEBI (LODR) Regulations, 2015",
               "Dear Sir/Madam,", *body, "This is for your information and records.", "For Alpha Infra Limited",
               "Company Secretary"]:
        c.drawString(60, y, ln)
        y -= 18
    c.save()


def _build(root: Path) -> str:
    root.mkdir(parents=True, exist_ok=True)
    _letter(root / "a.pdf", ["We are pleased to inform you that the Company has received a Letter of Acceptance",
                             "from Northern Railway for supply and installation of signalling equipment",
                             "worth Rs. 45.60 Crore. The order is to be executed within 18 months."])
    _letter(root / "b.pdf", ["We are pleased to inform you that the Company has received a work order",
                             "from Central Railway for track maintenance works",
                             "worth Rs. 12.30 Crore. The order is to be executed within 12 months."])
    url = f"sqlite:///{root / 'review.db'}"
    eng = get_engine(url)
    init_db(eng)
    with Session(eng) as s:
        co = Company(name="Alpha Infra Ltd", mcap_cr=5000.0, bse_scrip=500001, nse_symbol="ALPHA")
        s.add(co)
        s.flush()
        docs = {}
        for name in ("a.pdf", "b.pdf"):
            p = root / name
            d = Document(sha256=hashlib.sha256(p.read_bytes()).hexdigest(), ext="pdf", size=p.stat().st_size, path=name)
            s.add(d)
            s.flush()
            docs[name] = d

        def ann(exchange: str, exch_id: str, doc: str | None, minutes: int, **kw) -> None:
            s.add(Announcement(
                exchange=exchange, source="bse_api" if exchange == "BSE" else "nse_rss", exch_id=exch_id,
                company_id=co.id, company_name=co.name, subject=kw.pop("subject", "Award of Order / Receipt of Order"),
                headline=kw.pop("headline", "Alpha Infra Ltd has informed about receipt of order"), tier="order",
                disseminated_at=T0 + timedelta(minutes=minutes), ist_date=date(2026, 12, 1),
                document_id=docs[doc].id if doc else None,
                attachment_url=f"https://example.invalid/{exch_id}.pdf", **kw))

        ann("BSE", "B1", "a.pdf", 0)
        ann("NSE", "N1", "a.pdf", 7)  # the same letter on NSE
        ann("BSE", "B2", "b.pdf", 30)  # another order
        s.commit()
        fx = FxConverter(s, offline=True)
        ExtractStage(s, root, fx=fx, ocr=False).run()
        # a filing the classifier could not decide, with no order item
        s.add(Announcement(exchange="BSE", source="bse_api", exch_id="B3", company_id=co.id, company_name=co.name,
                           subject="General Updates", headline="Update", tier="hint", status="processed",
                           decision="review", decision_kind="none", disseminated_at=T0 + timedelta(minutes=60),
                           ist_date=date(2026, 12, 1), document_id=docs["b.pdf"].id))
        s.commit()
        ResolveStage(s).run()
        DedupStage(s).run()
    return url


@pytest.fixture()
def db(tmp_path):
    url = _build(tmp_path / "corpus")
    eng = get_engine(url)
    settings = Settings(corpus_dir=tmp_path / "corpus", var_dir=tmp_path, db_url=url, admin_token="secret",
                        enable_ocr=False)
    with Session(eng) as s:
        yield s, settings


def _event_of(s: Session, exch_id: str) -> OrderEvent:
    return s.scalar(select(OrderEvent).join(OrderItem, OrderItem.event_id == OrderEvent.id)
                    .join(Announcement, Announcement.id == OrderItem.announcement_id)
                    .where(Announcement.exch_id == exch_id))


def _reprocess(s: Session, settings: Settings) -> None:
    ExtractStage(s, settings.corpus_dir, fx=FxConverter(s, offline=True), ocr=False).run(reprocess=True)
    ResolveStage(s).run()
    DedupStage(s).run()


def test_the_pipeline_holds_an_e2_order_for_review(db):
    s, _ = db
    ev = _event_of(s, "B1")
    assert ev is not None and ev.n_members == 2 and ev.on_bse and ev.on_nse
    assert ev.needs_review and "value:level_E2" in ev.review_reasons and "awarder:level_E2" in ev.review_reasons
    q = review_queue(s, kind="orders")
    assert {x["key"] for x in q["items"]} >= {ev.key}
    fams = {r["family"] for x in q["items"] for r in x["reasons"]}
    assert "value:level_E2" in fams
    st = review_stats(s)
    assert st["orders"] == 2 and st["filings"] == 1


def test_accept_publishes_and_survives_reprocessing(db):
    s, settings = db
    ev = _event_of(s, "B1")
    out = ReviewService(s, actor="asha", settings=settings).accept(ev.key, note="checked against the letter")
    ev = _event_of(s, "B1")
    assert out["key"] == ev.key and ev.needs_review is False and ev.review_reasons in (None, [])
    assert ev.value_inr_sort == 456_000_000 and ev.awarder_name == "Northern Railway"
    assert ev.ownership == "GOVERNMENT"  # resolved from the registry as before
    assert s.scalar(select(AuditLog).where(AuditLog.actor == "asha")) is not None
    _reprocess(s, settings)
    assert _event_of(s, "B1").needs_review is False  # the same extraction: still accepted


def test_an_accepted_item_that_changes_goes_back_to_review(db):
    s, settings = db
    ev = _event_of(s, "B1")
    ReviewService(s, actor="asha", settings=settings).accept(ev.key)
    for ov in s.scalars(select(FieldOverride).where(FieldOverride.field == "accept")):
        ov.value = {**ov.value, "fingerprint": {**ov.value["fingerprint"], "value": ["exact", "INR", "1", None]}}
    s.commit()
    _reprocess(s, settings)
    ev = _event_of(s, "B1")
    assert ev.needs_review and "review:changed_since_accept" in ev.review_reasons


def test_fix_value_and_awarder_then_undo(db):
    s, settings = db
    svc = ReviewService(s, actor="asha", settings=settings)
    ev = _event_of(s, "B1")
    svc.fix(ev.key, value={"basis": "exact", "currency": "INR", "amount": "46.5", "unit": "crore"},
            awarder={"name": "Northern Railway"}, accept=True,
            note="annexure says 46.50")
    ev = _event_of(s, "B1")
    assert ev.value_inr_sort == 465_000_000 and ev.value_level == 4 and ev.value_source == "review"
    assert ev.needs_review is False
    item = s.scalar(select(OrderItem).join(Announcement).where(Announcement.exch_id == "B1"))
    assert item.evidence["_extracted"]["value"]["amount"] == "456000000.00"
    assert set(item.evidence["_review"]["groups"]) >= {"value", "awarder", "accept"}
    # survives a full reprocess
    _reprocess(s, settings)
    assert _event_of(s, "B1").value_inr_sort == 465_000_000
    # undo the value fix: the extracted value returns, and the stale accept sends it back to review
    ov = s.scalar(select(FieldOverride).join(Announcement, Announcement.id == FieldOverride.announcement_id)
                  .where(Announcement.exch_id == "B1", FieldOverride.field == "value"))
    svc.undo_override(ov.id)
    ev = _event_of(s, "B1")
    assert ev.value_inr_sort == 456_000_000 and ev.needs_review


def test_awarder_class_for_an_unknown_body(db):
    s, settings = db
    ev = _event_of(s, "B2")
    ReviewService(s, actor="asha", settings=settings).fix(
        ev.key, awarder={"name": "Zeta Port Trust Authority", "class": {"domicile": "DOMESTIC", "ownership": "GOVERNMENT",
                                                                       "subclass": "statutory_body"}})
    ev = _event_of(s, "B2")
    assert (ev.awarder_name, ev.ownership, ev.subclass, ev.class_source) == (
        "Zeta Port Trust Authority", "GOVERNMENT", "statutory_body", "review")
    assert ev.needs_review and all(not r.startswith("awarder:") for r in ev.review_reasons)  # value still E2


def test_not_an_order_removes_the_event_for_good(db):
    s, settings = db
    ev = _event_of(s, "B2")
    ReviewService(s, actor="asha", settings=settings).exclude(ev.key, reason="not_order")
    assert _event_of(s, "B2") is None
    _reprocess(s, settings)
    assert _event_of(s, "B2") is None
    a = s.scalar(select(Announcement).where(Announcement.exch_id == "B2"))
    assert a.decision == "not_order" and a.decision_kind == "review"


def test_a_filing_the_pipeline_missed_becomes_an_order(db):
    s, settings = db
    a = s.scalar(select(Announcement).where(Announcement.exch_id == "B3"))
    out = ReviewService(s, actor="asha", settings=settings).decide_filing(
        a.id, "order", value={"basis": "exact", "amount": "7.25", "unit": "crore"},
        awarder={"name": "Northern Railway"}, stage={"stage": "WORK_ORDER"})
    ev = s.scalar(select(OrderEvent).where(OrderEvent.key == out["key"]))
    assert ev.value_inr_sort == 72_500_000 and ev.awarder_name == "Northern Railway" and ev.ownership == "GOVERNMENT"
    assert ev.stage == "WORK_ORDER" and ev.counts_as_inflow and not ev.needs_review
    assert review_stats(s)["filings"] == 0


def test_links_merge_and_split_events(db):
    s, settings = db
    svc = ReviewService(s, actor="asha", settings=settings)
    k1, k2 = _event_of(s, "B1").key, _event_of(s, "B2").key
    out = svc.link(k1, k2, same=True)
    assert _event_of(s, "B1").id == _event_of(s, "B2").id
    assert _event_of(s, "B2").dedup_rule == "reviewer_must" and out["key"]
    _reprocess(s, settings)
    assert _event_of(s, "B1").id == _event_of(s, "B2").id  # the link outlives the item rows
    lid = svc.decisions_for(_event_of(s, "B1").key)["links"][0]["id"]
    svc.undo_link(lid)
    assert _event_of(s, "B1").id != _event_of(s, "B2").id


def test_value_validation():
    assert normalize_value({"basis": "range", "currency": "usd", "amount": 10, "amount_high": "12.5",
                            "unit": "million"}) == {"basis": "range", "currency": "USD", "amount": "10000000",
                                                    "amount_high": "12500000", "gst": None}
    for bad in ({"basis": "exact", "amount": "-1"}, {"basis": "range", "amount": "5"}, {"basis": "exact"},
                {"basis": "exact", "amount": "5", "amount_high": "6"}, {"basis": "guess", "amount": "5"},
                {"basis": "exact", "amount": "5", "currency": "RUPEES"}):
        with pytest.raises(ReviewError):
            normalize_value(bad)


def test_api_needs_the_admin_token(db, monkeypatch):
    s, settings = db
    from govorders.api.app import create_app

    monkeypatch.setenv("GOVORDERS_DB_URL", settings.db_url)
    monkeypatch.setenv("GOVORDERS_CORPUS_DIR", str(settings.corpus_dir))
    monkeypatch.setenv("GOVORDERS_ENABLE_OCR", "false")
    monkeypatch.delenv("GOVORDERS_ADMIN_TOKEN", raising=False)
    get_settings.cache_clear()
    try:
        c = TestClient(create_app(settings.db_url))
        key = _event_of(s, "B1").key
        assert c.get("/api/review/status").json() == {"enabled": False, "authorized": False}
        assert c.post(f"/api/review/orders/{key}/accept").status_code == 403  # read-only server
        monkeypatch.setenv("GOVORDERS_ADMIN_TOKEN", "secret")
        get_settings.cache_clear()
        assert c.post(f"/api/review/orders/{key}/accept", headers={"Authorization": "Bearer nope"}).status_code == 401
        h = {"Authorization": "Bearer secret", "X-Reviewer": "asha"}
        assert c.get("/api/review/status", headers=h).json() == {"enabled": True, "authorized": True}
        r = c.post(f"/api/review/orders/{key}/fix", headers=h, json={"value": {"basis": "exact", "amount": "x"}})
        assert r.status_code == 422 and "not a number" in r.json()["detail"]
        r = c.post(f"/api/review/orders/{key}/accept", headers=h, json={"note": "ok"})
        assert r.status_code == 200 and r.json()["needs_review"] is False
        q = c.get("/api/review/queue", params={"kind": "orders"}).json()
        assert key not in {x["key"] for x in q["items"]}
        audit = c.get("/api/review/audit").json()
        assert audit["total"] >= 2 and audit["items"][0]["actor"] == "asha"
        found = c.get("/api/review/awarders", params={"q": "Northern Rail"}).json()["items"]
        assert found and found[0]["ownership"] == "GOVERNMENT"
        dec = c.get(f"/api/review/orders/{key}/decisions").json()
        assert {o["group"] for o in dec["overrides"]} == {"accept"}
        assert all("_n_items" not in o["value"] for o in dec["overrides"])
    finally:
        get_settings.cache_clear()
