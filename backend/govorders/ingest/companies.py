"""Company identity: one row per listed company, joined across BSE and NSE by ISIN.

Sources: BSE ``ListofScripData`` (scrip code, symbol, ISIN, market cap), NSE ``EQUITY_L.csv``
and ``SME_EQUITY_L.csv`` (symbol, name, ISIN).  Raw files are kept in the corpus.  Companies
seen only in announcements (debt-only issuers, delisted scrips) are created on the fly from the
announcement and marked ``source="announcement"``.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.models import Company, CompanyIsin
from govorders.util.names import norm_name

log = logging.getLogger(__name__)


@dataclass
class MasterRow:
    name: str
    isin: str | None
    bse_scrip: int | None = None
    bse_symbol: str | None = None
    nse_symbol: str | None = None
    is_sme: bool = False
    bse_group: str | None = None
    mcap_cr: float | None = None
    industry: str | None = None
    status: str | None = None  # active | suspended | delisted


def parse_bse_scrips(rows: list[dict]) -> list[MasterRow]:
    out = []
    for r in rows:
        try:
            scrip = int(str(r.get("SCRIP_CD") or "").strip())
        except ValueError:
            continue
        try:
            mcap = float(str(r.get("Mktcap") or "").replace(",", "")) if r.get("Mktcap") else None
        except ValueError:
            mcap = None
        if mcap is not None and mcap <= 0:
            mcap = None  # a delisted scrip's "0.00" is no market cap
        group = (r.get("GROUP") or "").strip() or None
        isin = (r.get("ISIN_NUMBER") or "").strip()
        # rights entitlements (group R, ISIN INE…2…) and partly paid shares (IN9…) are not companies
        if (group or "").upper() == "R" or isin.startswith("IN9"):
            continue
        out.append(MasterRow(
            name=(r.get("Issuer_Name") or r.get("Scrip_Name") or "").strip(),
            isin=(r.get("ISIN_NUMBER") or "").strip() or None, bse_scrip=scrip,
            bse_symbol=(r.get("scrip_id") or "").strip() or None, bse_group=group,
            is_sme=bool(group and group.upper().startswith("M")), mcap_cr=mcap,
            industry=(r.get("INDUSTRY") or "").strip() or None,
            status=(str(r.get("Status") or "").strip().lower() or None),
        ))
    return out


def parse_nse_equity_csv(raw: bytes, *, sme: bool = False) -> list[MasterRow]:
    text = raw.decode("utf-8-sig", errors="replace")
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        rec = {(k or "").strip().upper().replace("_", " "): (v or "").strip() for k, v in row.items()}
        sym = rec.get("SYMBOL")
        if not sym:
            continue
        out.append(MasterRow(name=rec.get("NAME OF COMPANY", ""), isin=rec.get("ISIN NUMBER") or None,
                             nse_symbol=sym, is_sme=sme, status="active"))
    return out


def upsert_companies(
    session: Session, bse: list[MasterRow], nse: list[MasterRow], *, as_of: date | None = None
) -> dict:
    """Merge master rows into ``companies`` (match by ISIN, then by exchange code)."""
    as_of = as_of or datetime.now(UTC).date()
    existing = session.scalars(select(Company)).all()
    by_isin = {c.isin: c for c in existing if c.isin}
    by_scrip = {c.bse_scrip: c for c in existing if c.bse_scrip}
    by_symbol = {c.nse_symbol: c for c in existing if c.nse_symbol}
    for ci in session.scalars(select(CompanyIsin)).all():
        by_isin.setdefault(ci.isin, ci.company)
    stats = {"created": 0, "updated": 0}
    now = datetime.now(UTC)

    def _get(row: MasterRow) -> Company | None:
        if row.isin and row.isin in by_isin:
            return by_isin[row.isin]
        if row.bse_scrip and row.bse_scrip in by_scrip:
            return by_scrip[row.bse_scrip]
        if row.nse_symbol and row.nse_symbol in by_symbol:
            return by_symbol[row.nse_symbol]
        return None

    for row in [*bse, *nse]:
        c = _get(row)
        if c is None:
            c = Company(name=row.name, source="master")
            session.add(c)
            stats["created"] += 1
        else:
            stats["updated"] += 1
            c.updated_at = now
        # NSE names are full legal names; prefer them, else keep the BSE issuer name
        if row.nse_symbol or not c.name:
            c.name = row.name or c.name
        c.name_norm = norm_name(c.name, drop_legal=True)
        if row.bse_scrip and not c.bse_scrip and row.bse_scrip not in by_scrip:
            c.bse_scrip = row.bse_scrip
            by_scrip[row.bse_scrip] = c
        if row.bse_symbol:
            c.bse_symbol = row.bse_symbol
        if row.nse_symbol and not c.nse_symbol and row.nse_symbol not in by_symbol:
            c.nse_symbol = row.nse_symbol
            by_symbol[row.nse_symbol] = c
        if row.isin:
            if c.isin != row.isin:
                if c.isin:
                    c.isins.append(CompanyIsin(isin=c.isin, last_seen=as_of))
                c.isin = row.isin
            by_isin[row.isin] = c
        c.is_sme = c.is_sme or row.is_sme
        if row.bse_group:
            c.bse_group = row.bse_group
        if row.mcap_cr is not None:
            c.mcap_cr, c.mcap_as_of = row.mcap_cr, as_of
        if row.industry:
            c.industry = row.industry
        if row.status:  # NSE's rows come after BSE's: a company listed on NSE ends up active, whatever BSE says
            c.listing_status = row.status
    session.flush()
    return stats


class CompanyResolver:
    """Find the company of an announcement (BSE scrip code, NSE symbol, ISIN, or name)."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.reload()

    def reload(self) -> None:
        cs = self.session.scalars(select(Company)).all()
        self.by_scrip = {c.bse_scrip: c for c in cs if c.bse_scrip}
        self.by_symbol = {c.nse_symbol.upper(): c for c in cs if c.nse_symbol}
        self.by_bse_symbol = {c.bse_symbol.upper(): c for c in cs if c.bse_symbol}
        self.by_isin = {c.isin: c for c in cs if c.isin}
        self.by_name: dict[str, list[Company]] = {}
        for c in cs:
            if c.name_norm:
                self.by_name.setdefault(c.name_norm, []).append(c)

    def _unique_name(self, name: str, prefer: str | None = None) -> Company | None:
        """The company with this normalised name, if there is exactly one plausible candidate."""
        key = norm_name(name, drop_legal=True)
        if not key:  # a blank name names no company
            return None
        hits = self.by_name.get(key, [])
        if len(hits) <= 1:
            return hits[0] if hits else None
        for pick in (
            (lambda c: bool(c.nse_symbol)) if prefer == "nse" else (lambda c: bool(c.bse_scrip)),
            lambda c: c.listing_status != "delisted",  # a name a delisted company shared: the one still listed
            lambda c: c.isin is not None and c.isin.startswith("INE"),  # equity ISIN over funds/debt
            lambda c: c.source == "master",
        ):
            cand = [c for c in hits if pick(c)]
            if len(cand) == 1:
                return cand[0]
            if cand:
                hits = cand
        return None

    def for_bse(self, scrip: int | str | None, name: str) -> Company:
        try:
            code = int(str(scrip).strip()) if scrip not in (None, "") else None
        except ValueError:
            code = None
        if code and code in self.by_scrip:
            return self.by_scrip[code]
        c = self._unique_name(name, prefer="bse")
        if c is not None and (code is None or c.bse_scrip is None):
            if code is not None:  # a scrip missing from the master (e.g. renamed): learn its code
                c.bse_scrip = code
                self.by_scrip[code] = c
            return c
        return self._create(name, bse_scrip=code)

    def for_nse(self, *, name: str, symbol: str | None = None, isin: str | None = None,
                link_prefix: str | None = None) -> Company:
        if isin and isin in self.by_isin:
            return self.by_isin[isin]
        if symbol and symbol.upper() in self.by_symbol:
            return self.by_symbol[symbol.upper()]
        c = self._unique_name(name, prefer="nse")
        if c is not None:
            return c
        if link_prefix:
            p = link_prefix.upper()
            for cand in (p, p.rstrip("0123456789")):
                if cand in self.by_symbol:
                    return self.by_symbol[cand]
        return self._create(name, nse_symbol=symbol.upper() if symbol else None)

    def attach_codes(self, c: Company, *, bse_scrip: int | None = None, nse_symbol: str | None = None,
                     isin: str | None = None) -> None:
        """Learn exchange codes from an XBRL header (it carries scrip code, symbol and ISIN)."""
        if bse_scrip and not c.bse_scrip and bse_scrip not in self.by_scrip:
            c.bse_scrip = bse_scrip
            self.by_scrip[bse_scrip] = c
        if nse_symbol and not c.nse_symbol and nse_symbol.upper() not in self.by_symbol:
            c.nse_symbol = nse_symbol.upper()
            self.by_symbol[c.nse_symbol] = c
        if isin and not c.isin and isin not in self.by_isin:
            c.isin = isin
            self.by_isin[isin] = c

    def _create(self, name: str, *, bse_scrip: int | None = None, nse_symbol: str | None = None) -> Company:
        c = Company(name=name.strip() or "(unknown)", bse_scrip=bse_scrip, nse_symbol=nse_symbol,
                    name_norm=norm_name(name, drop_legal=True), source="announcement")
        self.session.add(c)
        self.session.flush()
        if bse_scrip:
            self.by_scrip[bse_scrip] = c
        if nse_symbol:
            self.by_symbol[nse_symbol] = c
        self.by_name.setdefault(c.name_norm or "", []).append(c)
        return c


