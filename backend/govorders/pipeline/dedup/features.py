"""Pairwise comparison of two order items: what agrees, what conflicts, what cannot be compared.

Values are compared only on a comparable basis: two exact figures agree within 1 %, approximate ones
within 5 %, bands and ranges by overlap (never a positive agreement on their own), and an incl-GST
figure against an excl-GST one by the GST multiplier.  A figure in another currency is compared through
its INR equivalent with a wide tolerance (exchange rates differ by date) and is never a positive key.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from rapidfuzz import fuzz

from govorders.pipeline.twins import overlap
from govorders.util.names import norm_name

AWARD_STAGES = {"LOA", "LOI", "WORK_ORDER", "PO", "CONTRACT", "NOA", "ADDITIONAL", "REPEAT", "AGREEMENT", "ORDER"}
STAGE_GROUP: dict[str, str] = {s: "award" for s in AWARD_STAGES} | {
    "L1": "l1", "MOU": "mou", "EMPANELMENT": "framework", "RATE_CONTRACT": "framework",
    "AGGREGATE_UPDATE": "aggregate", "ORDER_BOOK_UPDATE": "aggregate", "AMENDMENT": "amendment",
    "TERMINATION": "termination",
}
# a re-filing that corrects an earlier one ("Revised filing of work order received …")
REVISION_RE = re.compile(
    r"\b(?:revised\s+(?:filing|disclosure|intimation|announcement|submission)|revised\b(?=[^.]{0,40}\b(?:intimation|"
    r"disclosure|filing|letter)\b)|corrigendum|erratum|errata|rectifi(?:ed|cation)|correction\s+(?:in|to|of)|"
    r"corrected\s+(?:filing|disclosure|intimation)|re-?submission|resubmi\w+|modified\s+(?:filing|disclosure|intimation)|"
    r"updated\s+(?:filing|disclosure|intimation))\b", re.I)
PRESS_RE = re.compile(r"\b(?:press|media)\s+release\b", re.I)
# references that name one order; a tender can be split into several orders, so a shared tender number
# is no evidence of the same order (a different one is evidence of different orders)
STRONG_REF_TYPES = {"LOA", "LOI", "PO", "WO", "ORDER", "CONTRACT", "GEMC", "NOA", "AGREEMENT"}
GST_FACTORS = (Decimal("1.18"), Decimal("1.12"), Decimal("1.05"), Decimal("1.28"))
UNIT_SLIPS = (10, 100, 1000, 10**5, 10**7)

EXACT_TOL = Decimal("0.01")
APPROX_TOL = Decimal("0.05")
FX_TOL = Decimal("0.30")


@dataclass
class ItemView:
    """What dedup needs to know about one order item (and its filing)."""

    item_id: int
    ann_id: int
    item_index: int = 0
    n_items: int = 1
    exchange: str = "BSE"
    source: str = ""
    exch_id: str = ""
    is_xbrl: bool = False
    company_id: int | None = None
    company_name: str = ""
    at: datetime | None = None  # dissemination time (UTC)
    ist_date: date | None = None
    subject: str = ""
    headline: str = ""
    tier: str = ""
    document_id: int | None = None
    sha256: str | None = None
    text_hash: str | None = None
    shingles: set[int] = field(default_factory=set)
    stage: str | None = None
    value_basis: str | None = None
    currency: str | None = None
    amount: str | None = None
    amount_high: str | None = None
    gst: str | None = None
    value_inr_min: int | None = None
    value_inr_max: int | None = None
    value_level: int = 0
    awarder_key: str | None = None
    awarder_name: str | None = None
    awarder_undisclosed: bool = False
    awarder_descriptor: str | None = None
    awarder_level: int = 0
    refs: list = field(default_factory=list)
    order_date: date | None = None
    needs_review: bool = False

    @property
    def sort_key(self) -> tuple:
        return (self.at or datetime.max, self.exchange, self.exch_id, self.item_index, self.item_id)

    @property
    def is_revision(self) -> bool:
        return bool(REVISION_RE.search(f"{self.subject} | {self.headline}"))

    @property
    def is_press_release(self) -> bool:
        return bool(PRESS_RE.search(self.subject)) or self.tier == "hint"


# ---------------------------------------------------------------------------------------------
# values
# ---------------------------------------------------------------------------------------------
def _dec(s: str | None) -> Decimal | None:
    if s in (None, ""):
        return None
    try:
        return Decimal(str(s))
    except (InvalidOperation, ValueError):
        return None


def significant_digits(amount: str | None) -> int:
    """Digits that carry information: 14,41,04,00,000 → '144104' → 6; 12,00,00,000 → 2."""
    d = _dec(amount)
    if d is None or d == 0:
        return 0
    digits = format(d.normalize(), "f").replace(".", "").lstrip("0").rstrip("0")
    return len(digits)


def _interval(v: ItemView) -> tuple[Decimal, Decimal | None, str] | None:
    """(low, high, kind) in the item's currency; high None = open-ended.  None when not disclosed."""
    basis = v.value_basis or ""
    lo = _dec(v.amount)
    if basis == "undisclosed" or lo is None or (lo == 0 and basis != "upto"):
        return None
    if basis in ("exact", "computed"):
        return lo, lo, "point"
    if basis == "approx":
        return lo, lo, "approx"
    if basis in ("range", "band"):
        hi = _dec(v.amount_high)
        return lo, hi, "interval"
    if basis == "upto":
        return Decimal(0), lo, "interval"
    if basis == "over":
        return lo, None, "interval"
    return lo, lo, "point"


