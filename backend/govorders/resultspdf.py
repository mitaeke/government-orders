"""Reading a company's results filing (the PDF it files with the exchange each quarter): its trailing-twelve-month
(TTM) profit and loss lines and its balance sheet (book value, borrowings, cash), for the order book's valuation
(docs/GUIDE.md, "Financials").

BSE keeps revenue, PBT and PAT as data (``govorders.fundamentals``), but not the balance sheet, nor the profit of a
company's owners when it has partners in its subsidiaries. Those come from the PDF:

* **The statements.** Each page of the filing holding a statement of results (revenue from operations, and profit
  before tax or total expenses) or a statement of assets and liabilities is read line by line: the label on the left,
  the figures on the right, each figure in a column by where it ends (figures are right-aligned). The unit is the
  page's own ("₹ crore", "Rs. in lakhs", "₹ million"). Consolidated statements are preferred.
* **Strict figures.** A figure is read only when it is well formed ("1,23,456.78", "(1,234.56)", "-" for nil). Scanned
  filings carry garbled ones ("1.0288.05", "153,86", "6989094" among two-decimal figures): such a figure is not read,
  and nothing that needs it is shown. A figure the scan broke with a space ("1 ,69,115.92", "251 .53") is joined
  again when its pieces touch (``MERGE_GAP``).
* **TTM, anchored on BSE.** A results statement has the quarter's columns, the year to date's and the last full
  year's. TTM = year to date + last full year − last year's year to date (at the year's end: the year's column). The
  columns are the one combination whose revenue gives BSE's four latest quarters' revenue to the rounding: that
  confirms the columns and the unit together. Each other line is kept when it agrees with BSE's own figure for it
  (PBT, PAT, finance costs, depreciation: 0.5%) or with the statement's own sums (other income, the owners' share of
  profit); a line with nothing to check it against is kept as "unchecked" only when one row of the statement holds it.
* **The balance sheet** comes with the half-year's and the year's results (September and March). Its first column
  is the latest. It is used only if total assets = total equity and liabilities, and share capital + other equity =
  the equity of the company's owners (its book value), in the unit of the results statement it came with.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import permutations

UNIT_SCALE = {"crore": Decimal(10) ** 7, "lakh": Decimal(10) ** 5, "million": Decimal(10) ** 6,
              "thousand": Decimal(10) ** 3}
TOLERANCE = Decimal("0.005")  # 0.5%: a line against BSE's own figure for it
# the PDF's columns must give BSE's TTM revenue to the rounding: a quarter much like last year's same quarter makes a
# wrong combination come within 0.5% (KEC, Q2 2026-27: Q2 + year − last Q2 was off by ₹0.66 Cr in ₹22,882 Cr)
MATCH = Decimal("0.00001")  # 10 parts per million, or the rounding of the figures summed if more
BSE_ROUNDING = Decimal(5000)  # ₹: BSE keeps figures in ₹ million to two decimals (half of ₹10,000)
COLUMN_GAP = 14.0  # points between the right edges of two columns
MERGE_GAP = 3.0  # points: two pieces of one figure ("1" ",69,115.92") are set closer than any two columns

# -- figures ------------------------------------------------------------------------------------------------------
_NIL = {"-", "–", "—", "--", "nil", "—-", "- -"}
_FIG = re.compile(r"^(?P<neg>-)?(?P<int>\d{1,3}(?:,\d{2,3})+|\d+)(?:\.(?P<dec>\d{1,4}))?$")
# "484727,31": a decimal point printed as a comma (a scanned filing's text). Digit grouping never ends in two digits,
# so one comma followed by exactly two digits can only be the decimal point.
_DEC_COMMA = re.compile(r"^(?P<neg>-)?(?P<int>\d+),(?P<dec>\d{2})$")
_FIGURISH = re.compile(r"^[\d,.()\-]+$")


@dataclass(frozen=True)
class Fig:
    value: Decimal
    decimals: int
    nil: bool = False
    grouped: bool = False  # written with digit grouping ("1,079")


def parse_figure(token: str) -> Fig | None:
    """A well-formed figure, or None ("(1,234.56)" is −1234.56; "-" is nil)."""
    t = token.strip().strip("|").strip()
    if not t:
        return None
    if t.lower() in _NIL:
        return Fig(Decimal(0), -1, nil=True)
    neg = t.startswith("(") and t.endswith(")")
    if neg:
        t = t[1:-1].strip()
    dc = _DEC_COMMA.match(t)
    if dc:
        v = Decimal(f"{dc.group('int')}.{dc.group('dec')}")
        return Fig(-v if (neg or dc.group("neg")) else v, 2)
    m = _FIG.match(t)
    if not m:
        return None
    whole = m.group("int")
    if "," in whole and not _grouping_ok(whole):
        return None
    try:
        v = Decimal(whole.replace(",", "") + (f".{m.group('dec')}" if m.group("dec") else ""))
    except InvalidOperation:
        return None
    if neg or m.group("neg"):
        v = -v
    return Fig(v, len(m.group("dec") or ""), grouped="," in whole)


def _grouping_ok(whole: str) -> bool:
    """Indian (12,34,567) or Western (1,234,567) grouping, nothing else."""
    parts = whole.split(",")
    if not 1 <= len(parts[0]) <= 3:
        return False
    tail = parts[1:]
    western = all(len(p) == 3 for p in tail)
    indian = len(tail[-1]) == 3 and all(len(p) == 2 for p in tail[:-1])
    return western or indian


# -- rows and columns ----------------------------------------------------------------------------------------------
@dataclass
class Row:
    label: str
    top: float
    figures: dict[int, Fig] = field(default_factory=dict)  # column -> figure
    unread: set[int] = field(default_factory=set)  # columns with a token that is no figure
    stray: bool = False  # a figure no column takes


# "1 revenue", "ix profit", "ill" (OCR: III), "a revenue" (Welspun Corp: a letter alone)
_SERIAL_WORD = re.compile(r"^\s*(?:\d{1,2}|[ivxl]{1,4}|[a-h])\s+(?=[a-z(\[{])")
_SERIAL_MARK = re.compile(r"^[\s\[\]({|*•·:.\-]*(?:\d{1,2}|[ivxl]{1,4}|[a-h])[.)}\]]\s*")  # "(a)", "1)", "iv)", "b."


def _norm(label: str) -> str:
    """A label lowercased, its serial dropped, its punctuation and brackets turned into spaces."""
    t = label.lower().replace("’", "'")
    t = _SERIAL_WORD.sub("", t)
    t = _SERIAL_MARK.sub("", t)
    t = _SERIAL_MARK.sub("", t)  # "a) i)"
    t = re.sub(r"[^a-z0-9&' ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return "" if re.fullmatch(r"(?:\d{1,2}|[ivxl]{1,4}|[a-h])?", t) else t


def _words(line) -> list[tuple[str, float, float]]:
    words: list[tuple[str, float, float]] = []
    for seg in line.segments:
        words += list(seg.words) if seg.words else [(seg.text, seg.x0, seg.x1)]
    return _merge(words)


def _merge(words: list[tuple[str, float, float]]) -> list[tuple[str, float, float]]:
    """Join the pieces of a figure a scan broke with a space ("1" ",69,115.92"; "251" ".53"; "1802." "19"): pieces
    that touch (within ``MERGE_GAP``) and together make a well-formed figure."""
    out: list[tuple[str, float, float]] = []
    for w, x0, x1 in words:
        if out:
            pw, px0, px1 = out[-1]
            if x0 - px1 <= MERGE_GAP and _FIGURISH.match(pw) and _FIGURISH.match(w):
                f = parse_figure(pw + w)
                if f is not None and not f.nil:
                    out[-1] = (pw + w, px0, x1)
                    continue
        out.append((w, x0, x1))
    return out


def page_rows(lines) -> list[tuple[str, float, list[tuple[str, float, float]]]]:
    """Each line holding figures as (label, top, [(token, x0, x1)]): the label is the words before the first figure.
    A line of figures with no label of its own takes the label-only line just above it (a label set over two lines,
    its figures between them)."""
    out = []
    above: tuple[str, float] | None = None
    for ln in lines:
        words = _words(ln)
        first = next((i for i, (w, _, _) in enumerate(words) if parse_figure(w) is not None
                      and not _is_label_number(words, i)), None)
        if first is None:
            above = (" ".join(w for w, _, _ in words), ln.top)
            continue
        label = " ".join(w for w, _, _ in words[:first]).strip()
        if not _norm(label) and above is not None and ln.top - above[1] <= 14:
            label = above[0]
        out.append((label, ln.top, words[first:]))
        above = None
    return out


def _is_label_number(words: list[tuple[str, float, float]], i: int) -> bool:
    """A number that is part of the label: a serial ("1 Income", "3 Profit …")."""
    w = words[i][0]
    return i == 0 and bool(re.fullmatch(r"\d{1,2}|[ivx]{1,4}", w)) and len(words) > 1 \
        and parse_figure(words[1][0]) is None


def columns_of(rows, *, min_rows: int = 3) -> list[float]:
    """Column right edges: clusters of the figures' right edges (figures are right-aligned)."""
    edges = sorted(x1 for _, _, toks in rows for tok, _, x1 in toks if parse_figure(tok) is not None)
    clusters: list[list[float]] = []
    for x in edges:
        if clusters and x - clusters[-1][-1] <= COLUMN_GAP / 2:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    return [sum(c) / len(c) for c in clusters if len(c) >= min_rows]


