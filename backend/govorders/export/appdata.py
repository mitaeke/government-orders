"""The data behind the published copy of the full dashboard app (the React app in ``frontend/``, built in its
static mode, which answers its own API requests in the browser from these files).

Two layers:

* **the store** (``dashboard/data/app/``, committed): every order event as a full record, the detail of each
  (filings, evidence, awarder facts, market context, tags) and the filings held for review. It is the lasting
  record of the app's data, as ``dashboard/data/orders.json`` is of the published orders: a database that
  starts over keeps the events before its ``live_from`` from here (see :mod:`govorders.cloud`).
* **the bundle** (built next to the page, not committed): the store plus what the current database can always
  derive again: company facts and prices, registry facts of the awarders, the page metadata, the data health
  report and the review summary.

Records carry the fields the API's filters and aggregations read, serialised exactly as the API serialises
them (FastAPI's ``jsonable_encoder``), so the browser computes the same answers: a parity test compares the
two endpoint by endpoint (``tests/test_static_parity.py``).
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from datetime import UTC, date
from pathlib import Path
from typing import Any

from fastapi.encoders import jsonable_encoder
from pydantic_core import to_jsonable_python
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from govorders.db.models import Announcement, Awarder, Company, EventMarket, EventTag, OrderEvent

log = logging.getLogger(__name__)

STORE_FILES = ("events", "details", "filings")
BUNDLE_VERSION = 2
PATH_OFFSETS = range(-5, 6)  # the sessions of an event's abnormal-return path (govorders.enrich.market)

# OrderEvent columns the static API reads (order_out, filters, aggregations, the review queue)
EVENT_FIELDS = (
    "id", "key", "company_id", "company_name", "ist_date", "first_disseminated_at", "fy", "fy_q", "headline",
    "domicile", "ownership", "subclass", "govt_pct", "govt_pct_fi", "class_source", "class_confidence", "state",
    "country", "awarder_id", "awarder_name", "awarder_unit", "awarder_undisclosed", "awarder_descriptor",
    "end_client", "end_client_ownership", "value_basis", "currency", "amount", "amount_high", "amount_inr_stated",
    "gst", "band", "undisclosed_reason", "value_inr_min", "value_inr_max", "value_inr_sort", "fx_rate",
    "value_level", "stage", "counts_as_inflow", "nature", "period_months", "on_bse", "on_nse", "has_xbrl",
    "first_exchange", "exchange_lag_s", "n_members", "dedup_rule", "materiality_pct", "sector", "needs_review",
    "review_reasons", "related_party", "text_only", "thread_key", "thread_role", "first_disclosure", "revenue_pct",
    "revenue_inr", "revenue_fy_end", "revenue_basis", "x_median", "prior_orders", "prior_bigger", "nth_from_buyer",
    "caution", "ttm_revenue_pct", "ttm_revenue_inr", "ttm_end", "ttm_basis", "ob_branch", "ob_remaining_pct",
    "ob_period_basis",
)
# the list record's market summary: the daily path stays in the order's details (the drawer shows it); the list
# keeps only the abnormal returns of T-5..T+5 ("ars"), which the event study averages
MARKET_FIELDS = ("exchange", "ref_day", "mcap_inr", "mcap_source", "mcap_day", "t0", "ret_t0", "ar_t0", "ar_t1",
                 "car_0_5", "vol_ratio", "benchmark", "complete", "flags", "news_timing", "gap_t0", "gap_ar_t0",
                 "circuit_t0", "turnover_cr", "runup_10")


def path_ars(path: list | None) -> list | None:
    """The abnormal returns of a market path ([offset, day, return, benchmark, abnormal] rows) by offset -5..+5."""
    if not path:
        return None
    by_k = {int(r[0]): r[4] for r in path}
    return [by_k.get(k) for k in PATH_OFFSETS]


def slim_record(rec: dict) -> dict:
    """A list record as the bundle carries it: no review entry (the page builds it from the record's own fields)
    and no daily market path (its abnormal returns only).  Records of the committed store written before this
    format are brought to it here."""
    rec.pop("review_entry", None)
    m = rec.get("market")
    if m and "path" in m:
        m = dict(m)
        m["ars"] = path_ars(m.pop("path"))
        rec["market"] = m
    return rec


def record_entry(r: dict) -> dict:
    """The review queue's entry for a record (what govorders.review.queue._event_entry gives for the event)."""
    from govorders.review.queue import reason_family, reason_label

    return {
        "key": r["key"], "company_name": r["company_name"], "ist_date": r["ist_date"],
        "first_disseminated_at": r["first_disseminated_at"], "headline": r["headline"],
        "value": {"basis": r["value_basis"], "currency": r["currency"], "amount": r["amount"],
                  "amount_high": r["amount_high"], "inr_sort": r["value_inr_sort"], "level": r["value_level"]},
        "awarder_name": r["awarder_name"], "awarder_descriptor": r["awarder_descriptor"],
        "awarder_undisclosed": r["awarder_undisclosed"], "ownership": r["ownership"], "domicile": r["domicile"],
        "stage": r["stage"], "on_bse": r["on_bse"], "on_nse": r["on_nse"], "has_xbrl": r["has_xbrl"],
        "n_members": r["n_members"],
        "reasons": [{"code": x, "family": reason_family(x), "label": reason_label(x)}
                    for x in (r.get("review_reasons") or [])],
        "possible_duplicates": len(r.get("possible_duplicates") or []),
    }


def _enc(obj: Any) -> Any:
    """JSON values exactly as the API's responses carry them (FastAPI serialises with pydantic: "…Z" times)."""
    return to_jsonable_python(obj)


def _t_sort(dt) -> str | None:
    """A time that sorts as the database sorts it (fixed width; the API's "…Z" form drops a zero fraction)."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") if dt is not None else None


def event_records(s: Session, events: list[OrderEvent]) -> list[dict]:
    """Full records of these events: their columns, scheme tags, market summary and the references that identify
    their company and awarder in another database (ISIN and symbols, registry key)."""
    from govorders.api.app import ann_url

    ids = [ev.id for ev in events]
    schemes: dict[int, list[str]] = {}
    markets: dict[int, EventMarket] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for t in s.scalars(select(EventTag).where(EventTag.event_id.in_(chunk), EventTag.kind == "scheme")):
            schemes.setdefault(t.event_id, []).append(t.value)
        for m in s.scalars(select(EventMarket).where(EventMarket.event_id.in_(chunk))):
            markets[m.event_id] = m
    companies = {c.id: c for c in s.scalars(select(Company).where(
        Company.id.in_({ev.company_id for ev in events if ev.company_id is not None})))}
    awarders = {a.id: a.key for a in s.scalars(select(Awarder).where(
        Awarder.id.in_({ev.awarder_id for ev in events if ev.awarder_id is not None})))}
    anns = {a.id: a for a in s.scalars(select(Announcement).where(Announcement.id.in_(
        {i for ev in events for i in (ev.bse_announcement_id, ev.nse_announcement_id) if i is not None})))}
    out = []
    for ev in events:
        rec = {f: getattr(ev, f) for f in EVENT_FIELDS}
        rec["review_reasons"] = ev.review_reasons or []
        rec["schemes"] = sorted(schemes.get(ev.id, []))
        m = markets.get(ev.id)
        if m is not None:
            rec["market"] = {f: getattr(m, f) for f in MARKET_FIELDS}
            rec["market"]["ars"] = path_ars(m.path)
        else:
            rec["market"] = None
        prov = ev.provenance or {}
        rec["possible_duplicates"] = prov.get("possible_duplicates", [])
        rec["t_sort"] = _t_sort(ev.first_disseminated_at)
        rec["t_str"] = str(ev.first_disseminated_at)  # how the review queue orders duplicate pairs
        c = companies.get(ev.company_id)
        rec["company_ref"] = {"isin": c.isin, "nse_symbol": c.nse_symbol, "bse_scrip": c.bse_scrip} if c else None
        rec["awarder_key"] = awarders.get(ev.awarder_id)
        b, n = anns.get(ev.bse_announcement_id), anns.get(ev.nse_announcement_id)
        rec["bse_url"] = (ann_url(b) or "") if b else ""
        rec["nse_url"] = (ann_url(n) or "") if n else ""
        out.append(_enc(rec))
    return out


def event_details(s: Session, events: list[OrderEvent]) -> list[dict]:
    """Each event's detail (what /api/orders/{key} adds to the row), with the reviewers' decisions on it."""
    from govorders.api.app import order_detail_extras
    from govorders.review.service import ReviewService

    out = []
    for ev in events:
        d = order_detail_extras(s, ev)
        try:
            dec = ReviewService(s, actor="-").decisions_for(ev.key)
        except Exception:  # informative only
            dec = {"overrides": [], "links": []}
        d = jsonable_encoder(d)  # as /api/orders/{key} serialises it ("+00:00" times)
        if dec.get("overrides") or dec.get("links"):
            d["decisions"] = _enc(dec)
        out.append({"key": ev.key, **d})
    return out


def held_filings(s: Session) -> list[dict]:
    """The review queue's filings (uncertain classification without an order item, unreadable order filings)."""
    from govorders.review.queue import _filings

    return _enc(_filings(s, like=None, limit=1_000_000, offset=0)["items"])


# -- the store -------------------------------------------------------------------------------------------------
def read_store(directory: Path) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for name in STORE_FILES:
        try:
            out[name] = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))["rows"]
        except (OSError, ValueError, KeyError):
            out[name] = []
    return out