def _ratio_slip(x: Decimal, y: Decimal) -> int | None:
    big, small = max(x, y), min(x, y)
    if small <= 0:
        return None
    r = big / small
    for f in UNIT_SLIPS:
        if abs(r - f) / f < Decimal("0.01"):
            return f
    return None


def value_relation(a: ItemView, b: ItemView) -> tuple[str, str]:
    """('agree' | 'agree_gst' | 'compatible' | 'conflict' | 'na', detail)."""
    ia, ib = _interval(a), _interval(b)
    if ia is None or ib is None:
        return "na", "undisclosed"
    if (a.currency or "INR") != (b.currency or "INR"):
        # compare through INR equivalents (stated or converted); wide tolerance, never positive
        if a.value_inr_min and b.value_inr_min:
            x, y = Decimal(a.value_inr_min), Decimal(b.value_inr_min)
            rel = abs(x - y) / max(x, y)
            return ("compatible", f"fx:{rel:.3f}") if rel <= FX_TOL else ("conflict", f"fx:{rel:.3f}")
        return "na", "currency"
    (alo, ahi, ak), (blo, bhi, bk) = ia, ib
    if ak != "interval" and bk != "interval":
        x, y = alo, blo
        tol = EXACT_TOL if ak == bk == "point" else APPROX_TOL
        rel = abs(x - y) / max(x, y)
        if rel <= tol:
            return "agree", f"rel:{rel:.4f}"
        if a.gst != b.gst and a.gst and b.gst:
            r = max(x, y) / min(x, y)
            for f in GST_FACTORS:
                if abs(r - f) / f <= Decimal("0.01"):
                    return "agree_gst", f"gst:{f}"
        slip = _ratio_slip(x, y)
        return "conflict", f"rel:{rel:.4f}" + (f";unit_slip:x{slip}" if slip else "")
    # interval against anything: overlap (1 % slack) is compatible, disjoint is a conflict
    slack = Decimal("0.01")
    a_hi = ahi if ahi is not None else Decimal("Infinity")
    b_hi = bhi if bhi is not None else Decimal("Infinity")
    if alo <= b_hi * (1 + slack) and blo <= a_hi * (1 + slack):
        return "compatible", "overlap"
    return "conflict", "disjoint"


