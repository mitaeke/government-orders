"""Endpoints behind the Companies, Awarders, Materiality & Reaction and Data Health pages, and
the XLSX export.  Lists take the same filters as ``/api/orders`` (one filter builder)."""

from __future__ import annotations

import io
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean, median
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, case, distinct, func, select
from sqlalchemy.orm import Session

from govorders.api.app import POINT_BASES, _cr, _with_sections, filters_dep, order_out
from govorders.api.filters import OrderFilters, events_query, fresh_window
from govorders.config import get_settings
from govorders.db.models import (
    Announcement,
    Awarder,
    Company,
    Document,
    EventMarket,
    EventTag,
    IndexDaily,
    IngestState,
    MarketCap,
    OrderEvent,
    OrderItem,
    PriceDaily,
)
from govorders.enrich.market import MATERIALITY_BUCKETS, materiality_bucket
from govorders.enrich.tags import default_tagger


def _point_sum():
    E = OrderEvent
    point = and_(E.value_basis.in_(POINT_BASES), E.value_inr_sort.is_not(None))
    return func.coalesce(func.sum(case((point, E.value_inr_sort), else_=0)), 0)


def _bucket(pct: float | None) -> str:
    return materiality_bucket(pct)


def _market_out(m: EventMarket | None) -> dict | None:
    if m is None:
        return None
    return {"exchange": m.exchange, "ref_day": m.ref_day, "mcap_cr": _cr(m.mcap_inr), "mcap_source": m.mcap_source,
            "mcap_as_of": m.mcap_day, "t0": m.t0, "ret_t0": m.ret_t0, "ar_t0": m.ar_t0, "ar_t1": m.ar_t1,
            "car_0_5": m.car_0_5, "vol_ratio": m.vol_ratio, "benchmark": m.benchmark, "complete": m.complete,
            "news_timing": m.news_timing, "gap_t0": m.gap_t0, "gap_ar_t0": m.gap_ar_t0, "circuit_t0": m.circuit_t0,
            "turnover_cr": m.turnover_cr, "runup_10": m.runup_10,
            "flags": m.flags or [], "path": m.path or []}


def event_extras(s: Session, event_id: int) -> dict:
    """Market context and sector/scheme tags (with their evidence) of one event."""
    tagger = default_tagger()
    tags = s.scalars(select(EventTag).where(EventTag.event_id == event_id).order_by(EventTag.kind,
                                                                                    EventTag.score.desc())).all()
    return {
        "market": _market_out(s.get(EventMarket, event_id)),
        "sectors": [{"key": t.value, "label": tagger.sector_labels.get(t.value, t.value), "score": t.score,
                     "evidence": t.evidence or []} for t in tags if t.kind == "sector"],
        "schemes": [{"key": t.value, "label": tagger.scheme_labels.get(t.value, t.value),
                     "evidence": t.evidence or []} for t in tags if t.kind == "scheme"],
    }



def _state_info(key: str, value: dict) -> dict:
    """What a stored state says, for the Data health page: the backfilled range, the registry's size,
    the weekdays without market files (not the raw value, and not just when it last changed)."""
    from govorders.backfill import CURSOR_KEY
    from govorders.market.load import MISSING_KEY

    if key == CURSOR_KEY:
        return {"start": value.get("start"), "through": value.get("through")}
    if key == MISSING_KEY:
        return {"days": len(set().union(*(set(v) for v in value.values()))) if value else 0}
    if key == "registry_version":
        return {"entries": value.get("entries")}
    return {}

def company_facts(s: Session, c: Company) -> dict:
    """A company's identity and latest market value (its page's header)."""
    mcap = s.execute(select(MarketCap.day, MarketCap.mcap_inr).where(MarketCap.company_id == c.id)
                     .order_by(MarketCap.day.desc()).limit(1)).first()
    return {"id": c.id, "name": c.name, "nse_symbol": c.nse_symbol, "bse_scrip": c.bse_scrip,
            "isin": c.isin, "is_sme": bool(c.is_sme), "listing_status": c.listing_status,
            "mcap_cr": _cr(mcap[1]) if mcap else c.mcap_cr,
            "mcap_as_of": mcap[0] if mcap else c.mcap_as_of,
            "mcap_source": "NSE market-cap file" if mcap else "BSE scrip master"}