def write_store(directory: Path, store: dict[str, list[dict]]) -> None:
    """One record per line, in a fixed order, so a run's commit changes only the lines that changed."""
    directory.mkdir(parents=True, exist_ok=True)
    for name in STORE_FILES:
        rows = store.get(name, [])
        body = ",\n".join(json.dumps(r, ensure_ascii=False, allow_nan=False, sort_keys=True) for r in rows)
        tmp = directory / f".{name}.json.tmp"
        tmp.write_text('{"rows": [\n' + body + ("\n" if body else "") + "]}\n", encoding="utf-8")
        tmp.replace(directory / f"{name}.json")


def _sort_events(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (r["ist_date"], r.get("t_sort") or "", r["key"]), reverse=True)


def merge_store(previous: dict[str, list[dict]], live: dict[str, list[dict]], *, live_from: date | None,
                published_keys: set[str] | None) -> tuple[dict[str, list[dict]], list[str]]:
    """The store after this run, on the rule the published orders follow (govorders.cloud.merge_snapshot):
    events before ``live_from`` as the previous store has them; from ``live_from`` on, this database's events,
    and the published orders this database does not have (carried) from the previous store.  Accepted events
    that are not published (a late copy of an order published earlier, related-party orders) are left out.
    Returns the store and the published keys that have no record (there should be none)."""
    lf = live_from.isoformat() if live_from else ""
    live_events = [r for r in live["events"] if r["ist_date"] >= lf]
    if published_keys is not None:
        live_events = [r for r in live_events if r["needs_review"] or r["key"] in published_keys]
    live_keys = {r["key"] for r in live_events}
    kept = []
    for r in previous["events"]:
        if r["key"] in live_keys:
            continue
        if r["ist_date"] < lf:
            if r["needs_review"] or published_keys is None or r["key"] in published_keys:
                kept.append(r)
        elif not r["needs_review"] and published_keys is not None and r["key"] in published_keys:
            kept.append(r)  # carried: a published order this database could not read again
    events = _sort_events(live_events + kept)
    keys = {r["key"] for r in events}
    prev_details = {d["key"]: d for d in previous["details"]}
    live_details = {d["key"]: d for d in live["details"]}
    details = [live_details.get(k) or prev_details.get(k) for k in (r["key"] for r in events)]
    missing_detail = [r["key"] for r, d in zip(events, details, strict=True) if d is None]
    details = [d if d is not None else {"key": k} for d, k in zip(details, (r["key"] for r in events), strict=True)]
    filings = [f for f in previous["filings"] if str(f.get("ist_date") or "") < lf] + \
              [f for f in live["filings"] if str(f.get("ist_date") or "") >= lf]
    filings.sort(key=lambda f: (str(f.get("disseminated_at") or ""), f.get("announcement_id") or 0), reverse=True)
    missing = sorted((published_keys or set()) - keys)
    if missing_detail:
        log.warning("%d events have no detail record", len(missing_detail))
    return {"events": events, "details": details, "filings": filings}, missing


