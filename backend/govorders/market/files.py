"""Parsers for the exchanges' daily market files.

* **NSE PR bundle** (``PRddmmyy.zip``, the same daily file the announcement history comes
  from): ``pdDDMMYYYY.csv`` has every security's previous close, close, volume and turnover,
  and the index levels (rows with ``MKT = Y``); ``mcapDDMMYYYY.csv`` has issue size and market
  cap; ``bcDDMMYYYY.csv`` lists corporate actions with their ex-dates.
* **BSE bhavcopy** (UDiFF ``BhavCopy_BSE_CM_0_0_0_YYYYMMDD_F_0000.CSV``, from 2024): scrip code, ISIN,
  open, high, low, close, previous close, volume and turnover.  Before UDiFF, BSE's ``EQ_ISINCODE_DDMMYY.zip``
  carries the same figures (no date inside: the day is the file's).
* NSE's bundle also lists the securities that hit their **price band** (``bhDDMMYYYY.csv``: upper or lower
  circuit), kept with the day's price as ``band`` ("U" or "L").

The previous close in both files is the exchange's own, adjusted on ex-dates for splits and
bonuses, so ``close / prev_close - 1`` is a clean one-day return.
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime

# NSE series that are equity shares (rolling, trade-for-trade, SME); everything else in the
# file (bonds, G-secs, T-bills, InvITs, REITs, ETFs) is skipped.
NSE_EQUITY_SERIES = ("EQ", "BE", "BZ", "SM", "ST", "SZ")
NSE_SME_SERIES = frozenset({"SM", "ST", "SZ"})
BSE_SME_GROUPS = frozenset({"M", "MT", "MS"})


@dataclass(frozen=True)
class PriceRow:
    exchange: str
    key: str  # NSE symbol or BSE scrip code
    isin: str | None
    series: str
    day: date
    close: float
    prev_close: float | None
    volume: int | None
    turnover: float | None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    band: str | None = None  # "U": hit its upper price band (circuit) that day; "L": its lower one


@dataclass(frozen=True)
class IndexRow:
    name: str
    day: date
    close: float
    prev_close: float | None
    open: float | None = None
    high: float | None = None
    low: float | None = None


@dataclass(frozen=True)
class McapRow:
    symbol: str
    series: str
    day: date
    shares: int | None
    close: float | None
    mcap_inr: int


@dataclass(frozen=True)
class ActionRow:
    symbol: str
    series: str
    ex_date: date
    record_date: date | None
    purpose: str


@dataclass
class DayFiles:
    day: date
    prices: list[PriceRow] = field(default_factory=list)
    indices: list[IndexRow] = field(default_factory=list)
    mcaps: list[McapRow] = field(default_factory=list)
    actions: list[ActionRow] = field(default_factory=list)


def _num(value: str | None) -> float | None:
    v = (value or "").strip().replace(",", "")
    if not v or v in ("-", "NA"):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _int(value: str | None) -> int | None:
    f = _num(value)
    return None if f is None else round(f)


def _day(value: str | None) -> date | None:
    v = (value or "").strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


# NSE's indices were called "CNX …" until November 2015: their old names, as the benchmarks are known now
INDEX_RENAMES = {"CNX 500": "Nifty 500", "CNX Nifty": "Nifty 50", "S&P CNX Nifty": "Nifty 50",
                 "S&P CNX 500": "Nifty 500"}


def _rows(raw: bytes) -> list[dict[str, str]]:
    text = raw.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    return [{(k or "").strip(): (v or "").strip() for k, v in row.items() if k} for row in reader]


def _member(members: dict[str, bytes], prefix: str) -> bytes | None:
    for name, data in members.items():
        base = name.rsplit("/", 1)[-1].lower()
        if base.startswith(prefix) and base.endswith(".csv"):
            return data
    return None


def nse_band_hits(raw: bytes | None) -> dict[tuple[str, str], str]:
    """(symbol, series) -> "U" or "L" from NSE's price-band file (``HIGH/LOW`` H: upper band, L: lower)."""
    out: dict[tuple[str, str], str] = {}
    for r in _rows(raw) if raw else []:
        hl = (r.get("HIGH/LOW") or "").upper()[:1]
        if r.get("SYMBOL") and hl in ("H", "L"):
            out[(r["SYMBOL"], r.get("SERIES", ""))] = "U" if hl == "H" else "L"
    return out


