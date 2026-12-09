"""Government ownership of a registry entity on a date, and the class that follows from it.

Rules (see the plan, section 5):

* Departments, ministries, statutory and autonomous bodies, local bodies, PSU banks and insurers are
  government by type (100%).
* A company's share is computed from its holdings active on the date.  A holder that is itself
  government-controlled (51% or more) counts in full — a CPSE's promoter stake is a government stake;
  a holder that is not controlled counts in proportion (``pct × holder's share / 100``), which is how
  Navi Mumbai airport gets 26 + 0.74 × 26 = 45.24%.
* Government companies by kind (CPSE, SPSE, government JV) without recorded holdings are taken as
  government-controlled.
* Portfolio stakes of financial investors (LIC, banks, insurers, mutual funds) count only in the
  ``pct_fi`` figure; foreign sovereign stakes never count as Indian government and are tracked apart.
* 51% or more → GOVERNMENT; the threshold (default 24%) up to 51% → GOVT_LINKED; else PRIVATE.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from govorders.pipeline.resolve.registry import FOREIGN_KINDS, GOVT_BY_TYPE, GOVT_COMPANY_KINDS, Registry

CONTROL_PCT = 51.0
DEFAULT_THRESHOLD = 24.0

_SUBCLASS_BY_KIND = {"central_govt": "central_govt", "state_govt": "state_govt", "statutory": "statutory_body",
                     "autonomous": "autonomous_body", "local_body": "local_body", "psu_bank": "psu_bank",
                     "psu_insurer": "psu_insurer", "foreign_govt": "foreign_govt", "multilateral": "multilateral",
                     "cooperative": "cooperative", "non_profit": "non_profit"}


@dataclass
class GovtShare:
    pct: float  # Indian governments' share, financial-investor portfolio stakes excluded
    pct_fi: float  # the same with those stakes included
    foreign_pct: float  # foreign states' share (look-through)
    basis: str  # type | holdings | kind_default | none
    verified: bool  # every holding used is marked verified
    path: list[str] = field(default_factory=list)  # how the figure was reached, for the evidence view


@dataclass
class EntityClass:
    domicile: str
    ownership: str
    subclass: str
    govt_pct: float | None
    govt_pct_fi: float | None
    basis: str
    verified: bool
    path: list[str] = field(default_factory=list)


def govt_share(reg: Registry, key: str, on: date, *, _stack: tuple[str, ...] = ()) -> GovtShare:
    e = reg.entries[key]
    if e.kind in GOVT_BY_TYPE:
        return GovtShare(100.0, 100.0, 0.0, "type", True, [f"{e.name}: government by type ({e.kind})"])
    if e.kind in ("foreign_govt", "multilateral"):
        return GovtShare(0.0, 0.0, 100.0, "type", True, [f"{e.name}: foreign government by type ({e.kind})"])
    active = [h for h in e.holdings if h.active(on)]
    if not active:
        if e.kind in GOVT_COMPANY_KINDS:
            return GovtShare(100.0, 100.0, 0.0, "kind_default", e.verified, [f"{e.name}: {e.kind}, no holdings recorded"])
        if e.kind == "foreign_soe":
            return GovtShare(0.0, 0.0, 100.0, "kind_default", e.verified, [f"{e.name}: foreign state-owned"])
        return GovtShare(0.0, 0.0, 0.0, "none", e.verified, [])
    pct = pct_fi = foreign = 0.0
    verified = True
    path: list[str] = []
    for h in active:
        verified = verified and h.verified
        if h.holder_key:
            if h.holder_key in _stack or h.holder_key == key:
                path.append(f"{h.holder_name} {h.pct:g}%: ownership cycle, ignored")
                continue
            sub = govt_share(reg, h.holder_key, on, _stack=(*_stack, key))
            verified = verified and sub.verified
            if h.kind == "private":
                path.append(f"{h.holder_name} {h.pct:g}%: private")
                continue
            if h.kind == "foreign_sovereign":
                foreign += h.pct
                path.append(f"{h.holder_name} {h.pct:g}%: foreign sovereign")
                continue
            full = sub.pct >= CONTROL_PCT
            part = h.pct if full else h.pct * sub.pct / 100
            full_fi = sub.pct_fi >= CONTROL_PCT
            part_fi = h.pct if full_fi else h.pct * sub.pct_fi / 100
            foreign += h.pct if sub.foreign_pct >= CONTROL_PCT else h.pct * sub.foreign_pct / 100
            if h.kind == "fi_portfolio":
                pct_fi += part_fi
                path.append(f"{h.holder_name} {h.pct:g}%: financial investor's portfolio stake (counted only with the toggle)")
                continue
            pct += part
            pct_fi += part_fi
            how = "held in full (government-controlled holder)" if full else f"{sub.pct:.2f}% of it is government"
            path.append(f"{h.holder_name} {h.pct:g}% → {part:.2f}%: {how}")
        else:
            if h.kind in ("central_govt", "state_govt", "govt_entity"):
                pct += h.pct
                pct_fi += h.pct
                path.append(f"{h.holder_name} {h.pct:g}%: government")
            elif h.kind == "fi_portfolio":
                pct_fi += h.pct
                path.append(f"{h.holder_name} {h.pct:g}%: financial investor's portfolio stake (counted only with the toggle)")
            elif h.kind == "foreign_sovereign":
                foreign += h.pct
                path.append(f"{h.holder_name} {h.pct:g}%: foreign sovereign")
            else:
                path.append(f"{h.holder_name} {h.pct:g}%: private")
    return GovtShare(min(pct, 100.0), min(pct_fi, 100.0), min(foreign, 100.0), "holdings", verified, path)


def ownership_for(pct: float, threshold: float = DEFAULT_THRESHOLD) -> str:
    if pct >= CONTROL_PCT:
        return "GOVERNMENT"
    if pct >= threshold:
        return "GOVT_LINKED"
    return "PRIVATE"


def entity_class(reg: Registry, key: str, on: date | None = None, *, threshold: float = DEFAULT_THRESHOLD) -> EntityClass:
    """Domicile, ownership and subclass of a registry entry on a date."""
    on = on or date.today()
    e = reg.entries[key]
    share = govt_share(reg, key, on)
    dom = e.domicile
    if e.kind in GOVT_BY_TYPE:
        if e.kind in ("ministry", "department", "armed_force", "police"):
            sub = "state_govt" if reg.state_umbrella(key) else "central_govt"
        else:
            sub = _SUBCLASS_BY_KIND[e.kind]
        cls = EntityClass(dom, "GOVERNMENT", sub, 100.0, 100.0, "type", True, share.path)
    elif e.kind in FOREIGN_KINDS:
        if e.kind in ("foreign_govt", "multilateral"):
            own, sub = "GOVERNMENT", _SUBCLASS_BY_KIND[e.kind]
        elif share.foreign_pct >= CONTROL_PCT or (e.kind == "foreign_soe" and share.basis != "holdings"):
            own, sub = "GOVERNMENT", "foreign_soe"
        else:
            own, sub = "PRIVATE", "foreign_private"
        cls = EntityClass("INTERNATIONAL", own, sub, None, None, share.basis, share.verified, share.path)
    elif e.kind in ("cooperative", "non_profit"):
        cls = EntityClass(dom, "UNKNOWN", e.kind, None, None, "type", e.verified, [])
    else:  # cpse | spse | govt_jv | company
        if dom == "INTERNATIONAL":
            own = "GOVERNMENT" if share.foreign_pct >= CONTROL_PCT else "PRIVATE"
            cls = EntityClass(dom, own, "foreign_soe" if own == "GOVERNMENT" else "foreign_private", None, None,
                              share.basis, share.verified, share.path)
        else:
            own = ownership_for(share.pct, threshold)
            if own == "GOVERNMENT":
                sub = e.kind if e.kind in GOVT_COMPANY_KINDS else "govt_company"
            elif own == "GOVT_LINKED":
                sub = "govt_linked"
            else:
                sub = "private_company"
            cls = EntityClass(dom, own, sub, round(share.pct, 2), round(share.pct_fi, 2), share.basis,
                              share.verified, share.path)
    if e.ownership:  # explicit override in the registry (e.g. a co-operative bank → PRIVATE)
        cls.ownership = e.ownership
    return cls


__all__ = ["CONTROL_PCT", "DEFAULT_THRESHOLD", "EntityClass", "GovtShare", "entity_class", "govt_share", "ownership_for"]