# -- the bundle --------------------------------------------------------------------------------------------------
def _remap(s: Session, events: list[dict]) -> None:
    """Give events from another database this database's company and awarder ids (by ISIN or symbol, and by
    registry key), and every event an id unique in the bundle (it only orders events filed at the same time)."""
    by_isin, by_nse, by_bse = {}, {}, {}
    for c in s.scalars(select(Company)):
        if c.isin:
            by_isin.setdefault(c.isin, c.id)
        if c.nse_symbol:
            by_nse.setdefault(c.nse_symbol, c.id)
        if c.bse_scrip:
            by_bse.setdefault(str(c.bse_scrip), c.id)
    awarders = {a.key: a.id for a in s.scalars(select(Awarder))}
    unknown_company: dict[str, int] = {}
    for r in events:
        ref = r.get("company_ref") or {}
        cid = (by_isin.get(ref.get("isin") or "") or by_nse.get(ref.get("nse_symbol") or "")
               or by_bse.get(str(ref.get("bse_scrip") or "")))
        if cid is None and r.get("company_id") is not None:  # not listed here: a stable id of its own
            cid = unknown_company.setdefault(r["company_name"] or "", -1 - len(unknown_company))
        r["company_id"] = cid
        r["awarder_id"] = awarders.get(r["awarder_key"]) if r.get("awarder_key") else None
    order = sorted(events, key=lambda r: (r.get("t_sort") or "", r["key"]))
    for i, r in enumerate(order, 1):
        r["id"] = i


