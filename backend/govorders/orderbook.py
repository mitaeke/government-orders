"""Each company's order book and what it says about its earnings, on a trailing basis: the whiteboard of 19 December
2026 (docs/GUIDE.md, "Order book").

**Analysis ①: the order book, by branch.**

* *Branch*: the Government branch is an order from a government buyer (section "government" at the default 24% rule)
  or one the filing ties to a government scheme; the Company branch is every other order.
* *Stated order book*: the company's own figure ("the order book stands at ₹5,574 crore as on 30 September 2026"),
  read from its filings' text (``find_stated``) and from its results filings (govorders.financials). It is taken only
  where "order book" is followed by its amount, joined by words such as "stands at", "of", "as on <date>" and nothing
  else; never from a sentence about one order, a segment's or a country's book, or an amount in another currency.
  It is used when its date is within ``STATED_MAX_DAYS`` of the newest order day.
* *Estimated order book*: the unexecuted part of the company's verified orders counted as inflow,
  value × max(0, 1 − months since the order ÷ its execution period); the period is the order's own, else the
  company's median, else ``ASSUMED_MONTHS`` months (marked "assumed").
* *New and Existing*: with a stated book, Existing is the stated figure and New the orders after its date; without
  one, New is the orders of the fresh window (the 90 days to the newest order day) and Existing the estimate of the
  earlier ones' unexecuted part.

**Analysis ②: is the stock priced for what the order book will earn?** (``valuation``)

* Trailing: P/E = market cap ÷ TTM PAT of the owners (also price ÷ EPS), market cap ÷ TTM PBT, EV ÷ EBITDA
  (EV = market cap + borrowings − cash; EBITDA = profit before exceptional items and tax + finance costs +
  depreciation), P/B = market cap ÷ book value. A loss leaves the ratio empty (loss-making).
* Forward: the order book's revenue a year = order book ÷ its remaining execution years (weighted by the orders,
  at least ``MIN_YEARS``; ``DEFAULT_YEARS`` for a stated book, whose run the orders do not tell); forward PAT =
  that × the TTM PAT margin; forward P/E = market cap ÷ forward PAT; forward P/B = market cap ÷ (book value +
  forward PAT).
* Analysis ② of the whiteboard: does the price become EPS (P/E), does the market cap become PAT (the same ratio),
  does EV become EBITDA or the market cap PBT, over the years the order book takes.
* The verdict, "Does the order book change the fate of the company?": yes when the order book is at least
  ``VERDICT_OB_X`` × TTM revenue and the forward P/E is at most ``VERDICT_PE_RATIO`` × the trailing P/E; no otherwise;
  "insufficient" when an input is missing. The page lets the reader change both thresholds.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

ASSUMED_MONTHS = 24
DEFAULT_YEARS = 2.0
MIN_YEARS = 1.0
STATED_MAX_DAYS = 183
STATED_X_REVENUE = (0.05, 25.0)  # a stated book outside these multiples of revenue is a misreading, not used
VERDICT_OB_X = 1.0
VERDICT_PE_RATIO = 0.5
DAYS_PER_MONTH = 30.4375

# -- the stated order book -------------------------------------------------------------------------------------------
UNITS = {"crore": 10**7, "crores": 10**7, "cr": 10**7, "crs": 10**7, "lakh": 10**5, "lakhs": 10**5, "lac": 10**5,
         "lacs": 10**5, "million": 10**6, "millions": 10**6, "mn": 10**6, "billion": 10**9, "billions": 10**9,
         "bn": 10**9}
MONTHS = {m: i + 1 for i, m in enumerate(("january", "february", "march", "april", "may", "june", "july", "august",
                                          "september", "october", "november", "december"))}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
MONTHS["sept"] = 9
_INR = {"rs", "inr", "rupees", "re", "rupee"}
_FOREIGN = {"usd", "us", "dollar", "dollars", "eur", "euro", "euros", "gbp", "aed", "sar", "jpy"}
# the words that may stand between "order book" and its amount
_JOIN = {"of", "the", "company", "companys", "group", "groups", "s", "now", "stands", "stand", "stood", "standing",
         "is", "was", "has", "have", "been", "reached", "reaching", "amounting", "amounts", "aggregating", "aggregates",
         "valued", "worth", "expands", "expanded", "increases", "increased", "rises", "rose", "grew", "to", "at",
         "position", "currently", "presently", "level", "value", "total", "a", "an", "its", "our",
         "which", "it", "healthy", "robust", "strong", "consolidated", "outstanding", "unexecuted", "executable",
         "pending", "balance", "taking", "takes", "bringing", "brings", "for"}
_APPROX = {"approximately", "approx", "about", "around", "nearly", "close", "roughly", "estimated", "almost", "over",
           "above", "crossing", "crossed", "exceeding", "exceeds", "excess", "in", "more", "than", "beyond", "upwards"}
_OVER = {"over", "above", "crossing", "crossed", "exceeding", "exceeds", "excess", "more", "beyond", "upwards"}
# the word just before "order book" when the book is the company's ("total", "outstanding", "the company s"); any
# other word names a part of it ("transmission", "lubes greases", "dci")
_BEFORE_OK = {"total", "net", "current", "outstanding", "consolidated", "executable", "unexecuted", "pending",
              "overall", "healthy", "strong", "robust", "confirmed", "cumulative", "accumulated", "aggregate",
              "combined", "existing", "standalone", "global", "company", "companys", "s", "our", "its", "the", "their",
              "an", "a", "of", "this", "growing", "record", "solid", "firm", "entire", "whole", "present", "latest",
              "group", "groups", "balance", "open", "live", "under", "and", "has", "have", "had", "is", "was", "in",
              "at", "to", "on", "for", "as", "by", "now", "with", "into", "lifetime", "highest", "all", "time",
              "high", "plus", "secured", "visible", "firmed", "signed", "contracted", "booked", "remaining",
              "residual", "available", "un", "executed", "aggregated"}
# after the amount: the book of one buyer, or of a part of the company
_AFTER_NOT = {"from", "segment", "segments", "division", "divisions", "vertical", "verticals", "business"}
# a book that is not the company's: a segment's, a country's, a subsidiary's
_NOT_THE_COMPANYS = {"segment", "segments", "segmental", "international", "domestic", "export", "exports", "overseas",
                     "division", "divisions", "subsidiary", "subsidiaries", "vertical", "verticals", "bu", "unit",
                     "defence", "railway", "railways", "solar", "epc", "t", "d", "b", "f", "water", "power"}


@dataclass
class Stated:
    value_inr: int
    kind: str  # exact | approx | over
    as_on: date | None  # the date the filing gives the figure for (None: the filing's day)
    text: str  # the words it was read from
    basis: str | None = None  # consolidated | standalone, when the sentence says


def _number(groups: list[str]) -> float | None:
    """A figure whose punctuation the stored text dropped ("80 52" was 80.52, "5 574" was 5,574, "1 03 450" was
    1,03,450): grouped digits, then a decimal part of one or two digits (digit groups have three digits last)."""
    def grouped(gs: list[str]) -> bool:
        if not gs or (len(gs) > 1 and not 1 <= len(gs[0]) <= 3):
            return False
        if len(gs) == 1:
            return len(gs[0]) <= 7
        tail = gs[1:]
        western = all(len(g) == 3 for g in tail)
        indian = len(tail[-1]) == 3 and all(len(g) == 2 for g in tail[:-1])
        return western or indian

    if grouped(groups):
        return float("".join(groups))
    if len(groups) >= 2 and len(groups[-1]) <= 2 and grouped(groups[:-1]):
        return float("".join(groups[:-1]) + "." + groups[-1])
    return None


def _date(words: list[str], k: int) -> tuple[date | None, int]:
    """A date at ``k``: "30th september 2026", "1 st december 2026", "september 30 2026", "30 09 2026",
    "december 2026" (its last day); (None, k) when there is none."""
    import calendar

    def day_at(i: int) -> tuple[int | None, int]:
        m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?", words[i]) if i < len(words) else None
        if not m:
            return None, i
        d = int(m.group(1))
        nxt = i + 1
        if nxt < len(words) and words[nxt] in ("st", "nd", "rd", "th"):
            nxt += 1
        return (d if 1 <= d <= 31 else None), nxt

    def year_at(i: int) -> int | None:
        return int(words[i]) if i < len(words) and re.fullmatch(r"20\d\d", words[i]) else None

    def make(y: int | None, mo: int | None, d: int | None) -> date | None:
        if y is None or mo is None:
            return None
        try:
            return date(y, mo, d if d is not None else calendar.monthrange(y, mo)[1])
        except ValueError:
            return None

    d, i = day_at(k)
    if d is not None and i < len(words):
        if words[i] in MONTHS and (y := year_at(i + 1)):
            return make(y, MONTHS[words[i]], d), i + 2
        if re.fullmatch(r"\d{1,2}", words[i]) and (y := year_at(i + 1)):
            return make(y, int(words[i]), d), i + 2
    if k < len(words) and words[k] in MONTHS:
        d, i = day_at(k + 1)
        if d is not None and (y := year_at(i)):
            return make(y, MONTHS[words[k]], d), i + 1
        if y := year_at(k + 1):
            return make(y, MONTHS[words[k]], None), k + 2
    return None, k


def _amount_after(words: list[str], j: int) -> tuple[Stated, int] | None:
    """The amount "order book" leads to, from ``j``: only joining words, a date and a currency in between."""
    kind, as_on = "exact", None
    k, end = j, min(len(words), j + 25)
    while k < end:
        w = words[k]
        if w == "as" and k + 1 < len(words) and words[k + 1] in ("on", "at", "of"):
            as_on, k = _date(words, k + 2)
            if as_on is None and k + 2 < len(words) and words[k + 2] in ("date", "today", "now"):
                k += 3
            elif as_on is None:
                k += 2
            continue
        if w in _FOREIGN:
            return None
        if w in _JOIN or w in _INR:
            k += 1
            continue
        if w in _APPROX:
            kind = "over" if w in _OVER else ("approx" if kind == "exact" else kind)
            k += 1
            continue
        if w.isdigit():
            m = k
            while m < len(words) and words[m].isdigit() and len(words[m]) <= 7:
                m += 1
            if m >= len(words) or words[m] not in UNITS:
                return None
            value = _number(words[k:m])
            if value is None:
                return None
            scale = UNITS[words[m]]
            if words[m] in ("lakh", "lakhs", "lac", "lacs") and m + 1 < len(words) and words[m + 1] in (
                    "crore", "crores", "cr"):
                scale, m = 10**12, m + 1
            # a date just after it ("320 cr as on 30th september 2026")
            if as_on is None and m + 3 < len(words) and words[m + 1] == "as" and words[m + 2] in ("on", "at", "of"):
                as_on, _ = _date(words, m + 3)
            inr = round(value * scale)
            return (Stated(value_inr=inr, kind=kind, as_on=as_on, text=""), m + 1) if inr >= 10**5 else None
        return None
    return None


def find_stated(body: str) -> list[Stated]:
    """The company's stated order book in a filing's text (lowercase words, as stored: ``Document.body_text``)."""
    words = body.split()
    out: list[Stated] = []
    i = 0
    while i < len(words):
        if words[i] == "orderbook":
            j = i + 1
        elif words[i] == "order" and i + 1 < len(words) and words[i + 1] == "book":
            j = i + 2
        else:
            i += 1
            continue
        before = words[max(0, i - 5):i]
        if any(w in _NOT_THE_COMPANYS for w in before) or any(w in ("received", "receive", "receives")
                                                               for w in before[-3:]) or (
                before and before[-1].isalpha() and before[-1] not in _BEFORE_OK):
            i = j
            continue
        got = _amount_after(words, j)
        if got is not None and any(w in _AFTER_NOT for w in words[got[1]:got[1] + 6]):
            got = None
        if got is not None:
            st, end = got
            near = set(words[max(0, i - 6):end + 4])
            st.basis = "consolidated" if "consolidated" in near else "standalone" if "standalone" in near else None
            st.text = " ".join(words[max(0, i - 8):min(len(words), end + 8)])[:400]
            out.append(st)
            i = end
        else:
            i = j
    return out


# -- the estimated order book ---------------------------------------------------------------------------------------
@dataclass
class BookOrder:
    """One verified inflow order as the order book counts it."""
    event_id: int
    company_id: int
    day: date
    value_inr: float
    period_months: float | None
    branch: str  # government | company


def remaining(o: BookOrder, at: date, period: float) -> float:
    """The unexecuted share of an order at ``at``: 1 − months since it ÷ its execution period, at least 0."""
    months = max(0.0, (at - o.day).days / DAYS_PER_MONTH)
    return max(0.0, 1.0 - months / period) if period > 0 else 0.0


def periods(orders: list[BookOrder]) -> tuple[dict[int, float], dict[int, str]]:
    """Each order's execution period (months) and what it rests on: stated | median (the company's stated median) |
    assumed (ASSUMED_MONTHS)."""
    stated = defaultdict(list)
    for o in orders:
        if o.period_months and o.period_months > 0:
            stated[o.company_id].append(o.period_months)
    med = {cid: statistics.median(v) for cid, v in stated.items()}
    p, basis = {}, {}
    for o in orders:
        if o.period_months and o.period_months > 0:
            p[o.event_id], basis[o.event_id] = float(o.period_months), "stated"
        elif o.company_id in med:
            p[o.event_id], basis[o.event_id] = float(med[o.company_id]), "median"
        else:
            p[o.event_id], basis[o.event_id] = float(ASSUMED_MONTHS), "assumed"
    return p, basis


# -- the per-company figures ------------------------------------------------------------------------------------------
@dataclass
class Book:
    kind: str  # stated | estimated
    existing: float
    existing_date: date
    new: float
    new_since: date
    new_count: int
    by_branch: dict[str, dict[str, float | None]]  # government|company -> {"existing", "new"}
    years: float | None  # remaining execution years, weighted by value
    assumed_pct: float | None  # % of the estimate resting on an assumed period
    stated: Stated | None = None
    stated_source: str | None = None

    @property
    def total(self) -> float:
        return self.existing + self.new


def book_of(orders: list[BookOrder], period: dict[int, float], basis: dict[int, str], *, as_of: date,
            window_start: date, stated: tuple[Stated, str] | None) -> Book:
    """A company's order book (``orders``: its verified inflow orders)."""
    est = {o.event_id: o.value_inr * remaining(o, as_of, period[o.event_id]) for o in orders if o.day < window_start}
    left_months = {o.event_id: max(0.0, period[o.event_id] - (as_of - o.day).days / DAYS_PER_MONTH) for o in orders}
    weight = {o.event_id: (est[o.event_id] if o.day < window_start else o.value_inr) for o in orders}
    total_w = sum(weight.values())
    years = (sum(weight[e] * left_months[e] for e in weight) / total_w / 12) if total_w > 0 else None
    assumed = sum(weight[o.event_id] for o in orders if basis[o.event_id] == "assumed")
    assumed_pct = round(assumed / total_w * 100, 1) if total_w > 0 else None
    if stated is not None and stated[0].as_on is not None:
        st, source = stated
        new = [o for o in orders if o.day > st.as_on]
        by = {b: {"existing": None, "new": sum(o.value_inr for o in new if o.branch == b)}
              for b in ("government", "company")}
        # the disclosed orders' periods do not say how long the whole stated book runs: the default years
        return Book(kind="stated", existing=float(st.value_inr), existing_date=st.as_on,
                    new=sum(o.value_inr for o in new), new_since=st.as_on, new_count=len(new), by_branch=by,
                    years=None, assumed_pct=None, stated=st, stated_source=source)
    new = [o for o in orders if o.day >= window_start]
    by = {b: {"existing": sum(v for o in orders if o.branch == b and o.day < window_start
                              for v in (est[o.event_id],)),
              "new": sum(o.value_inr for o in new if o.branch == b)} for b in ("government", "company")}
    return Book(kind="estimated", existing=sum(est.values()), existing_date=window_start,
                new=sum(o.value_inr for o in new), new_since=window_start, new_count=len(new), by_branch=by,
                years=years, assumed_pct=assumed_pct)


