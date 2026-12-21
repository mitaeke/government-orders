"""FastAPI app: order events with filters, one event's evidence, and summary statistics.

    uvicorn govorders.api.app:app            (or: govorders serve)

Every list and chart endpoint takes the same filter parameters (see :func:`filters_dep`).
"""

from __future__ import annotations

import base64
import csv
import io
import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from govorders.api.filters import (
    CRORE,
    SECTIONS,
    SIZE_BANDS,
    OrderFilters,
    events_query,
    fresh_window,
    history_info,
)
from govorders.config import get_settings
from govorders.db.base import init_db, session_factory
from govorders.db.models import (
    Announcement,
    EventRedirect,
    IngestState,
    OrderEvent,
    OrderEventMember,
    OrderItem,
)
from govorders.enrich.tags import default_tagger
from govorders.pipeline.dedup.listings import row_is_xbrl

SECTION_LABELS = {
    "government": "Government (incl. govt-linked ≥ threshold)",
    "private": "Other private (domestic)",
    "international": "International (government + private)",
    "mixed": "Mixed / unclassified",
}
POINT_BASES = ("exact", "approx", "computed")
BANDED_BASES = ("band", "range", "over", "upto")


def _split(s: str | None) -> list[str]:
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def filters_dep(
    section: str | None = Query(None, description="government | private | international | mixed"),
    branch: str | None = Query(None, pattern="^(government|company)$",
                               description="government (government buyers and government schemes) | company"),
    subclass: str | None = Query(None, description="comma-separated subclasses"),
    ownership: str | None = Query(None),
    date_from: date | None = None,
    date_to: date | None = None,
    fy: str | None = Query(None, description='financial year, e.g. "FY27"'),
    value_min_cr: float | None = Query(None, ge=0),
    value_max_cr: float | None = Query(None, ge=0),
    bands: str | None = Query(None, description="size-band ids: " + ",".join(b[0] for b in SIZE_BANDS)),
    band_mode: str = Query("overlap", pattern="^(overlap|midpoint)$"),
    include_undisclosed: bool = True,
    stages: str | None = None,
    inflow_only: bool = False,
    exchange: str | None = Query(None, pattern="^(bse|nse|both|bse_only|nse_only)$"),
    company_id: int | None = None,
    awarder_id: int | None = None,
    state: str | None = None,
    country: str | None = None,
    sector: str | None = Query(None, description='comma-separated sector keys ("none" = unclassified)'),
    scheme: str | None = Query(None, description="comma-separated scheme keys"),
    materiality_min: float | None = Query(None, ge=0, description="order value, % of market cap (min)"),
    materiality_max: float | None = Query(None, ge=0, description="order value, % of market cap (max)"),
    q: str | None = Query(None, max_length=100),
    threshold: float | None = Query(None, ge=0, le=100, description="govt-linked threshold, % (default 24)"),
    include_fi: bool = Query(False, description="count LIC / bank / insurer portfolio stakes as government"),
    end_client: bool = Query(False, description="count orders for a government end client as government"),
    review: str = Query("accepted", pattern="^(accepted|text|review|all)$",
                        description="accepted | text (accepted, and orders read from prose) | review | all"),
    include_related: bool = False,
) -> OrderFilters:
    if section is not None and section not in SECTIONS:
        raise HTTPException(422, f"section must be one of {SECTIONS}")
    return OrderFilters(
        section=section, branch=branch, subclass=_split(subclass), ownership=_split(ownership), date_from=date_from,
        date_to=date_to, fy=fy, value_min_cr=value_min_cr, value_max_cr=value_max_cr, bands=_split(bands),
        band_mode=band_mode, include_undisclosed=include_undisclosed, stages=_split(stages),
        inflow_only=inflow_only, exchange=exchange, company_id=company_id, awarder_id=awarder_id, state=state,
        country=country, sectors=_split(sector), schemes=_split(scheme), materiality_min=materiality_min,
        materiality_max=materiality_max, q=q,
        threshold=threshold if threshold is not None else get_settings().govt_threshold_pct,
        include_fi=include_fi, end_client=end_client, review=review, include_related=include_related)


