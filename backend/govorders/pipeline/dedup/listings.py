"""Matching NSE's daily announcements file (the PR bundle) to BSE-only events.

The daily file gives each NSE filing's subject and a one-line description, but no document and no
time, so a row can only be matched to an event by company and day — and, where the description is
specific, by what it says.  These rules decide how a row fits an event and share a day's rows among a
company's events without guessing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from govorders.db.models import Announcement, OrderEvent
from govorders.pipeline.extract.amounts import find_amounts
from govorders.sources.nse import subject_is_xbrl
from govorders.util.names import norm_name

AGREES, BARE, NO_FIT = 2, 1, 0
_TOLERANCE = Decimal("0.03")
# words that every order filing shares: they say nothing about which order a row is
_STOP = frozenset((
    "the", "and", "for", "from", "with", "has", "have", "had", "been", "this", "that", "its", "our",
    "their", "was", "are", "into", "upon", "under", "over", "per", "via", "order", "orders", "contract",
    "contracts", "bagging", "receiving", "receipt", "received", "receive", "receives", "awarding", "award",
    "awards", "awarded", "secures", "secured", "wins", "won", "bags", "bagged", "informed", "inform",
    "exchange", "exchanges", "limited", "ltd", "company", "companies", "regulation", "regulations", "reg",
    "announcement", "intimation", "intimations", "disclosure", "lodr", "sebi", "pursuant", "press",
    "release", "media", "dated", "titled", "about", "regarding", "general", "updates", "update", "para",
    "sub", "letter", "enclosed", "please", "find", "herewith", "attached", "copy", "new", "worth", "value",
    "valued", "crore", "crores", "lakh", "lakhs", "rupees", "inr", "usd", "million", "billion", "approx",
    "approximately", "nearly"
))
_WORD_RE = re.compile(r"[a-z][a-z0-9]{2,}")
_PAREN_RE = re.compile(r"\(([A-Za-z][A-Za-z0-9&.\-]{2,})\)")


def row_is_xbrl(row: Announcement) -> bool:
    return bool(row.is_xbrl) or subject_is_xbrl(row.subject)


def _words(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(norm_name(text)) if w not in _STOP}


@dataclass
class EventText:
    """What an event says about itself, for comparing with a row's description."""

    words: set[str]
    company: set[str]
    awarder_names: list[str]


def event_text(ev: OrderEvent, bse: Announcement | None, awarder_names: Iterable[str] = ()) -> EventText:
    company = _words(ev.company_name or "")
    parts = [ev.headline, bse.subject if bse else None, bse.headline if bse else None]
    names = [n for n in dict.fromkeys([ev.awarder_name, *awarder_names]) if n]
    for n in list(names):
        names.extend(_PAREN_RE.findall(n))  # "… of India (NHAI)" is also called NHAI
    return EventText(words=_words(" ".join(p for p in parts if p)) - company, company=company,
                     awarder_names=list(dict.fromkeys(names)))


def _value_fit(ev: OrderEvent, text: str) -> int | None:
    """AGREES the row states the event's value; NO_FIT it states values and none is the event's; None it
    states none comparable (or the event has no value)."""
    if ev.value_inr_min is None and ev.amount is None:
        return None
    seen = False
    for m in find_amounts(text):
        if m.currency_assumed or m.periodic:
            continue
        if m.currency == "INR" and ev.value_inr_min is not None:
            lo = Decimal(ev.value_inr_min)
            hi = Decimal(ev.value_inr_max) if ev.value_inr_max is not None else lo
        elif m.currency == ev.currency and ev.amount is not None:
            lo = Decimal(ev.amount)
            hi = Decimal(ev.amount_high) if ev.amount_high is not None else lo
        else:
            continue
        if lo <= 0:
            continue
        seen = True
        m_hi = m.high if m.high is not None else m.value
        if m_hi >= lo * (1 - _TOLERANCE) and m.value <= hi * (1 + _TOLERANCE):
            return AGREES
    return NO_FIT if seen else None


def _names_awarder(et: EventText, text: str) -> bool:
    padded = f" {norm_name(text)} "
    for name in et.awarder_names:
        n = norm_name(name, drop_legal=True)
        if len(n) >= 4 and f" {n} " in padded:
            return True
    return False


