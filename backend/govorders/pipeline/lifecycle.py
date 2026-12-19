"""Order threads: the filings that disclose one order over time, so its value counts once.

A company often discloses one order several times: the L1 (lowest bidder) status, then the Letter of Award, then
the contract or work order; or the same award again, "in continuation to our intimation dated 17 August", or as a
"revised announcement with additional details".  Deduplication merges copies of one *filing* (BSE and NSE, the
XBRL copy); a thread links different filings of one *order*.  Two filings are linked when

- the later moves the order forward (L1 → LOI → LOA → contract / work order / PO) with the same buyer and a value
  within 2%, inside 180 days; or
- the later refers back to the earlier one's date ("our intimation dated September 2") with the same value; or
- the later calls itself a revised announcement, with the same buyer and value, within 30 days.

Equal values alone never link: companies receive repeat orders of the same size from the same buyer (lab-grown
diamond exporters, monthly supply orders), and those are separate orders; so are an additional order and an
amendment, which bring a value of their own.  A cancellation ("the contract has been
terminated") that names the buyer and the value, or refers back to the order's date, marks that order cancelled.

In a thread the value counts as order inflow once, on the earliest award that is not held for review; the other
filings keep their own reading and say which filing the order was counted on.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from dateutil import parser as dateparser
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.models import Announcement, OrderEvent
from govorders.pipeline.extract.assemble import names_agree

WINDOW = timedelta(days=180)
REVISED_WINDOW = timedelta(days=30)
VALUE_TOLERANCE = 0.02
STAGE_RANK = {"L1": 0, "LOI": 1, "LOA": 2, "WORK_ORDER": 3, "PO": 3, "CONTRACT": 3}
INFLOW_STAGES = {"LOA", "LOI", "WORK_ORDER", "PO", "CONTRACT", "ADDITIONAL"}
NEW_VALUE_STAGES = {"ADDITIONAL", "AMENDMENT"}

_BACK_RE = re.compile(r"\b(?:in\s+continuation\s+(?:to|of|with)|further\s+to|with\s+reference\s+to|in\s+reference\s+to|"
                      r"in\s+furtherance\s+(?:to|of)|referring\s+to|pursuant\s+to)\s+(?:our|the\s+company'?s?|its)\s+"
                      r"(?:earlier\s+|previous\s+|prior\s+)?(?:intimations?|disclosures?|letters?|announcements?|"
                      r"communications?|filings?|press\s+releases?)\b(?P<rest>.{0,120})", re.I | re.S)
_DATED_RE = re.compile(r"\b(?:dated|dt\.?|on)\s+(?P<d>(?:\d{1,2}(?:st|nd|rd|th)?[\s./-]+\w+[\s./-]*(?:,?\s*\d{2,4})?)|"
                       r"(?:[a-z]+\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s*\d{4})?))", re.I)
_REVISED_RE = re.compile(r"\b(?:revised\s+(?:announcement|intimation|disclosure|filing)|corrigendum|"
                         r"revision\s+(?:to|of|in)\s+(?:our|the)\s+(?:earlier\s+)?(?:announcement|intimation|disclosure))\b",
                         re.I)


@dataclass
class _Ev:
    ev: OrderEvent
    text: str  # headline and subject, where a filing refers back

    @property
    def day(self) -> date:
        return self.ev.ist_date


def referred_dates(text: str, around: date) -> list[date]:
    """The dates a filing's back-reference cites ("in continuation to our intimation dated August 17th, 2026")."""
    out: list[date] = []
    for m in _BACK_RE.finditer(text or ""):
        for d in _DATED_RE.finditer(m.group("rest")):
            raw = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", d.group("d")).strip(" ,.")
            try:
                got = dateparser.parse(raw, dayfirst=True, fuzzy=True,
                                       default=datetime(around.year, 1, 1)).date()
            except (ValueError, OverflowError):
                continue
            if got > around:  # "September 2" in a January filing is last year's
                got = got.replace(year=got.year - 1)
            if timedelta(0) <= around - got <= WINDOW:
                out.append(got)
    return out


def _same_buyer(a: OrderEvent, b: OrderEvent) -> bool:
    if a.awarder_id is not None and a.awarder_id == b.awarder_id:
        return True
    return bool(a.awarder_name and b.awarder_name and names_agree(a.awarder_name, b.awarder_name))


def _same_value(a: OrderEvent, b: OrderEvent) -> bool:
    if a.currency and a.currency == b.currency and a.amount and b.amount:
        x, y = float(a.amount), float(b.amount)
    elif a.value_inr_sort and b.value_inr_sort:
        x, y = float(a.value_inr_sort), float(b.value_inr_sort)
    else:
        return False
    return x > 0 and y > 0 and abs(x - y) <= VALUE_TOLERANCE * max(x, y)


def link_rule(a: _Ev, b: _Ev) -> str | None:
    """Why the later filing ``b`` continues the earlier ``a`` (one order), or None."""
    if a.ev.company_id != b.ev.company_id or not (timedelta(0) <= b.day - a.day <= WINDOW) or a.ev is b.ev:
        return None
    if (b.ev.stage or "") in NEW_VALUE_STAGES:  # an additional order or an amendment brings its own value
        return None
    buyer, value = _same_buyer(a.ev, b.ev), _same_value(a.ev, b.ev)
    ra, rb = STAGE_RANK.get(a.ev.stage or ""), STAGE_RANK.get(b.ev.stage or "")
    if ra is not None and rb is not None and rb > ra and buyer and value:
        return "progression"
    if value and any(abs((d - a.day).days) <= 1 for d in referred_dates(b.text, b.day)):
        return "refers_back"
    if _REVISED_RE.search(b.text) and buyer and value and b.day - a.day <= REVISED_WINDOW:
        return "revised"
    return None