# ---------------------------------------------------------------------------------------------
# serialisation
# ---------------------------------------------------------------------------------------------
def _cr(v: int | None) -> float | None:
    return None if v is None else round(v / CRORE, 4)


def badges(ev: OrderEvent, section: str, threshold: float, include_fi: bool) -> list[str]:
    out = []
    if ev.value_basis == "approx":
        out.append("approx")
    if ev.value_basis in BANDED_BASES:
        out.append(ev.value_basis)
    if ev.value_basis in (None, "undisclosed") or ev.value_inr_min is None:
        out.append("undisclosed")
    if ev.gst == "incl":
        out.append("incl_gst")
    if ev.currency and ev.currency != "INR":
        out.append(f"fx:{ev.currency}")
    pct = ev.govt_pct_fi if include_fi else ev.govt_pct
    if section == "government" and ev.ownership == "GOVT_LINKED" and pct is not None:
        out.append(f"govt_linked:{pct:g}")
    if ev.class_confidence == "low" or (ev.class_source or "").startswith(("rule:company_suffix", "descriptor")):
        out.append("class_inferred")
    if ev.awarder_undisclosed:
        out.append("awarder_undisclosed")
    if not ev.counts_as_inflow:
        out.append("not_inflow")
    if ev.thread_role in ("follow_up", "cancelled"):
        out.append(ev.thread_role)  # a later filing of an order counted on another one; an order cancelled since
    return out


def order_out(ev: OrderEvent, section: str, f: OrderFilters) -> dict[str, Any]:
    return {
        "key": ev.key, "company_id": ev.company_id, "company_name": ev.company_name, "ist_date": ev.ist_date,
        "first_disseminated_at": ev.first_disseminated_at, "fy": ev.fy, "fy_q": ev.fy_q, "headline": ev.headline,
        "section": section, "domicile": ev.domicile, "ownership": ev.ownership, "subclass": ev.subclass,
        "govt_pct": ev.govt_pct, "govt_pct_fi": ev.govt_pct_fi, "class_source": ev.class_source,
        "class_confidence": ev.class_confidence, "state": ev.state, "country": ev.country,
        "awarder_id": ev.awarder_id, "awarder_name": ev.awarder_name, "awarder_unit": ev.awarder_unit,
        "awarder_undisclosed": ev.awarder_undisclosed, "awarder_descriptor": ev.awarder_descriptor,
        "end_client": ev.end_client, "end_client_ownership": ev.end_client_ownership,
        "value": {
            "basis": ev.value_basis, "currency": ev.currency, "amount": ev.amount, "amount_high": ev.amount_high,
            "amount_inr_stated": ev.amount_inr_stated, "gst": ev.gst, "band": ev.band,
            "undisclosed_reason": ev.undisclosed_reason, "inr_min": ev.value_inr_min, "inr_max": ev.value_inr_max,
            "inr_sort": ev.value_inr_sort, "cr_min": _cr(ev.value_inr_min), "cr_max": _cr(ev.value_inr_max),
            "cr": _cr(ev.value_inr_sort), "fx_rate": ev.fx_rate, "level": ev.value_level,
        },
        "stage": ev.stage, "counts_as_inflow": ev.counts_as_inflow, "nature": ev.nature,
        "period_months": ev.period_months, "on_bse": ev.on_bse, "on_nse": ev.on_nse, "has_xbrl": ev.has_xbrl,
        "first_exchange": ev.first_exchange, "exchange_lag_s": ev.exchange_lag_s, "n_members": ev.n_members,
        "dedup_rule": ev.dedup_rule, "materiality_pct": ev.materiality_pct, "sector": ev.sector,
        "revenue_pct": ev.revenue_pct,
        "record": {"x_median": ev.x_median, "prior_orders": ev.prior_orders, "prior_bigger": ev.prior_bigger,
                   "nth_from_buyer": ev.nth_from_buyer},
        "caution": ev.caution or [],
        "revenue": ({"cr": _cr(ev.revenue_inr), "fy_end": ev.revenue_fy_end, "basis": ev.revenue_basis}
                    if ev.revenue_inr else None),
        "book": ({"branch": ev.ob_branch, "remaining_pct": ev.ob_remaining_pct, "period_basis": ev.ob_period_basis}
                 if ev.ob_branch else None),
        "ttm_revenue_pct": ev.ttm_revenue_pct,
        "ttm_revenue": ({"cr": _cr(ev.ttm_revenue_inr), "end": ev.ttm_end, "basis": ev.ttm_basis}
                        if ev.ttm_revenue_inr else None),
        "needs_review": ev.needs_review,
        "review_reasons": ev.review_reasons or [],
        "text_only": bool(ev.text_only),
        "thread": ({"key": ev.thread_key, "role": ev.thread_role, "first_disclosure": ev.first_disclosure}
                   if ev.thread_key else None),
        "badges": badges(ev, section, f.threshold, f.include_fi),
    }


