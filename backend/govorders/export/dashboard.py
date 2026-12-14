"""Snapshot of the published orders for the shareable dashboard page (a Claude artifact of the "Data" type).

The page reads two JSON files, each ``{rows, meta}``: ``orders.json``, every order the app's default view
publishes (accepted, related-party orders left out, government = 24% or more held by government bodies,
financial investors not counted) with its filings and evidence; and ``coverage.json``, the pipeline's counts.

``govorders dashboard-export`` writes them.  On a machine without the full database (a fresh cloud session),
it can rebuild a window of days and merge it into the previous snapshot (``--previous``, ``--since``).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from govorders.api.app import ann_url, order_out
from govorders.api.filters import SIZE_BANDS, OrderFilters
from govorders.db.models import Announcement, Awarder, EventMarket, EventTag, OrderEvent, OrderItem
from govorders.pipeline.runner import PIPELINE_VERSION

SECTION_LABEL = {"government": "Government", "private": "Other private", "international": "International",
                 "mixed": "Mixed / unclassified"}
STAGE_LABEL = {"LOA": "Letter of award", "LOI": "Letter of intent", "WORK_ORDER": "Work order",
               "PO": "Purchase order", "CONTRACT": "Contract", "NOA": "Notice of award",
               "ADDITIONAL": "Additional order", "REPEAT": "Repeat order",
               "AGREEMENT": "Agreement", "ORDER": "Order", "L1": "Lowest bidder (L1)", "MOU": "MoU",
               "EMPANELMENT": "Empanelment", "RATE_CONTRACT": "Rate contract", "AMENDMENT": "Amendment",
               "TERMINATION": "Termination", "AGGREGATE_UPDATE": "Roll-up of orders", "ORDER_BOOK_UPDATE": "Order book"}
RULE_TEXT = {"same_document": "the same document was filed more than once",
             "same_text": "the letters say the same",
             "xbrl_copy": "the XBRL copy agrees with the filing",
             "cross_exchange_keys": "BSE and NSE filings agree on value and buyer",
             "revision": "a revised filing replaces the first",
             "press_release_companion": "a press release repeats the order",
             "xbrl_parts": "XBRL copies itemise this filing's total", "reviewer_must": "a reviewer merged them"}
SOURCE_TEXT = {"annexure": "Regulation 30 annexure", "narrative": "letter text", "xbrl": "XBRL", "headline": "headline",
               "words": "amount in words"}


def cr_text(v: float | None) -> str:
    if v is None:
        return ""
    s = f"{v:,.2f}"
    whole, frac = s.split(".")
    digits = whole.replace(",", "")
    if len(digits) > 3:  # Indian grouping: 1,23,456
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([head, *groups, tail]) if head else ",".join([*groups, tail])
    return f"{whole}.{frac}"


def value_text(v: dict) -> str:
    basis, cur = v["basis"], v["currency"] or "INR"
    if basis in (None, "undisclosed") or v["inr_min"] is None:
        return "Not disclosed"
    lo, hi, mid = v["cr_min"], v["cr_max"], v["cr"]
    if basis in ("band", "range"):
        t = f"₹{cr_text(lo)}–{cr_text(hi)} Cr" if hi else f"over ₹{cr_text(lo)} Cr"
        if v["band"]:
            t += f" ({v['band']})"
    elif basis == "over":
        t = f"over ₹{cr_text(lo)} Cr"
    elif basis == "upto":
        t = f"up to ₹{cr_text(hi)} Cr"
    else:
        t = ("≈ " if basis == "approx" else "") + f"₹{cr_text(mid)} Cr"
    if cur != "INR":
        try:
            amt = f"{float(v['amount']):,.0f}"
        except (TypeError, ValueError):
            amt = v["amount"] or ""
        t = f"{cur} {amt} (≈ {t.lstrip('≈ ')})"
    if v["gst"] == "incl":
        t += ", incl. GST"
    return t


def size_band(v: dict) -> str:
    if v["basis"] in (None, "undisclosed") or v["inr_min"] is None:
        return "undisclosed"
    lo, hi = v["cr_min"], v["cr_max"]
    if hi is not None and v["basis"] in ("band", "range"):
        x = (lo + hi) / 2
    else:
        x = v["cr"] if v["cr"] is not None else lo
    for bid, _label, low, high in SIZE_BANDS:
        if x >= low and (high is None or x < high):
            return bid
    return "undisclosed"


def evidence(item: OrderItem | None, field: str) -> str:
    for e in ((item.evidence or {}).get(field) or []) if item else []:
        text = " ".join(str(e.get("text") or "").split())
        if text:
            src = SOURCE_TEXT.get(e.get("source"), e.get("source") or "")
            return (f"{src}: " if src else "") + (text if len(text) <= 260 else text[:259] + "…")
    return ""


def https(url: str | None) -> str:
    return url if url and url.startswith(("https://", "http://")) else ""




def order_rows(s: Session) -> list[dict]:
    f = OrderFilters()  # the app's default view
    rows = []
    tags: dict[int, list[str]] = {}
    for eid, kind, value in s.execute(select(EventTag.event_id, EventTag.kind, EventTag.value)):
        if kind == "scheme":
            tags.setdefault(eid, []).append(value)
    for ev, section in s.execute(f.apply(select(OrderEvent, f.section_col().label("section")))):
        o = order_out(ev, section, f)
        v = o["value"]
        bse = s.get(Announcement, ev.bse_announcement_id) if ev.bse_announcement_id else None
        nse = s.get(Announcement, ev.nse_announcement_id) if ev.nse_announcement_id else None
        prim = s.get(OrderItem, ev.primary_item_id) if ev.primary_item_id else None
        mk = s.get(EventMarket, ev.id)
        linked = section == "government" and ev.ownership == "GOVT_LINKED" and ev.govt_pct is not None
        rows.append({
            "key": ev.key,
            "date": ev.ist_date.isoformat(),
            "company": ev.company_name,
            "buyer": ev.awarder_name if not ev.awarder_undisclosed else (ev.awarder_descriptor or "Not named"),
            "buyer_named": not ev.awarder_undisclosed,
            "buyer_unit": ev.awarder_unit or "",
            "buyer_group": (s.get(Awarder, ev.awarder_id).name if ev.awarder_id else None)
            or (ev.awarder_name if not ev.awarder_undisclosed else ""),
            "section": section,
            "section_label": SECTION_LABEL[section],
            "govt_linked_pct": round(ev.govt_pct, 2) if linked else None,
            "class_inferred": "class_inferred" in o["badges"],
            "place": ev.country if ev.domicile == "INTERNATIONAL" else (ev.state or ""),
            "value_cr": v["cr"],
            "banded": v["basis"] in ("band", "range") and v["inr_min"] is not None,
            "value_low_cr": v["cr_min"] if v["basis"] in ("band", "range") else None,
            "value_high_cr": v["cr_max"] if v["basis"] in ("band", "range") else None,
            "value_text": value_text(v),
            "size_band": size_band(v),
            "stage": STAGE_LABEL.get(ev.stage or "", (ev.stage or "").title()),
            "new_order": bool(ev.counts_as_inflow),
            "sector": ev.sector or "",
            "schemes": ", ".join(sorted(tags.get(ev.id, []))),
            "on_bse": ev.on_bse, "on_nse": ev.on_nse, "xbrl": ev.has_xbrl,
            "filings": ev.n_members,
            "merged_because": RULE_TEXT.get(ev.dedup_rule or "", "") if ev.n_members > 1 else "",
            "first_exchange": ev.first_exchange or "",
            "lag_minutes": round(ev.exchange_lag_s / 60, 1) if ev.exchange_lag_s is not None else None,
            "materiality_pct": round(ev.materiality_pct, 2) if ev.materiality_pct is not None else None,
            "reaction_t0_pct": round(mk.ar_t0 * 100, 2) if mk is not None and mk.ar_t0 is not None else None,
            "received_by": (prim.recipient or "") if prim else "",
            "end_client": ev.end_client or "",
            "bse_url": https(ann_url(bse)) if bse else "",
            "nse_url": https(ann_url(nse)) if nse else "",
            "value_evidence": evidence(prim, "value"),
            "buyer_evidence": evidence(prim, "awarder"),
            "headline": " ".join((ev.headline or "").split())[:300],
        })
    rows.sort(key=lambda r: (r["date"], r["value_cr"] or 0), reverse=True)
    return rows


def coverage_rows(s: Session, n_published: int, eval_summary: str | None = None) -> list[dict]:
    n_ann = s.scalar(select(func.count()).select_from(Announcement))
    n_read = s.scalar(select(func.count()).select_from(Announcement)
                      .where(Announcement.tier.in_(("order", "hint", "generic"))))
    n_items = s.scalar(select(func.count()).select_from(OrderItem))
    n_held = s.scalar(select(func.count()).select_from(OrderItem).where(OrderItem.needs_review.is_(True)))
    n_events = s.scalar(select(func.count()).select_from(OrderEvent))
    n_multi = s.scalar(select(func.count()).select_from(OrderEvent).where(OrderEvent.n_members > 1))
    out = [
        {"metric": "filings_captured", "label": "Filings captured from BSE and NSE", "value": n_ann},
        {"metric": "filings_read", "label": "Filings read (subject could hold an order)", "value": n_read},
        {"metric": "order_items", "label": "Orders found in them", "value": n_items},
        {"metric": "held_items", "label": "Held for a reviewer (value or buyer not confirmed)", "value": n_held},
        {"metric": "accepted_items", "label": "Accepted and published", "value": n_items - n_held},
        {"metric": "events", "label": "Orders after merging copies (all)", "value": n_events},
        {"metric": "merged_events", "label": "Orders filed more than once and merged", "value": n_multi},
        {"metric": "published_orders", "label": "Orders on this page", "value": n_published},
    ]
    if eval_summary:  # "labels=286 confirmed=286 silent_errors=0 ..."
        kv = dict(p.split("=", 1) for p in eval_summary.split() if "=" in p)
        out += [
            {"metric": "labels", "label": "Orders checked by hand against their filings", "value": int(kv["labels"])},
            {"metric": "confirmed", "label": "Of those, published exactly as checked", "value": int(kv["confirmed"])},
            {"metric": "silent_errors", "label": "Published wrongly", "value": int(kv["silent_errors"])},
        ]
    return out


def merge_rows(previous: list[dict], fresh: list[dict], since: date) -> list[dict]:
    """The previous snapshot's orders filed before ``since``, and every order of the fresh window (which
    replaces whatever the previous snapshot had from ``since`` on)."""
    keys = {r["key"] for r in fresh}
    kept = [r for r in previous if r["date"] < since.isoformat() and r["key"] not in keys]
    rows = kept + fresh
    rows.sort(key=lambda r: (r["date"], r["value_cr"] or 0), reverse=True)
    return rows


def write_snapshot(out: Path, rows: list[dict], coverage: list[dict]) -> dict:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    common = [{"label": "dashboard.py", "value": Path(__file__).read_text(), "type": "code", "lang": "python"},
              {"label": "Input", "value": f"the app's database after pipeline {PIPELINE_VERSION}"},
              {"label": "Exported", "value": now}]
    dates = [r["date"] for r in rows]
    out.mkdir(parents=True, exist_ok=True)
    (out / "orders.json").write_text(json.dumps({"rows": rows, "meta": [
        *common, {"label": "Filings dated", "value": f"{min(dates)} to {max(dates)}" if dates else "none"}]},
        ensure_ascii=False, allow_nan=False))
    (out / "coverage.json").write_text(json.dumps({"rows": coverage, "meta": common}, ensure_ascii=False,
                                                  allow_nan=False))
    return {"orders": len(rows), "first": min(dates) if dates else None, "last": max(dates) if dates else None}
