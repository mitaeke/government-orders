"""One filter builder for every endpoint, so the orders table and the charts always agree.

The dashboard section is computed in SQL from the stored classification and both government
percentages, so the threshold and the financial-investor toggle apply at query time (the same rule as
:func:`govorders.pipeline.resolve.resolver.section_of`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import ColumnElement, and_, case, exists, func, literal, or_, select
from sqlalchemy.orm import aliased
from sqlalchemy.sql import Select

from govorders.db.models import EventTag, OrderEvent

CRORE = 10**7
SECTIONS = ("government", "private", "international", "mixed")
# the two branches of the order book: government buyers and orders under a government scheme or policy
# (whoever the buyer), and every other order
BRANCHES = ("government", "company")
# ₹ crore size bands shown as chips: (id, label, low, high) with high None = open-ended
SIZE_BANDS: tuple[tuple[str, str, float, float | None], ...] = (
    ("lt10", "< ₹10 Cr", 0, 10),
    ("10-50", "₹10–50 Cr", 10, 50),
    ("50-100", "₹50–100 Cr", 50, 100),
    ("100-500", "₹100–500 Cr", 100, 500),
    ("500-1k", "₹500–1,000 Cr", 500, 1000),
    ("1k-5k", "₹1,000–5,000 Cr", 1000, 5000),
    ("gt5k", "> ₹5,000 Cr", 5000, None),
)
BAND_BY_ID = {b[0]: b for b in SIZE_BANDS}
GOVT = ("GOVERNMENT", "GOVT_LINKED")


def section_expr(*, threshold: float, include_fi: bool, end_client: bool = False) -> ColumnElement[str]:
    E = OrderEvent
    pct = E.govt_pct_fi if include_fi else E.govt_pct
    whens = [
        (E.domicile == "INTERNATIONAL", literal("international")),
        (or_(E.domicile.is_(None), E.domicile != "DOMESTIC", E.ownership.is_(None), E.ownership == "UNKNOWN"),
         literal("mixed")),
    ]
    if end_client:  # a private contractor's order for a government end client counts as government
        whens.append((E.end_client_ownership.in_(GOVT), literal("government")))
    whens += [
        (pct.is_not(None), case((or_(pct >= threshold, pct >= 51), literal("government")), else_=literal("private"))),
        (E.ownership.in_(GOVT), literal("government")),
    ]
    return case(*whens, else_=literal("private"))


@dataclass
class OrderFilters:
    section: str | None = None  # government | private | international | mixed (None: all)
    branch: str | None = None  # government (section government, or a scheme tag) | company (the rest)
    subclass: list[str] = field(default_factory=list)
    ownership: list[str] = field(default_factory=list)
    date_from: date | None = None
    date_to: date | None = None
    fy: str | None = None
    value_min_cr: float | None = None
    value_max_cr: float | None = None
    bands: list[str] = field(default_factory=list)
    band_mode: str = "overlap"  # overlap | midpoint (how band / range values meet a size filter)
    include_undisclosed: bool = True
    stages: list[str] = field(default_factory=list)
    inflow_only: bool = False
    exchange: str | None = None  # bse | nse | both | bse_only | nse_only
    company_id: int | None = None
    awarder_id: int | None = None
    state: str | None = None
    country: str | None = None
    sectors: list[str] = field(default_factory=list)  # sector keys ("none" = unclassified)
    schemes: list[str] = field(default_factory=list)  # scheme keys (any of them)
    materiality_min: float | None = None  # order value as % of market cap before the news
    materiality_max: float | None = None
    q: str | None = None
    threshold: float = 24.0
    include_fi: bool = False
    end_client: bool = False
    review: str = "accepted"  # accepted | text (accepted + read from text) | review | all
    include_related: bool = False

    def section_col(self) -> ColumnElement[str]:
        return section_expr(threshold=self.threshold, include_fi=self.include_fi, end_client=self.end_client)

    def government_branch(self) -> ColumnElement[bool]:
        """An order of the Government branch: a government buyer (this threshold), or a government scheme."""
        T = aliased(EventTag)
        scheme = exists().where(T.event_id == OrderEvent.id, T.kind == "scheme")
        return or_(self.section_col() == "government", scheme)

    def _value_ranges(self) -> list[tuple[float, float | None]]:
        ranges: list[tuple[float, float | None]] = []
        for b in self.bands:
            if b in BAND_BY_ID:
                _, _, lo, hi = BAND_BY_ID[b]
                ranges.append((lo, hi))
        if self.value_min_cr is not None or self.value_max_cr is not None:
            ranges.append((self.value_min_cr or 0, self.value_max_cr))
        return ranges

    def conditions(self, *, with_section: bool = True) -> list[ColumnElement[bool]]:
        E = OrderEvent
        conds: list[ColumnElement[bool]] = []
        if with_section and self.section:
            conds.append(self.section_col() == self.section)
        if self.branch == "government":
            conds.append(self.government_branch())
        elif self.branch == "company":
            conds.append(~self.government_branch())
        if self.subclass:
            conds.append(E.subclass.in_(self.subclass))
        if self.ownership:
            conds.append(E.ownership.in_(self.ownership))
        if self.date_from:
            conds.append(E.ist_date >= self.date_from)
        if self.date_to:
            conds.append(E.ist_date <= self.date_to)
        if self.fy:
            conds.append(E.fy == self.fy)
        ranges = self._value_ranges()
        if ranges:
            disclosed = []
            for lo_cr, hi_cr in ranges:
                lo = int(lo_cr * CRORE)
                hi = int(hi_cr * CRORE) if hi_cr is not None else None
                if self.band_mode == "midpoint":
                    c = E.value_inr_sort >= lo
                    if hi is not None:
                        c = and_(c, E.value_inr_sort < hi)
                else:  # the value interval [min, max] overlaps [lo, hi); max None is open-ended
                    c = or_(E.value_inr_max.is_(None), E.value_inr_max >= lo)
                    if hi is not None:
                        c = and_(c, E.value_inr_min < hi)
                    c = and_(E.value_inr_min.is_not(None), c)
                disclosed.append(c)
            value_cond = or_(*disclosed)
            if self.include_undisclosed:
                value_cond = or_(value_cond, E.value_inr_min.is_(None))
            conds.append(value_cond)
        elif not self.include_undisclosed:
            conds.append(E.value_inr_min.is_not(None))
        if self.stages:
            conds.append(E.stage.in_(self.stages))
        if self.inflow_only:
            conds.append(E.counts_as_inflow.is_(True))
        ex = (self.exchange or "").lower()
        if ex == "bse":
            conds.append(E.on_bse.is_(True))
        elif ex == "nse":
            conds.append(E.on_nse.is_(True))
        elif ex == "both":
            conds.append(and_(E.on_bse.is_(True), E.on_nse.is_(True)))
        elif ex == "bse_only":
            conds.append(and_(E.on_bse.is_(True), E.on_nse.is_(False)))
        elif ex == "nse_only":
            conds.append(and_(E.on_nse.is_(True), E.on_bse.is_(False)))
        if self.company_id is not None:
            conds.append(E.company_id == self.company_id)
        if self.awarder_id is not None:
            conds.append(E.awarder_id == self.awarder_id)
        if self.state:
            conds.append(E.state == self.state)
        if self.country:
            conds.append(E.country == self.country)
        if self.sectors:
            named = [x for x in self.sectors if x != "none"]
            parts = [E.sector.in_(named)] if named else []
            if "none" in self.sectors:
                parts.append(E.sector.is_(None))
            conds.append(or_(*parts))
        if self.schemes:
            # an alias of its own: the summary's by-scheme query joins EventTag itself, and an unaliased
            # EXISTS would correlate to that join and lose its FROM clause (a 500 before this)
            T = aliased(EventTag)
            conds.append(exists().where(T.event_id == E.id, T.kind == "scheme", T.value.in_(self.schemes)))
        if self.materiality_min is not None:
            conds.append(E.materiality_pct >= self.materiality_min)
        if self.materiality_max is not None:
            conds.append(E.materiality_pct < self.materiality_max)
        if self.q:
            like = f"%{self.q.lower()}%"
            conds.append(or_(func.lower(E.company_name).like(like), func.lower(E.awarder_name).like(like),
                             func.lower(E.headline).like(like), func.lower(E.awarder_descriptor).like(like)))
        if self.review == "accepted":
            conds.append(E.needs_review.is_(False))
        elif self.review == "text":
            conds.append(or_(E.needs_review.is_(False), E.text_only.is_(True)))
        elif self.review == "review":
            conds.append(E.needs_review.is_(True))
        if not self.include_related:
            conds.append(or_(E.related_party.is_(None), E.related_party.is_(False)))
        return conds

    def apply(self, stmt: Select, *, with_section: bool = True) -> Select:
        conds = self.conditions(with_section=with_section)
        return stmt.where(*conds) if conds else stmt


def fresh_window(newest: date | None, days: int) -> dict:
    """The fresh orders' window: the ``days`` days up to the newest order's day (it moves on with every update,
    so orders roll from fresh into historical by themselves).  Orders before ``from`` are historical."""
    if newest is None:
        return {"days": days, "from": None, "through": None}
    return {"days": days, "from": (newest - timedelta(days=days - 1)).isoformat(), "through": newest.isoformat()}


def history_info(s) -> dict | None:
    """How far the history walk (govorders.history) has gone back, or None when this database has none."""
    from govorders.history import walk_state

    st = walk_state(s)
    if not st:
        return None
    return {"floor": st.get("floor"), "from": st.get("from"), "to": st.get("to"), "complete": bool(st.get("complete")),
            "tiers": st.get("tiers") or []}


def events_query(f: OrderFilters) -> Select:
    return f.apply(select(OrderEvent, f.section_col().label("section")))
