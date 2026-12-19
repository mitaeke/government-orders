"""Assemble order items from annexure rows, narrative text, exchange metadata and XBRL.

Every field gets candidates with an evidence level:

* E1 heuristic, E2 narrative pattern, E3 labelled annexure / structured field,
* E4 labelled **and** corroborated by an independent source (amount-in-words, XBRL, or the
  exchange headline typed separately by the company).

The item is auto-accepted only when value and awarder reach E3 (or are explicitly
undisclosed at E3), there is no conflict, and sanity checks pass; otherwise it carries
``needs_review`` with reasons.  Nothing is guessed.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz

from govorders.pipeline.extract import entities as ent
from govorders.pipeline.extract.amounts import AmountMention, find_amounts, find_unit_header
from govorders.pipeline.extract.fields import (
    detect_stage_scoped,
    find_refs,
    parse_date,
    parse_domestic,
    parse_period,
    parse_yes_no,
)
from govorders.pipeline.extract.labels import match_label, strip_label_echo
from govorders.pipeline.pdftext.model import KeyValue
from govorders.util.numbers import significant_digits

EXTRACTOR_VERSION = "1.0.0"

E1, E2, E3, E4 = 1, 2, 3, 4

UNDISCLOSED_VALUE_RE = re.compile(
    r"\b(not\s+(?:being\s+)?disclos\w*|undisclosed|confidential\w*|cannot\s+be\s+disclosed|can\s?not\s+disclose|"
    r"commercially\s+sensitive|not\s+quantif\w+|cannot\s+be\s+quantified|not\s+ascertainable|rate\s+contract\s+basis|"
    r"as\s+per\s+actuals?|(?:based|depend\w*)\s+on\s+(?:the\s+)?(?:actual|quantit|requirement|call[\s-]off)|item\s+rate|"
    r"unit\s+rate\s+basis|per\s+unit\s+basis|will\s+be\s+(?:decided|determined)|to\s+be\s+(?:decided|determined|finali[sz]ed)|"
    r"not\s+(?:specified|mentioned|available)|refer\s+(?:the\s+)?(?:press\s+release|annexure))\b|^\s*(?:n\.?\s?a\.?|nil|-+|–)\s*$",
    re.I,
)
# Amounts that are never the order value, wherever they appear.
REJECT_ALWAYS_RE = re.compile(
    r"\b(emd|earnest\s+money|bank\s+guarantee|performance\s+(?:bank\s+)?guarantee|pbg|security\s+deposit|"
    r"turnover|net\s+worth|networth|liquidated\s+damages|\bld\b|mobili[sz]ation\s+advance|"
    r"order\s+book|order\s+inflows?|cumulative\s+(?:order|inflow)|till\s+date|so\s+far|ytd|year\s+to\s+date|total\s+orders|"
    r"paid[\s-]up|share\s+capital|market\s+cap\w*|profit|ebitda|loan|borrowing|debt|credit\s+facilit\w+|penalty|fine|"
    r"dividend|equity|preferential|warrants?|ipo|issue\s+size|fund\s+rais\w+|nav\b|tender\s+fee|processing\s+fee|"
    r"concession\s+fees?|licen[cs]e\s+fees?|lease\s+rent\w*|royalty|upfront\s+premium|"
    # a real-estate project's gross development value, not the order's: "having an estimated GDV of ₹250 crores"
    r"gdv|gross\s+development\s+value)\b",
    re.I,
)
# Additionally rejected in free text (in a labelled consideration cell they describe the order itself).
REJECT_NARRATIVE_RE = re.compile(
    r"\b(revenue|tender\s+(?:estimated?|value|cost)|estimated\s+(?:cost|value)\s+of\s+(?:the\s+)?(?:project|tender)|"
    r"project\s+cost|total\s+project|capex|investment|claim|dues|compensation|subsidy|grant|pat\b|"
    r"sales|income|budget|outlay|sanctioned\s+cost|scheme\s+(?:cost|outlay)|valuation|consideration\s+for\s+acquisition|"
    r"acquisition|cumulative)\b",
    re.I,
)
REJECT_CONTEXT_RE = re.compile(REJECT_ALWAYS_RE.pattern + "|" + REJECT_NARRATIVE_RE.pattern, re.I)
# Money the company pays (concession / licence fees, lease rent, premium): never the order value.
PAYABLE_BY_COMPANY_RE = re.compile(
    r"\bpayable\s+by\s+(?:the\s+|our\s+)?(?:company|us|concessionaire|licensee|lessee|successful\s+bidder|bidder|operator)\b|"
    r"\b(?:to\s+be\s+)?paid\s+by\s+(?:the\s+|our\s+)?company\s+to\b",
    re.I,
)


def _clause_after(text: str, pos: int, reach: int = 220) -> str:
    """Text after an amount up to the end of its sentence (bounded)."""
    tail = text[pos:pos + reach]
    m = re.search(r"\.(?:\s|$)|;|\n\s*\n", tail)
    return tail[:m.start()] if m else tail


ORDER_VALUE_CONTEXT_RE = re.compile(
    r"\b(worth|valued|value|amounting|aggregating|totalling|totaling|consideration|size|for\s+an?\s+(?:amount|sum)|"
    r"of\s+(?:approx|about|around)|orders?|contracts?|loas?|lois?|pos?|purchase\s+orders?|work\s+orders?|awards?|"
    r"letters?\s+of\s+(?:intent|award|acceptance))\b",
    re.I,
)


@dataclass
class Evidence:
    source: str  # annexure | narrative | headline | xbrl | words | profile
    text: str
    level: int
    page: int | None = None


@dataclass
class ValueInfo:
    basis: str  # exact | approx | range | band | upto | over | computed | undisclosed
    currency: str = "INR"
    amount: str | None = None  # decimal string in currency units (low end for ranges)
    amount_high: str | None = None
    amount_inr_stated: str | None = None  # INR figure stated alongside a foreign amount
    gst: str | None = None
    band: str | None = None
    undisclosed_reason: str | None = None
    currency_assumed: bool = False
    words_agree: bool | None = None
    periodic: str | None = None
    level: int = E1
    source: str = ""
    unit: str | None = None  # unit written with the digits (None: digits stood alone)
    raw_number: str | None = None  # the digits as written ("12.00", "97,00,000")
    flags: list[str] = field(default_factory=list)

    def inr_bounds(self) -> tuple[int | None, int | None]:
        """(min, max) in whole rupees for INR values (FX conversion happens in enrichment)."""
        if self.basis == "undisclosed" or self.amount is None:
            return None, None
        if self.currency != "INR":
            if self.amount_inr_stated:
                v = int(Decimal(self.amount_inr_stated))
                return v, v
            return None, None
        lo = int(Decimal(self.amount))
        hi = int(Decimal(self.amount_high)) if self.amount_high else (None if self.basis == "over" else lo)
        if self.basis == "upto":
            return 0, lo
        return lo, hi


@dataclass
class Candidate:
    value: Any
    level: int
    evidence: Evidence


@dataclass
class ItemDraft:
    index: int = 0
    value: ValueInfo | None = None
    awarder_name: str | None = None
    awarder_unit: str = ""  # office / unit / address after the name ("Koradi Thermal Power Station")
    awarder_raw: str = ""  # the annexure cell as written
    awarder_level: int = 0
    awarder_undisclosed: bool = False
    awarder_descriptor: str | None = None
    awarder_hints: dict = field(default_factory=dict)
    end_client: str | None = None
    recipient: str | None = None
    share_pct: float | None = None
    domestic_intl: str | None = None
    country: str | None = None
    nature: str | None = None
    terms: str | None = None
    period_months: float | None = None
    period_text: str | None = None
    order_date: date | None = None
    refs: list[tuple[str, str]] = field(default_factory=list)
    promoter_interest: bool | None = None
    related_party: bool | None = None
    stage: str = "UNKNOWN"
    direction: str = "unknown"
    needs_review: bool = False
    review_reasons: list[str] = field(default_factory=list)
    evidence: dict[str, list[dict]] = field(default_factory=dict)
    levels: dict[str, int] = field(default_factory=dict)
    counterparty_cin: str | None = None
    xbrl_amount: str | None = None

    def add_evidence(self, fld: str, ev: Evidence) -> None:
        self.evidence.setdefault(fld, []).append(asdict(ev))

    def to_dict(self) -> dict:
        d = asdict(self)
        d["order_date"] = self.order_date.isoformat() if self.order_date else None
        return d


@dataclass
class ExtractionContext:
    company_name: str = ""
    subject: str = ""
    headline: str = ""
    exchange: str = ""
    disseminated: date | None = None
    profile: dict = field(default_factory=dict)  # company format profile (bands, quirks)
    bands: dict = field(default_factory=dict)  # value-band legend found in the document {name: (min_cr, max_cr)}
    xbrl_orders: list[dict] = field(default_factory=list)  # parsed XBRL order facts


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------

def _norm_name(s: str | None) -> str:
    s = (s or "").lower()
    s = re.sub(r"\b(m/s|messrs|the|limited|ltd|pvt|private|corporation|corp|company|co|inc|llc|plc)\b\.?", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def names_agree(a: str | None, b: str | None) -> bool:
    na, nb = _norm_name(a), _norm_name(b)
    if not na or not nb:
        return False
    if na == nb or na in nb or nb in na:
        return True
    # acronym: "NHAI" vs "National Highways Authority of India"
    def acro(x: str) -> str:
        return "".join(w[0] for w in x.split() if w not in ("of", "and", "for", "in"))
    if (len(na) <= 8 and na.replace(" ", "") == acro(nb)) or (len(nb) <= 8 and nb.replace(" ", "") == acro(na)):
        return True
    return fuzz.token_set_ratio(na, nb) >= 90


def _amount_to_value(a: AmountMention, *, level: int, source: str) -> ValueInfo:
    basis = {"exact": "exact", "approx": "approx", "range": "range", "upto": "upto", "over": "over"}[a.kind]
    v = ValueInfo(basis=basis, currency=a.currency, amount=str(a.value), level=level, source=source,
                  amount_high=str(a.high) if a.high is not None else None, gst=a.gst,
                  currency_assumed=a.currency_assumed, words_agree=a.words_agree, periodic=a.periodic,
                  unit=a.unit, raw_number=a.raw_number, flags=list(a.flags))
    return v


# typed by the company in the exchange forms, apart from the letter: the announcement headline and the
# XBRL filing.  The letter's narrative and annexure are the document's own sources.
TYPED_SOURCES = frozenset({"headline", "xbrl"})
DOC_SOURCES = frozenset({"narrative", "annexure"})


def _corroborate_e2(primary: ValueInfo, others: list[ValueInfo]) -> ValueInfo | None:
    """A value read from the letter's narrative and the same figure typed separately by the company
    (the exchange headline or the XBRL filing) corroborate each other: E2 → E3.  Amount-in-words does
    not count: it re-reads the same sentence, so it confirms the digits, not that they are the order's
    value.  Same currency, within 1 %, no ranges or bands; the more precise of the two is kept, and
    "approx" in either makes the result approximate."""
    for o in others:
        pair = {primary.source, o.source}
        if len(pair) < 2 or not pair <= (TYPED_SOURCES | DOC_SOURCES) or not pair & TYPED_SOURCES or o.level < E2:
            continue
        if {primary.basis, o.basis} & {"undisclosed", "range", "band", "upto", "over"}:
            continue
        if primary.currency != o.currency or not primary.amount or not o.amount or primary.periodic or o.periodic:
            continue
        x, y = Decimal(primary.amount), Decimal(o.amount)
        if x <= 0 or y <= 0 or abs(x - y) / max(x, y) > Decimal("0.01"):
            continue
        best = max((primary, o), key=lambda v: (significant_digits(v.amount), v.source in DOC_SOURCES))
        other = o if best is primary else primary
        if "approx" in (primary.basis, o.basis):
            best.basis = "approx"
        best.level = E3
        best.flags.append(f"corroborated_by:{other.source}")
        return best
    return None


def _values_agree(a: ValueInfo, b: ValueInfo, tol: float = 0.01) -> bool | None:
    """True agree, False conflict, None not comparable (different basis/currency/GST)."""
    if a.basis == "undisclosed" or b.basis == "undisclosed":
        return None
    if a.currency != b.currency or a.amount is None or b.amount is None:
        return None
    x, y = Decimal(a.amount), Decimal(b.amount)
    if a.basis in ("range", "band") or b.basis in ("range", "band"):
        lo1, hi1 = x, Decimal(a.amount_high) if a.amount_high else x
        lo2, hi2 = y, Decimal(b.amount_high) if b.amount_high else y
        return not (hi1 < lo2 * Decimal("0.99") or hi2 < lo1 * Decimal("0.99"))
    if x == 0 or y == 0:
        return None
    rel = abs(x - y) / max(x, y)
    if rel <= Decimal(str(tol)):
        return True
    if (a.gst and b.gst and a.gst != b.gst) and rel <= Decimal("0.19"):
        return None  # incl vs excl GST — not comparable
    for p, q in ((a, b), (b, a)):  # one-sided statements: consistent, but not the same figure
        px, qx = Decimal(p.amount), Decimal(q.amount)
        if p.basis == "over":
            return None if qx >= px * Decimal("0.95") else False
        if p.basis == "upto":
            return None if qx <= px * Decimal("1.05") else False
    if a.basis == "approx" or b.basis == "approx":
        if rel <= Decimal("0.05"):
            return True
        return None if rel <= Decimal("0.25") else False
    return False


UNIT_SLIPS = (Decimal(10), Decimal(100), Decimal(10) ** 5, Decimal(10) ** 7, Decimal(1000))


def unit_slip(a: ValueInfo, b: ValueInfo) -> str | None:
    if not a.amount or not b.amount or a.currency != b.currency:
        return None
    x, y = Decimal(a.amount), Decimal(b.amount)
    if x == 0 or y == 0:
        return None
    big, small = max(x, y), min(x, y)
    for f in UNIT_SLIPS:
        if abs(big / small - f) / f < Decimal("0.01"):
            return f"x{f}"
    return None


_DATE_RX = r"(\d{1,2}(?:st|nd|rd|th)?\s+\w+,?\s+\d{4}|\w+\s+\d{1,2},?\s+\d{4}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})"
# "LoA No. … dated 12.11.2026", "work order dt. 3rd December 2026"; never "SEBI Master Circular … dated July 13, 2023"
_ORDER_DATED_RE = re.compile(
    r"\b(?:lo[aiu]s?|noa|order|po|contract|agreement|award|letter(?:\s+of\s+(?:award|intent|acceptance))?|"
    r"acceptance|intent|indent|notification\s+of\s+award)\b(?P<gap>(?:\b(?:[Nn]os?|[Rr]ef|[Dd]t)\.|[^.;\n]|\.(?!\s+[A-Z][a-z])){0,120}?)\b(?:dated|dt\.?)\s*:?\s+"
    + _DATE_RX,
    re.I)
_REGULATORY_REF_RE = re.compile(r"\b(?:circulars?|notifications?|regulations?|sebi|gazette|act|rules|clause|schedule|"
                                r"listing\s+obligations|lodr)\b", re.I)
# one figure for several orders: "… from GAIL, and … from IOCL, aggregating to INR 360 Crores"
_AGGREGATE_RE = re.compile(r"\b(?:aggregat\w*|totall?ing|in\s+total|together|combined|cumulative(?:ly)?|collectively)\b", re.I)
MAX_ORDER_DATE_AGE_DAYS = 400


def plausible_order_date(d: date | None, disseminated: date | None) -> date | None:
    """An order date can't be after the filing, and Reg 30 filings follow the award within days or
    months: a date older than ~13 months is a cited document (circular, tender), not the award."""
    if d is None or disseminated is None:
        return d
    age = (disseminated - d).days
    return d if -1 <= age <= MAX_ORDER_DATE_AGE_DAYS else None


def _narrative_order_date(text: str, disseminated: date | None) -> date | None:
    for m in _ORDER_DATED_RE.finditer(text):
        if _REGULATORY_REF_RE.search(m.group("gap")):
            continue
        d = plausible_order_date(parse_date(m.group(2)), disseminated)
        if d:
            return d
    return None


def _pick_value_from_text(text: str, *, level: int, source: str, default_unit=None, default_currency=None,
                          narrative: bool = False) -> tuple[ValueInfo | None, list[str]]:
    """Choose the order value among amount mentions in ``text``. Returns (value, notes)."""
    notes: list[str] = []
    if not text:
        return None, notes
    ams = find_amounts(text, default_unit=default_unit, default_currency=default_currency)
    keep: list[AmountMention] = []
    reject_rx = REJECT_CONTEXT_RE if narrative or source != "annexure" else REJECT_ALWAYS_RE
    for a in ams:
        before = text[max(0, a.start - 70):a.start]
        after = text[a.end:a.end + 25]
        if reject_rx.search(before) and not re.search(r"\b(order|contract|loa|po)\s+(?:value|worth|of)\s*$", before, re.I):
            notes.append(f"rejected:{a.text}:{reject_rx.search(before).group(0)}")
            continue
        payable = PAYABLE_BY_COMPANY_RE.search(_clause_after(text, a.end))
        if payable:
            # "Annual Concession Fee of ₹19,25,000/- … payable by the Company to the Authority"
            notes.append(f"rejected_payable_by_company:{a.text}")
            continue
        if re.match(r"\s*(?:per\s+share|/share|per\s+unit|/unit|per\s+kwh|/kwh|per\s+mt|/mt|per\s+tonne|per\s+km|per\s+mw\b|/\s*mw\b|per\s+kw\b|/\s*kw\b|per\s+kl\b|/\s*kl\b)",
                    after, re.I):
            notes.append(f"rejected_unit_price:{a.text}")
            continue
        if narrative and not ORDER_VALUE_CONTEXT_RE.search(text[max(0, a.start - 120):a.start]):
            notes.append(f"no_value_context:{a.text}")
            continue
        keep.append(a)
    if not keep:
        return None, notes
    # foreign amount + stated INR equivalent
    foreign = [a for a in keep if a.currency != "INR"]
    inr = [a for a in keep if a.currency == "INR"]
    if foreign and inr and len(foreign) == 1:
        f = foreign[0]
        nearest = min(inr, key=lambda a: abs(a.start - f.end))
        gap = text[f.end:nearest.start] if nearest.start > f.end else ""
        if abs(nearest.start - f.end) < 60 or (
                0 < nearest.start - f.end < 170 and re.search(r"equivalent|approx|i\.e|convert|translat|amounting|\binr\b|\brs\b", gap, re.I)):
            v = _amount_to_value(f, level=level, source=source)
            v.amount_inr_stated = str(nearest.value)
            # a rate stays a rate in either currency: "Day Rate of Rs. 51,99,293 equivalent to USD 54,633"
            v.periodic = v.periodic or nearest.periodic
            return v, notes + ["foreign_with_inr"]
    if len(keep) == 1:
        return _amount_to_value(keep[0], level=level, source=source), notes
    # incl and excl GST pair → excl as primary
    excl = [a for a in keep if a.gst == "excl"]
    incl = [a for a in keep if a.gst in ("incl", "plus")]
    if excl and incl and len(excl) == 1:
        return _amount_to_value(excl[0], level=level, source=source), notes + ["excl_gst_preferred"]
    # identical repeated value (digits repeated in the same cell)
    vals = {(a.currency, a.value) for a in keep}
    if len(vals) == 1:
        return _amount_to_value(keep[0], level=level, source=source), notes
    # an explicit total
    for a in keep:
        if re.search(r"\b(total|aggregate|aggregating|cumulative\s+value|in\s+aggregate|totalling|combined)\b",
                     text[max(0, a.start - 50):a.start], re.I):
            return _amount_to_value(a, level=level, source=source), notes + ["explicit_total"]
    if narrative:
        return _amount_to_value(keep[0], level=E1, source=source), notes + [f"multiple_amounts:{len(keep)}"]
    return _amount_to_value(keep[0], level=max(E1, level - 1), source=source), notes + [f"multiple_amounts:{len(keep)}"]


LAKH = Decimal(10) ** 5


def _unitless_small(v: ValueInfo) -> bool:
    """An INR figure written without a unit and below ₹1 lakh: almost surely a unit left out."""
    if v.basis == "undisclosed" or v.amount is None or v.currency != "INR" or v.unit is not None:
        return False
    if any(f.startswith("unit_from") for f in v.flags) or "slash_dash" in v.flags:
        return False
    try:
        return Decimal(v.amount) < LAKH
    except ArithmeticError:
        return False


def _unit_from_same_digits(v: ValueInfo, sources: list[tuple[str, str]]) -> tuple[str, str, str] | None:
    """Find the same digits with a unit elsewhere ("₹12.00 crore" for a cell "Rs. 12.00")."""
    try:
        want = Decimal((v.raw_number or "").replace(",", ""))
    except ArithmeticError:
        return None
    units: dict[str, str] = {}
    for src, text in sources:
        for a in find_amounts(text or ""):
            if a.unit and a.currency == v.currency and a.raw_number:
                try:
                    got = Decimal(a.raw_number.replace(",", ""))
                except ArithmeticError:
                    continue
                if got == want:
                    units.setdefault(a.unit, f"{src}:{text[max(0, a.start - 80):a.end + 40]}")
    if len(units) == 1:  # one unambiguous reading
        unit, snippet = next(iter(units.items()))
        src = snippet.split(":", 1)[0]
        return src, unit, snippet.split(":", 1)[1]
    return None


def _scale(v: ValueInfo, unit: str) -> None:
    from govorders.pipeline.extract.amounts import UNIT_MULT

    mult = UNIT_MULT[unit]
    v.amount = str(Decimal(v.amount) * mult)
    if v.amount_high:
        v.amount_high = str(Decimal(v.amount_high) * mult)
    v.unit = unit


BAND_MENTION_RE = re.compile(r"\(\s*(significant|large|major|mega|ultra[\s-]?mega|big|jumbo)\s*\*?\s*\)", re.I)


def _band_from_profile(ctx: ExtractionContext, title: str = "") -> ValueInfo | None:
    """Value band named in the headline ("L&T Wins (Major*) Order …"), sized by the company profile
    (hand-reviewed) or by a band legend printed in the same document."""
    hay = f"{ctx.subject} {ctx.headline} {title}"
    bands = (ctx.profile or {}).get("bands") or {}
    for name, spec in bands.items():
        if re.search(spec["pattern"], hay, re.I):
            lo = Decimal(str(spec["min_cr"])) * Decimal(10) ** 7
            hi = Decimal(str(spec["max_cr"])) * Decimal(10) ** 7 if spec.get("max_cr") is not None else None
            return ValueInfo(basis="band", currency="INR", amount=str(lo), amount_high=str(hi) if hi else None,
                             band=name, level=E3, source="profile")
    m = BAND_MENTION_RE.search(hay)
    if m and ctx.bands:
        key = re.sub(r"[\s-]+", "-", m.group(1).lower())
        if key in ctx.bands:
            lo_cr, hi_cr = ctx.bands[key]
            lo = Decimal(str(lo_cr)) * Decimal(10) ** 7
            hi = Decimal(str(hi_cr)) * Decimal(10) ** 7 if hi_cr is not None else None
            return ValueInfo(basis="band", currency="INR", amount=str(lo), amount_high=str(hi) if hi else None,
                             band=key, level=E3, source="legend")
    return None


_BOILERPLATE_RE_CACHE: dict[str, re.Pattern] = {}


def trim_boilerplate(text: str, company_name: str = "") -> str:
    """Cut the 'About <Company>' / safe-harbour sections of press releases (company size,
    market cap and other amounts there are not order values)."""
    first = re.split(r"[\s&.,]+", (company_name or "").strip())[0] if company_name else ""
    key = first.lower()
    rx = _BOILERPLATE_RE_CACHE.get(key)
    if rx is None:
        alts = [r"us\b", r"the\s+[Cc]ompany\b"]
        if len(first) >= 2:
            alts.append(re.escape(first) + r"\b")
            initials = re.findall(r"\b([A-Z])", company_name or "")
            if 2 <= len(initials) <= 5:
                alts.append(r"&".join(initials[:2]) + r"\b")
        rx = re.compile(r"(?:^|(?<=[\s.]))(?:About\s+(?:" + "|".join(alts) + r")\s*:?|ABOUT\s+[A-Z]|Safe\s+Harbou?r|"
                        r"Forward[\s-][Ll]ooking\s+[Ss]tatements?|Disclaimer\s*:)")
        _BOILERPLATE_RE_CACHE[key] = rx
    m = rx.search(text or "")
    if m and m.start() > 200:
        return text[:m.start()]
    return text


SOURCE_RANK = {"ruled": 0, "ruled_h": 0, "inline": 1, "text": 2}


def _cell_ok(fld: str, cell: str) -> bool:
    c = (cell or "").strip()
    if len(c) < 1:
        return False
    if fld == "consideration":
        return bool(find_amounts(c)) or bool(UNDISCLOSED_VALUE_RE.search(c))
    if fld == "domestic_intl":
        return parse_domestic(c) is not None
    if fld in ("promoter_interest", "related_party"):
        return parse_yes_no(c) is not None
    if fld == "order_date":
        return parse_date(c) is not None
    if fld == "awarder":
        return len(c) >= 2 and parse_yes_no(c) is None and bool(re.search(r"[A-Za-z]{2}", c))
    return len(c) >= 2


# ---------------------------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------------------------

def assemble_items(kv: list[KeyValue], narrative: str, ctx: ExtractionContext, *, stage: str = "UNKNOWN",
                   direction: str = "unknown", prose: str | None = None) -> list[ItemDraft]:
    unit_default, cur_default = None, None
    for row in kv:
        u, c = find_unit_header(row.label, brackets=False)
        if u:
            unit_default, cur_default = u, c
    # 1. annexure rows → best cell per field per value column
    columns = _best_columns(list(enumerate(kv)))
    # only value columns that look like orders (have at least one core field)
    order_cols = [ci for ci, f in sorted(columns.items()) if set(f) & {"awarder", "consideration", "nature", "terms"}]
    if not order_cols:
        order_cols = [0] if columns.get(0) else []
    item_cols = [columns.get(ci, {}) for ci in order_cols] or [{}]
    # 2. one annexure per order stacked down the pages ("Annexure A", "Annexure B", …)
    if len(item_cols) == 1:
        blocks = stacked_blocks(kv)
        if len(blocks) >= 2:
            item_cols = [_best_columns(b).get(0, {}) for b in blocks]
    n_items = len(item_cols)
    text = trim_boilerplate(prose if prose is not None else narrative, ctx.company_name)
    # a filing with one table per direction (EMROCK: the procurement order it placed, and the PPA it received):
    # each table keeps its own direction
    placed = [("outbound_party" in col and "awarder" not in col) for col in item_cols]
    both = any(placed) and not all(placed)
    items: list[ItemDraft] = []
    for idx, col in enumerate(item_cols):
        d = direction
        if both:
            d = "outbound" if placed[idx] else ("inbound" if direction == "outbound" else direction)
        items.append(_assemble_one(idx, col, text, ctx, stage=stage, direction=d,
                                   multi=n_items > 1, unit_default=unit_default, cur_default=cur_default))
    if n_items > 1:
        _check_headline_total(items, f"{ctx.subject}. {ctx.headline}".strip(". "))
    return items


def _best_columns(rows: list[tuple[int, KeyValue]]) -> dict[int, dict[str, tuple[str, KeyValue, Any]]]:
    cands: dict[int, dict[str, list[tuple[tuple, str, KeyValue, Any]]]] = {}
    for order_i, row in rows:
        m = match_label(row.label)
        if not m:
            continue
        for ci, cell in enumerate(row.values or [""]):
            cell = strip_label_echo(cell, row.label, m.field)
            if not cell:
                continue
            key = (not _cell_ok(m.field, cell), SOURCE_RANK.get(row.source, 3), -m.score, order_i)
            cands.setdefault(ci, {}).setdefault(m.field, []).append((key, cell, row, m))
    columns: dict[int, dict[str, tuple[str, KeyValue, Any]]] = {}
    for ci, fields in cands.items():
        columns[ci] = {}
        for fld, lst in fields.items():
            best = min(lst, key=lambda x: x[0])
            if best[0][0] and fld in ("domestic_intl", "promoter_interest", "related_party", "order_date"):
                continue  # no cell parses: leave the field empty rather than keep noise
            columns[ci][fld] = (best[1], best[2], best[3])
    return columns


def _block_signature(rows: list[tuple[int, KeyValue]]) -> tuple[str | None, tuple[str, Decimal] | None]:
    aw: str | None = None
    amt: tuple[str, Decimal] | None = None
    for _, row in rows:
        m = match_label(row.label)
        if not m:
            continue
        cell = strip_label_echo((row.values or [""])[0], row.label, m.field)
        if m.field == "awarder" and aw is None and cell.strip():
            ac = ent.parse_awarder_cell(cell)
            aw = ac.name or re.sub(r"\s+", " ", (ac.descriptor or cell).lower()).strip()
        elif m.field == "consideration" and amt is None:
            found = find_amounts(cell)
            if found:
                amt = (found[0].currency, found[0].value)
    return aw, amt


def _same_amount(a: tuple[str, Decimal] | None, b: tuple[str, Decimal] | None) -> bool:
    if a is None or b is None:
        return True
    return a[0] == b[0] and abs(a[1] - b[1]) <= max(Decimal(1), abs(a[1]) * Decimal("0.01"))


def stacked_blocks(kv: list[KeyValue]) -> list[list[tuple[int, KeyValue]]]:
    """Split annexure rows into one block per order when several annexures are stacked in one
    column (each starting at its "name of the entity awarding" row).  Blocks that repeat an
    earlier one (the same awarder and the same or no amount: a summary table and the annexure, or
    one annexure printed twice) are merged into it.  Returns [] when there is only one order."""
    blocks: list[list[tuple[int, KeyValue]]] = [[]]
    seen = False
    for i, row in enumerate(kv):
        m = match_label(row.label)
        # an order the company placed ("Name of the entity with whom order is placed") starts its own table too
        if m and m.field in ("awarder", "outbound_party") and strip_label_echo(
                (row.values or [""])[0], row.label, m.field).strip():
            if seen:
                blocks.append([])
            seen = True
        blocks[-1].append((i, row))
    if not seen or len(blocks) < 2:
        return []
    merged: list[tuple[str | None, list, list[tuple[int, KeyValue]]]] = []
    for b in blocks:
        aw, amt = _block_signature(b)
        has_value_row = any((m := match_label(r.label)) and m.field == "consideration" for _, r in b)
        if merged and not has_value_row:
            merged[-1][2].extend(b)  # an awarder row without its own consideration is not a separate order
            continue
        for k, (aw0, amt0, rows0) in enumerate(merged):
            if (aw0 == aw or names_agree(aw0, aw)) and _same_amount(amt0[0] if amt0 else None, amt):
                rows0.extend(b)
                if not amt0 and amt:
                    merged[k] = (aw0, [amt], rows0)
                break
        else:
            merged.append((aw, [amt] if amt else [], list(b)))
    return [rows for _, _, rows in merged] if len(merged) >= 2 else []


def _check_headline_total(items: list[ItemDraft], head: str) -> None:
    """Several orders in one filing: a headline value must be one order's value or their total."""
    head_v, _ = _pick_value_from_text(head, level=E2, source="headline", narrative=True) if head else (None, [])
    if head_v is None or head_v.basis == "undisclosed" or not head_v.amount:
        return
    vals = [it.value for it in items]
    if any(v is None or v.basis == "undisclosed" or not v.amount or v.currency != head_v.currency for v in vals):
        return
    total = sum((Decimal(v.amount) for v in vals if v is not None and v.amount), Decimal(0))
    tot_v = ValueInfo(basis="exact", currency=head_v.currency, amount=str(total), level=E2, source="sum")
    if _values_agree(tot_v, head_v) is not False:
        for it in items:
            it.add_evidence("value", Evidence("headline", f"total of {len(items)} orders: {head[:200]}", E2))
        return
    if any(v is not None and _values_agree(v, head_v) is not False for v in vals):
        return
    for it in items:
        it.review_reasons.append("value:headline_total_mismatch")
        it.needs_review = True