def build_bundle(s: Session, store: dict[str, list[dict]], *, remap: bool = True, status: dict | None = None,
                 health_days: int = 800, history: dict[str, list[dict]] | None = None) -> dict:
    """Everything the static app reads, from the store (and the history walk's part) and this database."""
    from govorders.api.app import SECTION_LABELS
    from govorders.api.filters import SIZE_BANDS, fresh_window, history_info
    from govorders.api.insights import (
        awarder_facts,
        company_facts,
        company_list_facts,
        company_prices,
        data_health_dict,
        price_chart_since,
    )
    from govorders.config import get_settings
    from govorders.db.models import IngestState
    from govorders.enrich.tags import default_tagger
    from govorders.pipeline.dedup.stage import DEDUP_VERSION
    from govorders.pipeline.runner import PIPELINE_VERSION
    from govorders.review.queue import REASON_LABELS, audit_log

    events = [slim_record(dict(r)) for r in store["events"]]
    details = list(store["details"])
    if history:
        known = {r["key"] for r in events}
        events += [slim_record(dict(r)) for r in history["events"] if r["key"] not in known]
        details += [d for d in history["details"] if d["key"] not in known]
        events = _sort_events(events)
    if remap:
        _remap(s, events)
    company_ids = sorted({r["company_id"] for r in events if r["company_id"] is not None and r["company_id"] > 0})
    since = price_chart_since(s)
    companies = {c.id: c for c in s.scalars(select(Company).where(Company.id.in_(company_ids)))}
    listing = company_list_facts(s, company_ids)
    company_rows = []
    for cid in company_ids:
        c = companies.get(cid)
        if c is None:
            continue
        company_rows.append(_enc({"id": cid, "facts": company_facts(s, c), "list": listing[cid],
                                  "prices": company_prices(s, cid, since)}))
    # the awarders of these events, and their parents and children (their pages link to those)
    from govorders.pipeline.resolve.registry import default_registry

    reg_entries = default_registry()
    used = {a.key for a in s.scalars(select(Awarder).where(Awarder.id.in_(
        {r["awarder_id"] for r in events if r["awarder_id"] is not None})))}
    linked = set(used)
    for key in used:
        linked.update(reg_entries.ancestors(key)[1:] if reg_entries.get(key) else [])
        linked.update(c.key for c in reg_entries.entries.values() if c.parent == key)
    awarder_rows = []
    for a in s.scalars(select(Awarder).where(Awarder.key.in_(linked)).order_by(Awarder.id)):
        awarder_rows.append(_enc({
            "awarder_id": a.id, "key": a.key, "name": a.name, "kind": a.kind, "registry_ownership": a.ownership,
            "subclass": a.subclass, "state": a.state, "country": a.country, "verified": a.verified,
            "sector": a.sector, "facts": awarder_facts(s, a.key)}))
    tagger = default_tagger()
    reg = s.get(IngestState, "registry_version")

    def distinct(field: str) -> list:
        return sorted({r[field] for r in events if r.get(field)})

    dates = [r["ist_date"] for r in events]
    meta = {
        "sections": [{"id": k, "label": v} for k, v in SECTION_LABELS.items()],
        "subclasses": distinct("subclass"), "stages": distinct("stage"), "states": distinct("state"),
        "countries": distinct("country"), "fys": distinct("fy"),
        "size_bands": [{"id": b[0], "label": b[1], "min_cr": b[2], "max_cr": b[3]} for b in SIZE_BANDS],
        "sectors": [{"id": k, "label": v} for k, v in tagger.sector_labels.items()],
        "schemes": [{"id": k, "label": v, "launched": tagger.scheme_launched.get(k)}
                    for k, v in tagger.scheme_labels.items()],
        "date_range": {"min": min(dates) if dates else None, "max": max(dates) if dates else None},
        "fresh": fresh_window(date.fromisoformat(max(dates)) if dates else None, get_settings().fresh_days),
        "history": history_info(s),
        "defaults": {"threshold": get_settings().govt_threshold_pct, "include_fi": False, "review": "accepted"},
        "versions": {"pipeline": PIPELINE_VERSION, "dedup": DEDUP_VERSION,
                     "registry": (reg.value or {}).get("version") if reg else None},
        "notes": ["Disclosed orders only: listed companies must disclose material orders; many disclose "
                  "others voluntarily. Values are as filed; banded and undisclosed values are never summed "
                  "into the disclosed total."],
    }
    from govorders.review.queue import _PREFIX_LABELS

    review = review_data(events, store["filings"])
    review["audit"] = _enc(audit_log(s, limit=500))
    review["known_families"] = list(REASON_LABELS)
    # the page builds each record's review entry with these (govorders.review.queue.reason_label)
    review["labels"] = dict(REASON_LABELS)
    review["prefix_labels"] = dict(_PREFIX_LABELS)
    health = _enc(data_health_dict(s, health_days))
    health["review"] = review["stats"]
    # the last filing day: the page asks for its last N days of coverage, cut from these in the browser
    health["last_day"] = _enc(s.scalar(select(func.max(Announcement.ist_date))))
    from govorders.orderbook import orderbook_out

    book = _enc(orderbook_out(s))
    book["rows"] = columnar(book["rows"])
    return {
        "version": BUNDLE_VERSION, "events": events, "details": details, "companies": company_rows,
        "orderbook": book,
        "awarders": awarder_rows, "meta": _enc(meta), "health": health, "review": review,
        "settings": {"govt_threshold_pct": get_settings().govt_threshold_pct}, "status": status,
    }


