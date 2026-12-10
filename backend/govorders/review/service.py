"""Reviewer actions.

Each action validates its input, stores the decision (field overrides or duplicate links) with an
audit record, and brings the affected filings up to date: overrides are applied, the awarders
re-resolved and the corpus re-clustered.  Actions on an order *event* apply to every filing of that
event (the BSE and NSE copies and the XBRL form all describe the same order).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from govorders.config import Settings, get_settings
from govorders.db.models import (
    Announcement,
    AuditLog,
    EventRedirect,
    FieldOverride,
    LinkConstraint,
    OrderEvent,
    OrderEventMember,
    OrderItem,
)
from govorders.review.overrides import (
    FILING_LEVEL,
    ReviewError,
    apply_overrides,
    fingerprint,
    normalize_awarder,
    normalize_details,
    normalize_stage,
    normalize_value,
)

log = logging.getLogger(__name__)

EXCLUDE_REASONS = ("not_order", "outbound", "duplicate_line", "total_row", "other")


class NotFound(LookupError):
    pass


@dataclass
class Member:
    item: OrderItem
    ann: Announcement

    @property
    def ref(self) -> tuple[int, int]:
        return self.ann.id, self.item.item_index


class ReviewService:
    def __init__(self, session: Session, *, actor: str, settings: Settings | None = None) -> None:
        self.s = session
        self.actor = (actor or "reviewer").strip()[:60] or "reviewer"
        self.settings = settings or get_settings()
        self._fx = None

    # -- lookups --------------------------------------------------------------------------------------
    def event(self, key: str) -> OrderEvent:
        ev = self.s.scalar(select(OrderEvent).where(OrderEvent.key == key))
        if ev is None:
            r = self.s.get(EventRedirect, key)
            if r is not None:
                ev = self.s.scalar(select(OrderEvent).where(OrderEvent.key == r.new_key))
        if ev is None:
            raise NotFound(f"no order {key!r}")
        return ev

    def members(self, ev: OrderEvent) -> list[Member]:
        rows = self.s.execute(
            select(OrderItem, Announcement)
            .join(OrderEventMember, OrderEventMember.item_id == OrderItem.id)
            .join(Announcement, Announcement.id == OrderItem.announcement_id)
            .where(OrderEventMember.event_id == ev.id)
            .order_by(Announcement.disseminated_at, OrderItem.item_index)).all()
        return [Member(it, a) for it, a in rows]

    def announcement(self, ann_id: int) -> Announcement:
        a = self.s.get(Announcement, ann_id)
        if a is None:
            raise NotFound(f"no filing {ann_id}")
        return a

    @staticmethod
    def pipeline_items(a: Announcement) -> int:
        return sum(1 for it in a.items if not ((it.evidence or {}).get("_review") or {}).get("created"))

    # -- storing ---------------------------------------------------------------------------------------
    def _audit(self, action: str, target: str, detail: dict | None = None) -> None:
        self.s.add(AuditLog(at=datetime.now().astimezone(), actor=self.actor, action=action, target=target[:120],
                            detail=detail))

    def _put(self, a: Announcement, idx: int, group: str, value: dict, note: str | None) -> FieldOverride:
        if idx != FILING_LEVEL:
            value = {**value, "_n_items": self.pipeline_items(a)}
        ov = self.s.scalar(select(FieldOverride).where(
            FieldOverride.announcement_id == a.id, FieldOverride.item_index == idx, FieldOverride.field == group))
        before = ov.value if ov is not None else None
        if ov is None:
            ov = FieldOverride(announcement_id=a.id, item_index=idx, field=group)
            self.s.add(ov)
        ov.value, ov.note, ov.actor, ov.at = value, (note or None), self.actor, datetime.now().astimezone()
        self._audit(f"override:{group}", f"{a.exchange}:{a.exch_id}#{idx}",
                    {"announcement_id": a.id, "item_index": idx, "before": before, "after": value, "note": note})
        return ov

    # -- actions on an order event ---------------------------------------------------------------------
    def accept(self, key: str, *, note: str | None = None) -> dict:
        """The order is right as shown: every filing's item is confirmed as it stands."""
        ev = self.event(key)
        ms = self.members(ev)
        for m in ms:
            self._put(m.ann, m.item.item_index, "accept", {"fingerprint": _roundtrip(fingerprint(m.item))}, note)
        return self._finish({m.ann.id for m in ms}, anchor=ms[0].ref if ms else None)

    def fix(self, key: str, *, value: dict | None = None, awarder: dict | None = None, stage: dict | None = None,
            details: dict | None = None, accept: bool = False, note: str | None = None) -> dict:
        """Correct fields of the order; with ``accept``, also confirm the rest of it."""
        groups = self._normalize_groups(value=value, awarder=awarder, stage=stage, details=details)
        if not groups and not accept:
            raise ReviewError("nothing to change")
        ev = self.event(key)
        ms = self.members(ev)
        for m in ms:
            for g, v in groups.items():
                self._put(m.ann, m.item.item_index, g, v, note)
        ann_ids = {m.ann.id for m in ms}
        self._apply(ann_ids)
        if accept:
            for m in ms:
                self.s.refresh(m.item)
                self._put(m.ann, m.item.item_index, "accept", {"fingerprint": _roundtrip(fingerprint(m.item))}, note)
        return self._finish(ann_ids, anchor=ms[0].ref if ms else None)

    def exclude(self, key: str, *, reason: str = "not_order", note: str | None = None) -> dict:
        """The event is not an order the company received (a non-order filing, an outbound order, a
        total row): its items are dropped from every filing."""
        if reason not in EXCLUDE_REASONS:
            raise ReviewError(f"reason must be one of {EXCLUDE_REASONS}")
        ev = self.event(key)
        ms = self.members(ev)
        for m in ms:
            self._put(m.ann, m.item.item_index, "exclude", {"reason": reason}, note)
        return self._finish({m.ann.id for m in ms}, anchor=None)

    # -- actions on a filing -----------------------------------------------------------------------------
    def decide_filing(self, ann_id: int, decision: str, *, value: dict | None = None, awarder: dict | None = None,
                      stage: dict | None = None, details: dict | None = None, note: str | None = None) -> dict:
        """Whether a filing is an order at all.  "order" on a filing the pipeline found no order in
        creates its item from the fields given."""
        if decision not in ("order", "not_order"):
            raise ReviewError("decision must be order or not_order")
        a = self.announcement(ann_id)
        groups = self._normalize_groups(value=value, awarder=awarder, stage=stage, details=details)
        if decision == "not_order" and groups:
            raise ReviewError("a filing that is not an order takes no fields")
        if decision == "order" and groups and self.pipeline_items(a) > 1:
            raise ReviewError("this filing has several orders: correct them one by one")
        self._put(a, FILING_LEVEL, "decision", {"decision": decision}, note)
        if decision == "order" and groups:
            for g, v in groups.items():
                self._put(a, 0, g, v, note)
        return self._finish({a.id}, anchor=(a.id, 0) if decision == "order" else None)

    # -- duplicates ------------------------------------------------------------------------------------------
    def link(self, key_a: str, key_b: str, *, same: bool, note: str | None = None) -> dict:
        """Two events are the same order (merge them) or different orders (never merge them)."""
        ea, eb = self.event(key_a), self.event(key_b)
        if ea.id == eb.id:
            raise ReviewError("that is one order already")
        ma, mb = self.members(ea), self.members(eb)
        if not ma or not mb:
            raise ReviewError("an order with no filings")
        pairs = [(ma[0], mb[0])] if same else [(x, y) for x in ma for y in mb]
        kind = "must" if same else "cannot"
        for x, y in pairs:
            (a1, i1), (a2, i2) = sorted((x.ref, y.ref))
            lc = self.s.scalar(select(LinkConstraint).where(
                LinkConstraint.ann_a == a1, LinkConstraint.idx_a == i1,
                LinkConstraint.ann_b == a2, LinkConstraint.idx_b == i2))
            if lc is None:
                lc = LinkConstraint(ann_a=a1, idx_a=i1, ann_b=a2, idx_b=i2)
                self.s.add(lc)
            lc.kind, lc.note, lc.actor, lc.at = kind, note or None, self.actor, datetime.now().astimezone()
        self._audit(f"link:{kind}", f"{ea.key}~{eb.key}",
                    {"a": ea.key, "b": eb.key, "pairs": [[x.ref, y.ref] for x, y in pairs], "note": note})
        return self._finish(set(), anchor=ma[0].ref)

    # -- undo -------------------------------------------------------------------------------------------------
    def undo_override(self, override_id: int, *, note: str | None = None) -> dict:
        ov = self.s.get(FieldOverride, override_id)
        if ov is None:
            raise NotFound(f"no decision {override_id}")
        a = self.announcement(ov.announcement_id)
        self._audit(f"undo:{ov.field}", f"{a.exchange}:{a.exch_id}#{ov.item_index}",
                    {"announcement_id": a.id, "item_index": ov.item_index, "before": ov.value, "note": note})
        self.s.delete(ov)
        self.s.flush()
        return self._finish({a.id}, reextract=True, anchor=(a.id, max(ov.item_index, 0)))

    def undo_link(self, link_id: int, *, note: str | None = None) -> dict:
        lc = self.s.get(LinkConstraint, link_id)
        if lc is None:
            raise NotFound(f"no link {link_id}")
        self._audit(f"unlink:{lc.kind}", f"{lc.ann_a}#{lc.idx_a}~{lc.ann_b}#{lc.idx_b}",
                    {"kind": lc.kind, "a": [lc.ann_a, lc.idx_a], "b": [lc.ann_b, lc.idx_b], "note": note})
        anchor = (lc.ann_a, lc.idx_a)
        self.s.delete(lc)
        self.s.flush()
        return self._finish(set(), anchor=anchor)

    # -- decisions on record -------------------------------------------------------------------------------
    def decisions_for(self, key: str) -> dict:
        ev = self.event(key)
        ms = self.members(ev)
        ann_ids = sorted({m.ann.id for m in ms})
        ovs = self.s.scalars(select(FieldOverride).where(FieldOverride.announcement_id.in_(ann_ids))
                             .order_by(FieldOverride.at)).all() if ann_ids else []
        refs = {m.ref for m in ms}
        links = self.s.scalars(select(LinkConstraint).where(or_(
            LinkConstraint.ann_a.in_(ann_ids), LinkConstraint.ann_b.in_(ann_ids)))).all() if ann_ids else []
        return {
            "overrides": [override_out(o) for o in ovs],
            "links": [link_out(lc) for lc in links if (lc.ann_a, lc.idx_a) in refs or (lc.ann_b, lc.idx_b) in refs],
        }

    # -- internals ---------------------------------------------------------------------------------------
    def _normalize_groups(self, *, value, awarder, stage, details) -> dict[str, dict]:
        out: dict[str, dict] = {}
        if value:
            out["value"] = normalize_value(value)
        if awarder:
            from govorders.pipeline.resolve.registry import default_registry

            out["awarder"] = normalize_awarder(awarder, registry_keys=set(default_registry().entries))
        if stage:
            out["stage"] = normalize_stage(stage)
        if details:
            out["details"] = normalize_details(details)
        return out

    @property
    def fx(self):
        if self._fx is None:
            from govorders.enrich.fx import FxConverter
            from govorders.sources.http import PoliteClient

            self._fx = FxConverter(self.s, PoliteClient(self.settings))
        return self._fx

    def _apply(self, ann_ids: set[int], *, reextract: bool = False) -> None:
        from govorders.pipeline.runner import PIPELINE_VERSION, ExtractStage, RunStats

        self.s.flush()
        stage = ExtractStage(self.s, self.settings.corpus_dir, fx=self.fx, ocr=self.settings.enable_ocr,
                             tesseract_cmd=self.settings.tesseract_cmd) if reextract else None
        for aid in sorted(ann_ids):
            a = self.announcement(aid)
            if stage is not None:
                stage.process(a, RunStats())
            else:
                apply_overrides(self.s, a, fx=self.fx, version=PIPELINE_VERSION)
        self.s.flush()

    def _finish(self, ann_ids: set[int], *, reextract: bool = False, anchor: tuple[int, int] | None) -> dict:
        from govorders.pipeline.dedup.stage import DedupStage
        from govorders.pipeline.resolve.resolver import ResolveStage

        t0 = time.monotonic()
        if ann_ids:
            self._apply(ann_ids, reextract=reextract)
            ResolveStage(self.s, threshold=self.settings.govt_threshold_pct).run(ids=sorted(ann_ids))
        stats = DedupStage(self.s).run()  # commits
        out: dict[str, Any] = {"ok": True, "seconds": round(time.monotonic() - t0, 2), "events": stats.events}
        if anchor is not None:
            ev = self.s.scalar(select(OrderEvent).join(OrderEventMember, OrderEventMember.event_id == OrderEvent.id)
                               .join(OrderItem, OrderItem.id == OrderEventMember.item_id)
                               .where(OrderItem.announcement_id == anchor[0], OrderItem.item_index == anchor[1]))
            out["key"] = ev.key if ev is not None else None
            out["needs_review"] = ev.needs_review if ev is not None else None
        return out


def override_out(o: FieldOverride) -> dict:
    v = {k: x for k, x in (o.value or {}).items() if not k.startswith("_")}
    return {"id": o.id, "announcement_id": o.announcement_id, "item_index": o.item_index, "group": o.field,
            "value": v, "note": o.note, "actor": o.actor, "at": o.at}


def link_out(lc: LinkConstraint) -> dict:
    return {"id": lc.id, "kind": lc.kind, "a": [lc.ann_a, lc.idx_a], "b": [lc.ann_b, lc.idx_b], "note": lc.note,
            "actor": lc.actor, "at": lc.at}


def _roundtrip(obj: Any) -> Any:
    import json

    return json.loads(json.dumps(obj, default=str))


def purge_dangling(session: Session) -> int:
    """Remove links whose filings are gone (e.g. a filing deleted from the corpus)."""
    ids = select(Announcement.id)
    res = session.execute(delete(LinkConstraint).where(or_(LinkConstraint.ann_a.not_in(ids),
                                                           LinkConstraint.ann_b.not_in(ids))))
    return res.rowcount or 0


__all__ = ["EXCLUDE_REASONS", "NotFound", "ReviewError", "ReviewService", "link_out", "override_out",
           "purge_dangling"]
