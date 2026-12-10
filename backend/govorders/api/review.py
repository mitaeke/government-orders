"""Review API.

Reading the queues is open.  Every write needs the admin token (``Authorization: Bearer <token>``,
set with ``GOVORDERS_ADMIN_TOKEN``); with no token configured, review is read-only.  ``X-Reviewer``
names the person, for the audit log.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable, Iterator
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from govorders.config import get_settings
from govorders.review.overrides import ReviewError
from govorders.review.queue import audit_log, review_queue, review_stats
from govorders.review.service import EXCLUDE_REASONS, NotFound, ReviewService


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ValueIn(_In):
    basis: str = Field(description="exact | approx | range | band | upto | over | undisclosed")
    currency: str | None = "INR"
    unit: str | None = Field(None, description="units | thousand | lakh | million | crore | billion")
    amount: str | float | None = None
    amount_high: str | float | None = None
    amount_inr_stated: str | float | None = None
    inr_stated_unit: str | None = None
    gst: str | None = Field(None, description="incl | excl | plus")
    undisclosed_reason: str | None = None


class AwarderClassIn(_In):
    domicile: str = Field(description="DOMESTIC | INTERNATIONAL | UNKNOWN")
    ownership: str = Field(description="GOVERNMENT | GOVT_LINKED | PRIVATE | UNKNOWN")
    subclass: str | None = None
    govt_pct: float | None = None
    state: str | None = None
    country: str | None = None


class AwarderIn(_In):
    name: str | None = None
    unit: str | None = None
    undisclosed: bool = False
    descriptor: str | None = None
    end_client: str | None = None
    key: str | None = Field(None, description="registry entry, from /api/review/awarders")
    class_: AwarderClassIn | None = Field(None, alias="class")


class StageIn(_In):
    stage: str
    counts_as_inflow: bool | None = None


class DetailsIn(_In):
    order_date: date | None = None
    recipient: str | None = None
    share_pct: float | None = None
    period_months: float | None = None
    nature: str | None = None


class NoteIn(_In):
    note: str | None = Field(None, max_length=1000)


class FixIn(NoteIn):
    value: ValueIn | None = None
    awarder: AwarderIn | None = None
    stage: StageIn | None = None
    details: DetailsIn | None = None
    accept: bool = Field(False, description="also confirm the fields not changed")


class ExcludeIn(NoteIn):
    reason: str = Field("not_order", description=" | ".join(EXCLUDE_REASONS))


class FilingDecisionIn(NoteIn):
    decision: str = Field(description="order | not_order")
    value: ValueIn | None = None
    awarder: AwarderIn | None = None
    stage: StageIn | None = None
    details: DetailsIn | None = None


class LinkIn(NoteIn):
    a: str = Field(description="order key")
    b: str = Field(description="order key")
    same: bool = Field(description="true: one order (merge); false: different orders (never merge)")


def _d(m: BaseModel | None) -> dict | None:
    if m is None:
        return None
    out = m.model_dump(exclude_unset=True, by_alias=True)
    if isinstance(out.get("order_date"), date):
        out["order_date"] = out["order_date"].isoformat()
    return out


def admin_actor(authorization: str | None = Header(None), x_reviewer: str | None = Header(None)) -> str:
    token = get_settings().admin_token
    if not token:
        raise HTTPException(403, "Review is read-only on this server: set GOVORDERS_ADMIN_TOKEN to enable it.")
    given = (authorization or "").removeprefix("Bearer ").strip()
    if not given or not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(401, "Missing or wrong admin token.", headers={"WWW-Authenticate": "Bearer"})
    return (x_reviewer or "admin").strip()[:60] or "admin"


def review_router(db: Callable[[], Iterator[Session]]) -> APIRouter:
    r = APIRouter(prefix="/api/review", tags=["review"])

    def act(s: Session, fn: Callable[[], dict]) -> dict:
        try:
            return fn()
        except ReviewError as e:
            s.rollback()
            raise HTTPException(422, str(e)) from e
        except NotFound as e:
            s.rollback()
            raise HTTPException(404, str(e)) from e
        except Exception:
            s.rollback()
            raise

    # -- reading -------------------------------------------------------------------------------------------
    @r.get("/status")
    def status(authorization: str | None = Header(None)) -> dict:
        token = get_settings().admin_token
        given = (authorization or "").removeprefix("Bearer ").strip()
        return {"enabled": bool(token),
                "authorized": bool(token and given and hmac.compare_digest(given.encode(), token.encode()))}

    @r.get("/stats")
    def stats(s: Session = Depends(db)) -> dict:
        return review_stats(s)

    @r.get("/queue")
    def queue(kind: str = Query("orders", pattern="^(orders|duplicates|filings)$"), reason: str | None = None,
              q: str | None = Query(None, max_length=100), limit: int = Query(50, ge=1, le=200),
              offset: int = Query(0, ge=0), s: Session = Depends(db)) -> dict:
        return review_queue(s, kind=kind, reason=reason, q=q, limit=limit, offset=offset)

    @r.get("/audit")
    def audit(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), s: Session = Depends(db)) -> dict:
        return audit_log(s, limit=limit, offset=offset)

    @r.get("/orders/{key}/decisions")
    def decisions(key: str, s: Session = Depends(db)) -> dict:
        return act(s, lambda: ReviewService(s, actor="-").decisions_for(key))

    @r.get("/awarders")
    def awarders(q: str = Query(..., min_length=2, max_length=100), limit: int = Query(15, ge=1, le=50)) -> dict:
        return {"items": search_registry(q, limit=limit)}

    # -- writing ---------------------------------------------------------------------------------------------
    @r.post("/orders/{key}/accept")
    def accept(key: str, body: NoteIn | None = None, actor: str = Depends(admin_actor),
               s: Session = Depends(db)) -> dict:
        return act(s, lambda: ReviewService(s, actor=actor).accept(key, note=body.note if body else None))

    @r.post("/orders/{key}/fix")
    def fix(key: str, body: FixIn, actor: str = Depends(admin_actor), s: Session = Depends(db)) -> dict:
        return act(s, lambda: ReviewService(s, actor=actor).fix(
            key, value=_d(body.value), awarder=_d(body.awarder), stage=_d(body.stage), details=_d(body.details),
            accept=body.accept, note=body.note))

    @r.post("/orders/{key}/exclude")
    def exclude(key: str, body: ExcludeIn, actor: str = Depends(admin_actor), s: Session = Depends(db)) -> dict:
        return act(s, lambda: ReviewService(s, actor=actor).exclude(key, reason=body.reason, note=body.note))

    @r.post("/filings/{ann_id}/decision")
    def filing_decision(ann_id: int, body: FilingDecisionIn, actor: str = Depends(admin_actor),
                        s: Session = Depends(db)) -> dict:
        return act(s, lambda: ReviewService(s, actor=actor).decide_filing(
            ann_id, body.decision, value=_d(body.value), awarder=_d(body.awarder), stage=_d(body.stage),
            details=_d(body.details), note=body.note))

    @r.post("/links")
    def link(body: LinkIn, actor: str = Depends(admin_actor), s: Session = Depends(db)) -> dict:
        return act(s, lambda: ReviewService(s, actor=actor).link(body.a, body.b, same=body.same, note=body.note))

    @r.delete("/overrides/{override_id}")
    def undo_override(override_id: int, actor: str = Depends(admin_actor), s: Session = Depends(db)) -> dict:
        return act(s, lambda: ReviewService(s, actor=actor).undo_override(override_id))

    @r.delete("/links/{link_id}")
    def undo_link(link_id: int, actor: str = Depends(admin_actor), s: Session = Depends(db)) -> dict:
        return act(s, lambda: ReviewService(s, actor=actor).undo_link(link_id))

    return r


def search_registry(q: str, *, limit: int = 15) -> list[dict[str, Any]]:
    """Registry entries whose name or an alias contains the query (exact alias first)."""
    from govorders.pipeline.resolve.matcher import match_key
    from govorders.pipeline.resolve.ownership import entity_class
    from govorders.pipeline.resolve.registry import default_registry

    reg = default_registry()
    k = match_key(q)
    ql = q.strip().lower()
    scored: list[tuple[int, str]] = []
    for key, e in reg.entries.items():
        names = e.names()
        keys = [match_key(n) for n in names]
        if k and k in keys:
            score = 0
        elif any(n.lower().startswith(ql) for n in names):
            score = 1
        elif any(ql in n.lower() for n in names) or (k and any(k in x for x in keys if x)):
            score = 2
        else:
            continue
        scored.append((score, key))
    scored.sort(key=lambda t: (t[0], len(reg.entries[t[1]].name), t[1]))
    today = date.today()
    out = []
    for _, key in scored[:limit]:
        e = reg.entries[key]
        cls = entity_class(reg, key, today)
        out.append({"key": key, "name": e.name, "kind": e.kind, "domicile": cls.domicile, "ownership": cls.ownership,
                    "subclass": cls.subclass, "govt_pct": cls.govt_pct, "state": e.state, "country": e.country,
                    "aliases": e.aliases[:6], "parent": e.parent})
    return out


__all__ = ["admin_actor", "review_router", "search_registry"]
