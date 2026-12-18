"""Small deterministic field parsers: stage, direction, execution period, yes/no flags, refs."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime

from dateutil import parser as dateparser

# ---------------------------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------------------------

STAGES = (
    "LOA", "LOI", "WORK_ORDER", "PO", "CONTRACT", "ADDITIONAL", "L1", "AMENDMENT", "TERMINATION",
    "AGGREGATE_UPDATE", "ORDER_BOOK_UPDATE", "MOU", "EMPANELMENT", "RATE_CONTRACT", "UNKNOWN",
)
INFLOW_STAGES = {"LOA", "LOI", "WORK_ORDER", "PO", "CONTRACT", "ADDITIONAL"}

_STAGE_RULES: list[tuple[str, re.Pattern]] = [
    ("TERMINATION", re.compile(r"\b(terminat\w+|cancell?ation|cancell?ed|foreclos\w+|short[\s-]?clos\w+|withdrawn)\b.{0,60}\b(order|contract|loa|agreement|work)|"
                               r"\b(?:order|contract|loa|letter\s+of\s+award|agreement|work\s+order|purchase\s+order)\s+"
                               r"(?:\w+\s+){0,3}?(?:has|have|had|is|was|stands|stood)\s+(?:been\s+)?"
                               r"(?:terminated|cancell?ed|foreclosed|short[\s-]?closed|withdrawn|annulled|revoked)\b", re.I)),
    ("ORDER_BOOK_UPDATE", re.compile(r"\border\s+book\s+(?:stands|position|as\s+(?:on|at)|of|is|at)\b|\b(?:outstanding|unexecuted|total)\s+order\s+book\b", re.I)),
    ("AGGREGATE_UPDATE", re.compile(r"\b(?:order\s+inflows?|orders?\s+received)\s+(?:during|in|for)\s+(?:the\s+)?(?:month|quarter|year|period|fy|q[1-4]|h[12])\b|"
                                    r"\b(?:order\s+inflows?|(?:orders|order\s*\(s\))\s+(?:received|bagged|secured|won))\s+(?:during|in|for)\s+"
                                    r"(?:the\s+)?(?:month\s+of\s+)?(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|"
                                    r"aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b|"
                                    r"\bmonthly\s+business\s+update\b|\b(?:ytd|year\s+to\s+date)\b.{0,40}\border|\bcumulative\s+order", re.I)),
    # the bid stage: lowest bidder (L1), or highest bidder (H1) where the best bid pays the most (toll, revenue share)
    ("L1", re.compile(r"\b(?:declared|emerged|been\s+declared|identified|stood|being|is|as)\s+(?:as\s+)?(?:the\s+)?"
                      r"(?:L-?1|H-?1|lowest\s+bidder|highest\s+bidder|lowest\s+\(L-?1\))\b|"
                      r"\b[LH]-?1\s+(?:bidder|position|status)\b|\b(?:lowest|highest)\s+bidder\b", re.I)),
    ("AMENDMENT", re.compile(r"\b(?:amendment|modification)s?\s+(?:to|in|of)\s+(?:the\s+)?(?:existing\s+|earlier\s+|original\s+)?"
                             r"(?:order|contract|loa|letter\s+of\s+award|work\s+order|purchase\s+order|po|agreement)\b|"
                             r"\b(?:order|contract|loa|po)\s+amendment\b|\bamended\s+(?:order|contract|loa|work\s+order|purchase\s+order|po)\b|"
                             r"\brevision\s+(?:in|of)\s+(?:the\s+)?(?:order|contract)\s+value|\bvariation\s+order|\bchange\s+order|"
                             r"\benhancement\s+(?:of|in)\s+(?:the\s+)?(?:order|contract)|\bextension\s+of\s+(?:the\s+)?(?:existing\s+)?(?:order|contract)\b", re.I)),
    ("EMPANELMENT", re.compile(r"\bempanel(?:ment|led|ed|ling)\b", re.I)),
    ("MOU", re.compile(r"\b(memorandum\s+of\s+understanding|mou|m\.o\.u\.)\b", re.I)),
    ("RATE_CONTRACT", re.compile(r"\b(rate\s+contract|framework\s+agreement|arc\b|annual\s+rate\s+contract|parallel\s+rate\s+contract)", re.I)),
    ("ADDITIONAL", re.compile(r"\b(repeat|additional|follow[\s-]on|add[\s-]on|incremental)\s+(order|purchase\s+order|work\s+order|contract)", re.I)),
    ("LOA", re.compile(r"\b(letter\s+of\s+(?:award|acceptance)|loa|noa|notification\s+of\s+award|notice\s+of\s+award)\b", re.I)),
    ("LOI", re.compile(r"\b(letter\s+of\s+(?:intent|indent)|loi)\b", re.I)),
    ("WORK_ORDER", re.compile(r"\bwork\s+orders?\b", re.I)),
    ("PO", re.compile(r"\b(purchase\s+orders?|supply\s+orders?|pos?)\b", re.I)),
    ("CONTRACT", re.compile(r"\b(contract|agreement|orders?|award(?:ed)?|mandate)\b", re.I)),
]


SPECIAL_STAGES = {"TERMINATION", "ORDER_BOOK_UPDATE", "AGGREGATE_UPDATE", "L1", "AMENDMENT", "EMPANELMENT", "MOU",
                  "RATE_CONTRACT", "ADDITIONAL"}


def detect_stage(text: str, *, only: set[str] | None = None) -> tuple[str, str]:
    """Return (stage, matched_text). Earlier rules take precedence."""
    for stage, rx in _STAGE_RULES:
        if only is not None and stage not in only:
            continue
        m = rx.search(text or "")
        if m:
            return stage, m.group(0)
    return "UNKNOWN", ""


# "In continuation to our intimation dated 17 August regarding the L-1 status …; we are pleased to inform …": the
# clause that refers back to an earlier filing names that filing's stage, not this one's
_BACK_REF_OPENER_RE = re.compile(
    r"\b(?:in\s+continuation\s+(?:to|of|with)|further\s+to|with\s+reference\s+to|in\s+reference\s+to|"
    r"in\s+furtherance\s+(?:to|of)|referring\s+to|reference\s*:?)\s+(?:our|the\s+company'?s?|its)\s+"
    r"(?:earlier\s+|previous\s+|prior\s+)?(?:intimations?|disclosures?|letters?|announcements?|communications?|"
    r"filings?)\b", re.I)
_NEW_NEWS_RE = re.compile(r"\b(?:we\s+(?:are|wish|would|hereby)|pleased\s+to|(?:has|have)\s+(?:now\s+)?(?:received|been\s+"
                          r"awarded|bagged|secured|signed|executed))\b", re.I)
# a firm order with its value ("marquee orders worth ~INR 1,381 cr ... signs a framework agreement"): a framework
# agreement signed with it does not make the order one
_FIRM_ORDERS_RE = re.compile(
    r"\b(?:purchase\s+|work\s+|supply\s+|marquee\s+|new\s+|firm\s+)?orders?\s+(?:\w+\s+){0,3}?(?:worth|valued\s+at|"
    r"aggregating(?:\s+to)?|amounting\s+to|of\s+(?:value|worth))\s+(?:approx\w*\.?\s+|~\s*|about\s+|around\s+|over\s+|"
    r"nearly\s+)?(?:inr|rs\.?|₹|usd|us\$|\$|eur|€)", re.I)


def in_back_reference(text: str, pos: int) -> bool:
    """``pos`` lies in a clause that refers back to an earlier filing: an opener ("in continuation to our
    intimation", "further to our earlier disclosure") within 300 characters before it, and no new news since."""
    window = text[max(0, pos - 300):pos]
    last = None
    for last in _BACK_REF_OPENER_RE.finditer(window):  # noqa: B007 - the last opener counts
        pass
    return last is not None and not _NEW_NEWS_RE.search(window[last.end():])


def _detect_current(text: str, only: set[str]) -> tuple[str, str]:
    """:func:`detect_stage`, skipping what a back-reference clause says about an earlier filing."""
    for stage, rx in _STAGE_RULES:
        if stage not in only:
            continue
        for m in rx.finditer(text or ""):
            if not in_back_reference(text, m.start()):
                return stage, m.group(0)
    return "UNKNOWN", ""


def detect_stage_scoped(*, meta: str, focus: str = "", body: str = "", exclude: frozenset[str] = frozenset()
                        ) -> tuple[str, str]:
    """Stage from the parts of a filing that describe *this* order.

    Special stages (amendment, L1, empanelment, order-book update …) count only when they appear
    in the subject/headline (``meta``) or in ``focus`` (the sentence announcing the order and the
    annexure's nature/terms cells) — letters routinely say "Regulations, 2015, as amended" or
    mention the order book in passing — and not in a clause that refers back to an earlier filing.
    A rate contract or framework agreement mentioned next to firm orders with a value is not their
    stage.  The base stage (LoA, LoI, work order, PO, contract) comes from the first scope that names one.
    """
    special = SPECIAL_STAGES - exclude
    firm = bool(_FIRM_ORDERS_RE.search(meta or "") or _FIRM_ORDERS_RE.search(focus or ""))
    for scope in (meta, focus):
        st, txt = _detect_current(scope, special)
        if st == "RATE_CONTRACT" and firm and re.search(r"framework", txt, re.I):
            # a framework agreement signed next to firm orders: the orders' stage ("on an ARC basis" stays a rate
            # contract: it says what the order itself is)
            st, txt = _detect_current(scope, special - {"RATE_CONTRACT"})
        if st != "UNKNOWN":
            return st, txt
    base = set(STAGES) - SPECIAL_STAGES - {"UNKNOWN"}
    for scope in (meta, focus):
        st, txt = _detect_current(scope, base - {"CONTRACT"})
        if st != "UNKNOWN":
            return st, txt
    for scope in (body,):
        st, txt = detect_stage(scope, only=base - {"CONTRACT"})
        if st != "UNKNOWN":
            return st, txt
    for scope in (meta, focus, body):
        st, txt = detect_stage(scope, only={"CONTRACT"})
        if st != "UNKNOWN":
            return st, txt
    return "UNKNOWN", ""


def counts_as_inflow(stage: str, *, amendment_adds_value: bool = False) -> bool:
    if stage == "AMENDMENT":
        return amendment_adds_value
    return stage in INFLOW_STAGES


# ---------------------------------------------------------------------------------------------
# Direction
# ---------------------------------------------------------------------------------------------

OUTBOUND_RE = re.compile(
    r"\b(?:company|we|it)\s+(?:has|have)\s+(?:\w+\s+){0,3}(?:awarded|placed|issued|given)\s+(?:an?\s+|the\s+)?"
    r"(?:\w+\s+){0,4}(?:orders?|contracts?|loa|loi|work\s+orders?|purchase\s+orders?|letters?\s+of\s+(?:award|intent|acceptance))"
    r"\s+(?:\w+\s+){0,6}?(?:on|to)\s+(?:m/s\.?\s*)?[A-Z]|"
    r"\b(?:letters?\s+of\s+(?:award|intent|acceptance)|loa|loi|work\s+orders?|purchase\s+orders?)\s+(?:has\s+been\s+)?"
    r"(?:issued\s+|awarded\s+|placed\s+|given\s+)?(?:to|on)\s+m/s\.?\s*[A-Z]|"
    r"\b(?:placed|placing)\s+(?:an?\s+)?(?:\w+\s+){0,3}orders?\s+(?:\w+\s+){0,4}?on\s+(?:m/s\.?\s*)?[A-Z]|"
    r"\bissued\s+(?:an?\s+|the\s+)?(?:loa|letter\s+of\s+award|work\s+order|purchase\s+order)\s+to\s+(?:m/s\.?\s*)?[A-Z]|"
    # "Signing and Issuance of Letter of Intent to Elekta Solutions AB, Sweden, for the proposed procurement of …"
    r"\bissu(?:e|ance|ing)\s+of\s+(?:an?\s+|the\s+)?(?:loa|loi|letters?\s+of\s+(?:award|intent|acceptance)|work\s+orders?|"
    r"purchase\s+orders?)\s+to\s+(?:m/s\.?\s*)?[A-Z]|"
    r"\bappointed\s+(?:m/s\.?\s*)?[A-Z][\w&.\- ]{2,80}\s+as\s+(?:the\s+)?(?:epc|bop|civil|main)\s+contractor",
    re.I,
)
INBOUND_RE = re.compile(
    r"\b(?:company|subsidiary|jv|joint\s+venture|consortium|we)\b[^.]{0,80}?\b(?:has|have|had)\s+(?:\w+\s+){0,2}"
    r"(?:received|bagged|secured|won|been\s+awarded|been\s+issued|been\s+declared|emerged|been\s+selected|obtained|"
    r"been\s+given|been\s+placed|bags|secures|wins|signed|entered|executed)",
    re.I,
)


def detect_direction(text: str) -> tuple[str, str]:
    """'inbound' | 'outbound' | 'unknown' with the matched text."""
    t = text or ""
    o = OUTBOUND_RE.search(t)
    i = INBOUND_RE.search(t)
    if i and not o:
        return "inbound", i.group(0)
    if o and not i:
        return "outbound", o.group(0)
    if o and i:
        return ("inbound", i.group(0)) if i.start() < o.start() else ("outbound", o.group(0))
    return "unknown", ""


# ---------------------------------------------------------------------------------------------
# Execution period
# ---------------------------------------------------------------------------------------------

_NUMWORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "eighteen": 18, "twenty": 20, "twenty four": 24,
             "thirty": 30, "thirty six": 36, "forty eight": 48, "sixty": 60}

