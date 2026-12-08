"""Document-level decision: is this announcement an order the company *received*?

Combines exchange metadata (triage tier, subject, headline) with the document text.  The
output is one of ``order`` / ``not_order`` / ``uncertain`` plus kind, stage and direction;
``uncertain`` goes to the review queue — the classifier never guesses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from govorders.pipeline.extract.entities import ORDER_NOUN, RECEIVE_VERB
from govorders.pipeline.extract.fields import detect_direction, detect_stage_scoped

_TAX = r"(?:gst|cgst|sgst|igst|utgst|income[\s-]tax|customs|excise|service\s+tax|vat|tds|sales\s+tax|commercial\s+tax(?:es)?|tax)"
_REGULATOR = (r"(?:sebi|rbi|irdai|cci|nhb|pfrda|epfo|esic|provident\s+fund|employees'?\s+provident|labour\s+commissioner|"
              r"pollution\s+control|enforcement\s+directorate|registrar\s+of\s+companies|roc\b|mca\b|"
              r"ministry\s+of\s+corporate\s+affairs|fssai|cdsco|drug\s+controller|nppa|dgft|directorate\s+general\s+of\s+gst)")
# a bare "order" (not "work order", "purchase order" …)
_BARE_ORDER = r"(?<!work )(?<!purchase )(?<!supply )(?<!service )(?<!job )(?<!sale )(?<!sales )(?<!repeat )(?<!release )\border(?:s)?\b"

HARD_NEGATIVES: list[tuple[str, re.Pattern]] = [
    ("judicial_order", re.compile(_BARE_ORDER + r"[^.]{0,60}?\b(?:passed|issued|pronounced|delivered|made)\s+by\s+(?:the\s+)?"
                                  r"(?:hon'?ble|honourable|learned|ld\.?)\b", re.I)),
    ("judicial_order", re.compile(_BARE_ORDER + r"\s+(?:dated\s+[\w ,./-]{4,30}\s+)?(?:passed|issued|pronounced)\s+by\s+(?:the\s+)?"
                                  r"(?:hon'?ble\s+)?(?:[\w.'’&-]+\s+){0,6}?(?:high\s+court|supreme\s+court|court|tribunal|nclt|nclat|bench|"
                                  r"national\s+company\s+law|appellate|commission|adjudicating|arbitral|arbitrator|"
                                  r"securities\s+appellate|consumer|labour|debt\s+recovery|drt|sat\b|itat|cestat|forum)", re.I)),
    ("judicial_order", re.compile(r"\b(?:hon'?ble|honourable)\s+(?:[\w.'’&-]+\s+){0,4}?(?:court|tribunal|bench|nclt|nclat|judge|"
                                  r"commissioner|authority|commission)\b|"
                                  r"\b(?:city\s+civil|civil|district|sessions|high|supreme|family|commercial|consumer)\s+court\b", re.I)),
    ("tax_order", re.compile(r"\b" + _TAX + r"\s+(?:demand|assessment|penalty|refund|rectification|dept\.?|department|"
                             r"authority|authorities|officer|appellate|tribunal|commissioner|adjudication)?\s*orders?\b|"
                             r"\b" + _TAX + r"\b[^.,;()\n]{0,50}?\b(?:demand|show\s+cause|assessment|penalty)\b|"
                             r"\b(?:assessment|demand|penalty|rectification|adjudication|adjudicating)\s+orders?\b|"
                             r"\badjudicat\w+\s+(?:authority|order)|\b(?:cgst|sgst|kgst|igst|gst|income[\s-]tax|customs)\s+act\b[^.]{0,200}?\b(?:demand|penalty|show\s+cause)\b|"
                             r"\border\s+(?:under|u/s)\s+section\s+\d+|" + _BARE_ORDER +
                             r"\s+(?:[A-Za-z]+\s+){0,2}?(?:from|by|under|passed\s+by|issued\s+by)\s+(?:the\s+)?(?:[A-Za-z.&-]+\s+){0,3}?"
                             + _TAX + r"\b(?!\s*(?:@|\d|amount|component|extra|inclusive|exclusive|included|excluded))", re.I)),
    ("regulatory_order", re.compile(r"\b" + _REGULATOR + r"\b[^.]{0,80}?\b(?:order|direction|notice|penalty|levied|imposed|damages|show\s+cause)\b|"
                                    + _BARE_ORDER + r"[^.]{0,40}?\b(?:from|by|of)\s+(?:the\s+)?(?:[\w.,&'’-]+\s+){0,4}?" + _REGULATOR + r"\b",
                                    re.I)),
    ("arbitral_award", re.compile(r"\barbitra(?:l|tion|tor)\b[^.]{0,60}\baward|\baward\b[^.]{0,40}\barbitra", re.I)),
    ("prize_award", re.compile(r"\b(?:conferred|felicitated|honou?red|recogni[sz]ed|bestowed|won|received|receives|wins|bags)\b[^.]{0,80}?"
                               r"\b(?:award|awards|trophy|recognition|accolade|certification)\b(?:\s+(?:for|at|in|by|under)\s+(?:the\s+)?"
                               r"(?:excellence|best|outstanding|innovation|category|summit|conclave|ceremony|awards?|\d{4}))", re.I)),
    ("l2_l3", re.compile(r"\b(?:become|became|emerged|declared|stood|is|as)\s+(?:the\s+)?L-?[2-9]\b|\bL-?[2-9]\s+bidder\b", re.I)),
    ("completion", re.compile(r"\b(?:completion\s+certificate|successfully\s+completed|commissioning\s+of|commercial\s+operation|"
                              r"\bcod\b|commenced\s+(?:commercial\s+)?(?:production|operations?))\b", re.I)),
    ("insurance_claim", re.compile(r"\binsurance\s+claim|\bclaim\s+(?:amount|settle\w*)\b", re.I)),
]

NEGATIVE_ONLY_IF_NO_POSITIVE = {"completion", "prize_award", "regulatory_order", "insurance_claim"}


def _sentence_around(text: str, pos: int) -> str:
    s = max(text.rfind(". ", 0, pos), text.rfind("\n\n", 0, pos), text.rfind("|", 0, pos))
    e = text.find(". ", pos)
    return text[s + 1 if s >= 0 else 0:e + 1 if e >= 0 else min(len(text), pos + 400)]

POSITIVE_RE = re.compile(
    rf"\b{RECEIVE_VERB}\b[^.;]{{0,140}}?\b{ORDER_NOUN}\b|\b{ORDER_NOUN}\b[^.;]{{0,60}}?\b(?:received|bagged|secured|won|awarded|issued)\b|"
    r"\b(?:declared|emerged)\s+(?:as\s+)?(?:the\s+)?(?:L-?1|lowest\s+bidder|successful\s+bidder)\b|"
    rf"\b(?:has|have)\s+(?:\w+\s+)?(?:awarded|placed|issued)\s+(?:an?\s+|the\s+)?(?:\w+\s+){{0,4}}{ORDER_NOUN}\s+(?:\w+\s+){{0,4}}?(?:on|to)\s+(?:the\s+|our\s+)?company",
    re.I,
)
OFFICIAL_SUBJECT_RE = re.compile(
    r"award\W*of\W*order|bagging\W*/?\W*receiving|awarding\W+of\W+order|receipt\W+of\W+order|"
    r"orders?\W*/?\W*contracts?\W*\(sub-para\s*4", re.I)


@dataclass
class DocDecision:
    decision: str  # order | not_order | uncertain
    kind: str  # order | l1 | aggregate | order_book | mou | empanelment | rate_contract | amendment | termination | outbound | negative:<x> | none
    stage: str
    direction: str
    reasons: list[str] = field(default_factory=list)
    positive: str = ""


def classify_document(
    *,
    subject: str,
    headline: str = "",
    tier: str = "generic",
    text: str = "",
    annexure_fields: set[str] | None = None,
    annexure_text: str = "",
    xbrl_subtype: str | None = None,
) -> DocDecision:
    annexure_fields = annexure_fields or set()
    meta = f"{subject} | {headline}"
    head_text = (text or "")[:6000]
    body = f"{meta}\n{head_text}"
    reasons: list[str] = []

    official = tier == "order" or bool(OFFICIAL_SUBJECT_RE.search(meta))
    if official:
        reasons.append("official_subject")
    annexure = len(annexure_fields & {"awarder", "consideration", "nature", "period", "domestic_intl", "terms"}) >= 2
    if annexure:
        reasons.append(f"order_annexure:{sorted(annexure_fields)}")
    pos = POSITIVE_RE.search(body)
    if pos:
        reasons.append(f"positive:{pos.group(0)[:80]}")

    negs = []
    meta_negs = []
    for name, rx in HARD_NEGATIVES:
        m = rx.search(body)
        if m:
            negs.append((name, m.group(0)[:80]))
        mm = rx.search(meta)
        if mm:
            meta_negs.append((name, mm.group(0)[:80]))
    focus = (_sentence_around(body, pos.start()) if pos else "") + "\n" + (annexure_text or "")
    stage, _stage_txt = detect_stage_scoped(meta=meta, focus=focus, body=head_text[:2500])
    direction, dir_txt = detect_direction(head_text[:4000] or meta)
    if direction != "unknown":
        reasons.append(f"direction:{direction}:{dir_txt[:60]}")
    if "outbound_party" in annexure_fields:
        direction = "outbound"
        reasons.append("annexure:outbound_party")

    if xbrl_subtype:
        x = xbrl_subtype.lower()
        reasons.append(f"xbrl:{xbrl_subtype}")
        if "termination" in x:
            stage = "TERMINATION"
        elif "amendment" in x:
            stage = "AMENDMENT"

    # hard negatives
    strong_negs = [n for n in negs if n[0] not in NEGATIVE_ONLY_IF_NO_POSITIVE]
    weak_negs = [n for n in negs if n[0] in NEGATIVE_ONLY_IF_NO_POSITIVE]
    if any(n[0] == "l2_l3" for n in negs) and not re.search(r"\bL-?1\b|letter\s+of\s+award|\bLoA\b", body, re.I):
        return DocDecision("not_order", "negative:l2_l3", stage, direction, reasons + [f"neg:{negs}"])
    # a negative in the company's own subject/headline ("Order from GST", "order passed by Hon'ble …")
    # decides unless the document carries a real order annexure
    if meta_negs and not annexure and meta_negs[0][0] not in ("completion", "prize_award"):
        return DocDecision("not_order", f"negative:{meta_negs[0][0]}", stage, direction, reasons + [f"neg_meta:{meta_negs}"])
    if strong_negs and not annexure:
        return DocDecision("not_order", f"negative:{strong_negs[0][0]}", stage, direction, reasons + [f"neg:{strong_negs}"])
    if weak_negs and not (pos or annexure):
        return DocDecision("not_order", f"negative:{weak_negs[0][0]}", stage, direction, reasons + [f"neg:{weak_negs}"])

    if direction == "outbound" and not annexure_fields & {"awarder"}:
        return DocDecision("not_order", "outbound", stage, direction, reasons)

    kind = {
        "L1": "l1", "AGGREGATE_UPDATE": "aggregate", "ORDER_BOOK_UPDATE": "order_book", "MOU": "mou",
        "EMPANELMENT": "empanelment", "RATE_CONTRACT": "rate_contract", "AMENDMENT": "amendment",
        "TERMINATION": "termination",
    }.get(stage, "order")

    if official and (annexure or pos):
        return DocDecision("order", kind, stage, direction, reasons, pos.group(0) if pos else "")
    if annexure and (pos or official):
        return DocDecision("order", kind, stage, direction, reasons, pos.group(0) if pos else "")
    if annexure:
        return DocDecision("order", kind, stage, direction, reasons + ["annexure_only"], "")
    if pos and tier in ("hint", "generic", "order"):
        # Order language in a non-order category: accept when the company is the receiver.
        if direction == "inbound" or kind != "order":
            return DocDecision("order", kind, stage, direction, reasons, pos.group(0))
        return DocDecision("uncertain", kind, stage, direction, reasons + ["positive_without_direction"], pos.group(0))
    if official:
        return DocDecision("uncertain", kind, stage, direction, reasons + ["official_without_text_evidence"])
    if kind in ("aggregate", "order_book"):
        return DocDecision("not_order", kind, stage, direction, reasons)
    return DocDecision("not_order", "none", stage, direction, reasons)