def assign(rows, cols: list[float]) -> list[Row]:
    out = []
    for label, top, toks in rows:
        r = Row(label=label, top=top)
        for tok, _x0, x1 in toks:
            ci = min(range(len(cols)), key=lambda i: abs(cols[i] - x1)) if cols else None
            near = ci is not None and abs(cols[ci] - x1) <= COLUMN_GAP
            f = parse_figure(tok)
            if not near:
                if f is not None and not f.nil:
                    r.stray = True
                continue
            if f is None:
                r.unread.add(ci)
            elif ci in r.figures:  # two figures in one column: neither is trusted
                r.unread.add(ci)
                r.figures.pop(ci)
            else:
                r.figures[ci] = f
        out.append(r)
    return out


# -- statements -----------------------------------------------------------------------------------------------------
# on labels as _norm leaves them: lowercase, no punctuation or brackets ("Profit/(Loss) before tax" → "profit loss
# before tax"). The order matters: a label is the first field it matches.
_P = r"(?:net )?(?:loss )?profit(?: loss)?"
_OWNERS = r"(?:owners?|shareholders?|equity holders?)"
PL_FIELDS: dict[str, re.Pattern] = {k: re.compile(v) for k, v in {
    "revenue": r"^(?:income from |net )?revenue from operations|^net sales(?: income from operations)?$"
               r"|^(?:total )?income from operations$",
    "other_income": r"^other income",
    "total_income": r"^total income|^total revenue$",
    "finance_costs": r"^finance costs?(?: note \d+)?$|^interest and finance (?:costs?|charges)$|^interest expenses?$",
    "depreciation": r"^depreciation",
    "total_expenses": r"^total expenses|^total expenditure",
    "exceptional": r"^exceptional items?",
    "pbt_before_exceptional": rf"^{_P} before exceptional items",
    "pbt": rf"^{_P}(?: after exceptional items(?: and)?)? before (?:income )?tax",
    "pat_owners": rf"^(?:{_P} (?:for the (?:period|year|quarter) |after tax )?)?attributable to (?:the )?(?:equity )?"
                  rf"{_OWNERS}|^(?:the )?(?:equity )?{_OWNERS} of (?:the )?(?:company|parent|holding)",
    "nci": rf"^(?:{_P} (?:for the (?:period|year|quarter) )?attributable to )?"
           r"(?:non \w*ontrolling|minority) interests?",
    "pat": rf"^{_P} (?:after tax|for the (?:period|year|quarter))(?! from discontinued)",
    "oci": r"^other comprehensive income|^items that will",
}.items()}
BS_FIELDS: dict[str, re.Pattern] = {k: re.compile(v) for k, v in {
    "share_capital": r"^(?:equity )?share capital$|^equity share capital|^paid up equity share capital",
    "other_equity": r"^other equity$|^other equity (?:note|excluding|attributable)|^reserves and surplus$",
    "equity_owners": r"^(?:total )?equity attributable to (?:the )?(?:owners?|shareholders?|equity holders?)",
    "nci": r"^(?:non \w*ontrolling|minority) interests?$",
    "total_equity": r"^total equity$",
    "borrowings": r"^borrowings$|^borrowings (?:note|non current|current)|^(?:long|short) term borrowings$"
                  r"|^current maturities of long term (?:borrowings|debts?)",
    "cash": r"^cash and cash equivalents",
    "other_bank": r"^(?:other )?bank balances|^bank balances other than",
    "total_assets": r"^total assets$",
    "total_nca": r"^total non current assets$",
    "total_ca": r"^total current assets$",
    "total_eq_liab": r"^total equity (?:and|&) liabilities|^total liabilities (?:and|&) equity",
}.items()}
_BS_START = re.compile(r"^property plant and equipment|^non current assets|^total non current assets")
_BS_ANY = re.compile(r"^cash and cash equivalents|^total assets$|^borrowings$")
# "₹ in Lakhs", "(Rs. in Cr.)", "Rs. inCrore", a scan's "l~ln Lakhsl"; never the "lac" of "Place: Mumbai"
_UNIT_RE = re.compile(r"(?<![a-z])(?:in)?(crores?|lakhs?|lacs?|millions?|thousands?)(?![a-z]{2})"
                      r"|(?<![a-z])(crs?)\b\.?", re.I)


