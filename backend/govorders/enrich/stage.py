"""Enrichment of order events, run after every dedup (events are rebuilt there).

* sector and scheme tags (``enrich.tags``) -> ``order_events.sector`` and ``event_tags``;
* market cap before the news, materiality and the share-price reaction (``enrich.market``)
  -> ``order_events.materiality_pct`` and ``event_market``;
* the order against its company's revenue (``govorders.fundamentals``) -> ``order_events.revenue_pct``;
* the order against the company's own record and facts worth checking -> ``order_events.x_median``,
  ``prior_orders``, ``prior_bigger``, ``nth_from_buyer``, ``caution``.

Everything is recomputed from the stored events and market data; it is cheap (one pass,
bulk queries) and deterministic.
"""

from __future__ import annotations

import bisect
import logging
import time as _time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from govorders.db.models import (
    Announcement,
    Awarder,
    Company,
    CorporateAction,
    Document,
    EventMarket,
    EventTag,
    IndexDaily,
    MarketCap,
    OrderEvent,
    OrderItem,
    PriceDaily,
)
from govorders.enrich.market import (
    BENCH_MAIN,
    BENCH_SME,
    Bar,
    Calendar,
    materiality_pct,
    news_days,
    news_timing,
    price_reaction,
)
from govorders.enrich.tags import Tagger, TagInput, default_tagger
from govorders.market.files import BSE_SME_GROUPS, NSE_SME_SERIES

log = logging.getLogger(__name__)

CRORE = 10_000_000
MCAP_STALE_DAYS = 7
# A market cap derived from a share count or a scrip-master figure dated further than this from the news is not
# used: shares change (issues, splits, bonuses), so a figure from years later would misstate an old order's size.
MCAP_FALLBACK_DAYS = 60


@dataclass
class EnrichStats:
    events: int = 0
    sectors: int = 0
    schemes: int = 0
    with_mcap: int = 0
    with_revenue: int = 0
    with_ttm: int = 0
    with_caution: int = 0
    order_book: dict = field(default_factory=dict)
    with_reaction: int = 0
    complete_reaction: int = 0
    mcap_sources: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    seconds: float = 0.0

    def as_dict(self) -> dict:
        d = dict(self.__dict__)
        d["mcap_sources"] = dict(self.mcap_sources)
        return d


class _Series:
    """One company's bars on one exchange, with quick 'latest close on or before' lookups."""

    def __init__(self) -> None:
        self.bars: dict[date, Bar] = {}
        self.series: dict[date, str] = {}
        self._days: list[date] | None = None

    def add(self, day: date, bar: Bar, series: str | None) -> None:
        self.bars[day] = bar
        self.series[day] = series or ""
        self._days = None

    def close_on_or_before(self, day: date, max_age: int = MCAP_STALE_DAYS) -> float | None:
        found = self.dated_close(day, max_age)
        return found[1] if found else None

    def dated_close(self, day: date, max_age: int = MCAP_STALE_DAYS) -> tuple[date, float] | None:
        """The latest close on or before ``day`` (at most ``max_age`` days older), with its day."""
        if self._days is None:
            self._days = sorted(self.bars)
        i = bisect.bisect_right(self._days, day)
        if i == 0:
            return None
        d = self._days[i - 1]
        close = self.bars[d].close
        return (d, close) if (day - d).days <= max_age and close else None

    def has_before(self, day: date) -> bool:
        return any(d <= day for d in self.bars)


