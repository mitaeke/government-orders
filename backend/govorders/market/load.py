"""Fetch the exchanges' daily market files into the corpus and load them into the database.

Files are cached under the corpus (``raw/nse/pr/PRddmmyy.zip`` — shared with the NSE
announcement history — and ``raw/market/bse/BhavCopy_BSE_CM_YYYYMMDD.csv``, or before UDiFF
``raw/market/bse/EQ_ISINCODE_DDMMYY.zip``), so loading can be repeated without fetching again.
Loading one day replaces that day's rows (idempotent).
"""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from govorders.db.models import Company, CompanyIsin, CorporateAction, IndexDaily, IngestState, MarketCap, PriceDaily
from govorders.market.files import DayFiles, parse_bse_bhavcopy, parse_bse_old, parse_nse_pr

log = logging.getLogger(__name__)

MISSING_KEY = "market:missing_days"  # weekdays an exchange published no file for (holidays)
# BSE's UDiFF bhavcopy starts in 2024; before that the day's file is the older EQ_ISINCODE zip
BSE_UDIFF_FROM = date(2024, 1, 1)


def weekdays(start: date, end: date) -> Iterable[date]:
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def nse_pr_path(corpus_dir: Path, day: date) -> Path:
    return corpus_dir / "raw" / "nse" / "pr" / f"PR{day.strftime('%d%m%y')}.zip"


def bse_bhav_path(corpus_dir: Path, day: date) -> Path:
    return corpus_dir / "raw" / "market" / "bse" / f"BhavCopy_BSE_CM_{day.strftime('%Y%m%d')}.csv"


def bse_old_path(corpus_dir: Path, day: date) -> Path:
    return corpus_dir / "raw" / "market" / "bse" / f"EQ_ISINCODE_{day.strftime('%d%m%y')}.zip"


@dataclass
class MarketStats:
    fetched: int = 0
    missing: int = 0
    failed: int = 0
    days: int = 0
    prices: int = 0
    indices: int = 0
    mcaps: int = 0
    actions: int = 0
    unmapped: dict[str, int] = field(default_factory=lambda: {"NSE": 0, "BSE": 0})

    def summary(self) -> str:
        return (f"fetched={self.fetched} missing={self.missing} failed={self.failed} days={self.days} "
                f"prices={self.prices} indices={self.indices} mcaps={self.mcaps} actions={self.actions} "
                f"unmapped={self.unmapped}")