def review_data(events: list[dict], filings: list[dict]) -> dict:
    """The review queue's numbers and its duplicate pairs, from the records (as govorders.review.queue does
    from the database)."""
    from govorders.review.queue import _PREFIX_LABELS, reason_family, reason_label

    held = [r for r in events if r["needs_review"]]
    fam: Counter = Counter()
    head: Counter = Counter()
    pairs: dict[tuple[str, str], dict] = {}
    by_key = {r["key"]: r for r in events}
    for r in sorted(held, key=lambda r: r["id"]):
        for f in sorted({reason_family(x) for x in r["review_reasons"]}):
            fam[f] += 1
        for h in sorted({x.split(":", 1)[0] for x in r["review_reasons"]}):
            head[h] += 1
    for r in sorted(held, key=lambda r: (r.get("t_sort") or "", r["id"]), reverse=True):
        for d in r.get("possible_duplicates") or []:
            k = tuple(sorted((r["key"], d.get("event"))))
            if k not in pairs:
                pairs[k] = {"rule": d.get("rule"), "features": d.get("features"), "keys": list(k)}
    duplicates = []
    for (ka, kb), p in pairs.items():
        if ka in by_key and kb in by_key:
            duplicates.append({**p, "a": record_entry(by_key[ka]), "b": record_entry(by_key[kb])})
    t_str = {r["key"]: r.get("t_str") or "None" for r in events}
    duplicates.sort(key=lambda p: max(t_str[p["keys"][0]], t_str[p["keys"][1]]), reverse=True)
    stats = {
        "orders": len(held), "events_total": len(events), "duplicates": len(pairs), "filings": len(filings),
        "by_reason": [{"family": f, "label": reason_label(f), "events": n} for f, n in fam.most_common()],
        "by_kind": [{"kind": h, "label": _PREFIX_LABELS.get(h, h), "events": n} for h, n in head.most_common()],
    }
    return {"stats": stats, "duplicates": duplicates, "filings": filings}