@dataclass
class Statement:
    kind: str  # pl | bs
    basis: str | None  # consolidated | standalone | None (not said)
    unit: str | None  # crore | lakh | million | thousand
    page: int
    columns: list[float]
    rows: list[Row]
    fields: dict[str, list[Row]] = field(default_factory=dict)  # field -> rows matched, in page order
    decimals: int | None = None  # the decimals most figures have

    def first(self, name: str) -> Row | None:
        rs = self.fields.get(name) or []
        return rs[0] if rs else None


def _unit(text: str) -> str | None:
    m = _UNIT_RE.search(text)
    if not m:
        return None
    w = (m.group(1) or m.group(2)).lower()
    return "crore" if w.startswith("cr") else "lakh" if w.startswith(("lakh", "lac")) else \
        "million" if w.startswith("million") else "thousand"


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", text.lower().replace("&", " and ")))


def statements_on(page) -> list[Statement]:
    """The results and balance-sheet statements on one page (a page can hold one of each)."""
    text = _flat(" ".join(ln.text for ln in page.lines))
    is_pl = bool(re.search(r"revenue from operations|income from operations|net sales", text)) and \
        bool(re.search(r"before tax|total expenses|total expenditure", text))
    assets = "total assets" in text or ("total non current assets" in text and "total current assets" in text)
    is_bs = assets and ("total equity and liabilities" in text or "statement of assets and liabilities" in text)
    if not (is_pl or is_bs):
        return []
    rows = page_rows(page.lines)
    if not rows:
        return []
    head = _flat(" ".join(ln.text for ln in page.lines[:25]))
    cons, alone = "consolidated" in head, "standalone" in head
    basis = "consolidated" if cons and not alone else "standalone" if alone and not cons else None
    unit = _unit(" ".join(ln.text for ln in page.lines[:30]))
    out = []

    def tops(pattern: re.Pattern, after: float = -1.0) -> list[float]:
        return [top for label, top, _ in rows if top > after and pattern.search(_norm(label))]

    for kind, wanted in (("pl", is_pl), ("bs", is_bs)):
        if not wanted:
            continue
        patterns = PL_FIELDS if kind == "pl" else BS_FIELDS
        # the rows of this statement: from its first line on, up to the other statement's (a page may hold both)
        starts = tops(PL_FIELDS["revenue"]) if kind == "pl" else (tops(_BS_START) or tops(_BS_ANY))
        if not starts:
            continue
        start = min(starts)
        mine = [r for r in rows if r[1] >= start - 1]
        other = (tops(_BS_START, start) or tops(_BS_ANY, start)) if kind == "pl" and is_bs else \
            tops(PL_FIELDS["revenue"], start) if kind == "bs" and is_pl else []
        if other:
            mine = [r for r in mine if r[1] < min(other)]
        cols = columns_of(mine)
        st = Statement(kind=kind, basis=basis, unit=unit, page=page.number, columns=cols, rows=assign(mine, cols))
        decs = [f.decimals for r in st.rows for f in r.figures.values() if not f.nil]
        st.decimals = max(set(decs), key=decs.count) if decs else None
        for r in st.rows:
            n = _norm(r.label)
            for name, p in patterns.items():
                if p.search(n):
                    st.fields.setdefault(name, []).append(r)
                    break
        out.append(st)
    return out