def listing_fit(ev: OrderEvent, row: Announcement, et: EventText) -> int:
    """How an NSE daily-file row fits an event.

    AGREES: the row states the event's value, names its awarder or repeats the filing's own wording.
    BARE: an order line that could be any order of the company ("X has informed the Exchange about
    Bagging/Receiving of orders/contracts") and states no other value.
    NO_FIT: anything else — another value, or a specific description (a press-release title, a "General
    Updates" note) that says nothing about this order, such as a results release that mentions the order
    book."""
    text = f"{row.subject or ''} {row.headline or ''}"
    value = _value_fit(ev, text)
    if value == NO_FIT:
        return NO_FIT
    if value == AGREES or _names_awarder(et, text):
        return AGREES
    theirs = _words(text) - et.company
    shared = et.words & theirs
    if len(shared) >= 3 and 2 * len(shared) >= min(len(et.words), len(theirs)):
        return AGREES
    return BARE if row.tier == "order" else NO_FIT


@dataclass
class Filing:
    """A company's BSE filing of one day and the events read from it (a filing with several orders
    gives several events, and NSE has one copy of the whole filing)."""

    day: date
    events: list[OrderEvent]
    texts: list[EventText]
    order_subject: bool  # filed under BSE's order subject, as NSE's "Bagging/Receiving" lines are
    rows: list[Announcement] = field(default_factory=list)
    how: str = ""


_ORDER_SUBJECT_RE = re.compile(r"bagging|receiving of order|award[_ ]of[_ ]order|receipt[_ ]of[_ ]order", re.I)


def is_order_subject(subject: str | None) -> bool:
    return bool(subject and _ORDER_SUBJECT_RE.search(subject))


def share_rows(filings: Sequence[Filing], rows: Sequence[Announcement], event_days: set[date]) -> None:
    """Give a company's NSE daily-file rows to its BSE-only filings; each row goes to one filing at most.

    1. A row that agrees with exactly one filing goes to it — a filing of the row's own day if any agrees,
       else one of the day before ("agrees").
    2. Bare lines of a filing's own day: all of them when the company made one filing that day
       ("unique"); when it made several the lines cannot say which is which, so one PDF and one XBRL
       line per filing are shared out only if there are enough for every filing still without one, or
       else for every filing made under the order subject ("same_day_multiple").
    3. Bare lines of the next day, for a filing still without any, only when the company has no event of
       its own that day — the lines would otherwise be that event's."""
    fit = {(k, r.id): max(listing_fit(ev, r, t) for ev, t in zip(f.events, f.texts, strict=True))
           for k, f in enumerate(filings) for r in rows if r.ist_date in (f.day, f.day + timedelta(days=1))}
    used: set[int] = set()

    def give(k: int, r: Announcement, how: str) -> None:
        filings[k].rows.append(r)
        filings[k].how = "agrees" if "agrees" in (filings[k].how, how) else filings[k].how or how
        used.add(r.id)

    for r in rows:
        same = [k for k, f in enumerate(filings) if f.day == r.ist_date and fit.get((k, r.id)) == AGREES]
        before = [k for k, f in enumerate(filings)
                  if f.day + timedelta(days=1) == r.ist_date and fit.get((k, r.id)) == AGREES]
        pick = same or before
        if len(pick) == 1:
            give(pick[0], r, "agrees")

    def share_bare(ks: list[int], when: date) -> None:
        pool = [r for r in rows if r.ist_date == when and r.id not in used]
        if len(ks) == 1:
            for r in pool:
                if fit.get((ks[0], r.id), NO_FIT) >= BARE:
                    give(ks[0], r, "unique")
            return
        for xbrl in (False, True):
            lines = [r for r in pool if row_is_xbrl(r) == xbrl and r.id not in used]
            want = [k for k in ks if not any(row_is_xbrl(r) == xbrl for r in filings[k].rows)]
            for group in (want, [k for k in want if filings[k].order_subject]):
                if group and len(lines) >= len(group) and all(
                        fit.get((k, r.id), NO_FIT) >= BARE for k in group for r in lines):
                    for k, r in zip(group, lines, strict=False):
                        give(k, r, "same_day_multiple")
                    break

    days = sorted({f.day for f in filings})
    for day in days:
        share_bare([k for k, f in enumerate(filings) if f.day == day], day)
    for day in days:
        nxt = day + timedelta(days=1)
        if nxt not in event_days:
            share_bare([k for k, f in enumerate(filings) if f.day == day and not f.rows], nxt)
