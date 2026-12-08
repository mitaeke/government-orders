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
from govorders.pipeline.extract.labels import match_label
from govorders.pipeline.pdftext.model import KeyValue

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
    r"dividend|equity|preferential|warrants?|ipo|issue\s+size|fund\s+rais\w+|nav\b|tender\s+fee|processing\s+fee)\b",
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
ORDER_VALUE_CONTEXT_RE = re.compile(
    r"\b(worth|valued|value|amounting|aggregating|totalling|totaling|consideration|size|for\s+an?\s+(?:amount|sum)|"
    r"of\s+(?:approx|about|around)|order|contract|loa|loi|po|purchase\s+order|work\s+order|award)\b",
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
                  currency_assumed=a.currency_assumed, words_agree=a.words_agree, periodic=a.periodic)
    return v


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
    if a.basis in ("approx",) or b.basis in ("approx",):
        return rel <= Decimal("0.05") or None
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
        if re.match(r"\s*(?:per\s+share|/share|per\s+unit|/unit|per\s+kwh|/kwh|per\s+mt|/mt|per\s+tonne|per\s+km)", after, re.I):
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
    # 1. annexure rows → best cell per field per value column
    cands: dict[int, dict[str, list[tuple[tuple, str, KeyValue, Any]]]] = {}
    unit_default, cur_default = None, None
    for order_i, row in enumerate(kv):
        u, c = find_unit_header(row.label)
        if u:
            unit_default, cur_default = u, c
        m = match_label(row.label)
        if not m:
            continue
        for ci, cell in enumerate(row.values or [""]):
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
    # only value columns that look like orders (have at least one core field)
    order_cols = [ci for ci, f in sorted(columns.items()) if set(f) & {"awarder", "consideration", "nature", "terms"}]
    if not order_cols:
        order_cols = [0] if columns.get(0) else []
    n_items = max(1, len(order_cols))
    text = trim_boilerplate(prose if prose is not None else narrative, ctx.company_name)
    items: list[ItemDraft] = []
    for idx in range(n_items):
        col = columns.get(order_cols[idx], {}) if order_cols else {}
        items.append(_assemble_one(idx, col, text, ctx, stage=stage, direction=direction,
                                   multi=n_items > 1, unit_default=unit_default, cur_default=cur_default))
    return items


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
    if head:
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
        if corroborated and primary.level >= E3:
            primary.level = E4
        if primary.basis == "undisclosed" and xb_v is not None and xb_v.basis != "undisclosed" and primary.source != "xbrl":
            it.review_reasons.append("value:annexure_undisclosed_but_xbrl_amount")
        if primary.currency_assumed:
            it.review_reasons.append("value:currency_assumed")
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
            _merge_hints(hints, ent.awarder_hints(" ".join([ac.name] + ac.appositives)))
        if ac.end_client:
            it.end_client = ac.end_client
    nar_mentions = ent.find_awarders(narrative[:6000]) if narrative and not multi else []
    for m in nar_mentions[:6]:
        if ent.is_generic_descriptor(m.text):
            descriptors.append(m.text)
            continue
        aw_cands.append((Candidate(m.text, E2, Evidence("narrative", m.sentence[:300] or m.text, E2)), m.start))
        if m.appositive:
            _merge_hints(hints, ent.awarder_hints(m.appositive))
            hints.reasons.append(f"appositive:{m.appositive[:60]}")
    head_mentions = ent.find_awarders(head) if head else []
    for m in head_mentions[:2]:
        if ent.is_generic_descriptor(m.text):
            descriptors.append(m.text)
            continue
        aw_cands.append((Candidate(m.text, E2, Evidence("headline", head[:240], E2)), 10_000 + m.start))
    if xb and xb.get("awarder"):
        xa = xb["awarder"]
        xc = ent.parse_awarder_cell(xa)
        if xc.undisclosed or not xc.name:
            descriptors.append(xa)
        else:
            aw_cands.append((Candidate(xc.name, E3, Evidence("xbrl", f"NameOfTheEntityAwardingTheOrdersOrContracts={xa}", E3)), 20_000))
        it.add_evidence("awarder", Evidence("xbrl", xa[:200], E3))
        if xb.get("cin"):
            it.counterparty_cin = xb["cin"]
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
        src_rank = {"annexure": 3, "xbrl": 2, "headline": 1, "narrative": 0}
        best, _pos = max(aw_cands, key=lambda cp: (cp[0].level, src_rank.get(cp[0].evidence.source, 0), support(cp[0]), -cp[1]))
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
    if xb and xb.get("country"):
        it.country = xb["country"]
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
        it.order_date = parse_date(col["order_date"][0])
    if not it.order_date and xb and xb.get("order_date"):
        it.order_date = parse_date(xb["order_date"], dayfirst=False)
    if not it.order_date:
        m = re.search(r"\b(?:dated|dt\.?)\s+(\d{1,2}(?:st|nd|rd|th)?\s+\w+,?\s+\d{4}|\w+\s+\d{1,2},?\s+\d{4}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})",
                      narrative[:3000], re.I)
        if m:
            d = parse_date(m.group(1))
            if d and (not ctx.disseminated or d <= ctx.disseminated):
                it.order_date = d
    if "promoter_interest" in col:
        it.promoter_interest = parse_yes_no(col["promoter_interest"][0])
    if "related_party" in col:
        it.related_party = parse_yes_no(col["related_party"][0])
    if it.related_party is None and xb and xb.get("related_party") is not None:
        it.related_party = xb["related_party"]
    if "recipient" in col:
        it.recipient = ent.clean_entity(col["recipient"][0])
    if "end_client" in col:
        it.end_client = ent.clean_entity(col["end_client"][0])
    refs = find_refs(" ".join(x[0] for x in col.values()) + " " + narrative[:4000])
    it.refs = refs[:6]
    if not it.recipient:
        hay = " ".join([head] + [x[0] for k, x in col.items() if k in ("consideration", "terms", "nature")] + [narrative[:4000]])
        m = ent.RECIPIENT_RE.search(hay)
        if m and (ent.SUBSIDIARY_RECEIVED_RE.search(hay) or re.search(r"\bsubsidiar", m.group(0), re.I)):
            it.recipient = ent.clean_entity(m.group("ent"))
    if narrative:
        m = ent.JV_SHARE_RE.search(narrative[:5000])
        if m:
            it.share_pct = float(m.group("pct") or m.group("pct2"))
    if it.stage == "UNKNOWN":
        focus = " ".join([it.nature or "", it.terms or ""])
        it.stage, _ = detect_stage_scoped(meta=head, focus=focus, body=narrative[:1500])

    # ---- acceptance rule -------------------------------------------------------------------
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
    if it.direction == "outbound":
        it.review_reasons.append("direction:outbound")
    it.needs_review = bool(it.review_reasons)
    return it


def asdict_ev(e: Evidence) -> Evidence:
    return e