def _joined(pages) -> list:
    """The pages as statements are read: a balance sheet set over two pages (its assets on one, its equity and
    liabilities on the next) is read as one page, the second page's lines below the first's."""
    from dataclasses import replace
    from types import SimpleNamespace

    def flat(pg) -> str:
        return _flat(" ".join(ln.text for ln in pg.lines))

    out, i = [], 0
    while i < len(pages):
        pg = pages[i]
        nxt = pages[i + 1] if i + 1 < len(pages) else None
        if nxt is not None and nxt.number == pg.number + 1:
            a, b = flat(pg), flat(nxt)
            if "total assets" in a and "total equity and liabilities" not in a \
                    and "total equity and liabilities" in b and "total assets" not in b:
                shift = max((ln.bottom for ln in pg.lines), default=0.0) + 20.0
                lines = list(pg.lines) + [replace(ln, top=ln.top + shift, bottom=ln.bottom + shift) for ln in nxt.lines]
                out.append(SimpleNamespace(number=pg.number, lines=lines))
                i += 2
                continue
        out.append(pg)
        i += 1
    return out


def document_statements(pages) -> list[Statement]:
    """Every statement in a filing; where a page does not say, a filing with no consolidated statement anywhere is
    standalone (a company without subsidiaries files only its own)."""
    sts = [st for pg in _joined(list(pages)) for st in statements_on(pg)]
    consolidated = any("consolidated" in " ".join(ln.text for ln in pg.lines[:40]).lower() for pg in pages)
    for st in sts:
        if st.basis is None and not consolidated:
            st.basis = "standalone"
    return sts