def cancels(a: _Ev, t: _Ev) -> bool:
    """The cancellation ``t`` is of the order ``a``: the same buyer with its value or its date."""
    if a.ev.company_id != t.ev.company_id or not (timedelta(0) <= t.day - a.day <= timedelta(days=730)):
        return False
    if not _same_buyer(a.ev, t.ev):
        return False
    return _same_value(a.ev, t.ev) or any(abs((d - a.day).days) <= 1 for d in referred_dates(t.text, t.day))


@dataclass
class ThreadStats:
    threads: int = 0
    linked: int = 0  # filings in a thread after its first
    follow_ups: int = 0  # filings whose value is no longer counted again
    cancelled: int = 0
    by_rule: dict | None = None

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _order(e: _Ev) -> tuple:
    return e.day, e.ev.first_disseminated_at or datetime.min, e.ev.key


def link_threads(session: Session, events: list[OrderEvent] | None = None) -> ThreadStats:
    """Set ``thread_key``, ``thread_role`` and ``first_disclosure`` on order events, and count each thread's value
    once (``counts_as_inflow``).  Deterministic: events are taken in date order."""
    evs = events if events is not None else list(session.scalars(select(OrderEvent)))
    subjects = {}
    ann_ids = {e.bse_announcement_id or e.nse_announcement_id for e in evs} - {None}
    if ann_ids:
        for aid, subj in session.execute(select(Announcement.id, Announcement.subject).where(Announcement.id.in_(ann_ids))):
            subjects[aid] = subj or ""
    items = [_Ev(e, f"{e.headline or ''} {subjects.get(e.bse_announcement_id or e.nse_announcement_id, '')}")
             for e in evs]
    for x in items:
        x.ev.thread_key = x.ev.thread_role = x.ev.first_disclosure = None
    by_company: dict[int, list[_Ev]] = defaultdict(list)
    for x in items:
        if x.ev.company_id is not None and x.ev.ist_date is not None:
            by_company[x.ev.company_id].append(x)
    st = ThreadStats(by_rule={})
    for group in by_company.values():
        group.sort(key=_order)
        parent = list(range(len(group)))

        def find(i: int, parent: list[int] = parent) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for j, b in enumerate(group):
            if b.ev.stage == "TERMINATION":
                continue
            for i in range(j - 1, -1, -1):
                a = group[i]
                if b.day - a.day > WINDOW:
                    break
                if a.ev.stage == "TERMINATION":
                    continue
                rule = link_rule(a, b)
                if rule:
                    parent[find(j)] = find(i)
                    st.by_rule[rule] = st.by_rule.get(rule, 0) + 1
                    break  # one link back is enough: the thread forms through it
        threads: dict[int, list[_Ev]] = defaultdict(list)
        for i, x in enumerate(group):
            if x.ev.stage != "TERMINATION":
                threads[find(i)].append(x)
        for members in threads.values():
            if len(members) < 2:
                continue
            members.sort(key=_order)
            st.threads += 1
            st.linked += len(members) - 1
            first = members[0]
            inflow = [m for m in members if m.ev.counts_as_inflow and (m.ev.stage or "") in INFLOW_STAGES]
            counted = next((m for m in inflow if not m.ev.needs_review), inflow[0] if inflow else None)
            for m in members:
                m.ev.thread_key, m.ev.first_disclosure = first.ev.key, first.day
                if m is counted:
                    m.ev.thread_role = "counted"
                elif counted is None:
                    m.ev.thread_role = "first" if m is first else "follow_up"  # no award yet (two L1 filings)
                elif _order(m) < _order(counted) and STAGE_RANK.get(m.ev.stage or "", 9) < STAGE_RANK.get(
                        counted.ev.stage or "", 9):
                    m.ev.thread_role = "precursor"  # an L1 or LOI before the award
                else:
                    m.ev.thread_role = "follow_up"
                if m is not counted and m.ev.counts_as_inflow and counted is not None:
                    m.ev.counts_as_inflow = False  # counted once, on the counted filing
                    st.follow_ups += 1
        # cancellations: the latest order before it that they name
        for t in group:
            if t.ev.stage != "TERMINATION":
                continue
            target = next((a for a in reversed(group) if a is not t and a.ev.stage != "TERMINATION"
                           and _order(a) < _order(t) and cancels(a, t)), None)
            if target is None:
                continue
            key = target.ev.thread_key or target.ev.key
            for m in group:
                if (m.ev.thread_key or m.ev.key) == key and m.ev.stage != "TERMINATION":
                    m.ev.thread_role = "cancelled"
                    m.ev.thread_key = m.ev.thread_key or key
                    m.ev.first_disclosure = m.ev.first_disclosure or target.day
                    m.ev.counts_as_inflow = False
            t.ev.thread_key, t.ev.thread_role = key, "cancellation"
            t.ev.first_disclosure = target.ev.first_disclosure or target.day
            st.cancelled += 1
    return st


__all__ = ["ThreadStats", "cancels", "link_rule", "link_threads", "referred_dates"]
