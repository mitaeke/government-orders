"""Market data: exchange file parsers, reaction day, abnormal returns, materiality, enrichment."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.base import get_engine, init_db
from govorders.db.models import (
    Announcement,
    Company,
    Document,
    EventMarket,
    EventTag,
    IndexDaily,
    MarketCap,
    OrderEvent,
    OrderItem,
    PriceDaily,
)
from govorders.enrich.market import Bar, Calendar, materiality_pct, news_days, price_reaction
from govorders.enrich.stage import EnrichStage
from govorders.market.files import parse_bse_bhavcopy, parse_nse_pr
from govorders.pipeline.dedup.stage import DedupStage

PD = b"""MKT,SERIES,SYMBOL,SECURITY,PREV_CL_PR,OPEN_PRICE,HIGH_PRICE,LOW_PRICE,CLOSE_PRICE,NET_TRDVAL,NET_TRDQTY,IND_SEC,CORP_IND,TRADES,HI_52_WK,LO_52_WK
Y, , ,Nifty 500,     23000.00,     23010.00,     23100.00,     22900.00,     23230.00,0.00,0,Y, ,0,         0.00,         0.00
N,EQ,ALPHA,ALPHA INFRA LTD,      100.00,      101.00,      112.00,      100.00,      110.00,               1100000.00,10000,N, ,100,      150.00,       80.00
N,GS,GS2030,GOI LOAN 2030,      100.00,      100.00,      100.00,      100.00,      100.10,0.00,5,N, ,1,      101.00,       99.00
N,SM,SMECO,SME CO LTD,       50.00,       50.00,       52.00,       50.00,       51.00,               51000.00,1000,N, ,4,       60.00,       40.00
"""
MCAP = b"""Trade Date,Symbol,Series,Security Name,Category,Last Trade Date,Face Value(Rs.),Issue Size,Close Price/Paid up value(Rs.),Market Cap(Rs.)
02 DEC 2026,ALPHA,EQ,ALPHA INFRA LTD           ,Listed    ,02 DEC 2026,               10.00,          50000000,            110.00,     5500000000.00
"""
BC = b"""SERIES,SYMBOL,SECURITY,RECORD_DT,BC_STRT_DT,BC_END_DT,EX_DT,ND_STRT_DT,ND_END_DT,PURPOSE
EQ,ALPHA,Alpha Infra Ltd,2026-12-04,,,2026-12-04,,,BONUS 1:1
N1,ALPHA30,Alpha Infra Ltd,2026-12-04,,,2026-12-04,,,INTEREST PAYMENT
"""
BHAV = b"""TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4
2026-12-02,2026-12-02,CM,BSE,STK,543210,INE000A01010,BETA,X,,,,,BETA POWER LTD,20.00,21.00,19.50,20.50,20.50,20.00,,20.45,,,5000,102500.00,40,F1,1,,,,,
2026-12-02,2026-12-02,CM,BSE,STK,ABC123,INE000A01011,JUNK,F,,,,,SOME BOND,1.00,1.00,1.00,1.00,1.00,1.00,,1.00,,,1,1.00,1,F1,1,,,,,
"""


def test_nse_pr_bundle_rows():
    f = parse_nse_pr(date(2026, 12, 2), {"pd02122026.csv": PD, "mcap02122026.csv": MCAP, "bc02122026.csv": BC})
    assert [(r.key, r.series, r.close, r.prev_close, r.volume) for r in f.prices] == [
        ("ALPHA", "EQ", 110.0, 100.0, 10000), ("SMECO", "SM", 51.0, 50.0, 1000)]  # the G-sec is skipped
    assert [(i.name, i.close) for i in f.indices] == [("Nifty 500", 23230.0)]
    assert [(m.symbol, m.shares, m.mcap_inr) for m in f.mcaps] == [("ALPHA", 50000000, 5500000000)]
    assert [(a.symbol, a.ex_date, a.purpose) for a in f.actions] == [("ALPHA", date(2026, 12, 4), "BONUS 1:1")]


def test_bse_bhavcopy_rows():
    f = parse_bse_bhavcopy(BHAV)
    assert f is not None and f.day == date(2026, 12, 2)
    assert [(r.key, r.isin, r.close, r.prev_close, r.volume) for r in f.prices] == [
        ("543210", "INE000A01010", 20.5, 20.0, 5000)]


# Mon 30 Nov .. Fri 11 Dec 2026 (no holidays); Sat/Sun are not trading days
DAYS = [date(2026, 11, 30) + timedelta(days=i) for i in range(12) if (date(2026, 11, 30) + timedelta(days=i)).weekday() < 5]
CAL = Calendar(DAYS)


def ist(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=UTC) - timedelta(hours=5, minutes=30)


@pytest.mark.parametrize("when, ref, t0", [
    (ist(2026, 12, 2, 11, 0), date(2026, 12, 1), date(2026, 12, 2)),   # during market hours: same day
    (ist(2026, 12, 2, 8, 0), date(2026, 12, 1), date(2026, 12, 2)),    # before the open: same day
    (ist(2026, 12, 2, 15, 30), date(2026, 12, 2), date(2026, 12, 3)),  # at/after the close: next day
    (ist(2026, 12, 2, 21, 0), date(2026, 12, 2), date(2026, 12, 3)),
    (ist(2026, 12, 5, 10, 0), date(2026, 12, 4), date(2026, 12, 7)),   # Saturday: Monday reacts
])
def test_reaction_day(when, ref, t0):
    assert news_days(when, when.date(), CAL)[:2] == (ref, t0)


def test_reaction_day_without_time_uses_the_date():
    ref, t0, flags = news_days(None, date(2026, 12, 2), CAL)
    assert (ref, t0, flags) == (date(2026, 12, 1), date(2026, 12, 2), ["time_unknown"])


def test_abnormal_returns_and_volume():
    bench = {d: Bar(100.0, 100.0, None) for d in DAYS}  # flat market
    bench[date(2026, 12, 3)] = Bar(101.0, 100.0, None)  # market +1 % on T0
    bars = {}
    for d in DAYS:
        bars[d] = Bar(50.0, 50.0, 1000)
    bars[date(2026, 12, 3)] = Bar(55.0, 50.0, 5000)  # stock +10 % on T0 with 5x volume
    bars[date(2026, 12, 4)] = Bar(56.1, 55.0, 2000)  # +2 % on T+1
    del bars[date(2026, 12, 7)]  # no trade on T+2: zero return
    r = price_reaction(date(2026, 12, 3), CAL, bars, bench)
    assert r.ret_t0 == pytest.approx(0.10)
    assert r.ar_t0 == pytest.approx(0.09)
    assert r.ar_t1 == pytest.approx(0.02)
    assert r.car_0_5 == pytest.approx(0.11)
    assert r.complete is True
    assert "no_trade_sessions" in r.flags
    # only 3 sessions of history before T0 (30 Nov, 1, 2 Dec): too short for a volume ratio
    assert r.vol_ratio is None and "short_history" in r.flags


def test_incomplete_window_and_volume_ratio():
    days = [date(2026, 10, 1) + timedelta(days=i) for i in range(80)]
    days = [d for d in days if d.weekday() < 5]
    cal = Calendar(days)
    t0 = days[-3]  # only T0..T+2 observed so far
    bench = {d: Bar(100.0, 100.0, None) for d in days}
    bars = {d: Bar(10.0, 10.0, 100) for d in days}
    bars[t0] = Bar(10.5, 10.0, 400)
    r = price_reaction(t0, cal, bars, bench)
    assert r.complete is False and "window_incomplete" in r.flags
    assert r.car_0_5 == pytest.approx(0.05)
    assert r.vol_ratio == 4.0


def test_materiality():
    assert materiality_pct(1_000_000_000, 5_000_000_000) == 20.0
    assert materiality_pct(None, 5) is None and materiality_pct(5, 0) is None


def test_enrich_stage_end_to_end(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'm.db'}")
    init_db(eng)
    with Session(eng) as s:
        co = Company(name="Alpha Infra Ltd", nse_symbol="ALPHA", mcap_cr=600.0, mcap_as_of=date(2026, 12, 11))
        s.add(co)
        s.flush()
        doc = Document(sha256="1" * 64, ext="pdf", size=1, path="x.pdf", text_hash="t",
                       body_text="Letter of Acceptance for supply of Kavach equipment for South Central Railway")
        s.add(doc)
        s.flush()
        a = Announcement(exchange="BSE", source="bse_api", exch_id="B1", company_id=co.id, company_name=co.name,
                         subject="Award of Order", headline="Alpha receives order from South Central Railway",
                         tier="order", disseminated_at=ist(2026, 12, 2, 18, 0), ist_date=date(2026, 12, 2),
                         document_id=doc.id, status="processed", decision="order")
        s.add(a)
        s.flush()
        s.add(OrderItem(announcement_id=a.id, item_index=0, company_id=co.id, value_basis="exact", currency="INR",
                        amount="1100000000", value_inr_min=1_100_000_000, value_inr_max=1_100_000_000,
                        value_inr_sort=1_100_000_000, value_level=3, awarder_name="South Central Railway",
                        awarder_level=3, ownership="GOVERNMENT", domicile="DOMESTIC", subclass="central_govt",
                        stage="LOA", nature="Supply of Kavach equipment", evidence={}))
        for d in DAYS:
            s.add(IndexDaily(name="Nifty 500", day=d, close=100.0, prev_close=100.0))
            up = d == date(2026, 12, 3)
            s.add(PriceDaily(company_id=co.id, exchange="NSE", day=d, series="EQ", close=110.0 if up else 100.0,
                             prev_close=100.0, volume=1000))
        s.add(MarketCap(company_id=co.id, day=date(2026, 12, 2), mcap_inr=5_500_000_000, shares=55_000_000,
                        source="nse_mcap"))
        s.commit()
        DedupStage(s).run()
        st = EnrichStage(s).run()
        s.commit()
        ev = s.scalars(select(OrderEvent)).one()
        m = s.get(EventMarket, ev.id)
        assert (m.ref_day, m.t0, m.mcap_source, m.mcap_inr) == (date(2026, 12, 2), date(2026, 12, 3), "nse_mcap",
                                                                5_500_000_000)
        assert ev.materiality_pct == 20.0
        assert m.ar_t0 == pytest.approx(0.10) and m.exchange == "NSE" and m.benchmark == "Nifty 500"
        assert ev.sector == "railways"
        tags = {(t.kind, t.value) for t in s.scalars(select(EventTag))}
        assert ("scheme", "kavach") in tags and ("sector", "railways") in tags
        assert st.with_reaction == 1 and st.schemes == 1


def test_run_up_gap_band_and_liquidity():
    """The ten sessions before T0 added up (abnormal), T0's open against the previous close (less the index's),
    the price band on T0, and the median value traded in the 20 sessions before T0."""
    from govorders.enrich.market import IST, news_timing

    days = [d for d in (date(2026, 10, 1) + timedelta(days=i) for i in range(70)) if d.weekday() < 5]
    cal = Calendar(days)
    t0 = days[40]
    bench = {d: Bar(100.0, 100.0, None, 100.0) for d in days}
    bench[t0] = Bar(101.0, 100.0, None, 100.5)  # the index opens +0.5%
    bars = {d: Bar(10.0, 10.0, 1_000_000) for d in days}  # ₹1 Cr traded a session
    for k in range(1, 11):  # +3% a session over the ten before T0
        bars[days[40 - k]] = Bar(10.3, 10.0, 1_000_000)
    bars[t0] = Bar(11.0, 10.0, 3_000_000, 10.8, "U")  # opens +8%, closes at its upper band
    r = price_reaction(t0, cal, bars, bench)
    assert r.runup_10 == pytest.approx(0.30)
    assert r.gap_t0 == pytest.approx(0.08) and r.gap_ar_t0 == pytest.approx(0.075)
    assert r.circuit_t0 == "upper"
    assert r.turnover_cr == pytest.approx(1.015)  # 20 sessions, 10 at ₹1 Cr and 10 at ₹1.03 Cr: the middle two
    # a session missing in the ten (the index has no level): no run-up rather than a partial one
    del bench[days[35]]
    assert price_reaction(t0, cal, bars, bench).runup_10 is None
    # when the news came out
    at = lambda d, h, m: datetime(d.year, d.month, d.day, h, m, tzinfo=IST)  # noqa: E731
    assert news_timing(at(t0, 8, 40), cal) == "pre_open"
    assert news_timing(at(t0, 11, 0), cal) == "market_hours"
    assert news_timing(at(t0, 18, 5), cal) == "after_close"
    assert news_timing(at(date(2026, 10, 3), 12, 0), cal) == "closed_day"  # a Saturday
    assert news_timing(at(days[-1] + timedelta(days=3), 12, 0), cal) is None  # past the last day known
    assert news_timing(None, cal) is None


def test_an_order_against_the_company_record_and_facts_worth_checking(tmp_path):
    """× the company's median order of the three years before, its last order at least as large, the nth order
    from this buyer, and the caution facts (stated as facts)."""
    from govorders.db.models import Company, OrderEvent

    eng = get_engine(f"sqlite:///{tmp_path / 'r.db'}")
    init_db(eng)
    cr = 10**7

    def ev(s, key, day, value_cr, **kw):
        v = int(value_cr * cr)
        e = OrderEvent(key=key, company_id=kw.pop("company_id"), company_name="Alpha Ltd", ist_date=day, fy="FY27",
                       fy_q="FY27-Q3", needs_review=kw.pop("needs_review", False), value_basis="exact",
                       value_inr_min=v, value_inr_max=v, value_inr_sort=v, amount=str(v), currency="INR",
                       counts_as_inflow=kw.pop("counts_as_inflow", True), domicile=kw.pop("domicile", "DOMESTIC"),
                       ownership=kw.pop("ownership", "GOVERNMENT"), awarder_name=kw.pop("awarder_name", "NHAI"),
                       **kw)
        s.add(e)
        return e

    with Session(eng) as s:
        c = Company(name="Alpha Ltd", bse_scrip=543210, is_sme=True)
        s.add(c)
        s.flush()
        ev(s, "a1", date(2024, 1, 10), 10, company_id=c.id)
        ev(s, "a2", date(2025, 3, 5), 40, company_id=c.id, awarder_name="Indian Railways")
        ev(s, "a3", date(2026, 1, 20), 20, company_id=c.id)
        ev(s, "a4", date(2026, 12, 1), 30, company_id=c.id)
        ev(s, "a5", date(2026, 12, 8), 5, company_id=c.id, domicile="INTERNATIONAL", ownership="PRIVATE",
           awarder_name="Foreign Co")
        ev(s, "a6", date(2026, 12, 9), 1, company_id=c.id, awarder_undisclosed=True, awarder_name=None,
           ownership="UNKNOWN")
        ev(s, "l1", date(2026, 12, 9), 500, company_id=c.id, counts_as_inflow=False)  # an L1: not its record
        s.commit()
        EnrichStage(s).run()
        s.commit()
        got = {e.key: e for e in s.scalars(select(OrderEvent))}
    a4 = got["a4"]
    assert a4.prior_orders == 3 and a4.x_median == 1.5 and a4.prior_bigger == date(2025, 3, 5)
    assert a4.nth_from_buyer == 3  # NHAI's third order to the company (a1, a3, a4)
    assert got["a2"].prior_bigger is None and got["a2"].nth_from_buyer == 1
    assert got["a1"].x_median is None  # fewer than three earlier orders
    assert got["a5"].caution == ["sme_first_foreign"]
    assert got["a6"].caution == ["buyer_unknown"]
    assert got["a4"].caution is None