def history_segment(s: Session) -> dict[str, list[dict]] | None:
    """The history walk's part of the data (govorders.history), from this database: every event of the days it
    has walked, as a store.  Not committed (the database holds it, and BSE's archive could give it again); the
    bundle adds it to the store's events each run.  Accepted related-party orders are left out, as the published
    orders leave them out."""
    from govorders.history import walk_state

    st = walk_state(s)
    if not st or not st.get("from"):
        return None
    lo, hi = date.fromisoformat(st["from"]), date.fromisoformat(st["to"])
    events = [ev for ev in s.scalars(select(OrderEvent).where(OrderEvent.ist_date >= lo, OrderEvent.ist_date <= hi))
              if ev.needs_review or not ev.related_party]
    return {"events": _sort_events(event_records(s, events)), "details": event_details(s, events), "filings": []}


def columnar(rows: list[dict]) -> dict:
    """Records as columns: the field names once, then one list of values per record (a missing field is null).
    About a third smaller than a list of objects, and quicker for the browser to read."""
    cols: list[str] = []
    seen: set[str] = set()
    for r in rows:
        for k in r:
            if k not in seen:
                seen.add(k)
                cols.append(k)
    return {"columns": cols, "rows": [[r.get(c) for c in cols] for r in rows]}


def from_columnar(part) -> list[dict]:
    """The records of :func:`columnar` (a plain list is returned as it is)."""
    if isinstance(part, list):
        return part
    cols = part["columns"]
    return [dict(zip(cols, row, strict=True)) for row in part["rows"]]