def _encode_cursor(obj: list) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj, default=str).encode()).decode()


def _decode_cursor(s: str) -> list:
    try:
        return json.loads(base64.urlsafe_b64decode(s.encode()))
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(422, "bad cursor") from e


def ann_url(a: Announcement) -> str | None:
    if a.attachment_url:
        return a.attachment_url
    if a.exchange == "NSE" and a.scrip:
        return f"https://www.nseindia.com/get-quotes/equity?symbol={a.scrip}"
    if a.exchange == "BSE" and a.scrip:
        return f"https://www.bseindia.com/stock-share-price/x/y/{a.scrip}/corp-announcements/"
    return None


# ---------------------------------------------------------------------------------------------
# app
# ---------------------------------------------------------------------------------------------
def create_app(db_url: str | None = None, *, static_dir: str | Path | None = None) -> FastAPI:
    app = FastAPI(title="OrderWatch India", version="0.1",
                  description="Orders disclosed by Indian listed companies on BSE and NSE, deduplicated.")
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"], allow_headers=["*"])
    factory = session_factory(db_url)
    from govorders.db.base import get_engine

    init_db(get_engine(db_url))

    def db() -> Iterator[Session]:
        s = factory()
        try:
            yield s
        finally:
            s.close()

    @app.get("/api/health")
    def health(s: Session = Depends(db)) -> dict:
        n_events = s.scalar(select(func.count()).select_from(OrderEvent)) or 0
        n_items = s.scalar(select(func.count()).select_from(OrderItem)) or 0
        last = s.scalar(select(func.max(Announcement.disseminated_at)))
        return {"status": "ok", "events": n_events, "items": n_items, "latest_filing": last}

    @app.get("/api/meta")
    def meta(s: Session = Depends(db)) -> dict:
        from govorders.pipeline.dedup.stage import DEDUP_VERSION
        from govorders.pipeline.runner import PIPELINE_VERSION

        E = OrderEvent
        lo, hi = s.execute(select(func.min(E.ist_date), func.max(E.ist_date))).one()
        reg = s.get(IngestState, "registry_version")
        return {
            "sections": [{"id": k, "label": v} for k, v in SECTION_LABELS.items()],
            "subclasses": [r for (r,) in s.execute(select(E.subclass).distinct().order_by(E.subclass)) if r],
            "stages": [r for (r,) in s.execute(select(E.stage).distinct().order_by(E.stage)) if r],
            "states": [r for (r,) in s.execute(select(E.state).distinct().order_by(E.state)) if r],
            "countries": [r for (r,) in s.execute(select(E.country).distinct().order_by(E.country)) if r],
            "fys": [r for (r,) in s.execute(select(E.fy).distinct().order_by(E.fy)) if r],
            "size_bands": [{"id": b[0], "label": b[1], "min_cr": b[2], "max_cr": b[3]} for b in SIZE_BANDS],
            "sectors": [{"id": k, "label": v} for k, v in default_tagger().sector_labels.items()],
            "schemes": [{"id": k, "label": v, "launched": default_tagger().scheme_launched.get(k)}
                        for k, v in default_tagger().scheme_labels.items()],
            "date_range": {"min": lo, "max": hi},
            "fresh": fresh_window(hi, get_settings().fresh_days),
            "history": history_info(s),
            "defaults": {"threshold": get_settings().govt_threshold_pct, "include_fi": False,
                         "review": "accepted"},
            "versions": {"pipeline": PIPELINE_VERSION, "dedup": DEDUP_VERSION,
                         "registry": (reg.value or {}).get("version") if reg else None},
            "notes": ["Disclosed orders only: listed companies must disclose material orders; many disclose "
                      "others voluntarily. Values are as filed; banded and undisclosed values are never summed "
                      "into the disclosed total."],
        }

    def _page(s: Session, f: OrderFilters, sort: str, limit: int, cursor: str | None):
        E = OrderEvent
        stmt = events_query(f)
        if sort == "value":
            sv = func.coalesce(E.value_inr_sort, -1)
            stmt = stmt.order_by(sv.desc(), E.id.desc())
            if cursor:
                v, i = _decode_cursor(cursor)
                stmt = stmt.where(or_(sv < v, and_(sv == v, E.id < i)))
        else:  # newest first; events always carry the time of their first filing
            stmt = stmt.order_by(E.first_disseminated_at.desc(), E.id.desc())
            if cursor:
                t, i = _decode_cursor(cursor)
                t = datetime.fromisoformat(t)
                stmt = stmt.where(or_(E.first_disseminated_at < t, and_(E.first_disseminated_at == t, E.id < i)))
        rows = s.execute(stmt.limit(limit + 1)).all()
        more = len(rows) > limit
        rows = rows[:limit]
        nxt = None
        if more and rows:
            ev = rows[-1][0]
            if sort == "value":
                nxt = _encode_cursor([ev.value_inr_sort if ev.value_inr_sort is not None else -1, ev.id])
            else:
                t = ev.first_disseminated_at or datetime.combine(ev.ist_date, datetime.min.time(), tzinfo=UTC)
                nxt = _encode_cursor([t.isoformat(), ev.id])
        return rows, nxt

    @app.get("/api/orders")
    def orders(f: OrderFilters = Depends(filters_dep), sort: str = Query("date", pattern="^(date|value)$"),
               limit: int = Query(50, ge=1, le=500), cursor: str | None = None, s: Session = Depends(db)) -> dict:
        rows, nxt = _page(s, f, sort, limit, cursor)
        total = s.scalar(f.apply(select(func.count()).select_from(OrderEvent)))
        return {"total": total, "next_cursor": nxt, "items": [order_out(ev, sec, f) for ev, sec in rows]}

    @app.get("/api/orders.csv")
    def orders_csv(f: OrderFilters = Depends(filters_dep), s: Session = Depends(db)) -> StreamingResponse:
        rows = s.execute(events_query(f).order_by(OrderEvent.ist_date.desc(), OrderEvent.id.desc())).all()
        cols = ["key", "ist_date", "company_name", "section", "awarder_name", "awarder_descriptor", "ownership",
                "subclass", "govt_pct", "stage", "value_basis", "currency", "amount", "value_cr_min", "value_cr_max",
                "gst", "on_bse", "on_nse", "headline"]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        for ev, sec in rows:
            w.writerow([ev.key, ev.ist_date, ev.company_name, sec, ev.awarder_name, ev.awarder_descriptor,
                        ev.ownership, ev.subclass, ev.govt_pct, ev.stage, ev.value_basis, ev.currency, ev.amount,
                        _cr(ev.value_inr_min), _cr(ev.value_inr_max), ev.gst, ev.on_bse, ev.on_nse, ev.headline])
        buf.seek(0)
        return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=orders.csv"})

    @app.get("/api/orders/{key}", response_model=None)
    def order_detail(key: str, threshold: float | None = None, include_fi: bool = False,
                     s: Session = Depends(db)) -> dict | RedirectResponse:
        ev = s.scalar(select(OrderEvent).where(OrderEvent.key == key))
        if ev is None:
            r = s.get(EventRedirect, key)
            if r is not None:
                return RedirectResponse(f"/api/orders/{r.new_key}", status_code=301)
            raise HTTPException(404, "no such order")
        f = OrderFilters(threshold=threshold if threshold is not None else get_settings().govt_threshold_pct,
                         include_fi=include_fi)
        section = s.scalar(select(f.section_col()).where(OrderEvent.id == ev.id))
        out = order_out(ev, section, f)
        out.update(order_detail_extras(s, ev))
        return out

    from govorders.api.insights import insights_router
    from govorders.api.review import review_router

    app.include_router(review_router(db))
    app.include_router(insights_router(db))

    @app.get("/api/stats/summary")
    def summary(f: OrderFilters = Depends(filters_dep), s: Session = Depends(db),
                bucket: str | None = Query(None, pattern="^(day|week|month)$",
                                           description="time-series bucket; default from the date span")) -> dict:
        return stats_summary(s, f, bucket=bucket)

    if static_dir is not None and Path(static_dir).is_dir():
        _serve_spa(app, Path(static_dir))
    return app