PERIOD_RE = re.compile(
    r"(?P<num>\d{1,4}(?:\.\d+)?|" + "|".join(sorted(_NUMWORDS, key=len, reverse=True)) + r")\s*"
    r"(?:\(\s*\w+\s*\)\s*)?(?P<unit>years?|yrs?|months?|mths?|weeks?|days?)\b",
    re.I,
)
DATE_RANGE_RE = re.compile(
    r"(?:from\s+)?(?P<d1>\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}(?:st|nd|rd|th)?\s+\w+,?\s+\d{4}|\w+\s+\d{1,2},?\s+\d{4})\s*"
    r"(?:to|till|until|-|–)\s*(?P<d2>\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}(?:st|nd|rd|th)?\s+\w+,?\s+\d{4}|\w+\s+\d{1,2},?\s+\d{4})",
    re.I,
)
BY_DATE_RE = re.compile(
    r"\b(?:by|before|on\s+or\s+before|till|until|up\s*to)\s+(?P<d>\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}(?:st|nd|rd|th)?\s+\w+,?\s+\d{4}|\w+\s+\d{1,2},?\s+\d{4}|\w+\s*,?\s*\d{4})",
    re.I,
)


_EARLY = datetime(2000, 1, 1)
_LATE = datetime(2000, 12, 28)