PRICE_CHART_LOOKBACK_DAYS = 45  # the company chart: the fresh window and this many days before it


def price_chart_since(s: Session) -> date | None:
    """The first day of the company chart: the fresh window's start (it moves with the newest order) less the
    lookback.  Older prices in the database are the history walk's windows around old orders, too sparse for a
    line chart (a line across the gaps would be made up)."""
    fresh = fresh_window(s.scalar(select(func.max(OrderEvent.ist_date))), get_settings().fresh_days)
    return date.fromisoformat(fresh["from"]) - timedelta(days=PRICE_CHART_LOOKBACK_DAYS) if fresh["from"] else None


def company_prices(s: Session, company_id: int, since: date | None = None) -> dict:
    """Daily closes and volumes (NSE when there are any, else BSE) for the company page's chart, from ``since``."""
    where = [PriceDaily.company_id == company_id]
    if since is not None:
        where.append(PriceDaily.day >= since)
    ex = "NSE" if s.scalar(select(func.count()).select_from(PriceDaily).where(
        *where, PriceDaily.exchange == "NSE")) else "BSE"
    prices = [[d, close, vol] for d, close, vol in s.execute(
        select(PriceDaily.day, PriceDaily.close, PriceDaily.volume)
        .where(*where, PriceDaily.exchange == ex).order_by(PriceDaily.day))]
    return {"exchange": ex if prices else None, "rows": prices}


def company_list_facts(s: Session, ids: list[int]) -> dict[int, dict]:
    """What the companies list shows beside each company's orders: symbols and the latest market value."""
    info = {c.id: c for c in s.scalars(select(Company).where(Company.id.in_(ids)))}
    last = (select(MarketCap.company_id, func.max(MarketCap.day).label("day"))
            .where(MarketCap.company_id.in_(ids)).group_by(MarketCap.company_id).subquery())
    latest = {cid: v for cid, v in s.execute(
        select(MarketCap.company_id, MarketCap.mcap_inr)
        .join(last, and_(last.c.company_id == MarketCap.company_id, last.c.day == MarketCap.day)))}
    out = {}
    for cid in ids:
        c = info.get(cid)
        out[cid] = {"nse_symbol": c.nse_symbol if c else None, "bse_scrip": c.bse_scrip if c else None,
                    "is_sme": bool(c.is_sme) if c else False,
                    "mcap_cr": _cr(latest[cid]) if latest.get(cid) else (c.mcap_cr if c else None)}
    return out


def largest_vs_mcap(s: Session, f: OrderFilters, ids: list[int]) -> dict[int, dict]:
    """For each company, the market cap its largest order against market cap was compared with: the figure, the
    day it is as of and its source.  Ties go to the latest order (as the static app breaks them)."""
    from govorders.export.appdata import _t_sort

    if not ids:
        return {}
    E, M = OrderEvent, EventMarket
    q = f.apply(select(E.company_id, E.materiality_pct, E.first_disseminated_at, E.key, M.mcap_inr, M.mcap_source,
                       M.mcap_day).select_from(E).join(M, M.event_id == E.id))
    best: dict[int, tuple[tuple, dict]] = {}
    for r in s.execute(q.where(E.company_id.in_(ids), E.materiality_pct.is_not(None))):
        rank = (r.materiality_pct, _t_sort(r.first_disseminated_at) or "", r.key)
        if r.company_id not in best or rank > best[r.company_id][0]:
            best[r.company_id] = (rank, {"cr": _cr(r.mcap_inr), "as_of": r.mcap_day, "source": r.mcap_source})
    return {cid: v for cid, (_, v) in best.items()}