def order_detail_extras(s: Session, ev: OrderEvent) -> dict:
    """What one order's page shows beyond its row, whatever the filters: its filings and why they were merged,
    the evidence, the matched awarder with its registry facts, market context and tags.  The API and the
    published app's data export (govorders.export.appdata) both use this."""
    from govorders.api.insights import event_extras

    out: dict[str, Any] = {}
    members = s.execute(
        select(OrderEventMember, OrderItem, Announcement)
        .join(OrderItem, OrderItem.id == OrderEventMember.item_id)
        .join(Announcement, Announcement.id == OrderItem.announcement_id)
        .where(OrderEventMember.event_id == ev.id)
        .order_by(Announcement.disseminated_at)).all()
    out["filings"] = [{
        "role": m.role, "rule": m.rule, "why": m.features, "exchange": a.exchange, "source": a.source,
        "exch_id": a.exch_id, "disseminated_at": a.disseminated_at, "subject": a.subject, "headline": a.headline,
        "url": ann_url(a), "is_xbrl": it.is_xbrl, "item_index": it.item_index, "stage": it.stage,
        "value": {"basis": it.value_basis, "currency": it.currency, "amount": it.amount,
                  "cr": _cr(it.value_inr_sort), "level": it.value_level},
        "awarder": it.awarder_name or it.awarder_descriptor, "needs_review": it.needs_review,
        "review_reasons": it.review_reasons or [], "announcement_id": a.id,
        "reviewed": ((it.evidence or {}).get("_review") or {}).get("groups") or [],
    } for m, it, a in members]
    primary = s.get(OrderItem, ev.primary_item_id) if ev.primary_item_id else None
    out["evidence"] = primary.evidence if primary else None
    out["recipient"] = primary.recipient if primary else None  # the subsidiary, JV or unit named as receiving it
    out["awarder_match"] = primary.awarder_match if primary else None
    prov = ev.provenance or {}
    listing = prov.get("nse_listing")
    if listing:
        anns = s.scalars(select(Announcement).where(Announcement.id.in_(listing.get("announcements", [])))).all()
        out["nse_listing"] = {"match": listing.get("match"), "rows": [
            {"subject": a.subject, "description": a.headline, "ist_date": a.ist_date, "is_xbrl": row_is_xbrl(a),
             "url": ann_url(a)} for a in anns]}
    out["possible_duplicates"] = prov.get("possible_duplicates", [])
    out["awarder"] = _awarder_info(primary.awarder_match if primary else None)
    out.update(event_extras(s, ev.id))
    return out