def value(st: Statement, row: Row | None, col: int) -> Decimal | None:
    """A row's figure in a column, only when it reads and has the statement's usual decimals (a whole number is let
    through when grouped or short: "1,079", "1079"; "6989094" among two-decimal figures is a garbled one)."""
    if row is None or col in row.unread or col not in row.figures:
        return None
    f = row.figures[col]
    if f.nil:
        return f.value
    if st.decimals is not None and st.decimals > 0 and f.decimals != st.decimals:
        whole = f.decimals == 0 and (f.grouped or len(str(abs(int(f.value)))) <= 4)
        if not whole:
            return None
    return f.value


def close(a: Decimal | None, b: Decimal | None, tol: Decimal = TOLERANCE, floor: Decimal = Decimal("0.02")) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= max(abs(b) * tol, floor)


# -- TTM from a results statement ------------------------------------------------------------------------------------
@dataclass
class Anchor:
    """BSE's figures for the four quarters to ``period_end``, summed, in ₹: what the statement's columns must give."""
    period_end: date
    basis: str
    revenue: Decimal
    pbt: Decimal | None = None
    pbt_before_exceptional: Decimal | None = None
    net_profit: Decimal | None = None
    finance_costs: Decimal | None = None
    depreciation: Decimal | None = None
    quarters: int = 4
    quarter_revenues: tuple[Decimal, ...] = ()  # each quarter's revenue, ₹


@dataclass
class Ttm:
    basis: str | None
    unit: str
    page: int
    period_end: date
    cols: tuple[int, ...]  # (year to date, last full year, last year's year to date) or (year,)
    lines: dict[str, Decimal]  # line -> TTM in ₹
    checked: list[str]  # lines agreeing with BSE's own figure or with the statement's sums
    problems: list[str]

    @property
    def ebitda(self) -> Decimal | None:
        """Profit before exceptional items and tax + finance costs + depreciation."""
        parts = [self.lines.get(k) for k in ("pbt_before_exceptional", "finance_costs", "depreciation")]
        return None if any(p is None for p in parts) else sum(parts, Decimal(0))