def _merge_hints(h: ent.AwarderHints, h2: ent.AwarderHints) -> None:
    h.govt |= h2.govt
    h.private |= h2.private
    h.international |= h2.international
    h.officer |= h2.officer
    h.subcontract |= h2.subcontract
    h.reasons += h2.reasons


def _assemble_one(idx, col, narrative, ctx: ExtractionContext, *, stage, direction, multi, unit_default, cur_default) -> ItemDraft:
    it = ItemDraft(index=idx, stage=stage, direction=direction)
    head = f"{ctx.subject}. {ctx.headline}".strip(". ")

    # ---- value -----------------------------------------------------------------------------
    cands: list[ValueInfo] = []
    if "consideration" in col:
        cell, row, lm = col["consideration"]
        lvl = E3 if lm.score >= 0.95 else E2
        u, c = find_unit_header(row.label)
        if UNDISCLOSED_VALUE_RE.search(cell) and not find_amounts(cell):
            v = ValueInfo(basis="undisclosed", undisclosed_reason=cell[:160], level=lvl, source="annexure")
            cands.append(v)
        else:
            v, notes = _pick_value_from_text(cell, level=lvl, source="annexure", default_unit=u or unit_default,
                                             default_currency=c or cur_default)
            if v and _unitless_small(v):
                # "Rs. 12.00 (approximately)" while the letter says "₹12.00 crore": the unit was left
                # out of the cell.  Take it from the same digits elsewhere in the filing, else review.
                found = _unit_from_same_digits(v, [("narrative", narrative[:8000]), ("headline", head)])
                if found:
                    src, unit, snippet = found
                    _scale(v, unit)
                    v.flags.append(f"unit_from_{src}:{unit}")
                    it.add_evidence("value", Evidence(src, snippet[:240], lvl))
                else:
                    it.review_reasons.append("value:unit_missing")
            if v:
                if v.words_agree:
                    # digits and amount-in-words agree: independent readings of the same figure
                    v.level = min(E4, v.level + 1)
                    it.add_evidence("value", Evidence("words", cell[:240], v.level, row.page))
                cands.append(v)
            elif not find_amounts(cell):
                cands.append(ValueInfo(basis="undisclosed", undisclosed_reason=f"no amount stated: {cell[:120]}",
                                       level=E2, source="annexure"))
                it.review_reasons.append("value:no_amount_in_consideration")
            for n in notes:
                if n.startswith("multiple_amounts"):
                    it.review_reasons.append(f"value:{n}")
        it.add_evidence("value", Evidence("annexure", f"{row.label[:80]}: {cell[:240]}", lvl, row.page))
    nar_v = None
    if narrative and not multi:
        nar_v, _ = _pick_value_from_text(narrative[:5000], level=E2, source="narrative", narrative=True)
        if nar_v:
            cands.append(nar_v)
    head_v = None
    if head and not multi:  # several orders: the headline value is checked against their total instead
        head_v, _ = _pick_value_from_text(head, level=E2, source="headline", narrative=True)
        if head_v:
            cands.append(head_v)
            it.add_evidence("value", Evidence("headline", head[:240], E2))
    band = _band_from_profile(ctx, narrative[:400] if narrative else "")
    if band:
        cands.append(band)
        it.add_evidence("value", Evidence(band.source, f"band {band.band}", E3))
    xb = ctx.xbrl_orders[idx] if idx < len(ctx.xbrl_orders) else (ctx.xbrl_orders[0] if ctx.xbrl_orders and not multi else None)
    xb_v = None
    if xb:
        amt = xb.get("amount")
        if amt is not None:
            it.xbrl_amount = str(amt)
            if Decimal(str(amt)) > 0:
                xb_v = ValueInfo(basis="exact", currency="INR", amount=str(Decimal(str(amt))), level=E3, source="xbrl")
            else:
                xb_v = ValueInfo(basis="undisclosed", undisclosed_reason="XBRL amount 0", level=E3, source="xbrl")
            it.add_evidence("value", Evidence("xbrl", f"AmountOfTheOrdersOrContracts={amt}; {xb.get('consideration','')[:160]}", E3))

    primary = None
    if cands:
        src_rank = {"annexure": 3, "profile": 2, "legend": 2, "headline": 1, "narrative": 0}
        primary = max(cands, key=lambda v: (v.level, src_rank.get(v.source, 0), v.basis != "undisclosed"))
    if primary is None and xb_v is not None:
        primary = xb_v
        it.review_reasons.append("value:only_xbrl")
    if primary is not None:
        others = [v for v in cands if v is not primary] + ([xb_v] if xb_v is not None and xb_v is not primary else [])
        corroborated = False
        for o in others:
            ag = _values_agree(primary, o)
            if ag is True and o.source in ("headline", "xbrl", "words") and primary.source != o.source:
                corroborated = True
            elif ag is False and o.level >= E2:
                slip = unit_slip(primary, o)
                if o.source == "xbrl" and primary.level >= E3:
                    it.review_reasons.append(f"value:xbrl_mismatch{':unit_slip_' + slip if slip else ''}")
                elif o.source == "narrative" and primary.source == "annexure":
                    it.review_reasons.append(f"value:annexure_vs_narrative{':unit_slip_' + slip if slip else ''}")
                elif o.source == "headline":
                    it.review_reasons.append(f"value:headline_mismatch{':unit_slip_' + slip if slip else ''}")
        if primary.level == E2:
            lifted = _corroborate_e2(primary, others)
            if lifted is not None:
                primary = lifted
                it.add_evidence("value", Evidence("corroboration", "; ".join(primary.flags[-1:]), E3))
        if corroborated and primary.level >= E3:
            primary.level = E4
        if primary.basis == "undisclosed" and xb_v is not None and xb_v.basis != "undisclosed" and primary.source != "xbrl":
            it.review_reasons.append("value:annexure_undisclosed_but_xbrl_amount")
        if primary.currency_assumed:
            it.review_reasons.append("value:currency_assumed")
        if primary.words_agree is False and not corroborated:
            # digits and words differ and no independent source (headline, XBRL) backs the digits
            it.review_reasons.append("value:words_disagree")
        if primary.periodic:
            it.review_reasons.append(f"value:periodic_{primary.periodic}")
        it.value = primary
        it.levels["value"] = primary.level
    else:
        it.levels["value"] = 0

    # ---- awarder ---------------------------------------------------------------------------
    aw_cands: list[tuple[Candidate, int]] = []  # (candidate, position: earlier mentions first)
    hints = ent.AwarderHints()
    undisclosed_level = 0
    descriptors: list[str] = []
    if "awarder" in col:
        cell, row, lm = col["awarder"]
        lvl = E3 if lm.score >= 0.95 else E2
        it.awarder_raw = cell[:300]
        ac = ent.parse_awarder_cell(cell)
        it.add_evidence("awarder", Evidence("annexure", f"{row.label[:80]}: {cell[:240]}", lvl, row.page))
        if ac.undisclosed:
            it.awarder_undisclosed = True
            undisclosed_level = lvl
            descriptors.append(ac.descriptor or cell[:200])
            _merge_hints(hints, ent.awarder_hints(cell))
        elif ac.name:
            aw_cands.append((Candidate(ac.name, lvl, Evidence("annexure", cell[:240], lvl, row.page)), -1))
            it.awarder_unit = ac.unit[:200]
            if ac.multiple:
                it.review_reasons.append("awarder:multiple_candidates")
            _merge_hints(hints, ent.awarder_hints(" ".join([ac.name] + ac.appositives)))
        if ac.end_client:
            it.end_client = ac.end_client
        if ac.cin:
            it.counterparty_cin = ac.cin
    nar_mentions = ent.find_awarders(narrative[:6000]) if narrative and not multi else []
    near_name: dict[int, str] = {}  # the words right after each name in the letter (its value, if stated)
    for m in nar_mentions[:6]:
        if ent.is_generic_descriptor(m.text):
            descriptors.append(m.text)
            continue
        c = Candidate(m.text, E2, Evidence("narrative", m.sentence[:300] or m.text, E2))
        near_name[id(c)] = narrative[m.end:m.end + 120]  # "from Gail Gas Limited of Rs. 2,83,88,143.03"
        aw_cands.append((c, m.start))
        if m.appositive:
            _merge_hints(hints, ent.awarder_hints(m.appositive))
            hints.reasons.append(f"appositive:{m.appositive[:60]}")
    head_mentions = ent.find_awarders(head) if head else []
    for m in head_mentions[:2]:
        if ent.is_generic_descriptor(m.text):
            descriptors.append(m.text)
            continue
        aw_cands.append((Candidate(m.text, E2, Evidence("headline", head[:240], E2)), 10_000 + m.start))
    head_names = list(dict.fromkeys(m.text for m in head_mentions if not ent.is_generic_descriptor(m.text)))
    if len(head_names) >= 2 and _AGGREGATE_RE.search(head or "") and "awarder" not in col and not multi:
        # "a DBO order from GAIL, and an O&M order from IOCL, aggregating to INR 360 Crores": one total for two
        # awarders is a basket of both, never the first one's order
        letter = [c.value for c, _ in aw_cands if c.evidence.source == "narrative"]
        lvl = E3 if all(any(names_agree(n, v) for v in letter) for n in head_names) else E2
        aw_cands = [(Candidate(", ".join(head_names), lvl, Evidence("headline", head[:240], lvl)), 0)]
    if xb and xb.get("awarder"):
        xa = xb["awarder"]
        xc = ent.parse_awarder_cell(xa)
        if xc.undisclosed or not xc.name:
            descriptors.append(xa)
        else:
            aw_cands.append((Candidate(xc.name, E3, Evidence("xbrl", f"NameOfTheEntityAwardingTheOrdersOrContracts={xa}", E3)), 20_000))
        it.add_evidence("awarder", Evidence("xbrl", xa[:200], E3))
        xcin = str(xb.get("cin") or "").strip().upper()
        if xcin:
            if not it.counterparty_cin:
                it.counterparty_cin = xcin
            elif ent.CIN_RE.fullmatch(xcin) and xcin != it.counterparty_cin:
                it.review_reasons.append(f"awarder:cin_mismatch:{xcin}")
    named = [c for c, _ in aw_cands]
    if it.awarder_undisclosed:
        # labelled "not disclosed": a name found elsewhere is an end client or a mistake → review
        strong = [c for c in named if c.evidence.source in ("headline", "xbrl")]
        if strong:
            it.review_reasons.append(f"awarder:annexure_undisclosed_but_named:{strong[0].value[:60]}")
        aw_cands = []
    if not aw_cands and not it.awarder_undisclosed and descriptors:
        # only generic descriptions ("a leading Maharatna PSU", "Private Entity")
        it.awarder_undisclosed = True
        undisclosed_level = E2
        if "awarder" in col and ent.parse_awarder_cell(col["awarder"][0]).generic:
            undisclosed_level = E3 if col["awarder"][2].score >= 0.95 else E2
    if not aw_cands and not it.awarder_undisclosed:
        mdesc = re.search(r"\bfrom\s+((?:a|an|one\s+of\s+the|one\s+of\s+its)\s+[^.,;]{3,120})", narrative[:4000] + " " + head, re.I)
        if mdesc and ent.UNDISCLOSED_RE.search(mdesc.group(1)):
            it.awarder_undisclosed = True
            undisclosed_level = E2
            descriptors.append(mdesc.group(1))
            it.add_evidence("awarder", Evidence("narrative", mdesc.group(0)[:240], E2))
    if it.awarder_undisclosed:
        it.awarder_descriptor = (descriptors[0] if descriptors else "")[:200]
        for d in descriptors:
            _merge_hints(hints, ent.awarder_hints(d))
        it.awarder_level = undisclosed_level
    if aw_cands:
        def support(c: Candidate) -> int:
            return sum(1 for o, _ in aw_cands if o is not c and o.evidence.source != c.evidence.source
                       and names_agree(c.value, o.value))

        def states_the_value(c: Candidate) -> bool:
            """The letter's sentence names this awarder with the order's own value ("received new orders from Gail
            Gas Limited of Rs. 2,83,88,143.03"): the value is theirs, whoever else a headline names ("New Orders
            totaling Rs. 2.84 Cr and LOI Received from Adani Total Gas")."""
            lo = it.value.inr_bounds()[0] if it.value is not None else None
            if c.evidence.source != "narrative" or lo is None or id(c) not in near_name:
                return False
            return any(a.currency == "INR" and abs(a.value - lo) <= max(Decimal(1), Decimal(lo) / 100)
                       for a in find_amounts(near_name[id(c)]))

        src_rank = {"annexure": 3, "xbrl": 2, "headline": 1, "narrative": 0}
        names = [c.value for c, _ in aw_cands]
        # two different awarders named ("CIDCO" and its full name are one)
        named_twice = any(not names_agree(x, y) for i, x in enumerate(names) for y in names[i + 1:])
        best, _pos = max(aw_cands, key=lambda cp: (cp[0].level, named_twice and states_the_value(cp[0]),
                                                   src_rank.get(cp[0].evidence.source, 0), support(cp[0]), -cp[1]))
        level = best.level
        independent = [c for c, _ in aw_cands if c is not best and c.evidence.source != best.evidence.source]
        agree = [c for c in independent if names_agree(best.value, c.value)]
        conflict = [c for c in independent if not names_agree(best.value, c.value) and c.level >= E2]
        sources = {best.evidence.source} | {c.evidence.source for c in agree}
        if agree and any(c.evidence.source in ("headline", "xbrl") for c in agree) and level >= E3:
            level = E4
        elif agree and level == E2 and len(sources) >= 2:
            level = E3  # e.g. the headline typed in the exchange form and the letter itself
        if conflict and best.level >= E3 and any(c.evidence.source in ("xbrl",) for c in conflict):
            it.review_reasons.append(f"awarder:xbrl_mismatch:{conflict[0].value[:60]}")
        it.awarder_name = best.value
        it.awarder_level = level
        it.add_evidence("awarder", asdict_ev(best.evidence))
        if best.evidence.source != "annexure":
            _merge_hints(hints, ent.awarder_hints(best.value))
    it.awarder_hints = {"govt": hints.govt, "private": hints.private, "international": hints.international,
                        "subcontract": hints.subcontract, "officer": hints.officer, "reasons": hints.reasons[:8]}
    it.levels["awarder"] = it.awarder_level
    if not it.end_client and (hints.subcontract or it.awarder_undisclosed):
        it.end_client = ent.find_end_client((it.awarder_descriptor or "") + " " + narrative[:3000])

    # ---- other fields -----------------------------------------------------------------------
    if "domestic_intl" in col:
        it.domestic_intl = parse_domestic(col["domestic_intl"][0])
        it.levels["domestic_intl"] = E3
    if xb and xb.get("domestic_intl"):
        x = parse_domestic(xb["domestic_intl"])
        if it.domestic_intl and x and x != it.domestic_intl:
            it.review_reasons.append("domestic_intl:xbrl_mismatch")
        it.domestic_intl = it.domestic_intl or x
    if "country" in col:
        it.country = _clean_country(col["country"][0])
        it.levels["country"] = E3
    if xb and xb.get("country"):
        xc = _clean_country(xb["country"])
        if it.country and xc and it.country.lower() != xc.lower():
            it.review_reasons.append("country:xbrl_mismatch")
        it.country = it.country or xc
    if "nature" in col:
        it.nature = col["nature"][0][:600]
    if "terms" in col:
        it.terms = col["terms"][0][:600]
    if not it.nature and xb and xb.get("nature"):
        it.nature = xb["nature"][:600]
    period_src = col.get("period", (None, None, None))[0] or (xb or {}).get("period")
    if period_src:
        p = parse_period(period_src, ctx.disseminated)
        it.period_text = period_src[:200]
        if p:
            it.period_months = p.months
    if "order_date" in col:
        it.order_date = plausible_order_date(parse_date(col["order_date"][0]), ctx.disseminated)
    if not it.order_date and xb and xb.get("order_date"):
        it.order_date = plausible_order_date(parse_date(xb["order_date"], dayfirst=False), ctx.disseminated)
    if not it.order_date:
        it.order_date = _narrative_order_date(narrative[:3000], ctx.disseminated)
    if "promoter_interest" in col:
        it.promoter_interest = parse_yes_no(col["promoter_interest"][0])
    if "related_party" in col:
        it.related_party = parse_yes_no(col["related_party"][0])
    if it.related_party is None and xb and xb.get("related_party") is not None:
        it.related_party = xb["related_party"]
    if "recipient" in col:
        it.recipient = ent.recipient_from_cell(col["recipient"][0], ctx.company_name, it.awarder_name)
    if "end_client" in col:
        it.end_client = ent.clean_entity(col["end_client"][0])
    refs = find_refs(" ".join(x[0] for x in col.values()) + " " + narrative[:4000])
    it.refs = refs[:6]
    if not it.recipient:
        hay = " ".join([head] + [x[0] for k, x in col.items() if k in ("consideration", "terms", "nature")] + [narrative[:4000]])
        received = ent.SUBSIDIARY_RECEIVED_RE.search(hay)
        for m in ent.RECIPIENT_RE.finditer(hay):
            name = ent.clean_entity(m.group("ent"))
            if ((received or re.search(r"\bsubsidiar", m.group(0), re.I))
                    and ent.recipient_owned_by(m.group("owner"), ctx.company_name)
                    and not ent.same_org(name, it.awarder_name) and not ent.same_org(name, ctx.company_name)):
                it.recipient = name
                break
    if narrative:
        m = ent.JV_SHARE_RE.search(narrative[:5000])
        if m:
            it.share_pct = float(m.group("pct") or m.group("pct2"))
    if it.stage == "UNKNOWN":
        focus = " ".join([it.nature or "", it.terms or ""])
        it.stage, _ = detect_stage_scoped(meta=head, focus=focus, body=narrative[:1500])

    apply_acceptance(it)
    return it