def _serve_spa(app: FastAPI, static_dir: Path) -> None:
    """The built dashboard: its files as they are, and index.html for any other page path (/review …),
    so that pages can be bookmarked and reloaded."""
    root = static_dir.resolve()
    index = root / "index.html"
    if (root / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(root / "assets")), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "no such endpoint")
        f = (root / path).resolve()
        if path and f.is_file() and root in f.parents:
            return FileResponse(f)
        return FileResponse(index)


def _awarder_info(match: dict | None) -> dict | None:
    """Registry facts for the matched awarder: kind, parents, effective-dated holdings with sources."""
    if not match or not match.get("key"):
        return None
    from govorders.pipeline.resolve.registry import default_registry

    reg = default_registry()
    e = reg.get(match["key"])
    if e is None:
        return None
    return {
        "key": e.key, "name": e.name, "kind": e.kind, "state": e.state, "country": e.country,
        "parents": [reg.entries[k].name for k in reg.ancestors(e.key)[1:]],
        "verified": e.verified, "source": e.source,
        "holdings": [{"holder": h.holder_name or h.holder_key, "kind": h.kind, "pct": h.pct, "start": h.start,
                      "end": h.end, "source": h.source, "verified": h.verified} for h in e.holdings],
        "match": {k: match.get(k) for k in ("method", "alias", "score")},
    }


