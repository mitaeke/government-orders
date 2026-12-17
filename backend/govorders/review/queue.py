"""What is waiting for a reviewer, and why.

Three queues:

* **orders**: order events held back from the dashboard (``needs_review``), with their reasons;
* **duplicates**: pairs of events the dedup engine thinks may be one order;
* **filings**: filings whose classification was uncertain and yielded no order item, and order
  filings the pipeline could not read.
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from govorders.db.models import Announcement, AuditLog, OrderEvent, OrderItem

# reason family → what the reviewer should check (shown in the queue)
REASON_LABELS: dict[str, str] = {
    "value:missing": "No order value found",
    "value:level_E1": "Value is only a guess (E1)",
    "value:level_E2": "Value read from prose only, not corroborated (E2)",
    "value:no_amount_in_consideration": "The consideration field states no amount",
    "value:multiple_amounts": "Several different amounts: which is the order value?",
    "value:annexure_vs_narrative": "Annexure and letter state different values",
    "value:headline_mismatch": "Exchange headline states a different value",
    "value:headline_total_mismatch": "Headline total differs from the sum of the orders",
    "value:xbrl_mismatch": "XBRL form states a different value",
    "value:only_xbrl": "Value only in the XBRL form",
    "value:annexure_undisclosed_but_xbrl_amount": "Annexure withholds the value, XBRL states one",
    "value:currency_assumed": "Currency not written next to the amount",
    "value:unit_missing": "Amount has no unit (crore? lakh?)",
    "value:words_disagree": "Amount in words disagrees with the digits",
    "value:implausibly_small": "Value under ₹1 lakh",
    "value:exceeds_3x_mcap": "Value over 3× the company's market cap",
    "value:no_fx_rate": "No exchange rate for the currency",
    "value:periodic_per_annum": "Value is per year, not the order total",
    "value:periodic_per_month": "Value is per month, not the order total",
    "value:periodic_per_day": "Value is a day rate, not the order total",
    "awarder:missing": "No awarder found",
    "awarder:level_E2": "Awarder read from prose only (E2)",
    "awarder:level_E1": "Awarder is only a guess (E1)",
    "awarder:undisclosed_level_E2": "Undisclosed awarder inferred from prose (E2)",
    "awarder:implausible_name": "Awarder name looks wrong",
    "awarder:descriptor_unclear": "Awarder description too vague to classify",
    "awarder:noise_in_name": "Awarder name has stray text",
    "awarder:multiple_candidates": "Several possible awarders",
    "awarder:xbrl_mismatch": "XBRL form names a different awarder",
    "awarder:cin_mismatch": "Counterparty CIN belongs to another entity",
    "awarder:annexure_undisclosed_but_named": "Annexure withholds the name, the letter names one",
    "filing:annexure_without_order_rows": "Disclosure annexure without order details: is it an order?",
    "filing:positive_without_direction": "Order language, but who received the order?",
    "direction:outbound": "Looks like an order the company placed",
    "dedup:possible_duplicate": "May be the same order as another event",
    "review:changed_since_accept": "Changed since a reviewer accepted it",
    "review:items_changed": "Filing now splits into a different number of orders",
}
QUEUE_KINDS = ("orders", "duplicates", "filings")
_PREFIX_LABELS = {"value": "Value", "awarder": "Awarder", "filing": "Is it an order?", "direction": "Direction",
                  "dedup": "Duplicate", "review": "Reviewed before", "class": "Classification", "stage": "Stage"}


# An order held only because its value or awarder was read from the filing's prose, rather than from a labelled
# annexure or form (filings before 2023 mostly have none), is shown as "read from text", never as verified, and
# only when what is left is solid: the company filed it as an order (BSE's order category or subject), its stage
# is an order win (not an MoU, L1, rate contract or termination) and it states a value.  Any other doubt (is it
# an order? conflicting amounts, a possible duplicate, a name that looks wrong, no awarder, no value) keeps it
# held: in the live data such filings include registrar changes, EGM notices, land purchases and MoUs.
TEXT_ONLY_REASONS = frozenset({"value:level_E2", "awarder:level_E2", "awarder:undisclosed_level_E2"})


def text_only(needs_review: bool, reasons: list[str] | None, *, filed_as_order: bool, inflow: bool | None) -> bool:
    """Held only because its value or awarder was read from prose, and otherwise solid (see above)."""
    return bool(needs_review and reasons and filed_as_order and inflow
                and all(reason_family(r) in TEXT_ONLY_REASONS for r in reasons))


def reason_family(r: str) -> str:
    """"value:multiple_amounts:5" → "value:multiple_amounts"; "dedup:possible_duplicate:<key>" → ..."""
    parts = r.split(":")
    fam = ":".join(parts[:2])
    if fam.startswith("filing:") and fam not in REASON_LABELS:
        return "filing:other"
    return fam


def reason_label(r: str) -> str:
    fam = reason_family(r)
    if fam in REASON_LABELS:
        return REASON_LABELS[fam]
    head, _, rest = fam.partition(":")
    return f"{_PREFIX_LABELS.get(head, head.title())}: {rest.replace('_', ' ')}" if rest else fam


def _event_entry(ev: OrderEvent) -> dict:
    prov = ev.provenance or {}
    return {
        "key": ev.key, "company_name": ev.company_name, "ist_date": ev.ist_date,
        "first_disseminated_at": ev.first_disseminated_at, "headline": ev.headline,
        "value": {"basis": ev.value_basis, "currency": ev.currency, "amount": ev.amount,
                  "amount_high": ev.amount_high, "inr_sort": ev.value_inr_sort, "level": ev.value_level},
        "awarder_name": ev.awarder_name, "awarder_descriptor": ev.awarder_descriptor,
        "awarder_undisclosed": ev.awarder_undisclosed, "ownership": ev.ownership, "domicile": ev.domicile,
        "stage": ev.stage, "on_bse": ev.on_bse, "on_nse": ev.on_nse, "has_xbrl": ev.has_xbrl,
        "n_members": ev.n_members,
        "reasons": [{"code": r, "family": reason_family(r), "label": reason_label(r)}
                    for r in (ev.review_reasons or [])],
        "possible_duplicates": len(prov.get("possible_duplicates", [])),
    }


def _matches(reasons: list[str] | None, reason: str | None) -> bool:
    if not reason:
        return True
    return any(r == reason or reason_family(r) == reason or r.startswith(reason.rstrip(":") + ":")
               for r in reasons or [])


def review_queue(s: Session, *, kind: str = "orders", reason: str | None = None, q: str | None = None,
                 limit: int = 50, offset: int = 0) -> dict:
    if kind not in QUEUE_KINDS:
        raise ValueError(f"kind must be one of {QUEUE_KINDS}")
    like = f"%{q.strip().lower()}%" if q and q.strip() else None
    if kind == "filings":
        return _filings(s, like=like, limit=limit, offset=offset)
    stmt = select(OrderEvent).where(OrderEvent.needs_review.is_(True))
    if like:
        stmt = stmt.where(or_(func.lower(OrderEvent.company_name).like(like),
                              func.lower(OrderEvent.headline).like(like)))
    events = s.scalars(stmt.order_by(OrderEvent.first_disseminated_at.desc(), OrderEvent.id.desc())).all()
    if kind == "duplicates":
        return _duplicates(s, events, limit=limit, offset=offset)
    rows = [ev for ev in events if _matches(ev.review_reasons, reason)]
    return {"kind": kind, "total": len(rows), "offset": offset,
            "items": [_event_entry(ev) for ev in rows[offset:offset + limit]]}


def _duplicates(s: Session, events: list[OrderEvent], *, limit: int, offset: int) -> dict:
    by_key = {ev.key: ev for ev in events}
    pairs: dict[tuple[str, str], dict] = {}
    for ev in events:
        for d in (ev.provenance or {}).get("possible_duplicates", []):
            other = d.get("event")
            k = tuple(sorted((ev.key, other)))
            if k in pairs:
                continue
            pairs[k] = {"rule": d.get("rule"), "features": d.get("features"), "keys": list(k)}
    missing = {k for p in pairs for k in p if k not in by_key}
    if missing:
        for ev in s.scalars(select(OrderEvent).where(OrderEvent.key.in_(missing))):
            by_key[ev.key] = ev
    out = []
    for (ka, kb), p in pairs.items():
        if ka in by_key and kb in by_key:
            out.append({**p, "a": _event_entry(by_key[ka]), "b": _event_entry(by_key[kb])})
    out.sort(key=lambda p: max(str(p["a"]["first_disseminated_at"]), str(p["b"]["first_disseminated_at"])),
             reverse=True)
    return {"kind": "duplicates", "total": len(out), "offset": offset, "items": out[offset:offset + limit]}


def _filings(s: Session, *, like: str | None, limit: int, offset: int) -> dict:
    no_items = ~exists().where(OrderItem.announcement_id == Announcement.id)
    cond = or_(Announcement.decision == "review",
               (Announcement.status == "error") & Announcement.tier.in_(("order", "hint")))
    stmt = select(Announcement).where(no_items, cond, Announcement.document_id.is_not(None))
    if like:
        stmt = stmt.where(or_(func.lower(Announcement.company_name).like(like),
                              func.lower(Announcement.subject).like(like)))
    total = s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = s.scalars(stmt.order_by(Announcement.disseminated_at.desc(), Announcement.id.desc())
                     .offset(offset).limit(limit)).all()
    from govorders.api.app import ann_url

    return {"kind": "filings", "total": total, "offset": offset, "items": [{
        "announcement_id": a.id, "exchange": a.exchange, "exch_id": a.exch_id, "company_name": a.company_name,
        "ist_date": a.ist_date, "disseminated_at": a.disseminated_at, "subject": a.subject, "headline": a.headline,
        "url": ann_url(a), "is_xbrl": a.is_xbrl, "decision": a.decision, "decision_kind": a.decision_kind,
        "status": a.status, "error": a.error, "reasons": a.decision_reasons or [], "stage": a.stage,
    } for a in rows]}


def review_stats(s: Session) -> dict:
    events = s.execute(select(OrderEvent.key, OrderEvent.review_reasons, OrderEvent.provenance)
                       .where(OrderEvent.needs_review.is_(True))).all()
    fam: Counter = Counter()
    head: Counter = Counter()
    dup_pairs: set[tuple[str, str]] = set()
    for key, reasons, prov in events:
        for f in {reason_family(r) for r in reasons or []}:
            fam[f] += 1
        for h in {r.split(":", 1)[0] for r in reasons or []}:
            head[h] += 1
        for d in (prov or {}).get("possible_duplicates", []):
            dup_pairs.add(tuple(sorted((key, d.get("event")))))
    filings = _filings(s, like=None, limit=0, offset=0)["total"]
    total_events = s.scalar(select(func.count()).select_from(OrderEvent)) or 0
    return {
        "orders": len(events), "events_total": total_events, "duplicates": len(dup_pairs), "filings": filings,
        "by_reason": [{"family": f, "label": reason_label(f), "events": n} for f, n in fam.most_common()],
        "by_kind": [{"kind": h, "label": _PREFIX_LABELS.get(h, h), "events": n} for h, n in head.most_common()],
    }


def audit_log(s: Session, *, limit: int = 100, offset: int = 0) -> dict:
    total = s.scalar(select(func.count()).select_from(AuditLog)) or 0
    rows = s.scalars(select(AuditLog).order_by(AuditLog.at.desc(), AuditLog.id.desc()).offset(offset).limit(limit))
    return {"total": total, "items": [{"id": r.id, "at": r.at, "actor": r.actor, "action": r.action,
                                       "target": r.target, "detail": r.detail} for r in rows]}


__all__ = ["QUEUE_KINDS", "REASON_LABELS", "audit_log", "reason_family", "reason_label", "review_queue",
           "review_stats"]