def _parse_with(t: str, default: datetime, dayfirst: bool) -> datetime | None:
    try:
        return dateparser.parse(t, dayfirst=dayfirst, fuzzy=False, default=default)
    except (ValueError, OverflowError, TypeError):
        try:
            return dateparser.parse(t, dayfirst=dayfirst, fuzzy=True, default=default)
        except (ValueError, OverflowError, TypeError):
            return None


def parse_date(text: str, *, dayfirst: bool = True, end: bool = False) -> date | None:
    """A date, never filled in from today: a missing day or month is the first of the month (January)
    or, with ``end=True`` (a deadline such as "by September 2027"), the last day of the month (December)."""
    t = (text or "").strip().rstrip(".")
    if not t or len(t) > 40:
        return None
    early, late = _parse_with(t, _EARLY, dayfirst), _parse_with(t, _LATE, dayfirst)
    if early is None or late is None:
        return None
    d = early
    if early.month != late.month:  # no month given: the year's first or last day
        d = early.replace(month=12, day=31) if end else early
    elif early.day != late.day:  # no day given: the month's first or last day
        d = early.replace(day=calendar.monthrange(early.year, early.month)[1]) if end else early
    if not (1990 <= d.year <= 2100):
        return None
    return d.date()


@dataclass
class Period:
    months: float | None
    text: str
    end_date: date | None = None


