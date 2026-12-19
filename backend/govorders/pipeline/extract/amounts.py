"""Amount grammar for Indian corporate filings.

Recognises, in free text or table cells:

* currencies: ₹ / Rs / INR / Rupees and ~40 foreign currencies (codes, symbols, names);
* numbers in Indian (1,05,00,000) or Western (10,500,000) grouping, decimals, ``/-``;
* units: crore/cr/crs, lakh/lac/lakhs, million/mn/mio, billion/bn, thousand/k;
* ranges ("₹1,000-2,500 Cr", "between Rs 500 and 1,000 crore"), qualifiers (approx., over,
  up to), GST/tax qualifiers (inclusive/exclusive/plus);
* amounts in words, Indian and Western ("Rupees One Crore Five Lakhs Only"), which are
  parsed independently and used as a cross-check of the digits;
* table unit headers such as "(₹ in Lakhs)".

Every mention is returned with its span so the caller can decide (by context) whether it
is the order value or something to reject (EMD, bank guarantee, turnover …).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

# ---------------------------------------------------------------------------------------------
# Currencies
# ---------------------------------------------------------------------------------------------

CURRENCY_TOKENS: list[tuple[str, str]] = [
    # (regex, ISO code) — longest/most specific first
    (r"US\s?\$|USD|U\.S\.\s?Dollars?|US\s+Dollars?|United\s+States\s+Dollars?", "USD"),
    (r"₹|Rs\.?|R\.s\.?|INR|Indian\s+Rupees?|Rupees|Rupee", "INR"),
    (r"€|EUR|Euros?", "EUR"),
    (r"£|GBP|Pounds?\s+Sterling|British\s+Pounds?", "GBP"),
    (r"AED|UAE\s+Dirhams?|Dirhams?", "AED"),
    (r"SAR|Saudi\s+Riyals?", "SAR"),
    (r"QAR|Qatari?\s+Riyals?", "QAR"),
    (r"OMR|Omani\s+Rials?|Omani\s+Riyals?", "OMR"),
    (r"KWD|Kuwaiti\s+Dinars?", "KWD"),
    (r"BHD|Bahraini\s+Dinars?", "BHD"),
    (r"JPY|Japanese\s+Yen|¥|Yen", "JPY"),
    (r"CNY|RMB|Renminbi|Chinese\s+Yuan|Yuan", "CNY"),
    (r"SGD|Singapore\s+Dollars?|S\$", "SGD"),
    (r"AUD|Australian\s+Dollars?|A\$", "AUD"),
    (r"CAD|Canadian\s+Dollars?|C\$", "CAD"),
    (r"NZD|New\s+Zealand\s+Dollars?", "NZD"),
    (r"HKD|Hong\s+Kong\s+Dollars?", "HKD"),
    (r"CHF|Swiss\s+Francs?", "CHF"),
    (r"SEK|Swedish\s+Kronor|Swedish\s+Krona", "SEK"),
    (r"NOK|Norwegian\s+Kroner", "NOK"),
    (r"DKK|Danish\s+Kroner", "DKK"),
    (r"ZAR|South\s+African\s+Rand|Rand", "ZAR"),
    (r"KES|Kenyan\s+Shillings?|KShs?\.?", "KES"),
    (r"TZS|Tanzanian\s+Shillings?", "TZS"),
    (r"UGX|Ugandan\s+Shillings?", "UGX"),
    (r"NGN|Naira", "NGN"),
    (r"GHS|Ghana\s+Cedis?|Cedis?", "GHS"),
    (r"ETB|Ethiopian\s+Birr|Birr", "ETB"),
    (r"EGP|Egyptian\s+Pounds?", "EGP"),
    (r"BDT|Bangladeshi\s+Taka|Taka|Tk\.?", "BDT"),
    (r"LKR|Sri\s+Lankan\s+Rupees?|SLR", "LKR"),
    (r"NPR|Nepalese\s+Rupees?|Nepali\s+Rupees?", "NPR"),
    (r"MYR|Malaysian\s+Ringgit|Ringgit|RM", "MYR"),
    (r"IDR|Indonesian\s+Rupiah|Rupiah", "IDR"),
    (r"THB|Thai\s+Baht|Baht", "THB"),
    (r"VND|Vietnamese\s+Dong", "VND"),
    (r"PHP|Philippine\s+Pesos?", "PHP"),
    (r"BRL|Brazilian\s+Reals?", "BRL"),
    (r"MXN|Mexican\s+Pesos?", "MXN"),
    (r"TRY|Turkish\s+Lira", "TRY"),
    (r"RUB|Russian\s+Roubles?|Russian\s+Rubles?", "RUB"),
    (r"KRW|Korean\s+Won", "KRW"),
    (r"XOF|CFA\s+Francs?", "XOF"),
    (r"MZN|Mozambican\s+Meticais|Meticais", "MZN"),
    (r"ZMW|Zambian\s+Kwacha|Kwacha", "ZMW"),
    (r"\$|Dollars?", "USD"),  # bare $ / dollar → USD (flagged as assumed)
]

CURRENCY_DECIMALS = {"KWD": 3, "BHD": 3, "OMR": 3, "JPY": 0, "KRW": 0, "VND": 0, "IDR": 0, "UGX": 0}

_CUR_WORDS = "|".join(f"(?:{rx})" for rx, _ in CURRENCY_TOKENS)
# a currency is a word of its own: "RM" (ringgit) is not the end of "term", nor "Rand" the end of "brand"
_CUR_ALT = rf"(?<![A-Za-z])(?:{_CUR_WORDS})(?![A-Za-z])"
CURRENCY_RE = re.compile(_CUR_ALT, re.I)


def currency_code(token: str) -> str | None:
    t = token.strip()
    for rx, code in CURRENCY_TOKENS:
        if re.fullmatch(rx, t, re.I):
            return code
    return None


# ---------------------------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------------------------

UNIT_MULT: dict[str, Decimal] = {
    "crore": Decimal(10) ** 7,
    "lakh": Decimal(10) ** 5,
    "thousand": Decimal(10) ** 3,
    "million": Decimal(10) ** 6,
    "billion": Decimal(10) ** 9,
    "trillion": Decimal(10) ** 12,
    "arab": Decimal(10) ** 9,
}

UNIT_ALT = (
    r"crores?|cror|crs?\.?|cr\.?|lakhs?|lacs?|lakh|lac|lkhs?|lks?\.?|"
    r"millions?|mn\.?|mio\.?|mill?\.?|billions?|bn\.?|thousands?|k\b|trillions?|tn\.?|arabs?"
)
UNIT_RX = rf"(?P<unit>{UNIT_ALT})"
# "USD 145+ Million": a '+' between the number and its unit means "more than" (not "+ GST")
PLUS_RX = rf"(?P<plus>\+(?=\s*(?:{UNIT_ALT})(?![A-Za-z])))?"


def unit_name(tok: str | None) -> str | None:
    if not tok:
        return None
    t = tok.lower().rstrip(".")
    if t.startswith(("cr", "cror")):
        return "crore"
    if t.startswith(("lakh", "lac", "lkh", "lk")):
        return "lakh"
    if t.startswith(("mill", "mn", "mio")):
        return "million"
    if t.startswith(("bill", "bn")):
        return "billion"
    if t.startswith(("thous",)) or t == "k":
        return "thousand"
    if t.startswith(("trill", "tn")):
        return "trillion"
    if t.startswith("arab"):
        return "arab"
    return None


# ---------------------------------------------------------------------------------------------
# Numbers in words
# ---------------------------------------------------------------------------------------------

_SMALL = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "a": 1, "an": 1,
}
_WORD_UNITS = {
    "hundred": 100, "thousand": 10**3, "lakh": 10**5, "lakhs": 10**5, "lac": 10**5, "lacs": 10**5,
    "crore": 10**7, "crores": 10**7, "million": 10**6, "millions": 10**6, "billion": 10**9,
    "billions": 10**9, "trillion": 10**12,
}
_WORD_FILLERS = {"and", "only", "rupees", "rupee", "rs", "inr", "of", "&", "-", "dollars", "dollar", "us",
                 "usd", "paise", "paisa", "cents", "cent", "euro", "euros", "the", "amount", "total"}

NUMBER_WORD_RE = re.compile(
    r"\b(?:(?:" + "|".join(sorted(set(_SMALL) - {"a", "an"} | set(_WORD_UNITS), key=len, reverse=True))
    + r")[\s,\-]*(?:and\s+)?)+",
    re.I,
)


_SCALES = {"thousand": 10**3, "lakh": 10**5, "lakhs": 10**5, "lac": 10**5, "lacs": 10**5, "crore": 10**7,
           "crores": 10**7, "million": 10**6, "millions": 10**6, "billion": 10**9, "billions": 10**9,
           "trillion": 10**12}


def words_to_number(text: str) -> Decimal | None:
    """Parse an amount written in words (Indian or Western system). None if not parseable.

    A scale word multiplies everything before it that is smaller than itself, so both
    "One Crore Five Lakh" (10,500,000) and "One Thousand Three Hundred Ninety-Five Lakhs"
    (139,500,000) read correctly.
    """
    toks = re.findall(r"[a-z]+|\d+(?:\.\d+)?", text.lower().replace("-", " "))
    if not toks:
        return None
    total = Decimal(0)  # completed groups
    current = Decimal(0)  # the group being read (< 1000)
    seen_number = False
    after_point = False
    point_digits = ""
    for tok in toks:
        if tok in _WORD_FILLERS:
            continue
        if tok == "point":
            after_point = True
            continue
        if after_point:
            if tok in _SMALL and _SMALL[tok] < 10:
                point_digits += str(_SMALL[tok])
                continue
            after_point = False
        if point_digits and (tok in _SCALES or tok == "hundred"):
            current += Decimal("0." + point_digits)  # "One Point Five Crore"
            point_digits = ""
        if tok in _SMALL:
            current += _SMALL[tok]
            seen_number = True
        elif tok == "hundred":
            current = (current or 1) * 100
            seen_number = True
        elif tok in _SCALES:
            scale = _SCALES[tok]
            if total < scale:
                total = (total + (current or (0 if total else 1))) * scale
            else:
                total += (current or 1) * scale
            current = Decimal(0)
            seen_number = True
        elif re.fullmatch(r"\d+(?:\.\d+)?", tok):
            # digits mixed with words, e.g. "1.5 million" inside a words span
            current += Decimal(tok)
            seen_number = True
        else:
            return None
    if not seen_number:
        return None
    value = total + current
    if point_digits:
        value += Decimal("0." + point_digits)
    return value


# ---------------------------------------------------------------------------------------------
# Mentions
# ---------------------------------------------------------------------------------------------

QUAL_APPROX = r"(?:approx(?:imately|imate|\.)?|appx\.?|about|around|nearly|close\s+to|roughly|estimated(?:\s+at)?|~|c\.|circa|aprox\.?)"
QUAL_OVER = r"(?:over|more\s+than|above|exceeding|in\s+excess\s+of|upwards\s+of|greater\s+than|beyond)"
QUAL_UPTO = r"(?:up\s*to|upto|not\s+exceeding|maximum\s+of|max\.?|ceiling\s+of|a\s+maximum\s+of|capped\s+at)"

NUM_RX = r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
NUM2_RX = r"(?P<num2>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"

# currency before the number:  "₹ 1,05,00,000/-", "Rs. 52.89 Crore", "USD 5.2 million"
_PRE = re.compile(
    rf"(?P<qual>{QUAL_APPROX}|{QUAL_OVER}|{QUAL_UPTO})?\s*"
    rf"(?P<cur>{_CUR_ALT})\s*\.?\s*(?:of\s+)?"
    rf"{NUM_RX}\s*{PLUS_RX}\s*(?:/-|/\-|\-/)?\s*"
    rf"(?:(?:-|–|to|and)\s*(?:(?:{_CUR_ALT})\s*\.?\s*)?{NUM2_RX}\s*)?"
    rf"(?:{UNIT_RX})?",
    re.I,
)
# number then currency / unit:  "52.89 Crores INR", "250 crore", "5 million USD", "1,500 Mn"
_POST = re.compile(
    rf"(?P<qual>{QUAL_APPROX}|{QUAL_OVER}|{QUAL_UPTO})?\s*"
    rf"{NUM_RX}\s*{PLUS_RX}\s*"
    rf"(?:(?:-|–|to)\s*{NUM2_RX}\s*)?"
    rf"{UNIT_RX}\s*(?:of\s+)?(?P<cur>{_CUR_ALT})?",
    re.I,
)
# number then currency, no unit:  "1,44,000 $.", "Approx. 2,21,000 USD", "5,636,000/- USD" (codes, symbols and the
# commonest names only: "SLR", "RM" or "Tk" after a number is seldom money)
_POST_CUR_TOKENS = (r"US\s?\$|USD|US\s+Dollars?|Dollars?|\$|INR|₹|Rupees|EUR|€|Euros?|GBP|£|AED|SAR|QAR|OMR|KWD|BHD|"
                    r"JPY|CNY|SGD|AUD|CAD|CHF")
_POST_CUR = re.compile(
    rf"(?P<qual>{QUAL_APPROX}|{QUAL_OVER}|{QUAL_UPTO})?\s*"
    rf"{NUM_RX}\s*(?:/-|/\-|\-/)?\s*(?P<cur>(?<![A-Za-z])(?:{_POST_CUR_TOKENS})(?![A-Za-z]))",
    re.I,
)
# a unit glued to its currency:  "Approx 850 MINR" (₹850 million), "12.5 MUSD", "1.2 BnUSD"
_GLUED = re.compile(
    rf"(?P<qual>{QUAL_APPROX}|{QUAL_OVER}|{QUAL_UPTO})?\s*"
    rf"{NUM_RX}\s*(?P<unit>mn?|bn?)(?P<cur>INR|USD|EUR|GBP|AED)(?![A-Za-z])",
    re.I,
)
_RANGE_BETWEEN = re.compile(
    rf"between\s+(?P<cur>{_CUR_ALT})?\s*\.?\s*{NUM_RX}\s*(?:{UNIT_RX})?\s*(?:and|to|-)\s*"
    rf"(?:{_CUR_ALT})?\s*\.?\s*{NUM2_RX}\s*(?P<unit2>crores?|cr\.?|lakhs?|lacs?|millions?|mn|billions?|bn)?",
    re.I,
)
GST_RX = re.compile(
    r"(?P<incl>(?:inclusive|including|incl\.?|inclusive\s+of\s+all|with)\s+(?:of\s+)?(?:applicable\s+|all\s+)?(?:GST|IGST|taxes|tax|duties|Goods\s+(?:and|&)\s+Services?\s+Tax(?:\s*\(GST\))?)|"
    r"(?:GST|taxes)\s+inclusive)|"
    r"(?P<excl>(?:exclusive|excluding|excl\.?|without|net\s+of|exclusive\s+of\s+all)\s+(?:of\s+)?(?:applicable\s+|all\s+)?(?:GST|IGST|taxes|tax|duties|Goods\s+(?:and|&)\s+Services?\s+Tax(?:\s*\(GST\))?)|"
    r"(?:GST|taxes)\s+(?:extra|exclusive|excluded))|"
    r"(?P<plus>(?:\+|plus)\s*(?:applicable\s+)?(?:GST|taxes|tax))",
    re.I,
)
UNIT_HEADER_RE = re.compile(
    r"\(?\s*(?:amount|value|figures?|all\s+amounts?)?\s*\(?\s*(?:in\s+)?(?P<cur>₹|Rs\.?|INR|USD|US\$)?\s*"
    r"(?:\.\s*)?in\s+(?P<unit>crores?|cr\.?|lakhs?|lacs?|millions?|mn|billions?|bn|thousands?)\s*\)?",
    re.I,
)
PER_ANNUM_RE = re.compile(r"\b(per\s+annum|p\.?\s?a\.?|per\s+year|annually|yearly|per\s+month|p\.?\s?m\.?|monthly|"
                          r"per\s+day|a\s+day|daily|per\s+diem)\b", re.I)


@dataclass
class AmountMention:
    text: str
    start: int
    end: int
    currency: str
    value: Decimal  # in currency units (point value, or low end of a range)
    high: Decimal | None = None  # range upper bound
    kind: str = "exact"  # exact | approx | range | upto | over
    unit: str | None = None
    raw_number: str = ""
    currency_assumed: bool = False
    gst: str | None = None  # incl | excl | plus
    words_value: Decimal | None = None
    words_agree: bool | None = None
    periodic: str | None = None  # per_annum | per_month
    flags: list[str] = field(default_factory=list)

    @property
    def inr(self) -> Decimal | None:
        return self.value if self.currency == "INR" else None


def _to_decimal(num: str) -> Decimal | None:
    try:
        return Decimal(num.replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None


def _qual_kind(q: str | None) -> str:
    if not q:
        return "exact"
    q = q.lower()
    if re.fullmatch(QUAL_APPROX, q, re.I):
        return "approx"
    if re.fullmatch(QUAL_OVER, q, re.I):
        return "over"
    if re.fullmatch(QUAL_UPTO, q, re.I):
        return "upto"
    return "exact"


def _grouping_ok(num: str) -> bool:
    """Reject malformed digit groupings such as '1,2,3' (keeps Indian and Western)."""
    if "," not in num:
        return True
    intpart = num.split(".")[0]
    groups = intpart.split(",")
    if any(not g.isdigit() for g in groups):
        return False
    if len(groups[-1]) != 3:
        return False
    mids = groups[1:-1]
    return all(len(g) in (2, 3) for g in mids) and 1 <= len(groups[0]) <= 3


_SLASH_DASH_RX = re.compile(r"(?<![\d.,])(?P<num>\d{1,2}(?:,\d{2})*,\d{3}(?:\.\d{1,2})?)\s*/\s*-")
_WORDED_INDIAN_RX = re.compile(r"(?<![\d.,])(?P<num>\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d{1,2})?)\s*/?-?\s*\(\s*(?:rupees\s+)?"
                               r"(?P<words>(?:[A-Za-z]+[\s,\-]+){1,24}?(?:crores?|lakhs?|thousand|hundred|only)\b[^)]{0,80})\)",
                               re.I)
# "₹ 97, 00,000/-": a space typed after a grouping comma.  Only a tail that is itself a complete
# Indian/Western group run ("00,000", "25,00,000") is joined, so lists such as "1, 2 and 3" are left alone.
_SPACED_GROUP_RX = re.compile(r"(?<![\d.,])(\d{1,3}),[ \u00a0]((?:\d{2},)*\d{2,3},\d{3}|\d{2},\d{3})(?![\d,])")


# ...or before the last group: "36,57,29, 635/-" is 36,57,29,635 (only after Indian groups of two digits)
_SPACED_LAST_GROUP_RX = re.compile(r"(?<![\d.,])(\d{1,2}(?:,\d{2})+),[ \u00a0](\d{3})(?![\d,])")


# a decimal point the PDF set apart from its integer part: "USD3 .68 Million" is USD 3.68 million
_SPACED_POINT_RX = re.compile(r"(\d)\s\.(\d+)")


def repair_spaced_grouping(text: str) -> str:
    """Join digit groups split by a space after the comma, and a decimal point split from its integer part,
    preserving string length (the space moves behind the number) so that spans still index the original text."""
    for _ in range(3):
        new = _SPACED_GROUP_RX.sub(lambda m: f"{m.group(1)},{m.group(2)} ", text)
        new = _SPACED_LAST_GROUP_RX.sub(lambda m: f"{m.group(1)},{m.group(2)} ", new)
        new = _SPACED_POINT_RX.sub(lambda m: f"{m.group(1)}.{m.group(2)} ", new)
        if new == text:
            break
        text = new
    return text


def find_amounts(text: str, *, default_unit: str | None = None, default_currency: str | None = None) -> list[AmountMention]:
    """All amount mentions in ``text`` (non-overlapping, leftmost-longest)."""
    if not text:
        return []
    text = repair_spaced_grouping(text)
    cands: list[AmountMention] = []
    for rx, origin in ((_RANGE_BETWEEN, "between"), (_PRE, "pre"), (_POST, "post"), (_POST_CUR, "post_cur"),
                       (_GLUED, "glued")):
        for m in rx.finditer(text):
            mm = _mention_from_match(text, m, origin, default_unit, default_currency)
            if mm:
                cands.append(mm)
    # "3,21,03,853/-": Indian-grouped rupee figure with the "/-" suffix and no currency word
    for m in _SLASH_DASH_RX.finditer(text):
        if any(c.start <= m.start() < c.end for c in cands):
            continue
        num = m.group("num")
        v = _to_decimal(num)
        if v is None or v == 0 or not _grouping_ok(num):
            continue
        cands.append(AmountMention(text=m.group(0), start=m.start(), end=m.end(), currency="INR", value=v, unit=None,
                                   raw_number=num, currency_assumed=False, flags=["slash_dash"]))
    # "30,36,79,635 (Thirty Crore Thirty Six Lakh Seventy Nine Thousand …)": an Indian-grouped figure that its own
    # words, in crores and lakhs, confirm is rupees
    for m in _WORDED_INDIAN_RX.finditer(text):
        if any(c.start <= m.start() < c.end for c in cands):
            continue
        v = _to_decimal(m.group("num"))
        w = words_to_number(m.group("words"))
        if v and w and abs(w - v.to_integral_value()) <= max(Decimal(1), v / 1000):
            cands.append(AmountMention(text=m.group(0), start=m.start(), end=m.end(), currency="INR", value=v,
                                       unit=None, raw_number=m.group("num"), currency_assumed=False,
                                       flags=["words_confirm"]))
    # bare numbers inside a table cell whose label names the unit or the currency ("Amount (In ₹ crore): 7.99",
    # "… (in INR): 14,94,94,227"); a count of things ("100 units") is not money, and a bare figure is at least ₹1,000
    if (default_unit or default_currency) and not cands:
        for m in re.finditer(NUM_RX, text):
            num = m.group("num")
            if not _grouping_ok(num) or _QUANTITY_AFTER_RE.match(text, m.end()):
                continue
            v = _to_decimal(num)
            if v is None or v == 0 or (not default_unit and v < 1000):
                continue
            mult = UNIT_MULT[default_unit] if default_unit else Decimal(1)
            cands.append(AmountMention(text=m.group(0), start=m.start(), end=m.end(),
                                       currency=default_currency or "INR", value=v * mult, unit=default_unit,
                                       raw_number=num, currency_assumed=default_currency is None,
                                       flags=["unit_from_header"]))
    # leftmost-longest, non-overlapping
    cands.sort(key=lambda a: (a.start, -(a.end - a.start)))
    out: list[AmountMention] = []
    last_end = -1
    for a in cands:
        if a.start >= last_end:
            out.append(a)
            last_end = a.end
    for a in out:
        _attach_qualifiers(text, a)
    return out


# "462 lakh units generation @2.76 per unit", "15 lakh smart meters": a count of things, not rupees
_QUANTITY_AFTER_RE = re.compile(
    r"\s*(?:units?|kwh|kw|mwh|mw|gwh|kva|mva|nos\b\.?|numbers?|pieces?|pcs|tonnes?|tons?|mt\b|metric|kgs?\b|kilograms?|"
    r"litres?|liters?|kl\b|sq\.?\s*(?:ft|m|mtrs?)|square|cubic|cum\b|km\b|kms\b|kilomet\w*|households?|connections?|"
    r"(?:smart\s+)?meters?|metres?|beneficiar\w*|people|persons|students|seats|beds|cylinders|vehicles|trees|"
    r"saplings|doses|kits|consumers|customers|subscribers|passengers|man[\s-]?days|man[\s-]?hours)\b", re.I)


def _mention_from_match(text, m, origin, default_unit, default_currency) -> AmountMention | None:
    num = m.group("num")
    if not num or not _grouping_ok(num):
        return None
    if re.match(r",\d", text[m.end("num"):]):  # "USD 2345,208": a broken grouping, not USD 2,345
        return None
    cur_tok = m.groupdict().get("cur")
    unit_tok = m.groupdict().get("unit") or m.groupdict().get("unit2")
    if origin == "glued":
        unit_tok = "million" if unit_tok.lower().startswith("m") else "billion"
    if origin == "post" and not unit_tok:
        return None
    if origin == "post_cur":
        after = text[m.end():]
        # the currency of the next figure ("in 2025 USD 5 million"), a rate ("3.51 INR/kWh"), or a year
        if re.match(r"\s*\.?\s*(?:of\s+)?\d", after) or re.match(rf"\s*(?:{UNIT_ALT})(?![A-Za-z])", after, re.I) \
                or re.match(r"\s*(?:/|per\b)", after, re.I) or re.fullmatch(r"(?:19|20)\d\d", num):
            return None
    if not cur_tok and _QUANTITY_AFTER_RE.match(text, m.end()):
        return None
    unit = unit_name(unit_tok) if unit_tok else None
    if unit_tok and unit is None:
        return None
    # "Rs. 10 k" style: accept 'k' only with an explicit currency
    if unit == "thousand" and unit_tok and unit_tok.lower() == "k" and not cur_tok:
        return None
    if origin == "pre" and not cur_tok:
        return None
    code = currency_code(cur_tok) if cur_tok else None
    assumed = False
    indian_grouping = bool(re.fullmatch(r"\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?", num or "")) and num.count(",") >= 2
    if code is None:
        code = default_currency or "INR"
        # crore / lakh are Indian units: the currency is rupees unless stated otherwise
        assumed = not (unit_tok and unit_name(unit_tok) in ("crore", "lakh"))
    elif code != "INR" and cur_tok and len(cur_tok.strip()) == 1 and origin != "post_cur" and (
        indian_grouping or (unit_tok and unit_name(unit_tok) in ("crore", "lakh"))
    ):
        # a single glyph (¥ $ € £) before an Indian-grouped number: a mis-mapped ₹ glyph (one written after the
        # number, "1,44,000 $", is meant)
        code = "INR"
    v = _to_decimal(num)
    if v is None:
        return None
    if not unit and default_unit and not cur_tok:
        unit = default_unit
    mult = UNIT_MULT.get(unit, Decimal(1)) if unit else Decimal(1)
    value = v * mult
    high = None
    kind = _qual_kind(m.groupdict().get("qual"))
    if m.groupdict().get("plus") and kind == "exact":
        kind = "over"
    num2 = m.groupdict().get("num2")
    if num2:
        v2 = _to_decimal(num2)
        if v2 is not None and _grouping_ok(num2):
            high = v2 * mult
            if high < value:  # "₹ 1,000-2,500 Cr" fine; "Rs 5 crore - 1 lakh" nonsense
                high = None
            else:
                kind = "range"
    if value == 0 or (origin == "post_cur" and value < 1000):  # "5 USD": a price, not an order
        return None
    # reject years and dates mis-parsed as amounts without a currency
    if assumed and not unit:
        return None
    start, end = m.start("num"), m.end()
    # extend start back to the currency/qualifier if it precedes the number
    qs = m.start("qual") if m.groupdict().get("qual") else None
    cs = m.start("cur") if cur_tok and m.start("cur") < m.start("num") else None
    start = min(x for x in (qs, cs, m.start("num")) if x is not None)
    mm = AmountMention(text=text[start:end].strip(), start=start, end=end, currency=code, value=value, high=high,
                       kind=kind, unit=unit, raw_number=num, currency_assumed=assumed)
    if (code == "USD" and cur_tok and cur_tok.strip() == "$") or (cur_tok and cur_tok.lower().startswith("dollar")):
        mm.flags.append("bare_dollar")
    return mm


def _attach_qualifiers(text: str, a: AmountMention) -> None:
    window_after = text[a.end:a.end + 160]
    window_before = text[max(0, a.start - 60):a.start]
    # amount in words right after: "(Rupees One Crore Five Lakhs Only)".  Only a complete reading
    # counts (closed by "only", a bracket or "/-"): a typo or a cut cell leaves a partial number.
    wspan = scan_number_words(window_after)
    if wspan and words_complete(window_after, wspan):
        wv = words_to_number(wspan)
        if wv is not None and wv > 0:
            a.words_value = wv
            # words often drop the decimals ("1,395.99 lakhs" / "One Thousand … Ninety-Five Lakhs")
            a.words_agree = abs(wv - a.value) <= max(Decimal(1), a.value * Decimal("0.01"))
            if not a.words_agree and a.unit is None:
                # "Rs 52.89 (Rupees Fifty Two Crore …)" — digits missing the unit: the words carry it
                for unit in ("crore", "lakh", "million", "billion"):
                    mult = UNIT_MULT[unit]
                    if abs(wv - a.value * mult) <= wv * Decimal("0.0005"):
                        a.flags.append(f"unit_from_words:{unit}")
                        a.value *= mult
                        a.high = a.high * mult if a.high is not None else None
                        a.unit = unit
                        a.words_agree = None  # the unit rests on the words alone
                        break
    g = GST_RX.search(window_after[:120]) or GST_RX.search(window_before[-40:])
    if g:
        a.gst = "incl" if g.group("incl") else "excl" if g.group("excl") else "plus"
    p = PER_ANNUM_RE.search(window_after[:40])
    if p:
        tok = p.group(1).lower()
        a.periodic = ("per_day" if re.search(r"day|daily|diem", tok) else
                      "per_month" if "month" in tok or tok.replace(" ", "").startswith("p.m") or tok == "pm" else "per_annum")
    else:
        pb = _PERIODIC_BEFORE_RE.search(window_before)
        if pb:
            g = pb.group(0)
            a.periodic = ("per_day" if re.search(r"\bday\b|daily|diem", g, re.I) else
                          "per_month" if re.search(r"month", g, re.I) else "per_annum")
    if a.kind == "exact" and (re.search(rf"{QUAL_APPROX}\s*{_STRAY_CUR}$", window_before, re.I)
                              or _APPROX_AFTER_RE.match(window_after)
                              or _ESTIMATED_VALUE_RE.search(window_before)):
        a.kind = "approx"
    if a.kind == "exact" and re.search(rf"{QUAL_OVER}\s*{_STRAY_CUR}$", window_before, re.I):
        a.kind = "over"
    if a.kind == "exact" and re.search(rf"{QUAL_UPTO}\s*{_STRAY_CUR}$", window_before, re.I):
        a.kind = "upto"


# "approx." after the amount: right after it, after an aside in brackets ("Rs. 252.00 Crores
# (excluding GST) - Approx."), after the amount in words ("(Rupees Seven Crore Forty-One Lakh
# (approx.))"), or after up to three words before a bracket ("Rs. 1.21 Crores New Order (approx.)").
# An aside with digits in it is another amount, and its "approx" is its own: "US $ 49,51,158.554
# (INR 45 Crores Approx)" and "USD 12.5 million (approx. INR 104 Crores)" are exact dollar
# figures with a rounded rupee conversion.
_APPROX_WORD = r"(?:approx(?:imately|\.)?|appx\.?|approximate(?:ly)?)\b"
_APPROX_AFTER_RE = re.compile(
    r"\s*(?:/-\s*)?(?:"
    rf"{_APPROX_WORD}"
    rf"|\(\s*{_APPROX_WORD}(?![^()]{{0,40}}\d)"
    rf"|\([^()\d]{{0,80}}\)\s*[-–,]?\s*\(?\s*{_APPROX_WORD}"
    rf"|\(\s*(?:Rupees|Rs\.?|INR)\b[^()\d]{{0,160}}?\(?\s*{_APPROX_WORD}"
    rf"|(?:[A-Za-z]+\s+){{1,3}}\(\s*{_APPROX_WORD})",
    re.I,
)
# a currency word or stray bracket left between a qualifier and the matched amount:
# "Approximate INR ₹2.31 Crore", "(approx. INR [323.40 Lakhs)"
_STRAY_CUR = r"(?:(?:INR|Rs\.?|Rupees|₹)\s*|[\[(:]\s*)*"
# "Expected Annual Revenue: ~INR 155 crore", "Annual Concession Fee of ₹19,25,000/-", "monthly billing of Rs …"
# ("Annual Maintenance Contract value" is a total, not a yearly figure)
# also a rig's or vessel's day rate: "Effective Day Rate (EDR) of Rs. 51,99,293.21 … for a period of 3 years"
_PERIODIC_BEFORE_RE = re.compile(
    r"(?:\b(?:annual(?:i[sz]ed)?|yearly|monthly|daily)\s+(?!maintenance\b|rate\s+contract\b|report\b|general\b|turnover\b)"
    r"(?:[a-z]+\s+){0,2}?(?:fees?|revenues?|rent(?:als?)?|value|billing|income|payments?|charges?|consideration|"
    r"amount|tariff|lease|rate|hire|charter)|\bper\s+(?:annum|year|month|day)|\b(?:effective\s+)?day\s+rates?\b)"
    r"\b[^.;\n]{0,40}$",
    re.I,
)
# "The estimated contract value is Rs. 2.73 crores", "approximate order value: ₹ 45 Cr"
_ESTIMATED_VALUE_RE = re.compile(
    r"\b(?:estimated|approximate|tentative|indicative|approx\.?)\s+(?:[a-z()/]+\s+){0,3}"
    r"(?:value|cost|amount|consideration|price|size|worth)\b[^.;\n\d]{0,30}$",
    re.I,
)


_NUMBER_TOKENS = set(_SMALL) - {"a", "an"} | set(_WORD_UNITS) | {"point"}
_LEAD_TOKENS = {"rupees", "rupee", "rs", "inr", "usd", "us", "dollars", "dollar", "i", "e", "ie", "in", "words",
                "amount", "only", "of", "eur", "euro", "euros", "aed", "dirhams"}


def scan_number_words(text: str, max_tokens: int = 40) -> str | None:
    """Return the run of number words at the start of ``text`` (after '(' / 'Rupees' / 'i.e.').

    "(Rupees One Crores Five Lakhs Only), exclusive …" → "One Crores Five Lakhs Only".
    """
    toks = list(re.finditer(r"[A-Za-z]+|\d+|[\(\)\[\]:,\.\-/&]", text[:400]))
    i = 0
    # leading punctuation and currency words
    while i < len(toks) and (toks[i].group(0) in "()[]:,.-/" or toks[i].group(0).lower() in _LEAD_TOKENS):
        if toks[i].group(0).lower() == "only":
            return None
        i += 1
    if i < len(toks) and toks[i].group(0).isdigit():
        return None  # digits ("(INR 45 Crores approx)"): not an amount in words
    start = None
    end = None
    count = 0
    while i < len(toks) and count < max_tokens:
        t = toks[i].group(0)
        tl = t.lower()
        if tl in _NUMBER_TOKENS:
            if start is None:
                start = toks[i].start()
            end = toks[i].end()
        elif tl in ("and", "only", "&", "-", ",", "paise", "paisa") and start is not None:
            if tl == "only":
                end = toks[i].end()
                break
        elif tl in ("rupees", "rupee", "dollars", "dollar", "crore", "lakh") and start is not None:
            end = toks[i].end()
        else:
            break
        i += 1
        count += 1
    if start is None:
        return None
    return text[start:end]


def words_complete(text: str, span: str) -> bool:
    """Was the amount in words read to its end?  It must close with "only", a bracket, "/-" or
    the end of the clause; stopping at an unknown word ("Thirty-Three Crore Ni Nine Lakh") or at
    the edge of a cut cell leaves a partial number that must not be compared with the digits."""
    if re.search(r"\bonly\s*$", span, re.I):
        return True
    k = text.find(span)
    if k < 0:
        return False
    rest = text[k + len(span):]
    return bool(re.match(r"\s*(?:only\b|[)\],;.]|/-)", rest, re.I))


# "(In ₹ crore)", "(in INR)", "(Rs.)", "(Amount in Rs.)": the unit and the currency written in a label's brackets
_LABEL_BRACKET_RE = re.compile(r"\(([^()]{1,40})\)")
_LABEL_CUR_RE = re.compile(r"(?:₹|\brs\b\.?|\binr\b|\busd\b|us\$)", re.I)
_LABEL_UNIT_RE = re.compile(r"\b(crores?|cr\.?|lakhs?|lacs?|millions?|mn|billions?|bn)(?:\b|$)", re.I)


def find_unit_header(text: str, *, brackets: bool = True) -> tuple[str | None, str | None]:
    """Detect a unit header such as "(₹ in Lakhs)" → ("lakh", "INR"); in a label's brackets also "(In ₹ crore)"
    → ("crore", "INR") and a currency alone, "(in INR)" or "(Rs.)" → (None, "INR") (``brackets``: for the value
    cell's own label; a document-wide unit header must say "in <unit>")."""
    m = UNIT_HEADER_RE.search(text or "")
    if m:
        unit = unit_name(m.group("unit"))
        cur = currency_code(m.group("cur")) if m.group("cur") else None
        return unit, cur
    for b in (_LABEL_BRACKET_RE.finditer(text or "") if brackets else ()):
        inner = b.group(1)
        cm = _LABEL_CUR_RE.search(inner)
        if cm is None:
            continue
        um = _LABEL_UNIT_RE.search(inner)
        return (unit_name(um.group(1)) if um else None), currency_code(cm.group(0).strip())
    return None, None


def words_amounts(text: str) -> list[tuple[int, int, Decimal]]:
    """Standalone amounts in words ("Rupees Two Hundred Crore only") without digits."""
    out = []
    for m in re.finditer(r"(?:Rupees|Rs\.?|INR)\s+((?:[A-Za-z]+[\s,\-]+){1,20}?(?:only|crores?|lakhs?))\b", text, re.I):
        v = words_to_number(m.group(1))
        if v:
            out.append((m.start(), m.end(), v))
    return out


def to_inr_paise_safe(value: Decimal) -> int:
    """Round a rupee Decimal to whole rupees (BIGINT storage)."""
    return int(value.to_integral_value())