def awarder_facts(s: Session, key: str) -> dict | None:
    """A registry awarder's page header: kind, hierarchy, aliases and its government share today."""
    from govorders.pipeline.resolve.ownership import govt_share
    from govorders.pipeline.resolve.registry import default_registry

    reg = default_registry()
    e = reg.get(key)
    row = s.scalar(select(Awarder).where(Awarder.key == key))
    if e is None or row is None:
        return None
    try:
        share = govt_share(reg, key, date.today())
    except (KeyError, RecursionError, ValueError):  # informative only: never fail the page on it
        share = None
    children = sorted((c.name, c.key) for c in reg.entries.values() if c.parent == key)
    return {
        "id": row.id, "key": e.key, "name": e.name, "short_name": row.short_name, "kind": e.kind,
        "ownership": row.ownership, "subclass": row.subclass, "domicile": row.domicile, "state": e.state,
        "country": e.country, "cin": row.cin, "sector": row.sector, "verified": e.verified,
        "source": e.source, "notes": row.notes,
        "aliases": sorted({a.alias for a in row.aliases})[:40],
        "parents": [{"key": k, "name": reg.entries[k].name} for k in reg.ancestors(e.key)[1:]],
        "children": [{"key": k, "name": n} for n, k in children][:100],
        "govt_pct_today": share.pct if share else None, "govt_pct_fi_today": share.pct_fi if share else None,
        "foreign_govt_pct_today": share.foreign_pct if share else None,
        "govt_pct_basis": share.basis if share else None, "govt_pct_path": share.path if share else [],
        "holdings": [{"holder": h.holder_name or h.holder_key, "holder_key": h.holder_key, "kind": h.kind,
                      "pct": h.pct, "start": h.start, "end": h.end, "source": h.source,
                      "verified": h.verified} for h in e.holdings],
    }


