"""The exchanges' daily market files: open/high/low with the close, NSE's price-band (circuit) hits, and BSE's
bhavcopy before UDiFF (2024), which the history walk needs for companies listed only on BSE."""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pytest
from sqlalchemy.orm import Session

from govorders.cloud import _raw_day
from govorders.db.base import get_engine, init_db
from govorders.db.models import Company, IndexDaily, PriceDaily
from govorders.market.files import nse_band_hits, parse_bse_old, parse_nse_pr
from govorders.market.load import MarketData, MarketStats, bse_bhav_path, bse_old_path

# a row as BSE's 15 June 2017 file has it (padded name and group), a debenture, and an SME scrip
OLD_BSE = (
    "SC_CODE,SC_NAME,SC_GROUP,SC_TYPE,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,NO_TRADES,NO_OF_SHRS,NET_TURNOV,TDCLOINDI,"
    "ISIN_CODE,FILLER1,FILLER2,FILLER3\n"
    "500002,ABB LTD.    ,A ,Q,1454.05,1523.80,1454.05,1505.15,1505.15,1457.40,835,27241,40430062.00,,INE117A01022,,,\n"
    "934567,SOME NCD     ,F ,D,1000.00,1000.00,1000.00,1000.00,1000.00,1000.00,1,10,10000.00,,INE000X07011,,,\n"
    "538001,SME CO LTD   ,M ,Q,40.00,42.00,40.00,42.00,42.00,40.00,3,6000,250000.00,,INE111S01011,,,\n"
)


def _zip(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, text)
    return buf.getvalue()


def test_bses_bhavcopy_before_udiff_is_read_from_its_zip():
    day = date(2017, 6, 15)
    f = parse_bse_old(_zip("EQ_ISINCODE_150617.CSV", OLD_BSE), day)
    assert f is not None and f.day == day
    assert [p.key for p in f.prices] == ["500002", "538001"]  # equity shares only (SC_TYPE Q)
    abb = f.prices[0]
    assert (abb.exchange, abb.series, abb.isin) == ("BSE", "A", "INE117A01022")
    assert (abb.open, abb.high, abb.low, abb.close, abb.prev_close) == (1454.05, 1523.80, 1454.05, 1505.15, 1457.40)
    assert (abb.volume, abb.turnover, abb.band) == (27241, 40430062.0, None)
    assert f.prices[1].series == "M"  # BSE's SME group, as the reaction's benchmark choice reads it
    # BSE answers a day without trading with a web page, not a zip
    assert parse_bse_old(b"<!DOCTYPE html><html>...", day) is None
    assert parse_bse_old(_zip("readme.txt", "nothing"), day) is None


def test_nses_bundle_gives_open_high_low_and_the_days_band_hits():
    pd = ("MKT,SERIES,SYMBOL,SECURITY,PREV_CL_PR,OPEN_PRICE,HIGH_PRICE,LOW_PRICE,CLOSE_PRICE,NET_TRDVAL,NET_TRDQTY,"
          "IND_SEC,CORP_IND,TRADES,HI_52_WK,LO_52_WK\n"
          "Y, , ,CNX 500,     8000.00,     8010.00,     8050.00,     7990.00,     8040.00,0,0,Y, ,0,0,0\n"
          "N,EQ,UPCO,UP CO LTD,100.00,102.00,110.00,101.00,110.00,1000000.00,10000,N, ,100,110,50\n"
          "N,EQ,DOWNCO,DOWN CO LTD,50.00,49.00,49.50,45.00,45.00,500000.00,10000,N, ,90,80,40\n"
          "N,SM,FLATCO,FLAT CO LTD,20.00,20.00,20.00,20.00,20.00,2000.00,100,N, ,3,25,15\n")
    bh = "SYMBOL,SERIES,SECURITY,HIGH/LOW\nUPCO,EQ,UP CO LTD,H\nDOWNCO,EQ,DOWN CO LTD,L\nOTHER,BE,OTHER LTD,H\n"
    f = parse_nse_pr(date(2017, 6, 15), {"Pd150617.csv": pd.encode(), "bh150617.csv": bh.encode()})
    by = {p.key: p for p in f.prices}
    assert (by["UPCO"].open, by["UPCO"].high, by["UPCO"].low, by["UPCO"].close) == (102.0, 110.0, 101.0, 110.0)
    assert (by["UPCO"].band, by["DOWNCO"].band, by["FLATCO"].band) == ("U", "L", None)
    idx = f.indices[0]
    assert (idx.name, idx.open, idx.high, idx.low, idx.close) == ("Nifty 500", 8010.0, 8050.0, 7990.0, 8040.0)
    assert nse_band_hits(None) == {} and nse_band_hits(b"SYMBOL,SERIES,SECURITY,HIGH/LOW\nX,EQ,X,?\n") == {}


