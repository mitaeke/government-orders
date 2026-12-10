"""Reviewer decisions, re-applied on top of the pipeline's output.

A reviewer never edits an extracted item in place.  Each decision is stored as a
:class:`~govorders.db.models.FieldOverride` keyed by the filing and the item's position in it
(``announcement_id``, ``item_index``).  The extract stage re-applies every override after it rebuilds
a filing's items, so decisions survive reprocessing and new pipeline versions.  Undoing a decision
means deleting its row and re-extracting the filing.

Override groups (``FieldOverride.field``):

* filing level (``item_index = -1``):
  ``decision``: ``{"decision": "order" | "not_order"}``.
* item level:
  * ``value``: ``{basis, currency, amount, amount_high, amount_inr_stated, gst, undisclosed_reason}``,
    with amounts in currency units (rupees, dollars);
  * ``awarder``: ``{name, unit, undisclosed, descriptor, end_client, key, class}``.  ``key`` names a
    registry entry; ``class`` is ``{domicile, ownership, subclass, govt_pct}`` for an awarder the
    registry does not know.  The resolve stage applies both;
  * ``stage``: ``{stage, counts_as_inflow}``;
  * ``details``: ``{order_date, recipient, share_pct, period_months, nature}``;
  * ``exclude``: ``{reason}``.  The item is not an order, e.g. a total row or a line about another
    order;
  * ``accept``: ``{fingerprint}``.  The reviewer confirmed the item as it stood.  If a later
    extraction differs, the item goes back to review (``review:changed_since_accept``) instead of
    being published unseen.

An item leaves the review queue only when no review reason is left.  Each group clears the reasons
about its own fields, and ``accept`` clears all of them.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.models import Announcement, FieldOverride, OrderItem
from govorders.pipeline.extract.fields import STAGES, counts_as_inflow

if TYPE_CHECKING:
    from govorders.enrich.fx import FxConverter

FILING_LEVEL = -1
ITEM_GROUPS = ("value", "awarder", "stage", "details", "exclude", "accept")
FILING_GROUPS = ("decision",)
REVIEW_LEVEL = 4  # E4: a reviewer checked the field against the filing
BASES = ("exact", "approx", "range", "band", "upto", "over", "undisclosed")
UNITS = {"units": 1, "thousand": 10**3, "lakh": 10**5, "million": 10**6, "crore": 10**7, "billion": 10**9}
GST = (None, "incl", "excl", "plus")
DOMICILES = ("DOMESTIC", "INTERNATIONAL", "UNKNOWN")
OWNERSHIPS = ("GOVERNMENT", "GOVT_LINKED", "PRIVATE", "UNKNOWN")
# the review reasons each group settles
CLEARS: dict[str, tuple[str, ...]] = {
    "value": ("value:",),
    "awarder": ("awarder:", "class:"),
    "stage": ("stage:",),
    "decision": ("filing:", "direction:"),
}
_CUR_RE = re.compile(r"^[A-Z]{3}$")


class ReviewError(ValueError):
    """A reviewer's input that cannot be applied (bad value, unknown stage, …)."""


# ---------------------------------------------------------------------------------------------
# validation: what the API accepts, normalised to what is stored
# ---------------------------------------------------------------------------------------------
def _dec(v: Any, what: str) -> Decimal:
    try:
        d = Decimal(str(v).replace(",", "").strip())
    except (InvalidOperation, AttributeError) as e:
        raise ReviewError(f"{what}: not a number: {v!r}") from e
    if not d.is_finite() or d <= 0:
        raise ReviewError(f"{what}: must be a positive number")
    return d


def _num_str(d: Decimal) -> str:
    s = format(d.normalize(), "f")
    return s