def insights_router(db) -> APIRouter:
    r = APIRouter()
    E = OrderEvent

    # -- companies ---------------------------------------------------------------------------------
    @r.get("/api/companies")
    def companies(f: OrderFilters = Depends(filters_dep), sort: str = Query("value", pattern="^(value|events|date)$"),
                  limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                  s: Session = Depends(db)) -> dict:
        M = EventMarket
        car = case((M.complete.is_(True), M.car_0_5))
        cols = [E.company_id.label("company_id"), func.max(E.company_name).label("company_name"),
                func.count().label("events"), _point_sum().label("disclosed_inr"),
                func.max(E.ist_date).label("last_date"), func.max(E.materiality_pct).label("max_materiality_pct"),
                func.avg(car).label("mean_car_0_5"), func.count(car).label("reaction_n")]
        base = f.apply(select(*cols).select_from(E).outerjoin(M, M.event_id == E.id)).where(E.company_id.is_not(None))
        order = {"value": _point_sum().desc(), "events": func.count().desc(), "date": func.max(E.ist_date).desc()}[sort]
        total = s.scalar(select(func.count()).select_from(base.group_by(E.company_id).subquery())) or 0
        rows = [dict(x._mapping) for x in s.execute(base.group_by(E.company_id).order_by(order, E.company_id)
                                                     .limit(limit).offset(offset))]
        facts = company_list_facts(s, [x["company_id"] for x in rows])
        largest = largest_vs_mcap(s, f, [x["company_id"] for x in rows])
        for x in rows:
            x["disclosed_cr"] = _cr(int(x.pop("disclosed_inr") or 0))
            x.update(facts[x["company_id"]])
            x["mean_car_0_5"] = None if x["mean_car_0_5"] is None else round(float(x["mean_car_0_5"]), 5)
            x["max_materiality_mcap"] = largest.get(x["company_id"])
        return {"total": total, "items": _with_sections(s, f, rows, "company_id")}

    @r.get("/api/companies/{company_id}")
    def company_detail(company_id: int, f: OrderFilters = Depends(filters_dep), s: Session = Depends(db)) -> dict:
        c = s.get(Company, company_id)
        if c is None:
            raise HTTPException(404, "no such company")
        f.company_id = company_id
        rows = s.execute(events_query(f).order_by(E.first_disseminated_at.desc(), E.id.desc())).all()
        markets = {m.event_id: m for m in s.scalars(select(EventMarket).where(
            EventMarket.event_id.in_([ev.id for ev, _ in rows])))} if rows else {}
        events = []
        for ev, sec in rows:
            o = order_out(ev, sec, f)
            o["market"] = _market_out(markets.get(ev.id))
            if o["market"]:
                o["market"].pop("path", None)
            events.append(o)
        from govorders.db.models import CompanyMetrics
        from govorders.orderbook import metrics_out

        m = s.get(CompanyMetrics, company_id)
        return {"company": company_facts(s, c), "events": events,
                "prices": company_prices(s, company_id, price_chart_since(s)),
                "metrics": metrics_out(m) if m is not None else None}

    # -- the order book -----------------------------------------------------------------------------
    @r.get("/api/orderbook")
    def orderbook(branch: str | None = Query(None, pattern="^(government|company)$"),
                  s: Session = Depends(db)) -> dict:
        """Every company's order book and valuation on a trailing basis (govorders.orderbook)."""
        from govorders.orderbook import orderbook_out

        return orderbook_out(s, branch)

    # -- schemes ------------------------------------------------------------------------------------
    @r.get("/api/schemes")
    def schemes(f: OrderFilters = Depends(filters_dep), s: Session = Depends(db)) -> dict:
        """Every scheme's orders over the whole span the data holds (since the scheme began, or the earliest
        order the data has), split fresh / historical, with its most recent order: the Historical orders tab's
        scheme table.  Schemes without any order are listed too (at the end), so an empty one shows as empty."""
        from govorders.export.appdata import _t_sort

        tagger = default_tagger()
        fresh = fresh_window(s.scalar(select(func.max(E.ist_date))), get_settings().fresh_days)
        fresh_from = date.fromisoformat(fresh["from"]) if fresh["from"] else None
        stmt = f.apply(select(EventTag.value, E, f.section_col()).select_from(E).join(
            EventTag, and_(EventTag.event_id == E.id, EventTag.kind == "scheme")))
        by: dict[str, list] = defaultdict(list)
        for key, ev, sec in s.execute(stmt):
            by[key].append((ev, sec))
        items = []
        for key, label in tagger.scheme_labels.items():
            rows = by.get(key, [])
            point = [ev.value_inr_sort for ev, _ in rows
                     if ev.value_basis in POINT_BASES and ev.value_inr_sort is not None]
            last = max(rows, key=lambda r: (r[0].ist_date.isoformat(), _t_sort(r[0].first_disseminated_at) or "",
                                            r[0].key)) if rows else None
            days = [ev.ist_date for ev, _ in rows]
            items.append({
                "scheme": key, "label": label, "launched": tagger.scheme_launched.get(key), "events": len(rows),
                "fresh_events": sum(1 for d in days if fresh_from is not None and d >= fresh_from),
                "disclosed_cr": _cr(sum(point)),
                "companies": len({ev.company_id for ev, _ in rows if ev.company_id is not None}),
                "first_date": min(days) if days else None, "last_date": max(days) if days else None,
                "last": order_out(last[0], last[1], f) if last else None,
            })
        items.sort(key=lambda x: (x["last_date"] is None, -(x["last_date"].toordinal()) if x["last_date"] else 0,
                                  x["label"]))
        return {"fresh": fresh, "items": items}

    # -- awarders ----------------------------------------------------------------------------------
    @r.get("/api/awarders")
    def awarders(f: OrderFilters = Depends(filters_dep), resolved: bool = True,
                 limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                 s: Session = Depends(db)) -> dict:
        if resolved:
            A = Awarder
            cols = [A.id.label("awarder_id"), A.key, A.name, A.kind, A.ownership.label("registry_ownership"),
                    A.subclass, A.state, A.country, A.verified, A.sector,
                    func.count().label("events"), _point_sum().label("disclosed_inr"),
                    func.count(distinct(E.company_id)).label("companies"), func.max(E.ist_date).label("last_date"),
                    func.max(E.govt_pct).label("govt_pct"), func.max(E.govt_pct_fi).label("govt_pct_fi")]
            base = f.apply(select(*cols).select_from(E).join(A, A.id == E.awarder_id))
            grp = [A.id]
        else:  # names the registry does not know yet: candidates for new registry entries
            name = E.awarder_name
            cols = [name.label("name"), func.count().label("events"), _point_sum().label("disclosed_inr"),
                    func.count(distinct(E.company_id)).label("companies"), func.max(E.ist_date).label("last_date"),
                    func.max(E.ownership).label("ownership"), func.max(E.class_source).label("class_source")]
            base = f.apply(select(*cols)).where(E.awarder_id.is_(None), name.is_not(None),
                                                 E.awarder_undisclosed.is_(False))
            grp = [name]
        total = s.scalar(select(func.count()).select_from(base.group_by(*grp).subquery())) or 0
        rows = [dict(x._mapping) for x in s.execute(base.group_by(*grp).order_by(_point_sum().desc(),
                                                                                 func.count().desc(), *grp)
                                                     .limit(limit).offset(offset))]
        for x in rows:
            x["disclosed_cr"] = _cr(int(x.pop("disclosed_inr") or 0))
        if resolved:
            rows = _with_sections(s, f, rows, "awarder_id")
        return {"total": total, "items": rows}

    @r.get("/api/awarders/{key}")
    def awarder_detail(key: str, f: OrderFilters = Depends(filters_dep), s: Session = Depends(db)) -> dict:
        facts = awarder_facts(s, key)
        if facts is None:
            raise HTTPException(404, "no such awarder")
        f.awarder_id = facts["id"]
        rows = s.execute(events_query(f).order_by(E.first_disseminated_at.desc(), E.id.desc()).limit(500)).all()
        return {"awarder": facts, "events": [order_out(ev, sec, f) for ev, sec in rows]}

    # -- materiality and price reaction ------------------------------------------------------------
    @r.get("/api/stats/reaction")
    def reaction(f: OrderFilters = Depends(filters_dep), s: Session = Depends(db)) -> dict:
        M = EventMarket
        sec = f.section_col()
        rows = s.execute(f.apply(select(E.key, E.company_name, E.ist_date, E.value_inr_sort, E.value_basis,
                                        E.materiality_pct, sec.label("section"), M.t0, M.ar_t0, M.car_0_5,
                                        M.vol_ratio, M.complete, M.path, M.mcap_inr, M.flags)
                                 .select_from(E).join(M, M.event_id == E.id)).order_by(E.ist_date, E.key)).all()
        points = []
        paths: dict[str, list[list]] = defaultdict(list)
        for x in rows:
            b = _bucket(x.materiality_pct)
            if x.car_0_5 is not None or x.ar_t0 is not None:
                points.append({"key": x.key, "company_name": x.company_name, "ist_date": x.ist_date,
                               "value_cr": _cr(x.value_inr_sort), "basis": x.value_basis,
                               "materiality_pct": x.materiality_pct, "section": x.section, "bucket": b,
                               "ar_t0": x.ar_t0, "car_0_5": x.car_0_5, "vol_ratio": x.vol_ratio,
                               "complete": x.complete, "flags": x.flags or []})
            if x.path:
                paths[b].append(x.path)
                paths["all"].append(x.path)
        study = []
        labels = {b[0]: b[1] for b in MATERIALITY_BUCKETS} | {"unknown": "Value or market cap unknown",
                                                             "all": "All orders"}
        for b in ["all", *[m[0] for m in MATERIALITY_BUCKETS], "unknown"]:
            ps = paths.get(b, [])
            by_k: dict[int, list[float]] = defaultdict(list)
            for p in ps:
                for k, _d, _r, _m, ar in p:
                    if ar is not None:
                        by_k[int(k)].append(ar)
            series, car = [], 0.0
            for k in range(-5, 6):
                vals = by_k.get(k, [])
                m = mean(vals) if vals else None
                if k >= 0 and m is not None:
                    car += m
                series.append({"k": k, "mean_ar": None if m is None else round(m, 5),
                               "median_ar": round(median(vals), 5) if vals else None, "n": len(vals),
                               "mean_car": round(car, 5) if k >= 0 and m is not None else None})
            study.append({"bucket": b, "label": labels[b], "events": len(ps), "path": series})
        complete = [p["car_0_5"] for p in points if p["complete"] and p["car_0_5"] is not None]
        return {
            "points": points,
            "event_study": study,
            "buckets": [{"id": b[0], "label": b[1], "min_pct": b[2], "max_pct": b[3]} for b in MATERIALITY_BUCKETS],
            "summary": {"events": len(rows), "with_reaction": len(points), "complete": len(complete),
                        "mean_car_0_5": round(mean(complete), 5) if complete else None,
                        "median_car_0_5": round(median(complete), 5) if complete else None,
                        "positive_share": round(sum(1 for c in complete if c > 0) / len(complete), 4)
                        if complete else None},
            "method": "Market-adjusted abnormal return: stock return minus Nifty 500 (Nifty SME Emerge for SME "
                      "stocks). T0 is the session after the news (same day if disseminated before 15:30 IST). "
                      "Materiality uses the market cap at the last close before T0.",
        }

    # -- data health ---------------------------------------------------------------------------------
    @r.get("/api/health/data")
    def data_health(days: int = Query(45, ge=1, le=800), s: Session = Depends(db)) -> dict:
        return data_health_dict(s, days)

    # -- XLSX export -------------------------------------------------------------------------------
    @r.get("/api/orders.xlsx")
    def orders_xlsx(f: OrderFilters = Depends(filters_dep), s: Session = Depends(db)) -> StreamingResponse:
        return orders_workbook(s, f)

    return r