# ---------------------------------------------------------------------------------------------
# awarders, references, stages
# ---------------------------------------------------------------------------------------------
_LEGAL_TAIL_RE = re.compile(r"\b(?:limited|ltd|private|pvt|llp|llc|inc|plc|gmbh|corporation|company)\b\.?", re.I)


def _looks_like_company(name: str) -> bool:
    return bool(_LEGAL_TAIL_RE.search(name or ""))


def awarder_relation(a: ItemView, b: ItemView, *, related: Callable[[str, str], bool] | None = None) -> str:
    """'agree' | 'agree_weak' (same undisclosed description) | 'conflict' | 'na'."""
    if a.awarder_key and b.awarder_key:
        if a.awarder_key == b.awarder_key or (related is not None and related(a.awarder_key, b.awarder_key)):
            return "agree"
        return "conflict"
    na = None if a.awarder_undisclosed else a.awarder_name
    nb = None if b.awarder_undisclosed else b.awarder_name
    if na and nb:
        ka, kb = norm_name(na, drop_legal=True), norm_name(nb, drop_legal=True)
        if not ka or not kb:
            return "na"
        if ka == kb or (min(len(ka), len(kb)) >= 6 and (ka in kb or kb in ka)):
            return "agree"
        score = fuzz.token_set_ratio(ka, kb)
        if score >= 92:
            return "agree"
        if _looks_like_company(na) and _looks_like_company(nb) and score < 60:
            return "conflict"  # two differently named companies
        return "na"
    if a.awarder_undisclosed and b.awarder_undisclosed and a.awarder_descriptor and b.awarder_descriptor:
        da, db = norm_name(a.awarder_descriptor), norm_name(b.awarder_descriptor)
        if da and da == db:
            return "agree_weak"
    return "na"


def _norm_ref(v: str) -> str:
    return re.sub(r"[^a-z0-9]", "", v.lower())


def _refs(v: ItemView) -> list[tuple[str, str]]:
    out = []
    for r in v.refs or []:
        if not isinstance(r, list | tuple) or len(r) != 2:
            continue
        typ, val = str(r[0]).upper(), _norm_ref(str(r[1]))
        if len(val) >= 5 and sum(ch.isdigit() for ch in val) >= 3:
            out.append((typ, val))
    return sorted(set(out))


def refs_relation(a: ItemView, b: ItemView) -> str:
    """'agree' (a shared order-level reference) | 'conflict' (one reference each of a type, different) | 'na'."""
    ra, rb = _refs(a), _refs(b)
    if not ra or not rb:
        return "na"
    shared = set(ra) & set(rb)
    if any(t in STRONG_REF_TYPES for t, _ in shared):
        return "agree"
    for typ in {t for t, _ in ra} & {t for t, _ in rb}:
        va = {v for t, v in ra if t == typ}
        vb = {v for t, v in rb if t == typ}
        if len(va) == 1 and len(vb) == 1 and va != vb:
            return "conflict"
    return "na"


def stage_relation(a: ItemView, b: ItemView) -> str:
    """'same' | 'compatible' | 'conflict'.  XBRL stages are read off a generic field: compatible."""
    if a.is_xbrl or b.is_xbrl or not a.stage or not b.stage:
        return "compatible"
    if a.stage == b.stage:
        return "same"
    ga, gb = STAGE_GROUP.get(a.stage, "award"), STAGE_GROUP.get(b.stage, "award")
    return "compatible" if ga == gb else "conflict"