@dataclass
class Valuation:
    pe: float | None = None
    mcap_pbt: float | None = None
    ev_inr: float | None = None
    ev_ebitda: float | None = None
    pb: float | None = None
    margin: float | None = None  # TTM PAT ÷ TTM revenue
    ob_x_revenue: float | None = None
    ob_x_mcap: float | None = None
    fwd_revenue_inr: float | None = None
    fwd_pat_inr: float | None = None
    fwd_pe: float | None = None
    fwd_pb: float | None = None
    verdict: str = "insufficient"  # yes | no | insufficient
    missing: list[str] | None = None


def _ratio(a: float | None, b: float | None) -> float | None:
    return round(a / b, 2) if a is not None and b is not None and b > 0 and a > 0 else None


def valuation(*, mcap: float | None, revenue: float | None, pbt: float | None, pat: float | None,
              ebitda: float | None, book_value: float | None, borrowings: float | None, cash: float | None,
              order_book: float | None, years: float | None, ob_x: float = VERDICT_OB_X,
              pe_ratio: float = VERDICT_PE_RATIO) -> Valuation:
    """The trailing and forward multiples and the verdict (the same arithmetic as the page's calculator)."""
    v = Valuation()
    v.pe, v.mcap_pbt, v.pb = _ratio(mcap, pat), _ratio(mcap, pbt), _ratio(mcap, book_value)
    if mcap is not None and borrowings is not None and cash is not None:
        v.ev_inr = mcap + borrowings - cash
        v.ev_ebitda = _ratio(v.ev_inr, ebitda)
    if revenue and revenue > 0 and pat is not None:
        v.margin = round(pat / revenue, 4)
    if order_book is not None and revenue and revenue > 0:
        v.ob_x_revenue = round(order_book / revenue, 2)
    if order_book is not None and mcap and mcap > 0:
        v.ob_x_mcap = round(order_book / mcap, 2)
    # a year's revenue from the book is at most the book: at least one year
    y = max(MIN_YEARS, years) if years and years > 0 else DEFAULT_YEARS
    if order_book is not None and order_book > 0:
        v.fwd_revenue_inr = order_book / y
        if v.margin is not None and v.margin > 0:
            v.fwd_pat_inr = v.fwd_revenue_inr * v.margin
            v.fwd_pe = _ratio(mcap, v.fwd_pat_inr)
            if book_value is not None:
                v.fwd_pb = _ratio(mcap, book_value + v.fwd_pat_inr)
    missing = [name for name, x in (("market cap", mcap), ("TTM revenue", revenue), ("order book", order_book),
                                    ("trailing P/E", v.pe), ("forward P/E", v.fwd_pe)) if x is None]
    if pat is not None and pat <= 0:
        missing = [m for m in missing if m not in ("trailing P/E", "forward P/E")] + ["profit (loss-making)"]
    v.missing = missing or None
    if not missing:
        v.verdict = "yes" if v.ob_x_revenue >= ob_x and v.fwd_pe <= pe_ratio * v.pe else "no"
    return v