def normalize_value(p: dict) -> dict:
    basis = p.get("basis")
    if basis not in BASES:
        raise ReviewError(f"value.basis must be one of {BASES}")
    if basis == "undisclosed":
        reason = str(p.get("undisclosed_reason") or "").strip() or "Value not disclosed in the filing"
        return {"basis": "undisclosed", "undisclosed_reason": reason[:300]}
    cur = str(p.get("currency") or "INR").strip().upper()
    if not _CUR_RE.match(cur):
        raise ReviewError("value.currency must be a 3-letter code such as INR or USD")
    unit = p.get("unit") or "units"
    if unit not in UNITS:
        raise ReviewError(f"value.unit must be one of {tuple(UNITS)}")
    mult = UNITS[unit]
    amount = _dec(p.get("amount"), "value.amount") * mult
    out: dict[str, Any] = {"basis": basis, "currency": cur, "amount": _num_str(amount), "amount_high": None}
    if basis in ("range", "band"):
        if p.get("amount_high") in (None, ""):
            raise ReviewError("value.amount_high is required for a range or band")
        hi = _dec(p.get("amount_high"), "value.amount_high") * mult
        if hi <= amount:
            raise ReviewError("value.amount_high must be above value.amount")
        out["amount_high"] = _num_str(hi)
    elif p.get("amount_high") not in (None, ""):
        raise ReviewError("value.amount_high is only for a range or band")
    if p.get("amount_inr_stated") not in (None, ""):
        if cur == "INR":
            raise ReviewError("value.amount_inr_stated is only for a foreign-currency value")
        iu = p.get("inr_stated_unit") or "units"
        if iu not in UNITS:
            raise ReviewError(f"value.inr_stated_unit must be one of {tuple(UNITS)}")
        out["amount_inr_stated"] = _num_str(_dec(p["amount_inr_stated"], "value.amount_inr_stated") * UNITS[iu])
    gst = p.get("gst") or None
    if gst not in GST:
        raise ReviewError(f"value.gst must be one of {GST}")
    out["gst"] = gst
    return out


def _text(v: Any, n: int = 300) -> str | None:
    s = re.sub(r"\s+", " ", str(v or "")).strip()
    return s[:n] or None


def normalize_awarder(p: dict, *, registry_keys: set[str] | None = None) -> dict:
    out: dict[str, Any] = {}
    key = _text(p.get("key"), 120)
    if key is not None:
        if registry_keys is not None and key not in registry_keys:
            raise ReviewError(f"awarder.key: no registry entry {key!r}")
        out["key"] = key
    if p.get("undisclosed"):
        out["undisclosed"] = True
        out["descriptor"] = _text(p.get("descriptor"))
        if key is not None:
            raise ReviewError("awarder: an undisclosed awarder cannot name a registry entry")
    else:
        name = _text(p.get("name"))
        if name is None and key is None:
            raise ReviewError("awarder.name (or a registry key, or undisclosed) is required")
        out["name"] = name
        out["unit"] = _text(p.get("unit"))
    if "end_client" in p:
        out["end_client"] = _text(p.get("end_client"))
    cls = p.get("class")
    if cls:
        if key is not None:
            raise ReviewError("awarder: give a registry key or a class, not both")
        dom, own = cls.get("domicile"), cls.get("ownership")
        if dom not in DOMICILES or own not in OWNERSHIPS:
            raise ReviewError(f"awarder.class needs domicile in {DOMICILES} and ownership in {OWNERSHIPS}")
        c: dict[str, Any] = {"domicile": dom, "ownership": own,
                             "subclass": _text(cls.get("subclass"), 40) or _default_subclass(dom, own)}
        if cls.get("govt_pct") not in (None, ""):
            try:
                pct = float(cls["govt_pct"])
            except (TypeError, ValueError) as e:
                raise ReviewError("awarder.class.govt_pct must be a number") from e
            if not 0 <= pct <= 100:
                raise ReviewError("awarder.class.govt_pct must be between 0 and 100")
            c["govt_pct"] = pct
        for k in ("state", "country"):
            if cls.get(k):
                c[k] = _text(cls[k], 60)
        out["class"] = c
    return out


def _default_subclass(domicile: str, ownership: str) -> str:
    if domicile == "INTERNATIONAL":
        return {"GOVERNMENT": "foreign_govt", "PRIVATE": "foreign_private"}.get(ownership, "unknown")
    return {"GOVERNMENT": "government", "GOVT_LINKED": "govt_company", "PRIVATE": "private_company"}.get(
        ownership, "unknown")