def apply_acceptance(it: ItemDraft) -> ItemDraft:
    """The auto-accept rule, shared by PDF and XBRL items: value and awarder (or the awarder class
    when undisclosed) at E3 or better, a publishable name, an inbound order and no conflicts."""
    v = it.value
    if v is None:
        it.review_reasons.append("value:missing")
    elif v.level < E3 and not (v.basis == "undisclosed" and v.level >= E3):
        it.review_reasons.append(f"value:level_E{v.level}")
    if it.awarder_name is None and not it.awarder_undisclosed:
        it.review_reasons.append("awarder:missing")
    elif it.awarder_name is not None and it.awarder_level < E3:
        it.review_reasons.append(f"awarder:level_E{it.awarder_level}")
    elif it.awarder_undisclosed and it.awarder_level < E3:
        it.review_reasons.append(f"awarder:undisclosed_level_E{it.awarder_level}")
    prob = ent.name_problem(it.awarder_name)
    if prob:
        it.review_reasons.append(f"awarder:{prob}")
    if it.awarder_undisclosed and not it.awarder_name:
        dprob = ent.descriptor_problem(it.awarder_descriptor)
        if dprob:
            it.review_reasons.append(f"awarder:{dprob}")
    if it.direction == "outbound":
        it.review_reasons.append("direction:outbound")
    it.review_reasons = list(dict.fromkeys(it.review_reasons))
    it.needs_review = bool(it.review_reasons)
    return it


def _clean_country(text: str | None) -> str | None:
    t = re.sub(r"\s+", " ", (text or "")).strip(" .,;:-")
    if not t or UNDISCLOSED_VALUE_RE.search(t) or len(t) > 60:
        return None
    return t


def asdict_ev(e: Evidence) -> Evidence:
    return e