def split_bundle(bundle: dict, *, embedded: bool = False) -> tuple[dict, dict[str, object]]:
    """The bundle as the website serves it, in files the page loads as it needs them.  Returns (main, files):

    * ``main`` (``bundle.json``): the fresh window's orders (what the page opens on), without their details and
      without the companies' price series;
    * ``details-fresh.json``: those orders' details (loaded when one is opened);
    * ``prices.json``: every company's price series (loaded when a company is opened);
    * ``history-<year>.json``: the older orders of a year that are verified or read from text, with the companies
      only they name, and ``history-<year>-held.json`` the year's orders held for review (loaded when a page asks
      for those days, or for held orders);
    * ``history-details-<year>.json``: the details of a year's older orders.

    Event lists are written as columns (:func:`columnar`).  ``embedded``: the one-file page, which cannot fetch
    anything: its bundle keeps the details and prices inside, and the history files are left out (it says so)."""
    fresh_from = ((bundle.get("meta") or {}).get("fresh") or {}).get("from")
    events = bundle["events"]
    recent = [e for e in events if not fresh_from or e["ist_date"] >= fresh_from]
    old = [e for e in events if fresh_from and e["ist_date"] < fresh_from]
    recent_keys = {e["key"] for e in recent}
    recent_companies = {e.get("company_id") for e in recent}
    all_companies = bundle.get("companies") or []
    all_details = bundle.get("details") or []
    companies = [{k: v for k, v in c.items() if k != "prices"} for c in all_companies]
    files: dict[str, object] = {}
    details_recent = [d for d in all_details if d["key"] in recent_keys]
    parts: dict = {"details": None, "prices": None, "history": None}
    if embedded:
        main_details = details_recent
        main_companies = [c for c in all_companies if c["id"] in recent_companies]
    else:
        main_details = []
        main_companies = [c for c in companies if c["id"] in recent_companies]
        files["details-fresh.json"] = details_recent
        files["prices.json"] = {str(c["id"]): c.get("prices") for c in all_companies}
        parts["details"], parts["prices"] = "details-fresh.json", "prices.json"
    if old:
        details_by_key = {d["key"]: d for d in all_details}
        by_year: dict[str, list[dict]] = defaultdict(list)
        for e in old:
            by_year[e["ist_date"][:4]].append(e)
        company_by_id = {c["id"]: c for c in companies}
        years = []
        for year in sorted(by_year, reverse=True):
            shown = [e for e in by_year[year] if not e["needs_review"] or e.get("text_only")]
            held = [e for e in by_year[year] if e["needs_review"] and not e.get("text_only")]
            entry = {"year": year, "events": f"history-{year}.json", "n": len(shown),
                     "held": f"history-{year}-held.json", "held_n": len(held),
                     "details": f"history-details-{year}.json"}
            years.append(entry)
            if embedded:
                continue
            for name, rows in ((entry["events"], shown), (entry["held"], held)):
                ids = sorted({e.get("company_id") for e in rows} - recent_companies - {None})
                files[name] = {"events": columnar(rows),
                               "companies": [company_by_id[i] for i in ids if i in company_by_id]}
            files[entry["details"]] = [details_by_key[e["key"]] for e in by_year[year] if e["key"] in details_by_key]
        parts["history"] = {"orders": len(old), "from": min(by_year), "years": years}
    main = {**bundle, "events": columnar(recent), "details": main_details, "companies": main_companies,
            "parts": parts}
    return main, files


def database_store(s: Session) -> dict[str, list[dict]]:
    """This database's events as a store (every event, newest first)."""
    events = list(s.scalars(select(OrderEvent).order_by(OrderEvent.ist_date.desc(), OrderEvent.id.desc())))
    return {"events": _sort_events(event_records(s, events)), "details": event_details(s, events),
            "filings": held_filings(s)}


def write_bundle(path: Path, bundle: dict) -> int:
    text = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return len(text.encode())


__all__ = ["BUNDLE_VERSION", "build_bundle", "columnar", "database_store", "event_details", "event_records",
           "from_columnar", "history_segment", "merge_store", "read_store", "record_entry", "review_data",
           "slim_record", "split_bundle", "write_bundle", "write_store"]