def _rounding(st: Statement, quarters: int) -> Decimal:
    """₹ two sums of the same thing may differ by: three units of the statement's last decimal, or BSE's rounding
    over its quarters, whichever is more."""
    unit = UNIT_SCALE[st.unit or "crore"] / Decimal(10) ** max(st.decimals or 0, 0)
    return max(3 * unit, quarters * BSE_ROUNDING)


def ttm_columns(st: Statement, anchor: Anchor, *, year_end: bool) -> tuple[int, ...] | None:
    """The columns giving BSE's TTM revenue to the rounding: at the year's end (``year_end``) the year's column
    alone, otherwise year to date + last year − last year to date. One combination must match; more than one that
    differ (a coincidence) or none: None. (A quarter's column and its year to date's are the same in the first quarter:
    combinations of equal columns are one.)"""
    if st.unit is None:
        return None
    scale = UNIT_SCALE[st.unit]
    rev = st.first("revenue")
    if rev is None:
        return None
    vals = {c: v for c in range(len(st.columns)) if (v := value(st, rev, c)) is not None and v > 0}
    target = anchor.revenue / scale
    tol = max(abs(target) * MATCH, _rounding(st, anchor.quarters) / scale)

    def matches(v: Decimal) -> bool:
        return abs(v - target) <= tol

    if year_end:
        found: list[tuple[int, ...]] = [(c,) for c, v in vals.items() if matches(v)]
    else:  # (year to date, last full year, last year's year to date): the full year is the largest of the three
        found = [(a, b, c) for a, b, c in permutations(vals, 3)
                 if vals[b] > max(vals[a], vals[c]) and matches(vals[a] + vals[b] - vals[c])]
    groups: list[list[tuple[int, ...]]] = []
    for combo in found:
        g = next((g for g in groups if all(x == y or _same(st, x, y) for x, y in zip(g[0], combo, strict=True))),
                 None)
        if g is None:
            groups.append([combo])
        else:
            g.append(combo)
    if len(groups) != 1:
        return None
    return max(groups[0], key=lambda combo: sum(value(st, r, c) is not None for r in st.rows for c in combo))


def unit_confirmed(st: Statement, anchor: Anchor) -> bool:
    """One of the statement's revenue figures is one of BSE's quarters' revenue to the rounding: its unit is right
    (a check of the unit when its columns do not give the TTM, a year to date's column being garbled, say)."""
    rev = st.first("revenue")
    if st.unit is None or rev is None:
        return False
    scale = UNIT_SCALE[st.unit]
    tol = _rounding(st, 1)
    for c in range(len(st.columns)):
        v = value(st, rev, c)
        if v is not None and v > 0 and any(abs(v * scale - q) <= max(tol, q * MATCH) for q in anchor.quarter_revenues):
            return True
    return False


def _same(st: Statement, c1: int, c2: int) -> bool:
    """Two columns holding the same figures wherever both read (at least three)."""
    n = 0
    for r in st.rows:
        a, b = value(st, r, c1), value(st, r, c2)
        if a is None or b is None:
            continue
        if a != b:
            return False
        n += 1
    return n >= 3