# ---------------------------------------------------------------------------------------------
# the pair
# ---------------------------------------------------------------------------------------------
@dataclass
class PairFeatures:
    dt_s: float | None
    same_announcement: bool
    same_exchange: bool
    xbrl: str  # none | one | both
    same_document: bool
    same_text: bool
    jaccard: float
    containment: float
    value: str
    value_detail: str
    value_specific: bool
    awarder: str
    refs: str
    order_date: str  # agree | conflict | na
    stage: str
    revision: bool
    companion: bool
    value_digits: int = 0  # significant digits of the agreeing value (0 when values do not agree)

    def positives(self) -> list[str]:
        out = []
        if self.value in ("agree", "agree_gst"):
            out.append("value")
        if self.refs == "agree":
            out.append("ref")
        if self.awarder == "agree":
            out.append("awarder")
        if self.order_date == "agree":
            out.append("date")
        return out

    def strong_positive(self) -> bool:
        """One key that identifies the order: the value, a reference, or the awarder on the same date."""
        p = self.positives()
        return "value" in p or "ref" in p or ("awarder" in p and "date" in p)

    @property
    def revision_pair(self) -> bool:
        """A corrected filing and the one it corrects: same awarder (or reference); the value may change."""
        return self.revision and (self.awarder == "agree" or self.refs == "agree")

    def blocking_conflicts(self) -> list[str]:
        """The cannot-link conflicts that apply to this pair (stage is not compared for two filings of one
        document or an XBRL copy; neither stage nor value for a revision and the filing it corrects)."""
        rev = self.revision_pair
        return self.conflicts(ignore_stage=self.same_document or self.xbrl != "none" or rev, ignore_value=rev)

    def conflicts(self, *, ignore_stage: bool = False, ignore_value: bool = False) -> list[str]:
        out = []
        if self.value == "conflict" and not ignore_value:
            out.append(f"value:{self.value_detail}")
        if self.awarder == "conflict":
            out.append("awarder")
        if self.refs == "conflict":
            out.append("ref")
        if self.stage == "conflict" and not ignore_stage:
            out.append("stage")
        return out

    def as_json(self) -> dict:
        return {
            "dt_s": None if self.dt_s is None else round(self.dt_s),
            "same_exchange": self.same_exchange, "xbrl": self.xbrl, "same_document": self.same_document,
            "same_text": self.same_text, "jaccard": round(self.jaccard, 3), "containment": round(self.containment, 3),
            "value": self.value, "value_detail": self.value_detail, "value_specific": self.value_specific,
            "value_digits": self.value_digits,
            "awarder": self.awarder, "refs": self.refs, "order_date": self.order_date, "stage": self.stage,
            "revision": self.revision, "companion": self.companion, "positives": self.positives(),
        }


def compare(a: ItemView, b: ItemView, *, related: Callable[[str, str], bool] | None = None) -> PairFeatures:
    dt = abs((a.at - b.at).total_seconds()) if a.at and b.at else None
    same_doc = bool(a.document_id and a.document_id == b.document_id) or bool(a.sha256 and a.sha256 == b.sha256)
    same_text = bool(a.text_hash and a.text_hash == b.text_hash)
    jac, cont = (1.0, 1.0) if same_doc or same_text else overlap(a.shingles, b.shingles)
    val, detail = value_relation(a, b)
    digits = min(significant_digits(a.amount), significant_digits(b.amount)) if val in ("agree", "agree_gst") else 0
    specific = digits >= 4
    if a.order_date and b.order_date:
        od = "agree" if a.order_date == b.order_date else "conflict"
    else:
        od = "na"
    return PairFeatures(
        dt_s=dt, same_announcement=a.ann_id == b.ann_id, same_exchange=a.exchange == b.exchange,
        xbrl="both" if a.is_xbrl and b.is_xbrl else "one" if a.is_xbrl or b.is_xbrl else "none",
        same_document=same_doc, same_text=same_text, jaccard=jac, containment=cont,
        value=val, value_detail=detail, value_specific=specific, value_digits=digits,
        awarder=awarder_relation(a, b, related=related), refs=refs_relation(a, b), order_date=od,
        stage=stage_relation(a, b), revision=a.is_revision != b.is_revision,
        companion=a.is_press_release != b.is_press_release,
    )