def normalize_stage(p: dict) -> dict:
    stage = p.get("stage")
    if stage not in STAGES:
        raise ReviewError(f"stage must be one of {STAGES}")
    out: dict[str, Any] = {"stage": stage}
    if p.get("counts_as_inflow") is not None:
        out["counts_as_inflow"] = bool(p["counts_as_inflow"])
    return out


def normalize_details(p: dict) -> dict:
    out: dict[str, Any] = {}
    if "order_date" in p:
        v = p.get("order_date")
        if v:
            try:
                out["order_date"] = date.fromisoformat(str(v)[:10]).isoformat()
            except ValueError as e:
                raise ReviewError("details.order_date must be YYYY-MM-DD") from e
        else:
            out["order_date"] = None
    for k in ("recipient", "nature"):
        if k in p:
            out[k] = _text(p.get(k), 500)
    for k, lo, hi in (("share_pct", 0, 100), ("period_months", 0, 600)):
        if k in p:
            v = p.get(k)
            if v in (None, ""):
                out[k] = None
                continue
            try:
                f = float(v)
            except (TypeError, ValueError) as e:
                raise ReviewError(f"details.{k} must be a number") from e
            if not lo < f <= hi:
                raise ReviewError(f"details.{k} must be in ({lo}, {hi}]")
            out[k] = f
    if not out:
        raise ReviewError("details: nothing to change")
    return out


# ---------------------------------------------------------------------------------------------
# applying
# ---------------------------------------------------------------------------------------------
def fingerprint(it: OrderItem) -> dict:
    """The fields a reviewer's *accept* vouches for."""
    return {
        "value": [it.value_basis, it.currency, it.amount, it.amount_high],
        "awarder": [it.awarder_name, bool(it.awarder_undisclosed), it.awarder_descriptor],
        "stage": it.stage,
    }


def load_overrides(session: Session, ann_ids: list[int]) -> dict[int, dict[int, dict[str, FieldOverride]]]:
    """announcement id → item index (−1: the filing) → group → override."""
    out: dict[int, dict[int, dict[str, FieldOverride]]] = defaultdict(lambda: defaultdict(dict))
    if not ann_ids:
        return out
    for ov in session.scalars(select(FieldOverride).where(FieldOverride.announcement_id.in_(ann_ids))):
        out[ov.announcement_id][ov.item_index][ov.field] = ov
    return out


def awarder_overrides(session: Session, ann_ids: list[int] | None = None) -> dict[tuple[int, int], dict]:
    """(announcement id, item index) → the reviewer's awarder decision (for the resolve stage)."""
    q = select(FieldOverride).where(FieldOverride.field == "awarder")
    if ann_ids:
        q = q.where(FieldOverride.announcement_id.in_(ann_ids))
    return {(ov.announcement_id, ov.item_index): (ov.value or {}) for ov in session.scalars(q)}