def parse_period(text: str, ref_date: date | None = None) -> Period | None:
    if not text:
        return None
    m = PERIOD_RE.search(text)
    if m:
        raw = m.group("num").lower()
        n = float(raw) if raw[0].isdigit() else float(_NUMWORDS.get(raw, 0))
        unit = m.group("unit").lower()
        months = n * 12 if unit.startswith("y") else n if unit.startswith("m") else n / 4.345 if unit.startswith("w") else n / 30.44
        return Period(months=round(months, 2), text=m.group(0))
    m = DATE_RANGE_RE.search(text)
    if m:
        d1, d2 = parse_date(m.group("d1")), parse_date(m.group("d2"), end=True)
        if d1 and d2 and d2 > d1:
            return Period(months=round((d2 - d1).days / 30.44, 2), text=m.group(0), end_date=d2)
    m = BY_DATE_RE.search(text)
    if m:
        d = parse_date(m.group("d"), end=True)
        if d and ref_date and d > ref_date:
            return Period(months=round((d - ref_date).days / 30.44, 2), text=m.group(0), end_date=d)
        if d:
            return Period(months=None, text=m.group(0), end_date=d)
    return None


# ---------------------------------------------------------------------------------------------
# Yes / No flags (promoter interest, related party)
# ---------------------------------------------------------------------------------------------