LOG_HIST_EDGES_CR = [round(10 ** (k / 4), 4) for k in range(-4, 19)]  # 0.1 Cr .. 31,623 Cr, 4 bins a decade


def _log_hist(values_inr: list[int]) -> list[dict]:
    """Counts of disclosed values in log-spaced crore bins (the size slider draws them behind its track)."""
    edges = LOG_HIST_EDGES_CR
    counts = [0] * (len(edges) + 1)
    for v in values_inr:
        cr = v / CRORE
        i = 0
        while i < len(edges) and cr >= edges[i]:
            i += 1
        counts[i] += 1
    out = []
    for i, c in enumerate(counts):
        lo = edges[i - 1] if i > 0 else 0.0
        hi = edges[i] if i < len(edges) else None
        out.append({"min_cr": lo, "max_cr": hi, "events": c})
    return out


def _with_sections(s: Session, f: OrderFilters, rows: list[dict], key: str, col=None) -> list[dict]:
    """Attach each top row's disclosed value and count per dashboard section (``col`` is the
    grouping expression whose values sit in ``row[key]``; by default the column named ``key``)."""
    ids = [r[key] for r in rows if r.get(key) is not None]
    if not ids:
        return rows
    E = OrderEvent
    col = getattr(E, key) if col is None else col
    sec = f.section_col()
    point = and_(E.value_basis.in_(POINT_BASES), E.value_inr_sort.is_not(None))
    value = func.coalesce(func.sum(case((point, E.value_inr_sort), else_=0)), 0)
    split: dict = {}
    for k, section, n, v in s.execute(
            f.apply(select(col, sec, func.count(), value)).where(col.in_(ids)).group_by(col, sec)):
        split.setdefault(k, {})[section] = {"events": n, "disclosed_cr": _cr(int(v or 0))}
    for r in rows:
        r["by_section"] = split.get(r.get(key), {})
    return rows


def _by_scheme(s: Session, f: OrderFilters) -> list[dict]:
    """Orders per scheme tag (an order can sit under more than one scheme)."""
    from govorders.db.models import EventTag

    E = OrderEvent
    point = and_(E.value_basis.in_(POINT_BASES), E.value_inr_sort.is_not(None))
    stmt = f.apply(select(EventTag.value, func.count(), func.coalesce(func.sum(case((point, E.value_inr_sort),
                                                                                    else_=0)), 0))
                   .select_from(E).join(EventTag, and_(EventTag.event_id == E.id, EventTag.kind == "scheme")))
    rows = s.execute(stmt.group_by(EventTag.value).order_by(func.count().desc(), EventTag.value)).all()
    return [{"scheme": k, "events": n, "disclosed_cr": _cr(int(v or 0))} for k, n, v in rows]