def window_start(as_of: date, fresh_days: int) -> date:
    return as_of - timedelta(days=fresh_days - 1)


# -- the rebuild (govorders.enrich) ----------------------------------------------------------------------------------
def _stated_from_filings(s, events) -> list:
    """The stated order books in the companies' filings' text, one row per statement (source "filing")."""
    from sqlalchemy import func, or_, select

    from govorders.db.models import Announcement, Document, OrderBookStatement

    q = (select(Document.id, Document.body_text, Announcement.company_id, func.min(Announcement.ist_date))
         .join(Announcement, Announcement.document_id == Document.id)
         .where(Announcement.company_id.is_not(None),
                or_(Document.body_text.like("%order book%"), Document.body_text.like("%orderbook%")))
         .group_by(Document.id, Document.body_text, Announcement.company_id))
    rows = []
    for doc_id, body, cid, day in s.execute(q):
        found = find_stated(body or "")
        if any(st.basis == "consolidated" for st in found):  # the group's figure, not the company's own beside it
            found = [st for st in found if st.basis != "standalone"]
        for st in found:
            as_on = st.as_on if st.as_on is not None and st.as_on <= day + timedelta(days=1) else day
            rows.append(OrderBookStatement(company_id=cid, as_on=as_on, value_inr=st.value_inr, kind=st.kind,
                                           source="filing", filed_on=day, document_id=doc_id, text=st.text))
    return rows