class EnrichStage:
    def __init__(self, session: Session, tagger: Tagger | None = None) -> None:
        self.s = session
        self.tagger = tagger or default_tagger()

    def run(self) -> EnrichStats:
        t_start = _time.perf_counter()
        st = EnrichStats()
        events = list(self.s.scalars(select(OrderEvent)))
        st.events = len(events)
        self.s.execute(delete(EventTag))
        self.s.execute(delete(EventMarket))
        if events:
            self._tags(events, st)
            rows = self._market(events, st)
            self._revenue(events, st)
            self._ttm_revenue(events, st)
            self._order_book(events, st)
            by_event = {r["event_id"]: r for r in rows}
            self._record(events, by_event, st)
            if rows:
                self.s.execute(insert(EventMarket), rows)
        self.s.flush()
        st.seconds = round(_time.perf_counter() - t_start, 2)
        log.info("enrich: %s", st.as_dict())
        return st

    # -- tags ------------------------------------------------------------------------------------
    def _tags(self, events: list[OrderEvent], st: EnrichStats) -> None:
        primary_ids = [e.primary_item_id for e in events if e.primary_item_id]
        items: dict[int, OrderItem] = {}
        for chunk in _chunks(primary_ids):
            items.update({i.id: i for i in self.s.scalars(select(OrderItem).where(OrderItem.id.in_(chunk)))})
        ann_ids = sorted({i.announcement_id for i in items.values()})
        anns: dict[int, tuple[str, str, int | None]] = {}
        for chunk in _chunks(ann_ids):
            q = select(Announcement.id, Announcement.subject, Announcement.headline, Announcement.document_id)
            for aid, subj, head, doc in self.s.execute(q.where(Announcement.id.in_(chunk))):
                anns[aid] = (subj or "", head or "", doc)
        doc_ids = sorted({a[2] for a in anns.values() if a[2]})
        bodies: dict[int, str] = {}
        for chunk in _chunks(doc_ids):
            bodies.update(self.s.execute(select(Document.id, Document.body_text)
                                         .where(Document.id.in_(chunk))).tuples().all())
        sectors = dict(self.s.execute(select(Awarder.id, Awarder.sector)
                                     .where(Awarder.sector.is_not(None))).tuples().all())
        rows: list[dict] = []
        for ev in events:
            it = items.get(ev.primary_item_id) if ev.primary_item_id else None
            subj, head, doc = anns.get(it.announcement_id, ("", "", None)) if it else ("", "", None)
            inp = TagInput(
                nature=" | ".join(x for x in (ev.nature, it.terms if it else None) if x),
                headline=" | ".join(x for x in (subj, head if head != ev.headline else "", ev.headline) if x),
                body=bodies.get(doc) or "" if doc else "",
                awarder=" | ".join(x for x in (ev.awarder_name, ev.end_client) if x),
                company=ev.company_name or "",
                awarder_sector=sectors.get(ev.awarder_id) if ev.awarder_id else None,
            )
            res = self.tagger.tag(inp)
            ev.sector = res.sector
            if res.sector:
                st.sectors += 1
            for sc in res.sectors:
                rows.append({"event_id": ev.id, "kind": "sector", "value": sc.key, "score": sc.score,
                             "evidence": sc.evidence[:8]})
            for sc in res.schemes:
                rows.append({"event_id": ev.id, "kind": "scheme", "value": sc.key, "score": sc.score,
                             "evidence": sc.evidence[:4]})
                st.schemes += 1
        if rows:
            self.s.execute(insert(EventTag), rows)

    # -- market ----------------------------------------------------------------------------------
    def _market(self, events: list[OrderEvent], st: EnrichStats) -> list[dict]:
        cal = Calendar([d for (d,) in self.s.execute(select(IndexDaily.day).where(IndexDaily.name == BENCH_MAIN))])
        bench: dict[str, dict[date, Bar]] = {BENCH_MAIN: {}, BENCH_SME: {}}
        for name, day, close, prev, open_ in self.s.execute(select(IndexDaily.name, IndexDaily.day, IndexDaily.close,
                                                                   IndexDaily.prev_close, IndexDaily.open)
                                                            .where(IndexDaily.name.in_(list(bench)))):
            bench[name][day] = Bar(close, prev, None, open_)
        cids = sorted({e.company_id for e in events if e.company_id})
        companies = {c.id: c for c in self.s.scalars(select(Company).where(Company.id.in_(cids)))} if cids else {}
        series: dict[tuple[int, str], _Series] = defaultdict(_Series)
        mcaps: dict[int, list[tuple[date, int, int | None]]] = defaultdict(list)
        actions: dict[int, list[date]] = defaultdict(list)
        if cal and cids:
            lo = min(e.ist_date for e in events) - timedelta(days=45)
            for chunk in _chunks(cids):
                for p in self.s.execute(select(PriceDaily.company_id, PriceDaily.exchange, PriceDaily.day,
                                               PriceDaily.close, PriceDaily.prev_close, PriceDaily.volume,
                                               PriceDaily.series, PriceDaily.open, PriceDaily.band)
                                        .where(PriceDaily.company_id.in_(chunk), PriceDaily.day >= lo)):
                    series[(p.company_id, p.exchange)].add(
                        p.day, Bar(p.close, p.prev_close, p.volume, p.open, p.band), p.series)
                q = select(MarketCap.company_id, MarketCap.day, MarketCap.mcap_inr, MarketCap.shares)
                for m in self.s.execute(q.where(MarketCap.company_id.in_(chunk))):
                    mcaps[m.company_id].append((m.day, m.mcap_inr, m.shares))
                for cid, ex_date in self.s.execute(select(CorporateAction.company_id, CorporateAction.ex_date)
                                                   .where(CorporateAction.company_id.in_(chunk))):
                    actions[cid].append(ex_date)
            for v in mcaps.values():
                v.sort()
        rows: list[dict] = []
        for ev in events:
            c = companies.get(ev.company_id) if ev.company_id else None
            if c is None:
                continue
            flags: list[str] = []
            ref_day = t0 = None
            if cal:
                ref_day, t0, flags = news_days(ev.first_disseminated_at, ev.ist_date, cal)
            nse, bse = series.get((c.id, "NSE")), series.get((c.id, "BSE"))
            use_ex, use = (("NSE", nse) if nse is not None and t0 is not None and nse.has_before(t0)
                           else ("BSE", bse) if bse is not None else (None, None))
            mcap, source, mcap_day = self._mcap(c, ref_day, mcaps.get(c.id, []), nse, bse, news_day=ev.ist_date)
            row = {"event_id": ev.id, "exchange": use_ex, "ref_day": ref_day, "mcap_inr": mcap, "mcap_source": source,
                   "mcap_day": mcap_day, "t0": t0, "complete": False, "flags": None, "path": None,
                   "news_timing": news_timing(ev.first_disseminated_at, cal)}
            if mcap:
                st.with_mcap += 1
                st.mcap_sources[source or "?"] += 1
            ev.materiality_pct = materiality_pct(ev.value_inr_sort, mcap)
            if use is not None and t0 is not None:
                sme = c.is_sme or _is_sme(use, t0)
                # the SME index only from the day it has a level (it started in 2017; before that, Nifty 500)
                bname = BENCH_SME if sme and t0 in bench[BENCH_SME] else BENCH_MAIN
                r = price_reaction(t0, cal, use.bars, bench[bname], actions.get(c.id))
                row.update(ret_t0=r.ret_t0, ar_t0=r.ar_t0, ar_t1=r.ar_t1, car_0_5=r.car_0_5, vol_ratio=r.vol_ratio,
                           benchmark=bname, complete=r.complete, flags=sorted(set(flags + r.flags)) or None,
                           path=r.path or None, gap_t0=r.gap_t0, gap_ar_t0=r.gap_ar_t0, circuit_t0=r.circuit_t0,
                           turnover_cr=r.turnover_cr, runup_10=r.runup_10)
                if r.ar_t0 is not None:
                    st.with_reaction += 1
                if r.complete:
                    st.complete_reaction += 1
            else:
                row["flags"] = sorted(set(flags + (["no_prices"] if cal else ["no_market_data"])))
            rows.append(row)
        return rows

    def _revenue(self, events: list[OrderEvent], st: EnrichStats) -> None:
        """Each order against the revenue of its company's last year whose results were due before it
        (govorders.fundamentals; nothing when that year is not in)."""
        from govorders.fundamentals import reference_year, revenue_for, revenue_pct

        results = revenue_for(self.s)
        cids = sorted({e.company_id for e in events if e.company_id})
        months = {cid: m for cid, m in self.s.execute(select(Company.id, Company.fy_end_month)
                                                      .where(Company.id.in_(cids)))} if cids and results else {}
        for ev in events:
            ev.revenue_pct = ev.revenue_inr = ev.revenue_fy_end = ev.revenue_basis = None
            if not ev.company_id or not results or ev.ist_date is None:
                continue
            r = results.get((ev.company_id, reference_year(ev.ist_date, months.get(ev.company_id) or 3)))
            if r is None:
                continue
            ev.revenue_inr, ev.revenue_fy_end, ev.revenue_basis = r.revenue_inr, r.fy_end, r.basis
            ev.revenue_pct = revenue_pct(ev.value_inr_sort, r.revenue_inr)
            if ev.revenue_pct is not None:
                st.with_revenue += 1

    def _ttm_revenue(self, events: list[OrderEvent], st: EnrichStats) -> None:
        """Each order against its company's revenue of the last four quarters whose results were out by its day
        (govorders.financials; nothing when those quarters are not in)."""
        from govorders.db.models import QuarterlyResult
        from govorders.financials import ttm_known_on
        from govorders.fundamentals import revenue_pct

        quarters: dict[int, dict[str, dict[date, QuarterlyResult]]] = defaultdict(lambda: defaultdict(dict))
        for r in self.s.scalars(select(QuarterlyResult).where(QuarterlyResult.status == "ok")):
            quarters[r.company_id][r.basis][r.period_end] = r
        months = {cid: m for cid, m in self.s.execute(select(Company.id, Company.fy_end_month)
                                                      .where(Company.id.in_(list(quarters))))} if quarters else {}
        for ev in events:
            ev.ttm_revenue_pct = ev.ttm_revenue_inr = ev.ttm_end = ev.ttm_basis = None
            if not ev.company_id or ev.company_id not in quarters or ev.ist_date is None:
                continue
            got = ttm_known_on(quarters[ev.company_id], ev.ist_date, months.get(ev.company_id) or 3)
            if got is None:
                continue
            ev.ttm_revenue_inr, ev.ttm_end, ev.ttm_basis = got
            ev.ttm_revenue_pct = revenue_pct(ev.value_inr_sort, ev.ttm_revenue_inr)
            if ev.ttm_revenue_pct is not None:
                st.with_ttm += 1

    def _order_book(self, events: list[OrderEvent], st: EnrichStats) -> None:
        """Each order's branch and unexecuted share, and each company's order book and valuation
        (govorders.orderbook)."""
        from govorders.config import get_settings
        from govorders.orderbook import rebuild

        st.order_book = rebuild(self.s, events, fresh_days=get_settings().fresh_days)

    def _record(self, events: list[OrderEvent], rows: dict[int, dict], st: EnrichStats) -> None:
        """Each order against its company's own record (its verified orders counted as inflow, earlier ones first),
        and facts worth checking (``caution``), stated as facts:

        * ``revenue_2x``: the order is at least twice the revenue of the year it is measured against;
        * ``buyer_unknown``: the filing neither names the buyer nor says what kind of buyer it is or where it is;
        * ``runup``: the stock beat the market by 20% or more in the ten sessions before the news;
        * ``burst``: five or more orders in 30 days that together are at least a year's revenue;
        * ``sme_first_foreign``: an SME company's first order from abroad in the data."""
        cids = sorted({e.company_id for e in events if e.company_id})
        sme = {cid: bool(x) for cid, x in self.s.execute(select(Company.id, Company.is_sme)
                                                          .where(Company.id.in_(cids)))} if cids else {}
        record: dict[int, list[OrderEvent]] = defaultdict(list)
        for e in events:
            if not e.needs_review and e.company_id and e.value_inr_sort and e.counts_as_inflow:
                record[e.company_id].append(e)
        for lst in record.values():
            lst.sort(key=lambda e: (e.ist_date, e.key))
        for e in events:
            e.x_median = e.prior_orders = e.prior_bigger = e.nth_from_buyer = None
            e.caution = None
            if not e.company_id:
                continue
            here = (e.ist_date, e.key)
            mine = record.get(e.company_id, [])
            before = [p for p in mine if (p.ist_date, p.key) < here]
            e.prior_orders = len(before)
            if e.value_inr_sort:
                recent = sorted(p.value_inr_sort for p in before if p.ist_date >= e.ist_date - RECORD_YEARS)
                if len(recent) >= RECORD_MIN:
                    e.x_median = round(e.value_inr_sort / _median(recent), 2)
                bigger = [p for p in before if p.value_inr_sort >= e.value_inr_sort]
                e.prior_bigger = bigger[-1].ist_date if bigger else None
            buyer = _buyer_key(e)
            if buyer is not None:
                e.nth_from_buyer = 1 + sum(1 for p in before if _buyer_key(p) == buyer)
            flags: list[str] = []
            if e.revenue_pct is not None and e.revenue_pct >= 200:
                flags.append("revenue_2x")
            if e.awarder_undisclosed and e.ownership in (None, "UNKNOWN") and not e.country:
                flags.append("buyer_unknown")
            runup = (rows.get(e.id) or {}).get("runup_10")
            if runup is not None and runup >= RUNUP_FLAG:
                flags.append("runup")
            if e.revenue_inr:
                window = [p for p in mine if e.ist_date - timedelta(days=BURST_DAYS - 1) <= p.ist_date
                          and (p.ist_date, p.key) <= here]
                if len(window) >= BURST_ORDERS and sum(p.value_inr_sort for p in window) >= e.revenue_inr:
                    flags.append("burst")
            if sme.get(e.company_id) and e.domicile == "INTERNATIONAL" and not any(
                    p.domicile == "INTERNATIONAL" for p in before):
                flags.append("sme_first_foreign")
            e.caution = flags or None
            if flags:
                st.with_caution += 1

    @staticmethod
    def _mcap(c: Company, ref_day: date | None, caps: list[tuple[date, int, int | None]],
              nse: _Series | None, bse: _Series | None, *,
              news_day: date | None = None) -> tuple[int | None, str | None, date | None]:
        """Market cap at the reference day's close, best source first, with the day it is as of: the
        market-cap file's day, the day of the close it was computed from, or (the last resort) the day the
        scrip master was fetched, which can be after the news.  A share count or scrip-master figure dated
        more than MCAP_FALLBACK_DAYS from the news is not used (none: better than a wrong size)."""
        near = ref_day or news_day

        def close_enough(d: date | None) -> bool:
            return d is not None and near is not None and abs((d - near).days) <= MCAP_FALLBACK_DAYS

        if ref_day is not None:
            i = bisect.bisect_right(caps, (ref_day, float("inf"), float("inf")))
            if i > 0 and (ref_day - caps[i - 1][0]).days <= MCAP_STALE_DAYS:
                return caps[i - 1][1], "nse_mcap", caps[i - 1][0]
            dated = (nse.dated_close(ref_day) if nse else None) or (bse.dated_close(ref_day) if bse else None)
            counted = [(abs((d - ref_day).days), d, sh) for d, _, sh in caps if sh and close_enough(d)]
            shares = min(counted)[2] if counted else None  # the share count nearest the news
            if dated and shares:
                return round(dated[1] * shares), "nse_shares", dated[0]
            if dated and c.mcap_cr and close_enough(c.mcap_as_of):
                base = (bse.close_on_or_before(c.mcap_as_of) if bse else None) or (
                    nse.close_on_or_before(c.mcap_as_of) if nse else None)
                if base:
                    return round(c.mcap_cr * CRORE / base * dated[1]), "bse_derived", dated[0]
        if c.mcap_cr and close_enough(c.mcap_as_of):
            return round(c.mcap_cr * CRORE), "scrip_master", c.mcap_as_of
        return None, None, None


RECORD_YEARS = timedelta(days=3 * 365)  # the company's orders an order is compared with
RECORD_MIN = 3  # at least this many of them for "× its median order"
RUNUP_FLAG = 0.20
BURST_DAYS, BURST_ORDERS = 30, 5
def _median(xs: list) -> float:
    xs = sorted(xs)
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def _round5(x: float | None) -> float | None:
    return None if x is None else round(x, 5)


def _buyer_key(e: OrderEvent) -> str | None:
    if e.awarder_undisclosed:
        return None
    if e.awarder_id:
        return f"id:{e.awarder_id}"
    name = "".join(ch for ch in (e.awarder_name or "").lower() if ch.isalnum())
    return f"name:{name}" if name else None


def _is_sme(ser: _Series, t0: date) -> bool:
    s = ser.series.get(t0) or next((v for _, v in sorted(ser.series.items(), reverse=True)), "")
    return s in NSE_SME_SERIES or s in BSE_SME_GROUPS


def _chunks(ids: list[int], n: int = 800):
    for i in range(0, len(ids), n):
        yield ids[i:i + n]