def data_health_dict(s: Session, days: int) -> dict:
    """The Data health page: daily coverage of the last ``days`` days, pipeline state, jobs, market data."""
    from govorders.review.queue import review_stats

    E = OrderEvent

    A = Announcement
    last = s.scalar(select(func.max(A.ist_date)))
    coverage: dict[Any, dict] = {}
    if last is not None:
        lo = date.fromordinal(last.toordinal() - days + 1)
        q = (select(A.ist_date, A.exchange, A.source, func.count(),
                    func.sum(case((A.tier == "order", 1), else_=0)),
                    func.sum(case((A.decision == "order", 1), else_=0)),
                    func.sum(case((A.status == "error", 1), else_=0)))
             .where(A.ist_date >= lo).group_by(A.ist_date, A.exchange, A.source))
        for d, ex, src, n, n_order_tier, n_orders, n_err in s.execute(q):
            row = coverage.setdefault(d, {"day": d, "bse": 0, "nse_rss": 0, "nse_pr": 0, "order_tier": 0,
                                          "orders": 0, "errors": 0})
            key = "bse" if ex == "BSE" else ("nse_rss" if src in ("nse_rss", "nse_api") else "nse_pr")
            row[key] += n
            row["order_tier"] += int(n_order_tier or 0)
            row["orders"] += int(n_orders or 0)
            row["errors"] += int(n_err or 0)
        for d, n in s.execute(select(E.ist_date, func.count()).where(E.ist_date >= lo).group_by(E.ist_date)):
            coverage.setdefault(d, {"day": d, "bse": 0, "nse_rss": 0, "nse_pr": 0, "order_tier": 0,
                                    "orders": 0, "errors": 0})["events"] = n
    status = [{"tier": t, "status": st, "n": n} for t, st, n in s.execute(
        select(A.tier, A.status, func.count()).group_by(A.tier, A.status).order_by(A.tier, A.status))]
    decisions = {d or "none": n for d, n in s.execute(select(A.decision, func.count()).group_by(A.decision))}
    versions = {v or "none": n for v, n in s.execute(
        select(A.pipeline_version, func.count()).where(A.status == "processed").group_by(A.pipeline_version))}
    n_events = s.scalar(select(func.count()).select_from(E)) or 0
    both = s.scalar(select(func.count()).select_from(E).where(E.on_bse.is_(True), E.on_nse.is_(True))) or 0
    xbrl = s.scalar(select(func.count()).select_from(E).where(E.has_xbrl.is_(True))) or 0
    lags = sorted(x for (x,) in s.execute(select(E.exchange_lag_s).where(E.exchange_lag_s.is_not(None))))
    mdays = s.execute(select(func.count(distinct(IndexDaily.day)), func.min(IndexDaily.day),
                             func.max(IndexDaily.day))).one()
    docs = s.execute(select(func.count(), func.sum(case((Document.error.is_not(None), 1), else_=0)),
                            func.sum(case((Document.ocr_pages.is_not(None), 1), else_=0)))).one()
    reacted = s.execute(select(func.count(), func.sum(case((EventMarket.complete.is_(True), 1), else_=0)),
                               func.sum(case((EventMarket.mcap_inr.is_not(None), 1), else_=0)))).one()
    from govorders.market.load import MISSING_KEY

    missing = s.get(IngestState, MISSING_KEY)
    per_exchange = [set(v) for v in (missing.value or {}).values()] if missing is not None else []
    holidays = sorted(set.intersection(*per_exchange)) if per_exchange else []  # no market files anywhere
    states, jobs = [], []
    for st in s.scalars(select(IngestState).order_by(IngestState.key)):
        if st.key.startswith("worker:"):  # the jobs card shows these
            if isinstance(st.value, dict):
                jobs.append({k: st.value.get(k) for k in ("job", "ok", "started", "finished", "seconds",
                                                          "summary", "runs", "failures", "last_ok")})
            continue
        states.append({"key": st.key, "updated_at": st.updated_at,
                       "info": _state_info(st.key, st.value if isinstance(st.value, dict) else {})})
    return {
        "coverage": sorted(coverage.values(), key=lambda x: x["day"]),
        "pipeline": {"status": status, "decisions": decisions, "versions": versions},
        "review": review_stats(s),
        "dedup": {"events": n_events, "both_exchanges": both, "with_xbrl": xbrl,
                  "median_lag_s": lags[len(lags) // 2] if lags else None, "lag_n": len(lags),
                  "items": s.scalar(select(func.count()).select_from(OrderItem)) or 0},
        "documents": {"total": docs[0] or 0, "errors": int(docs[1] or 0), "with_ocr": int(docs[2] or 0)},
        "market": {"days": mdays[0] or 0, "first_day": mdays[1], "last_day": mdays[2],
                   "events_with_mcap": int(reacted[2] or 0), "events_with_market_row": reacted[0] or 0,
                   "complete_reaction": int(reacted[1] or 0)},
        "sources": states,
        "jobs": jobs,
        "holidays": holidays,
        "settings": {"govt_threshold_pct": get_settings().govt_threshold_pct,
                     "ocr": get_settings().enable_ocr, "nse_api": get_settings().enable_nse_api},
    }



def orders_workbook(s: Session, f: OrderFilters) -> StreamingResponse:
    """The orders under these filters as an Excel workbook (an Orders sheet and an About sheet)."""
    E = OrderEvent
    from openpyxl import Workbook
    from openpyxl.styles import Font

    M = EventMarket
    rows = s.execute(events_query(f).add_columns(M.car_0_5, M.ar_t0, M.mcap_inr)
                     .outerjoin(M, M.event_id == E.id)
                     .order_by(E.ist_date.desc(), E.id.desc()).limit(50_000)).all()
    tagger = default_tagger()
    wb = Workbook()
    ws = wb.active
    ws.title = "Orders"
    head = ["Date (IST)", "Company", "Section", "Awarder", "Awarder (undisclosed)", "Ownership", "Subclass",
            "Govt %", "Stage", "Counts as inflow", "Value basis", "Currency", "Amount (stated)",
            "Value ₹ Cr (min)", "Value ₹ Cr (max)", "GST", "Sector", "Materiality % of mcap",
            "AR T0", "CAR T0..T+5", "On BSE", "On NSE", "XBRL", "Headline", "Event key"]
    ws.append(head)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for ev, sec, car, ar0, _mcap in rows:
        ws.append([ev.ist_date, ev.company_name, sec, ev.awarder_name, ev.awarder_descriptor, ev.ownership,
                   ev.subclass, ev.govt_pct, ev.stage, bool(ev.counts_as_inflow), ev.value_basis, ev.currency,
                   ev.amount, _cr(ev.value_inr_min), _cr(ev.value_inr_max), ev.gst,
                   tagger.sector_labels.get(ev.sector or "", None), ev.materiality_pct, ar0, car,
                   bool(ev.on_bse), bool(ev.on_nse), bool(ev.has_xbrl), ev.headline, ev.key])
    for col, width in zip("ABCDEFGHIJKLMNOPQRSTUVWXY", (11, 34, 13, 34, 24, 13, 16, 8, 12, 9, 11, 8, 16, 12,
                                                         12, 7, 22, 11, 8, 10, 7, 7, 7, 60, 18), strict=True):
        ws.column_dimensions[col].width = width
    ws.freeze_panes = "A2"
    notes = wb.create_sheet("About")
    notes.append(["Disclosed orders filed on BSE and NSE, deduplicated into one row per order."])
    notes.append(["Values are as filed. Banded/range values give min and max; undisclosed values are blank."])
    notes.append(["Filters: " + str({k: v for k, v in f.__dict__.items() if v not in (None, [], False)})])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=orders.xlsx"})