class Bse:
    """BSE's two daily files, as the fetch sees them."""

    def __init__(self, udiff: bytes, old: bytes):
        self.udiff, self.old, self.calls = udiff, old, []

    def bhavcopy(self, day):
        self.calls.append(("udiff", day))
        return self.udiff

    def bhavcopy_old(self, day):
        self.calls.append(("old", day))
        return self.old


@pytest.fixture()
def session(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'm.db'}")
    init_db(eng)
    with Session(eng) as s:
        yield s


def test_bses_file_is_udiff_from_2024_and_the_older_zip_before_it(session, tmp_path):
    md = MarketData(session, tmp_path)
    udiff, old, page = b"TradDt,BizDt,Sgmt\n", _zip("EQ.CSV", OLD_BSE), b"<html>no file</html>"
    src = Bse(udiff, old)
    data, path = md._bse_day(src, date(2024, 1, 15))
    assert data == udiff and path == bse_bhav_path(tmp_path, date(2024, 1, 15)) and src.calls == [("udiff", date(2024, 1, 15))]
    src = Bse(udiff, old)
    data, path = md._bse_day(src, date(2017, 6, 15))  # before UDiFF: the old zip only
    assert data == old and path == bse_old_path(tmp_path, date(2017, 6, 15)) and src.calls == [("old", date(2017, 6, 15))]
    src = Bse(page, old)  # a 2024 day UDiFF does not have: the old zip is tried
    data, path = md._bse_day(src, date(2024, 2, 1))
    assert data == old and path.name == "EQ_ISINCODE_010224.zip"
    data, _ = md._bse_day(Bse(page, page), date(2017, 6, 17))  # a Saturday: neither file
    assert data is None


def test_a_loaded_day_keeps_open_high_low_and_band(session, tmp_path):
    co = Company(name="ABB Ltd", bse_scrip=500002, nse_symbol="UPCO")
    session.add(co)
    session.commit()
    day = date(2017, 6, 15)
    old = bse_old_path(tmp_path, day)
    old.parent.mkdir(parents=True)
    old.write_bytes(_zip("EQ_ISINCODE_150617.CSV", OLD_BSE))
    st = MarketData(session, tmp_path, progress=lambda _m: None).load(day, day)
    assert st.days == 1 and st.prices == 1
    row = session.query(PriceDaily).one()
    assert (row.exchange, row.open, row.high, row.low, row.close, row.band) == ("BSE", 1454.05, 1523.80, 1454.05,
                                                                                1505.15, None)
    pd = ("MKT,SERIES,SYMBOL,SECURITY,PREV_CL_PR,OPEN_PRICE,HIGH_PRICE,LOW_PRICE,CLOSE_PRICE,NET_TRDVAL,NET_TRDQTY\n"
          "Y, , ,Nifty 500,8000,8010,8050,7990,8040,0,0\nN,EQ,UPCO,UP CO,100,102,110,101,110,1,1\n")
    files = parse_nse_pr(day, {"pd.csv": pd.encode(), "bh.csv": b"SYMBOL,SERIES,SECURITY,HIGH/LOW\nUPCO,EQ,UP,H\n"})
    md = MarketData(session, tmp_path)
    md._store(files, "NSE", {"UPCO": co.id}, {}, MarketStats())
    nse = session.query(PriceDaily).filter_by(exchange="NSE").one()
    assert (nse.open, nse.high, nse.low, nse.band) == (102.0, 110.0, 101.0, "U")
    idx = session.query(IndexDaily).one()
    assert (idx.open, idx.high, idx.low) == (8010.0, 8050.0, 7990.0)


def test_bses_older_files_are_pruned_by_their_day():
    assert _raw_day("EQ_ISINCODE_150617.zip") == date(2017, 6, 15)
    assert _raw_day("PR150617.zip") == date(2017, 6, 15)
    assert _raw_day("BhavCopy_BSE_CM_20240115.csv") == date(2024, 1, 15)
    assert _raw_day("EQ_ISINCODE_150617.CSV") is None