# ---------------------------------------------------------------------------------------------
# Fetching (raw files are kept in the corpus under raw/masters/ so ingestion can run offline)
# ---------------------------------------------------------------------------------------------
BSE_SCRIPS_URL = "https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w"


def fetch_masters(corpus, bse_source=None, nse_source=None) -> dict[str, int | str]:
    """Download the scrip masters into ``corpus/raw/masters/`` (latest copy wins).  One exchange refusing
    does not stop the other: its last saved copy, if any, stays in use."""
    from govorders.sources.bse import API_HEADERS
    from govorders.sources.http import FetchError

    got: dict[str, int | str] = {}
    if bse_source is not None:
        try:
            bse_source.warm_up()
            rows: list[dict] = []
            for status in ("Active", "Suspended", "Delisted"):  # delisted: history keeps the companies that left
                resp = bse_source.client.get(BSE_SCRIPS_URL, headers=API_HEADERS, params={
                    "Group": "", "Scripcode": "", "industry": "", "segment": "Equity", "status": status})
                data = resp.json()
                rows.extend(data if isinstance(data, list) else [])
            corpus.write_raw("masters/bse_scrips.json", json.dumps(rows, ensure_ascii=False))
            got["bse"] = len(rows)
        except FetchError as exc:
            log.warning("BSE scrip master not fetched: %s", exc)
            got["bse"] = f"failed: HTTP {exc.status}" if exc.status else "failed"
    if nse_source is not None:
        from govorders.sources.nse import EQUITY_L_URL, SME_EQUITY_L_URL

        for name, url in (("nse_equity_l.csv", EQUITY_L_URL), ("nse_sme_equity_l.csv", SME_EQUITY_L_URL)):
            raw = nse_source.client.get(url).content
            corpus.write_raw(f"masters/{name}", raw)
            got[name] = raw.count(b"\n")
    return got


def load_masters(session: Session, corpus) -> dict:
    """Upsert companies from the scrip masters saved in the corpus."""
    bse: list[MasterRow] = []
    nse: list[MasterRow] = []
    p = corpus.raw_path("masters/bse_scrips.json")
    if p.exists():
        bse = parse_bse_scrips(json.loads(p.read_text(encoding="utf-8")))
    for name, sme in (("nse_equity_l.csv", False), ("nse_sme_equity_l.csv", True)):
        p = corpus.raw_path(f"masters/{name}")
        if p.exists():
            nse.extend(parse_nse_equity_csv(p.read_bytes(), sme=sme))
    stats = upsert_companies(session, bse, nse)
    stats.update(bse_rows=len(bse), nse_rows=len(nse))
    return stats