def read_ttm(st: Statement, cols: tuple[int, ...], anchor: Anchor) -> Ttm:
    """The TTM of each line from the anchored columns, each line checked where it can be."""
    scale = UNIT_SCALE[st.unit or "crore"]
    floor = _rounding(st, anchor.quarters)
    out = Ttm(basis=st.basis, unit=st.unit or "", page=st.page, period_end=anchor.period_end, cols=cols, lines={},
              checked=[], problems=[])

    def ttm(row: Row | None) -> Decimal | None:
        if row is None:
            return None
        got = [value(st, row, c) for c in cols]
        if any(v is None for v in got):
            return None
        v = got[0] if len(cols) == 1 else got[0] + got[1] - got[2]
        return v * scale

    def agrees(v: Decimal | None, want: Decimal | None) -> bool:
        return v is not None and want is not None and abs(v - want) <= max(abs(want) * TOLERANCE, floor)

    def same(a: Decimal | None, b: Decimal | None) -> bool:
        return a is not None and b is not None and abs(a - b) <= floor

    def rows_of(name: str, before: float | None = None) -> list[Row]:
        return [r for r in st.fields.get(name, []) if before is None or r.top < before]

    def pick(name: str, want: Decimal | None, rows: list[Row], fallback: Row | None) -> None:
        got = [(r, ttm(r)) for r in rows]
        if want is not None:  # BSE has the line: the row agreeing with it
            hit = next((v for _r, v in got if agrees(v, want)), None)
            if hit is not None:
                out.lines[name] = hit
                out.checked.append(name)
            elif rows:
                out.problems.append(f"{name} does not agree with BSE's")
            return
        v = ttm(fallback) if fallback is not None else None
        if v is not None and len(rows) == 1:  # nothing to check it against: kept only when one row holds it
            if v < 0 and name in ("finance_costs", "depreciation"):
                out.problems.append(f"{name} is negative")  # an adjustment (a cash flow statement), not the expense
                return
            out.lines[name] = v

    out.lines["revenue"] = ttm(st.first("revenue")) or Decimal(0)
    out.checked.append("revenue")
    oi, ti = ttm(st.first("other_income")), ttm(st.first("total_income"))
    if oi is not None:
        out.lines["other_income"] = oi
        if ti is not None and same(out.lines["revenue"] + oi, ti):
            out.checked.append("other_income")
    # the profit lines above the owners' share and other comprehensive income
    ends = [r.top for k in ("pat_owners", "oci") for r in st.fields.get(k, [])]
    end = min(ends) if ends else None
    pbts = rows_of("pbt", end)
    pick("pbt", anchor.pbt, pbts, pbts[0] if pbts else None)
    pats = rows_of("pat", end)
    pick("pat", anchor.net_profit, pats, pats[-1] if pats else None)
    for name in ("finance_costs", "depreciation"):
        rows = rows_of(name, end)
        want = anchor.finance_costs if name == "finance_costs" else anchor.depreciation
        pick(name, want, rows, rows[0] if rows else None)
    # before exceptional items: BSE's, or PBT less the exceptional items, or PBT when there are none
    pbe_rows = rows_of("pbt_before_exceptional", end)
    exc = rows_of("exceptional", end)
    exc_v = ttm(exc[0]) if exc else Decimal(0)
    pbe = next((v for r in pbe_rows if (v := ttm(r)) is not None), None)
    pbt = out.lines.get("pbt")
    if pbe is not None and (agrees(pbe, anchor.pbt_before_exceptional)
                            or (pbt is not None and exc_v is not None
                                and (same(pbe - abs(exc_v), pbt) or same(pbe + abs(exc_v), pbt)
                                     or (same(pbe, pbt) and exc_v == 0)))):
        out.lines["pbt_before_exceptional"] = pbe
        out.checked.append("pbt_before_exceptional")
    elif pbe is None and pbt is not None and exc_v == 0 and "pbt" in out.checked:
        out.lines["pbt_before_exceptional"] = pbt  # no exceptional items
        out.checked.append("pbt_before_exceptional")
    elif pbe_rows:
        out.problems.append("profit before exceptional items does not add up")
    # the owners' share: owners + non-controlling interests = PAT; with neither line, all of PAT is the owners'
    pat = out.lines.get("pat")
    if pat is not None:
        owners_rows = st.fields.get("pat_owners", [])
        owners = ttm(owners_rows[0]) if owners_rows else None
        if owners_rows:  # the line right below the owners' share
            i = st.rows.index(owners_rows[0])
            nxt = st.rows[i + 1] if i + 1 < len(st.rows) else None
            nci_rows = [nxt] if nxt is not None and nxt in st.fields.get("nci", []) else []
        else:
            nci_rows = [r for r in st.fields.get("nci", []) if end is None or r.top <= end + 30][:1]
        nci = ttm(nci_rows[0]) if nci_rows else None
        if owners_rows and owners is not None:
            if same(owners + (nci or Decimal(0)), pat) and (nci is not None or not nci_rows):
                out.lines["pat_owners"] = owners
                out.checked.append("pat_owners")
            else:
                out.problems.append("the owners' share of profit does not add up")
        elif not owners_rows and not nci_rows:
            out.lines["pat_owners"] = pat
            if "pat" in out.checked:
                out.checked.append("pat_owners")
        elif not owners_rows and nci is not None:
            out.lines["pat_owners"] = pat - nci
            if "pat" in out.checked:
                out.checked.append("pat_owners")
        else:
            out.problems.append("the owners' share of profit does not read")
    return out