def parse_nse_pr(day: date, members: dict[str, bytes]) -> DayFiles:
    """Prices, index levels, market caps, price-band hits and corporate actions from one NSE PR bundle."""
    out = DayFiles(day=day)
    pd_raw = _member(members, "pd")
    bands = nse_band_hits(_member(members, "bh"))
    if pd_raw:
        for r in _rows(pd_raw):
            close = _num(r.get("CLOSE_PRICE"))
            if close is None:
                continue
            mkt, series = r.get("MKT", ""), r.get("SERIES", "")
            if mkt == "Y":  # an index level
                name = r.get("SECURITY", "")
                name = INDEX_RENAMES.get(name, name)
                if name:
                    out.indices.append(IndexRow(name=name, day=day, close=close, prev_close=_num(r.get("PREV_CL_PR")),
                                                open=_num(r.get("OPEN_PRICE")), high=_num(r.get("HIGH_PRICE")),
                                                low=_num(r.get("LOW_PRICE"))))
                continue
            if mkt != "N" or series not in NSE_EQUITY_SERIES or not r.get("SYMBOL"):
                continue
            out.prices.append(PriceRow(
                exchange="NSE", key=r["SYMBOL"], isin=None, series=series, day=day, close=close,
                prev_close=_num(r.get("PREV_CL_PR")), volume=_int(r.get("NET_TRDQTY")),
                turnover=_num(r.get("NET_TRDVAL")), open=_num(r.get("OPEN_PRICE")), high=_num(r.get("HIGH_PRICE")),
                low=_num(r.get("LOW_PRICE")), band=bands.get((r["SYMBOL"], series)),
            ))
    mcap_raw = _member(members, "mcap")
    if mcap_raw:
        for r in _rows(mcap_raw):
            mcap = _num(r.get("Market Cap(Rs.)"))
            series = r.get("Series", "")
            if mcap is None or mcap <= 0 or series not in NSE_EQUITY_SERIES or not r.get("Symbol"):
                continue
            out.mcaps.append(McapRow(symbol=r["Symbol"], series=series, day=day, shares=_int(r.get("Issue Size")),
                                     close=_num(r.get("Close Price/Paid up value(Rs.)")), mcap_inr=round(mcap)))
    bc_raw = _member(members, "bc")
    if bc_raw:
        for r in _rows(bc_raw):
            ex = _day(r.get("EX_DT"))
            series = r.get("SERIES", "")
            if ex is None or series not in NSE_EQUITY_SERIES or not r.get("SYMBOL"):
                continue
            out.actions.append(ActionRow(symbol=r["SYMBOL"], series=series, ex_date=ex,
                                         record_date=_day(r.get("RECORD_DT")), purpose=r.get("PURPOSE", "")[:200]))
    return out


def parse_bse_bhavcopy(raw: bytes) -> DayFiles | None:
    """Equity prices from one BSE UDiFF bhavcopy (``None`` if the file holds no rows)."""
    rows = _rows(raw)
    day = next((d for d in (_day(r.get("TradDt")) for r in rows[:5]) if d), None)
    if day is None:
        return None
    out = DayFiles(day=day)
    for r in rows:
        if r.get("FinInstrmTp", "STK") != "STK":
            continue
        close = _num(r.get("ClsPric"))
        scrip = r.get("FinInstrmId", "")
        if close is None or not scrip.isdigit():
            continue
        out.prices.append(PriceRow(
            exchange="BSE", key=scrip, isin=r.get("ISIN") or None, series=r.get("SctySrs", ""), day=day,
            close=close, prev_close=_num(r.get("PrvsClsgPric")), volume=_int(r.get("TtlTradgVol")),
            turnover=_num(r.get("TtlTrfVal")), open=_num(r.get("OpnPric")), high=_num(r.get("HghPric")),
            low=_num(r.get("LwPric")),
        ))
    return out


# BSE's security types in the old bhavcopy: Q equity shares (the others are bonds, debentures, funds, preference)
BSE_OLD_EQUITY_TYPES = frozenset({"Q"})


def parse_bse_old(raw: bytes, day: date) -> DayFiles | None:
    """Equity prices from BSE's bhavcopy before UDiFF (``EQ_ISINCODE_DDMMYY.zip``: SC_CODE, SC_GROUP, SC_TYPE,
    OPEN, HIGH, LOW, CLOSE, PREVCLOSE, NO_OF_SHRS, NET_TURNOV, ISIN_CODE).  It has no date: ``day`` is the file's.
    ``None`` when the file is not that zip or holds no rows."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if not names:
                return None
            data = zf.read(names[0])
    except zipfile.BadZipFile:
        return None
    out = DayFiles(day=day)
    for r in _rows(data):
        if r.get("SC_TYPE", "").strip() not in BSE_OLD_EQUITY_TYPES:
            continue
        close = _num(r.get("CLOSE"))
        scrip = (r.get("SC_CODE") or "").strip()
        if close is None or not scrip.isdigit():
            continue
        out.prices.append(PriceRow(
            exchange="BSE", key=scrip, isin=(r.get("ISIN_CODE") or "").strip() or None,
            series=(r.get("SC_GROUP") or "").strip(), day=day, close=close, prev_close=_num(r.get("PREVCLOSE")),
            volume=_int(r.get("NO_OF_SHRS")), turnover=_num(r.get("NET_TURNOV")), open=_num(r.get("OPEN")),
            high=_num(r.get("HIGH")), low=_num(r.get("LOW")),
        ))
    return out if out.prices else None