def apply_overrides(session: Session, a: Announcement, *, fx: FxConverter | None, version: str | None = None) -> bool:
    """Re-apply the reviewer's decisions to a filing whose items were just rebuilt.  Returns True when
    the filing had any override."""
    by_idx = load_overrides(session, [a.id]).get(a.id)
    if not by_idx:
        return False
    # items the pipeline built (an item a reviewer created for a filing the pipeline found no order in
    # is not one of them); applying is idempotent, so this also holds on already-reviewed items
    n_pipeline = sum(1 for it in a.items if not _created_by_review(it))
    filing = by_idx.get(FILING_LEVEL, {})
    dec = filing.get("decision")
    # Item decisions are keyed by position.  If the pipeline now splits the filing differently, a
    # position may name another order: hold the filing for review instead of guessing.
    stale = [ov for idx, g in by_idx.items() if idx != FILING_LEVEL for ov in g.values()
             if (ov.value or {}).get("_n_items", n_pipeline) != n_pipeline]
    if stale and not (dec is not None and (dec.value or {}).get("decision") == "not_order"):
        for it in a.items:
            reasons = list(it.review_reasons or [])
            if "review:items_changed" not in reasons:
                reasons.append("review:items_changed")
            it.review_reasons, it.needs_review = reasons, True
            ev = dict(it.evidence or {})
            ev["_review"] = {"groups": [], "stale": sorted(ov.id for ov in stale)}
            it.evidence = ev
        session.flush()
        return True
    if dec is not None:
        d = (dec.value or {}).get("decision")
        if d == "not_order":
            a.items.clear()
            a.decision, a.decision_kind = "not_order", "review"
            a.decision_reasons = [f"review:not_order:{dec.actor or 'reviewer'}"]
            session.flush()
            return True
        if d == "order":
            if a.decision != "order":
                a.decision_reasons = [f"review:order (was {a.decision}/{a.decision_kind})"][:20]
            a.decision, a.decision_kind = "order", "review"
            if not a.items:
                a.items.append(_blank_item(a, version))
                session.flush()
    excluded: list[OrderItem] = []
    for it in list(a.items):
        groups = by_idx.get(it.item_index, {})
        applied: list[str] = []
        extracted: dict[str, Any] = dict((it.evidence or {}).get("_extracted") or {})
        if "exclude" in groups:
            excluded.append(it)
            continue
        if "value" in groups:
            extracted.setdefault("value", _value_snapshot(it))
            _apply_value(it, groups["value"].value or {}, fx=fx, day=a.ist_date or it.order_date)
            applied.append("value")
        if "awarder" in groups:
            extracted.setdefault("awarder", _awarder_snapshot(it))
            _apply_awarder(it, groups["awarder"].value or {})
            applied.append("awarder")
        if "stage" in groups:
            extracted.setdefault("stage", {"stage": it.stage, "counts_as_inflow": it.counts_as_inflow})
            v = groups["stage"].value or {}
            it.stage = v.get("stage") or it.stage
            it.counts_as_inflow = v.get("counts_as_inflow", counts_as_inflow(it.stage))
            applied.append("stage")
        if "details" in groups:
            v = groups["details"].value or {}
            extracted.setdefault("details", {k: _jsonable(getattr(it, k)) for k in v})
            _apply_details(it, v)
            applied.append("details")
        if dec is not None and (dec.value or {}).get("decision") == "order":
            applied.append("decision")
            if it.direction in (None, "unknown", "outbound"):
                it.direction = "inbound"
        _settle(it, applied, groups, filing, extracted)
    for it in excluded:
        a.items.remove(it)
    if excluded and not a.items:
        a.decision, a.decision_kind = "not_order", "review"
        a.decision_reasons = ["review:all_items_excluded"]
    session.flush()
    return True


def _created_by_review(it: OrderItem) -> bool:
    return bool(((it.evidence or {}).get("_review") or {}).get("created"))


def _blank_item(a: Announcement, version: str | None) -> OrderItem:
    return OrderItem(item_index=0, company_id=a.company_id, is_xbrl=a.is_xbrl, stage=a.stage or "UNKNOWN",
                     counts_as_inflow=counts_as_inflow(a.stage or "UNKNOWN"), direction="inbound",
                     needs_review=True, review_reasons=["value:missing", "awarder:missing"],
                     evidence={"_review": {"created": True}}, version=version)


def _value_snapshot(it: OrderItem) -> dict:
    return {k: _jsonable(getattr(it, k)) for k in (
        "value_basis", "currency", "amount", "amount_high", "amount_inr_stated", "gst", "band", "undisclosed_reason",
        "value_inr_min", "value_inr_max", "value_inr_sort", "fx_rate", "value_level", "value_source")}


def _awarder_snapshot(it: OrderItem) -> dict:
    return {k: getattr(it, k) for k in ("awarder_name", "awarder_unit", "awarder_undisclosed", "awarder_descriptor",
                                        "awarder_level", "end_client")}


def _jsonable(v: Any) -> Any:
    return v.isoformat() if hasattr(v, "isoformat") else v