# -- the balance sheet ------------------------------------------------------------------------------------------------
@dataclass
class BalanceSheet:
    basis: str | None
    unit: str
    page: int
    book_value: Decimal | None = None  # equity of the company's owners, ₹
    borrowings: Decimal | None = None
    cash: Decimal | None = None  # cash and cash equivalents + other bank balances
    total_assets: Decimal | None = None
    notes: list[str] = field(default_factory=list)  # what was assumed
    problems: list[str] = field(default_factory=list)  # why it was not used

    @property
    def ok(self) -> bool:
        return self.book_value is not None


def balance_sheet(st: Statement) -> BalanceSheet:
    """The latest column, kept only when its totals and equity add up."""
    bs = BalanceSheet(basis=st.basis, unit=st.unit or "", page=st.page)
    if st.unit is None:
        bs.problems.append("no unit stated")
        return bs
    scale = UNIT_SCALE[st.unit]
    # the latest column: the leftmost holding figures on a good share of the lines (a column of serials or note
    # numbers may stand left of it); its totals must read there, never a column further right
    counts = [sum(1 for r in st.rows if i in r.figures) for i in range(len(st.columns))]
    data = [i for i, n in enumerate(counts) if n >= max(3, 0.3 * len(st.rows))]
    c = data[0] if data else 0
    # the totals are one figure printed twice, the equity a sum of two: equal to the rounding (a garbled digit is not)
    step = 2 / Decimal(10) ** max(st.decimals or 0, 0)
    ta, tel = value(st, st.first("total_assets"), c), value(st, st.first("total_eq_liab"), c)
    if ta is None:  # its line unreadable (a stamp over it, say): non-current + current assets
        nca, ca = value(st, st.first("total_nca"), c), value(st, st.first("total_ca"), c)
        ta = nca + ca if nca is not None and ca is not None else None
    if not close(ta, tel, Decimal(0), step):
        bs.problems.append("total assets do not equal total equity and liabilities")
        return bs
    cap, oth = value(st, st.first("share_capital"), c), value(st, st.first("other_equity"), c)
    owners = value(st, st.first("equity_owners"), c)
    total = value(st, st.first("total_equity"), c)
    nci = value(st, st.first("nci"), c)
    if cap is None or oth is None:
        bs.problems.append("share capital or other equity does not read")
        return bs
    equity = cap + oth
    if owners is not None:
        ok = close(equity, owners, Decimal(0), step)
    elif total is not None:
        ok = close(equity, total, Decimal(0), step) if nci in (None, Decimal(0)) else \
            close(equity + nci, total, Decimal(0), step)
    else:
        ok = False
    if not ok:
        bs.problems.append("share capital + other equity is not the owners' equity")
        return bs
    bs.book_value, bs.total_assets = equity * scale, ta * scale
    rows = st.fields.get("borrowings", [])
    borrow = [value(st, r, c) for r in rows]
    if not rows:
        bs.borrowings = Decimal(0)
        bs.notes.append("no borrowings line: taken as none")
    elif all(v is not None for v in borrow):
        bs.borrowings = sum(borrow, Decimal(0)) * scale
    else:
        bs.problems.append("a borrowings line does not read")
    cash = [value(st, r, c) for r in st.fields.get("cash", [])[:1] + st.fields.get("other_bank", [])[:1]]
    bs.cash = sum(cash, Decimal(0)) * scale if cash and all(v is not None for v in cash) else None
    if bs.cash is None:
        bs.problems.append("cash does not read")
    return bs


__all__ = ["Anchor", "BalanceSheet", "Fig", "Row", "Statement", "Ttm", "assign", "balance_sheet", "close",
           "columns_of", "document_statements", "page_rows", "parse_figure", "read_ttm", "statements_on",
           "ttm_columns", "unit_confirmed", "value"]