def parse_yes_no(text: str) -> bool | None:
    t = (text or "").strip().lower()
    if not t:
        return None
    if re.match(r"^(no|nil|none|not\s+applicable|n\.?a\.?|-|no\.|not\s+related|does\s+not|do\s+not|neither)\b", t):
        return False
    if re.search(r"\b(not\s+a\s+related\s+party|is\s+not|are\s+not|do(?:es)?\s+not|no\s+interest|none\s+of)\b", t):
        return False
    if re.match(r"^(yes|yes\.|yes,)\b", t) or re.search(r"\b(is\s+a\s+related\s+party|related\s+party\s+transaction\s+and)\b", t):
        return True
    return None


def parse_domestic(text: str) -> str | None:
    t = (text or "").lower()
    d = bool(re.search(r"\bdomestic\b|\bindian\b|\bwithin\s+india\b", t))
    i = bool(re.search(r"\binternational\b|\bforeign\b|\boverseas\b|\bexport\b|\boutside\s+india\b", t))
    if d and not i:
        return "DOMESTIC"
    if i and not d:
        return "INTERNATIONAL"
    return None


# ---------------------------------------------------------------------------------------------
# References (LoA / PO / tender numbers)
# ---------------------------------------------------------------------------------------------

REF_RE = re.compile(
    r"\b(?P<type>LoA|LOA|LoI|LOI|PO|P\.O\.|Work\s+Order|WO|Purchase\s+Order|Order|Contract|Agreement|Tender|NIT|GeM\s+Contract|GEMC)"
    r"\s*(?:No\.?|Number|#|Ref\.?|Reference)\s*[:.\-]?\s*(?P<ref>[A-Z0-9][A-Z0-9/\-_.:()]{3,60}[A-Z0-9)])",
    re.I,
)


def find_refs(text: str) -> list[tuple[str, str]]:
    out = []
    for m in REF_RE.finditer(text or ""):
        typ = re.sub(r"\W+", "_", m.group("type").upper()).strip("_")
        typ = {"P_O": "PO", "PURCHASE_ORDER": "PO", "WORK_ORDER": "WO", "GEM_CONTRACT": "GEMC"}.get(typ, typ)
        ref = m.group("ref").strip(" .:")
        if re.fullmatch(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", ref):
            continue  # a date, not a reference
        if sum(ch.isdigit() for ch in ref) < 2:
            continue
        out.append((typ, ref))
    return out