def _apply_value(it: OrderItem, v: dict, *, fx: FxConverter | None, day: date | None) -> None:
    from govorders.pipeline.extract.assemble import ValueInfo
    from govorders.pipeline.runner import inr_bounds

    basis = v.get("basis")
    if basis == "undisclosed":
        vi = ValueInfo(basis="undisclosed", undisclosed_reason=v.get("undisclosed_reason"))
        currency = None
    else:
        vi = ValueInfo(basis=basis, currency=v.get("currency") or "INR", amount=v.get("amount"),
                       amount_high=v.get("amount_high"), amount_inr_stated=v.get("amount_inr_stated"),
                       gst=v.get("gst"))
        currency = vi.currency
    rate = None
    if currency and currency != "INR" and not vi.amount_inr_stated and fx is not None and day is not None:
        rate = fx.inr_per_unit(currency, day)
    mn, mx, srt = inr_bounds(vi, rate=rate)
    it.value_basis, it.currency, it.amount, it.amount_high = basis, currency, vi.amount, vi.amount_high
    it.amount_inr_stated, it.gst, it.band = vi.amount_inr_stated, vi.gst, None
    it.undisclosed_reason = vi.undisclosed_reason
    it.value_inr_min, it.value_inr_max, it.value_inr_sort = mn, mx, srt
    it.fx_rate = float(rate) if rate else None
    it.value_level, it.value_source = REVIEW_LEVEL, "review"


def _apply_awarder(it: OrderItem, v: dict) -> None:
    if v.get("undisclosed"):
        it.awarder_name, it.awarder_unit = None, None
        it.awarder_undisclosed, it.awarder_descriptor = True, v.get("descriptor")
    else:
        if v.get("name"):
            it.awarder_name = v["name"]
        it.awarder_unit = v.get("unit")
        it.awarder_undisclosed, it.awarder_descriptor = False, None
    if "end_client" in v:
        it.end_client = v.get("end_client")
    it.awarder_level = REVIEW_LEVEL


def _apply_details(it: OrderItem, v: dict) -> None:
    for k, val in v.items():
        if k == "order_date":
            it.order_date = date.fromisoformat(val) if val else None
        elif k in ("recipient", "nature", "share_pct", "period_months"):
            setattr(it, k, val)


def _settle(it: OrderItem, applied: list[str], groups: dict[str, FieldOverride], filing: dict[str, FieldOverride],
            extracted: dict) -> None:
    """Recompute the item's review state after the reviewer's decisions."""
    reasons = list(it.review_reasons or [])
    cleared: list[str] = []
    prefixes = tuple(p for g in applied for p in CLEARS.get(g, ()))
    if prefixes:
        cleared += [r for r in reasons if r.startswith(prefixes)]
        reasons = [r for r in reasons if not r.startswith(prefixes)]
    if "value" in applied and it.currency not in (None, "INR") and it.value_basis != "undisclosed" \
            and it.value_inr_sort is None:
        reasons.append(f"value:no_fx_rate:{it.currency}")
    acc = groups.get("accept")
    if acc is not None:
        want = (acc.value or {}).get("fingerprint")
        if want == _roundtrip(fingerprint(it)):
            cleared += reasons
            reasons = []
            applied.append("accept")
        else:
            reasons.append("review:changed_since_accept")
    every = [*groups.values(), *filing.values()]
    ev = dict(it.evidence or {})
    ev["_review"] = {
        **(ev.get("_review") or {}),
        "groups": sorted(set(applied)),
        "cleared": list(dict.fromkeys(cleared)),
        "by": sorted({o.actor for o in every if o.actor}),
        "at": max((o.at.isoformat() for o in every if o.at), default=None),
        "notes": [o.note for o in every if o.note][:10],
    }
    if extracted:
        ev["_extracted"] = extracted
    it.evidence = ev
    it.review_reasons = list(dict.fromkeys(reasons)) or None
    it.needs_review = bool(reasons)


def _roundtrip(obj: Any) -> Any:
    import json

    return json.loads(json.dumps(obj, default=str))


__all__ = ["BASES", "FILING_LEVEL", "ITEM_GROUPS", "REVIEW_LEVEL", "UNITS", "ReviewError", "apply_overrides",
           "awarder_overrides", "fingerprint", "load_overrides", "normalize_awarder", "normalize_details",
           "normalize_stage", "normalize_value"]