def _period_expr(bucket: str, dialect: str):
    """The first day of the bucket holding each event's IST date (weeks start on Monday)."""
    E = OrderEvent
    if dialect == "postgresql":
        return E.ist_date if bucket == "day" else func.date(func.date_trunc(bucket, E.ist_date))
    if bucket == "day":
        return func.date(E.ist_date)
    if bucket == "month":
        return func.date(E.ist_date, "start of month")
    return func.date(E.ist_date, "weekday 0", "-6 days")


def _auto_bucket(s: Session, f: OrderFilters) -> str:
    E = OrderEvent
    lo, hi = s.execute(f.apply(select(func.min(E.ist_date), func.max(E.ist_date)))).one()
    lo = f.date_from or lo
    hi = f.date_to or hi
    if lo is None or hi is None:
        return "day"
    span = (date.fromisoformat(str(hi)) - date.fromisoformat(str(lo))).days
    return "day" if span <= 62 else "week" if span <= 400 else "month"


def stats_summary(s: Session, f: OrderFilters, *, bucket: str | None = None) -> dict:
    E = OrderEvent
    sec = f.section_col()
    point = and_(E.value_basis.in_(POINT_BASES), E.value_inr_sort.is_not(None))
    banded = and_(E.value_basis.in_(BANDED_BASES), E.value_inr_min.is_not(None))
    undisclosed = E.value_inr_min.is_(None)

    def agg(*extra):
        return [
            func.count().label("events"),
            func.sum(case((E.counts_as_inflow.is_(True), 1), else_=0)).label("inflow_events"),
            func.coalesce(func.sum(case((point, E.value_inr_sort), else_=0)), 0).label("disclosed_inr"),
            func.coalesce(func.sum(case((and_(point, E.counts_as_inflow.is_(True)), E.value_inr_sort), else_=0)),
                          0).label("inflow_disclosed_inr"),
            func.sum(case((point, 1), else_=0)).label("disclosed_count"),
            func.coalesce(func.sum(case((banded, E.value_inr_min), else_=0)), 0).label("banded_min_inr"),
            func.sum(case((banded, E.value_inr_max), else_=0)).label("banded_max_inr"),
            func.sum(case((and_(banded, E.value_inr_max.is_(None)), 1), else_=0)).label("banded_open"),
            func.sum(case((banded, 1), else_=0)).label("banded_count"),
            func.sum(case((undisclosed, 1), else_=0)).label("undisclosed_count"),
            *extra,
        ]

    def rowdict(r) -> dict:
        d = dict(r._mapping)
        for k in ("disclosed_inr", "inflow_disclosed_inr", "banded_min_inr", "banded_max_inr"):
            if k in d:
                d[k] = int(d[k] or 0)
                d[k.replace("_inr", "_cr")] = _cr(d[k])
        return d

    kpi = rowdict(s.execute(f.apply(select(*agg()))).one())
    # section tabs: counts under every other filter
    sections = {r.section: rowdict(r) for r in s.execute(
        f.apply(select(*agg(sec.label("section"))), with_section=False).group_by(sec))}
    # time series per section; the bucket follows the date span unless asked for
    bucket = bucket or _auto_bucket(s, f)
    period = _period_expr(bucket, s.get_bind().dialect.name)
    series = [rowdict(r) for r in s.execute(
        f.apply(select(period.label("period"), sec.label("section"), *agg())).group_by(period, sec)
        .order_by(period, sec))]
    # events awaiting review under the same filters (the dashboard says how many are held back)
    review_events = None
    if f.review == "accepted":
        review_events = s.scalar(replace(f, review="review").apply(select(func.count()).select_from(E))) or 0
    elif f.review == "text":  # held for a reason other than prose-only evidence
        review_events = s.scalar(replace(f, review="review").apply(select(func.count()).select_from(E)).where(
            or_(E.text_only.is_(None), E.text_only.is_(False)))) or 0

    def top(col, label, n=10, *, where=None, key=None):
        cols = [col.label(label)] + ([key] if key is not None else [])
        stmt = f.apply(select(*cols, *agg()))
        if where is not None:
            stmt = stmt.where(where)
        group = [col] + ([key] if key is not None else [])
        stmt = stmt.group_by(*group).order_by(
            func.coalesce(func.sum(case((point, E.value_inr_sort), else_=0)), 0).desc(), func.count().desc(),
            *group).limit(n)
        return [rowdict(r) for r in s.execute(stmt)]

    # size facets: counted under every filter except the size filter itself, so the chips and the
    # slider histogram show what choosing them would give
    nosize = replace(f, bands=[], value_min_cr=None, value_max_cr=None, include_undisclosed=True)
    hist = []
    for bid, label, lo, hi in SIZE_BANDS:
        c = E.value_inr_sort >= int(lo * CRORE)
        if hi is not None:
            c = and_(c, E.value_inr_sort < int(hi * CRORE))
        hist.append({"band": bid, "label": label, "min_cr": lo, "max_cr": hi,
                     "events": s.scalar(nosize.apply(select(func.count()).select_from(E)).where(c)) or 0})
    hist.append({"band": "undisclosed", "label": "Undisclosed", "min_cr": None, "max_cr": None,
                 "events": s.scalar(nosize.apply(select(func.count()).select_from(E)).where(undisclosed)) or 0})
    value_hist = _log_hist([v for (v,) in s.execute(
        nosize.apply(select(E.value_inr_sort)).where(E.value_inr_sort.is_not(None)))])
    def count(*where) -> int:
        return s.scalar(f.apply(select(func.count()).select_from(E)).where(*where)) or 0

    both = count(E.on_bse.is_(True), E.on_nse.is_(True))
    bse_only = count(E.on_bse.is_(True), E.on_nse.is_not(True))
    nse_only = count(E.on_nse.is_(True), E.on_bse.is_not(True))
    with_xbrl = count(E.has_xbrl.is_(True))
    lags = sorted(x for (x,) in s.execute(f.apply(select(E.exchange_lag_s)).where(E.exchange_lag_s.is_not(None))))
    kpi["review_events"] = review_events
    awarder = func.coalesce(E.awarder_name, E.awarder_descriptor)
    kpi["non_inflow_events"] = None
    if f.inflow_only:
        kpi["non_inflow_events"] = s.scalar(
            replace(f, inflow_only=False).apply(select(func.count()).select_from(E))
            .where(E.counts_as_inflow.is_not(True))) or 0
    return {
        "kpi": kpi,
        "sections": [{"section": k, **sections.get(k, {"events": 0})} for k in SECTIONS],
        "bucket": bucket,
        "series": series,
        "top_companies": _with_sections(s, f, top(E.company_name, "company_name", key=E.company_id), "company_id"),
        # named awarders only: an item with neither a name nor a descriptor is not an awarder to rank
        "top_awarders": _with_sections(s, f, top(awarder, "awarder",
                                                 where=and_(E.awarder_undisclosed.is_(False), awarder.is_not(None)),
                                                 key=E.awarder_id), "awarder", awarder),
        "by_subclass": _with_sections(s, f, top(E.subclass, "subclass", 30), "subclass"),
        "by_ownership": _with_sections(s, f, top(E.ownership, "ownership", 10), "ownership"),
        "by_state": _with_sections(s, f, top(E.state, "state", 40, where=E.state.is_not(None)), "state"),
        "by_country": _with_sections(s, f, top(E.country, "country", 40, where=E.country.is_not(None)), "country"),
        "by_sector": _with_sections(s, f, top(func.coalesce(E.sector, "none"), "sector", 40), "sector",
                                    func.coalesce(E.sector, "none")),
        "by_scheme": _by_scheme(s, f),
        "size_hist": hist,
        "value_hist": value_hist,
        "exchange": {"both": both, "bse_only": bse_only, "nse_only": nse_only, "with_xbrl": with_xbrl,
                     "median_lag_s": lags[len(lags) // 2] if lags else None, "lag_n": len(lags)},
        "as_of": datetime.now().astimezone().isoformat(timespec="seconds"),
    }