def rebuild(s, events, *, fresh_days: int) -> dict:
    """Each order's branch and unexecuted share, the stated order books from the filings, and each company's
    metrics (CompanyMetrics), from the events, financials and market caps in the database."""
    from sqlalchemy import delete, func, select

    from govorders.api.filters import OrderFilters
    from govorders.db.models import (
        AnnualResult,
        Company,
        CompanyFinancials,
        CompanyMetrics,
        EventTag,
        MarketCap,
        OrderBookStatement,
        OrderEvent,
    )

    stats = {"book_orders": 0, "companies": 0, "stated": 0, "stated_used": 0, "verdict_yes": 0}
    days = [e.ist_date for e in events if e.ist_date]
    s.execute(delete(CompanyMetrics))
    s.execute(delete(OrderBookStatement).where(OrderBookStatement.source == "filing"))
    if not days:
        return stats
    as_of = max(days)
    ws = window_start(as_of, fresh_days)
    s.flush()
    section = dict(s.execute(select(OrderEvent.id, OrderFilters().section_col())).all())
    schemes = set(s.scalars(select(EventTag.event_id).where(EventTag.kind == "scheme")))
    for e in events:
        e.ob_branch = "government" if section.get(e.id) == "government" or e.id in schemes else "company"
        e.ob_remaining_pct = e.ob_period_basis = None
    book = [e for e in events if e.company_id and not e.needs_review and e.counts_as_inflow and e.value_inr_sort
            and e.value_inr_sort > 0 and e.ist_date]
    orders = [BookOrder(event_id=e.id, company_id=e.company_id, day=e.ist_date, value_inr=float(e.value_inr_sort),
                        period_months=e.period_months, branch=e.ob_branch) for e in book]
    period, basis = periods(orders)
    by_id = {e.id: e for e in book}
    for o in orders:
        ev = by_id[o.event_id]
        ev.ob_remaining_pct = round(remaining(o, as_of, period[o.event_id]) * 100, 1)
        ev.ob_period_basis = basis[o.event_id]
    stats["book_orders"] = len(orders)
    # the stated order books: the filings' (rebuilt here) and the results filings' (kept)
    stated_rows = _stated_from_filings(s, events)
    s.add_all(stated_rows)
    s.flush()
    stated: dict[int, OrderBookStatement] = {}
    for r in s.scalars(select(OrderBookStatement).order_by(OrderBookStatement.as_on, OrderBookStatement.source)):
        stated[r.company_id] = r  # the latest; on one day a results filing's (sorted last) over a filing's
    stats["stated"] = len(stated_rows)
    # market caps, financials, last full years
    last = (select(MarketCap.company_id, func.max(MarketCap.day).label("day")).group_by(MarketCap.company_id)
            .subquery())
    mcaps = {cid: (day, inr) for cid, day, inr in s.execute(
        select(MarketCap.company_id, MarketCap.day, MarketCap.mcap_inr)
        .join(last, (last.c.company_id == MarketCap.company_id) & (last.c.day == MarketCap.day)))}
    ttm: dict[int, CompanyFinancials] = {}
    bs: dict[int, CompanyFinancials] = {}
    for r in s.scalars(select(CompanyFinancials).order_by(CompanyFinancials.period_end)):
        if r.revenue_inr:
            ttm[r.company_id] = r
        if r.book_value_inr is not None:
            bs[r.company_id] = r
    fy: dict[int, AnnualResult] = {}
    for r in s.scalars(select(AnnualResult).where(AnnualResult.status == "ok").order_by(AnnualResult.fy_end)):
        fy[r.company_id] = r
    per_company: dict[int, list[BookOrder]] = defaultdict(list)
    for o in orders:
        per_company[o.company_id].append(o)
    cids = sorted({e.company_id for e in events if e.company_id})
    companies = {c.id: c for c in s.scalars(select(Company).where(Company.id.in_(cids)))}
    for cid in cids:
        c = companies.get(cid)
        if c is None:
            continue
        m = CompanyMetrics(company_id=cid, as_of=as_of)
        if cid in mcaps:
            m.mcap_day, m.mcap_inr = mcaps[cid]
        elif c.mcap_cr:
            m.mcap_day, m.mcap_inr = c.mcap_as_of, int(c.mcap_cr * 10**7)
        f, a = ttm.get(cid), fy.get(cid)
        if f is not None:
            m.fin_source, m.fin_basis, m.fin_end = f.ttm_source, f.ttm_basis, f.period_end
            m.revenue_inr, m.pbt_inr = f.revenue_inr, f.pbt_inr
            m.pat_inr = f.pat_owners_inr if f.pat_owners_inr is not None else f.pat_inr
            m.pat_owners = f.pat_owners_inr is not None
            parts = (f.pbt_before_exceptional_inr, f.finance_costs_inr, f.depreciation_inr)
            m.ebitda_inr = sum(parts) if all(p is not None for p in parts) else None
        elif a is not None:  # no quarters read: the last full year's, said so
            m.fin_source, m.fin_basis, m.fin_end = "fy", a.basis, a.fy_end
            m.revenue_inr, m.pat_inr = a.revenue_inr, a.net_profit_inr
            m.pat_owners = a.basis == "standalone"
        if a is not None:
            m.py_revenue_inr, m.py_fy_end = a.revenue_inr, a.fy_end
        b = bs.get(cid)
        if b is not None and (f is None or b.bs_basis == f.ttm_basis):
            m.bs_date, m.book_value_inr = b.period_end, b.book_value_inr
            m.borrowings_inr, m.cash_inr = b.borrowings_inr, b.cash_inr
        mine = per_company.get(cid, [])
        m.n_gov_orders = sum(1 for o in mine if o.branch == "government")
        m.n_co_orders = len(mine) - m.n_gov_orders
        st = stated.get(cid)
        if st is not None:
            m.stated_inr, m.stated_as_on, m.stated_source, m.stated_text = st.value_inr, st.as_on, st.source, st.text
        revenue = m.revenue_inr or m.py_revenue_inr
        usable = st is not None and st.as_on >= as_of - timedelta(days=STATED_MAX_DAYS) and (
            not revenue or STATED_X_REVENUE[0] <= st.value_inr / revenue <= STATED_X_REVENUE[1])
        if mine or usable:
            bk = book_of(mine, period, basis, as_of=as_of, window_start=ws,
                         stated=(Stated(value_inr=st.value_inr, kind=st.kind, as_on=st.as_on, text=st.text or ""),
                                 st.source) if usable else None)
            m.ob_kind = bk.kind
            m.ob_existing_inr, m.ob_existing_date = round(bk.existing), bk.existing_date
            m.ob_new_inr, m.ob_new_since, m.ob_new_count = round(bk.new), bk.new_since, bk.new_count
            m.ob_total_inr = round(bk.total)
            gov, co = bk.by_branch["government"], bk.by_branch["company"]
            m.ob_gov_existing_inr = round(gov["existing"]) if gov["existing"] is not None else None
            m.ob_co_existing_inr = round(co["existing"]) if co["existing"] is not None else None
            m.ob_gov_new_inr, m.ob_co_new_inr = round(gov["new"] or 0), round(co["new"] or 0)
            m.ob_years = round(bk.years, 2) if bk.years is not None else None
            m.ob_assumed_pct = bk.assumed_pct
            stats["stated_used"] += bk.kind == "stated"
        v = valuation(mcap=m.mcap_inr, revenue=m.revenue_inr, pbt=m.pbt_inr, pat=m.pat_inr, ebitda=m.ebitda_inr,
                      book_value=m.book_value_inr, borrowings=m.borrowings_inr, cash=m.cash_inr,
                      order_book=m.ob_total_inr, years=m.ob_years)
        m.pe, m.mcap_pbt, m.ev_ebitda, m.pb, m.margin = v.pe, v.mcap_pbt, v.ev_ebitda, v.pb, v.margin
        m.ev_inr = round(v.ev_inr) if v.ev_inr is not None else None
        m.ob_x_revenue, m.ob_x_mcap = v.ob_x_revenue, v.ob_x_mcap
        m.fwd_revenue_inr = round(v.fwd_revenue_inr) if v.fwd_revenue_inr is not None else None
        m.fwd_pat_inr = round(v.fwd_pat_inr) if v.fwd_pat_inr is not None else None
        m.fwd_pe, m.fwd_pb, m.verdict, m.verdict_missing = v.fwd_pe, v.fwd_pb, v.verdict, v.missing
        stats["verdict_yes"] += v.verdict == "yes"
        s.add(m)
        stats["companies"] += 1
    s.flush()
    return stats