class MarketData:
    def __init__(self, session: Session, corpus_dir: Path, *, client=None,
                 progress: Callable[[str], None] | None = None) -> None:
        self.s = session
        self.corpus_dir = corpus_dir
        self.client = client
        self.progress = progress or log.info

    # -- fetching ------------------------------------------------------------------------------
    def _missing(self) -> dict[str, list[str]]:
        row = self.s.get(IngestState, MISSING_KEY)
        return dict(row.value or {}) if row is not None else {}

    def _save_missing(self, missing: dict[str, list[str]]) -> None:
        row = self.s.get(IngestState, MISSING_KEY)
        if row is None:
            row = IngestState(key=MISSING_KEY)
            self.s.add(row)
        row.value = {k: sorted(set(v)) for k, v in missing.items()}
        row.updated_at = datetime.now(UTC)

    def fetch(self, start: date, end: date, *, nse: bool = True, bse: bool = True) -> MarketStats:
        """Download the daily files that are not cached yet (about one request per second)."""
        from govorders.sources.bse import BseSource
        from govorders.sources.http import FetchError, PoliteClient
        from govorders.sources.nse import NseSource

        client = self.client or PoliteClient()
        st = MarketStats()
        missing = self._missing()
        today = datetime.now(UTC).date()
        for day in weekdays(start, end):
            for ex, enabled in (("NSE", nse), ("BSE", bse)):
                if not enabled or day.isoformat() in missing.get(ex, []):
                    continue
                path = nse_pr_path(self.corpus_dir, day) if ex == "NSE" else bse_bhav_path(self.corpus_dir, day)
                if path.exists() or (ex == "BSE" and bse_old_path(self.corpus_dir, day).exists()):
                    continue
                try:
                    if ex == "NSE":
                        data = NseSource(client).pr_bundle(day)
                    else:
                        data, path = self._bse_day(BseSource(client), day)
                except FetchError as exc:
                    if exc.status in (403, 404):
                        data = None
                    else:
                        st.failed += 1
                        self.progress(f"market {ex} {day}: {exc}")
                        continue
                if not data:
                    st.missing += 1
                    if (today - day).days > 3:  # old enough: a holiday, not a late file
                        missing.setdefault(ex, []).append(day.isoformat())
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                st.fetched += 1
        self._save_missing(missing)
        self.s.commit()
        self.progress(f"market fetch {start}..{end}: {st.summary()}")
        return st

    def _bse_day(self, src, day: date) -> tuple[bytes | None, Path]:
        """BSE's file of a day and where it goes: UDiFF from 2024, the older zip before (and as a fallback)."""
        if day >= BSE_UDIFF_FROM:
            data = src.bhavcopy(day)
            if data.lstrip().startswith(b"TradDt"):
                return data, bse_bhav_path(self.corpus_dir, day)
        data = src.bhavcopy_old(day)
        if data[:2] == b"PK":  # a zip, not the error page BSE answers for a day without trading
            return data, bse_old_path(self.corpus_dir, day)
        return None, bse_old_path(self.corpus_dir, day)

    # -- loading -------------------------------------------------------------------------------
    def _maps(self) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
        nse: dict[str, int] = {}
        bse: dict[str, int] = {}
        isin: dict[str, int] = {}
        cols = select(Company.id, Company.nse_symbol, Company.bse_scrip, Company.isin)
        for cid, sym, scrip, isn in self.s.execute(cols):
            if sym:
                nse[sym.upper()] = cid
            if scrip:
                bse[str(scrip)] = cid
            if isn:
                isin[isn] = cid
        for cid, isn in self.s.execute(select(CompanyIsin.company_id, CompanyIsin.isin)):
            isin.setdefault(isn, cid)
        return nse, bse, isin

    def load(self, start: date, end: date, *, companies: set[int] | None = None) -> MarketStats:
        """Load the cached files of these days.  With ``companies`` (the history walk: only the companies with
        orders around those days, so years of history stay small) only their prices, market caps and
        corporate actions are replaced; index levels always are."""
        st = MarketStats()
        nse_map, bse_map, isin_map = self._maps()
        if companies is not None:
            nse_map = {k: v for k, v in nse_map.items() if v in companies}
            bse_map = {k: v for k, v in bse_map.items() if v in companies}
            isin_map = {k: v for k, v in isin_map.items() if v in companies}
        for day in weekdays(start, end):
            loaded = False
            p = nse_pr_path(self.corpus_dir, day)
            if p.exists():
                try:
                    with zipfile.ZipFile(io.BytesIO(p.read_bytes())) as zf:
                        members = {n: zf.read(n) for n in zf.namelist()}
                except zipfile.BadZipFile:
                    st.failed += 1
                    self.progress(f"market NSE {day}: bad zip {p.name}")
                else:
                    self._store(parse_nse_pr(day, members), "NSE", nse_map, isin_map, st, companies)
                    loaded = True
            b, old = bse_bhav_path(self.corpus_dir, day), bse_old_path(self.corpus_dir, day)
            files = None
            if b.exists():
                files = parse_bse_bhavcopy(b.read_bytes())
            elif old.exists():
                files = parse_bse_old(old.read_bytes(), day)
            if files is not None and files.day == day:
                self._store(files, "BSE", bse_map, isin_map, st, companies)
                loaded = True
            if loaded:
                st.days += 1
                self.s.commit()
        self.progress(f"market load {start}..{end}: {st.summary()}")
        return st

    def _store(self, f: DayFiles, ex: str, key_map: dict[str, int], isin_map: dict[str, int], st: MarketStats,
               companies: set[int] | None = None) -> None:
        rows: dict[int, dict] = {}
        for p in f.prices:
            cid = key_map.get(p.key.upper()) or (isin_map.get(p.isin) if p.isin else None)
            if cid is None:
                if companies is None:
                    st.unmapped[ex] += 1
                continue
            prev = rows.get(cid)
            # one row per company and day: prefer the rolling series (EQ) over trade-for-trade
            if prev is not None and _series_rank(prev["series"]) <= _series_rank(p.series):
                continue
            rows[cid] = {"company_id": cid, "exchange": ex, "day": f.day, "series": p.series[:4], "close": p.close,
                         "prev_close": p.prev_close, "volume": p.volume, "turnover": p.turnover, "open": p.open,
                         "high": p.high, "low": p.low, "band": p.band}
        gone = delete(PriceDaily).where(PriceDaily.exchange == ex, PriceDaily.day == f.day)
        if companies is not None:
            gone = gone.where(PriceDaily.company_id.in_(sorted(companies)))
        self.s.execute(gone)
        if rows:
            self.s.execute(insert(PriceDaily), list(rows.values()))
        st.prices += len(rows)
        if ex != "NSE":
            return
        self.s.execute(delete(IndexDaily).where(IndexDaily.day == f.day))
        idx = {r.name: {"name": r.name[:60], "day": f.day, "close": r.close, "prev_close": r.prev_close,
                        "open": r.open, "high": r.high, "low": r.low} for r in f.indices}
        if idx:
            self.s.execute(insert(IndexDaily), list(idx.values()))
        st.indices += len(idx)
        caps: dict[int, dict] = {}
        for m in f.mcaps:
            cid = key_map.get(m.symbol.upper())
            if cid is None:
                continue
            if cid not in caps or _series_rank(m.series) < _series_rank(caps[cid]["_series"]):
                caps[cid] = {"company_id": cid, "day": f.day, "mcap_inr": m.mcap_inr, "shares": m.shares,
                             "source": "nse_mcap", "_series": m.series}
        gone = delete(MarketCap).where(MarketCap.day == f.day, MarketCap.source == "nse_mcap")
        if companies is not None:
            gone = gone.where(MarketCap.company_id.in_(sorted(companies)))
        self.s.execute(gone)
        if caps:
            self.s.execute(insert(MarketCap), [{k: v for k, v in c.items() if k != "_series"} for c in caps.values()])
        st.mcaps += len(caps)
        have = {(cid, ex_d, purpose) for cid, ex_d, purpose in self.s.execute(
            select(CorporateAction.company_id, CorporateAction.ex_date, CorporateAction.purpose)
            .where(CorporateAction.exchange == "NSE"))}
        new = []
        for a in f.actions:
            cid = key_map.get(a.symbol.upper())
            k = (cid, a.ex_date, a.purpose)
            if cid is None or k in have:
                continue
            have.add(k)
            new.append({"company_id": cid, "exchange": "NSE", "ex_date": a.ex_date, "purpose": a.purpose,
                        "record_date": a.record_date})
        if new:
            self.s.execute(insert(CorporateAction), new)
        st.actions += len(new)


def _series_rank(series: str) -> int:
    order = ("EQ", "BE", "BZ", "SM", "ST", "SZ", "A", "B", "T", "X", "XT", "M", "MT")
    return order.index(series) if series in order else len(order)