# -- the API's answer (shared with the static copy, govorders.export.appdata) ---------------------------------------
VERDICT_ORDER = {"yes": 0, "no": 1, "insufficient": 2}


def metrics_out(m) -> dict:
    """One company's metrics as the API and the page show them: money in ₹ crore (``*_cr``), ratios as they are."""
    from govorders.api.app import _cr

    out: dict = {}
    for col in m.__table__.columns:
        if col.name == "company_id":
            continue
        v = getattr(m, col.name)
        if col.name.endswith("_inr"):
            out[col.name[:-4] + "_cr"] = _cr(v) if v is not None else None
        else:
            out[col.name] = v
    return out


def orderbook_out(s, branch: str | None = None) -> dict:
    """The Order book page: every company's order book and valuation, "yes" first, then by order book ÷ TTM
    revenue; ``branch``: only the companies with orders of that branch."""
    from sqlalchemy import select

    from govorders.db.models import Company, CompanyMetrics

    rows = []
    for m, c in s.execute(select(CompanyMetrics, Company).join(Company, Company.id == CompanyMetrics.company_id)):
        if branch == "government" and not m.n_gov_orders:
            continue
        if branch == "company" and not m.n_co_orders:
            continue
        rows.append({"company": {"id": c.id, "name": c.name, "nse_symbol": c.nse_symbol, "bse_scrip": c.bse_scrip,
                                 "is_sme": bool(c.is_sme)}, **metrics_out(m)})
    rows.sort(key=lambda r: (VERDICT_ORDER.get(r["verdict"] or "insufficient", 3),
                             -(r["ob_x_revenue"] if r["ob_x_revenue"] is not None else -1), r["company"]["name"],
                             r["company"]["id"]))
    as_of = max((r["as_of"] for r in rows), default=None)
    return {"as_of": as_of, "branch": branch,
            "thresholds": {"ob_x": VERDICT_OB_X, "pe_ratio": VERDICT_PE_RATIO, "default_years": DEFAULT_YEARS,
                           "assumed_months": ASSUMED_MONTHS, "stated_max_days": STATED_MAX_DAYS},
            "rows": rows}


__all__ = [
    "ASSUMED_MONTHS",
    "DEFAULT_YEARS",
    "STATED_MAX_DAYS",
    "VERDICT_OB_X",
    "VERDICT_PE_RATIO",
    "Book",
    "BookOrder",
    "Stated",
    "Valuation",
    "book_of",
    "find_stated",
    "periods",
    "rebuild",
    "remaining",
    "valuation",
    "window_start",
]
