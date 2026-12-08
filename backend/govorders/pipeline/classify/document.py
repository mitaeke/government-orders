"""Document-level decision: is this announcement an order the company *received*?

Combines exchange metadata (triage tier, subject, headline) with the document text.  The
output is one of ``order`` / ``not_order`` / ``uncertain`` plus kind, stage and direction;
``uncertain`` goes to the review queue — the classifier never guesses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from govorders.pipeline.extract.entities import ORDER_NOUN, RECEIVE_VERB
from govorders.pipeline.extract.fields import detect_direction, detect_stage

HARD_NEGATIVES: list[tuple[str, re.Pattern]] = [
    ("judicial_order", re.compile(r"\border(?:s)?\s+(?:dated\s+[\w ,./-]{4,30}\s+)?(?:passed|issued|pronounced)\s+by\s+(?:the\s+)?"
                                  r"(?:hon'?ble\s+)?(?:high\s+court|supreme\s+court|court|tribunal|nclt|nclat|bench|"
                                  r"national\s+company\s+law|appellate|commission|adjudicating|arbitral|arbitrator|"
                                  r"securities\s+appellate|consumer|labour|debt\s+recovery|drt|sat\b|itat|cestat)", re.I)),
    ("judicial_order", re.compile(r"\b(?:hon'?ble|honourable)\s+(?:high|supreme|district)?\s*(?:court|tribunal|bench|nclt|nclat)\b", re.I)),
    ("tax_order", re.compile(r"\b(?:gst|cgst|sgst|igst|income[\s-]tax|customs|excise|service\s+tax|vat|tds|sales\s+tax)\b[^.]{0,80}?"
                             r"\b(?:order|demand|notice|assessment|penalty|show\s+cause)\b|\b(?:assessment|demand|penalty|rectification)\s+order\b|"
                             r"\border\s+(?:under|u/s)\s+section\s+\d+", re.I)),
    ("regulatory_order", re.compile(r"\b(?:sebi|rbi|irdai|cci|nhb|pfrda|epfo|esic|provident\s+fund|labour\s+commissioner|"
                                    r"pollution\s+control|enforcement\s+directorate|registrar\s+of\s+companies)\b[^.]{0,80}?"
                                    r"\b(?:order|direction|notice|penalty|levied|imposed|damages|show\s+cause)\b", re.I)),
    ("arbitral_award", re.compile(r"\barbitra(?:l|tion|tor)\b[^.]{0,60}\baward|\baward\b[^.]{0,40}\barbitra", re.I)),
    ("prize_award", re.compile(r"\b(?:conferred|felicitated|honou?red|recogni[sz]ed|bestowed|won|received|receives|wins|bags)\b[^.]{0,80}?"
                               r"\b(?:award|awards|trophy|recognition|accolade|certification)\b(?:\s+(?:for|at|in|by|under)\s+(?:the\s+)?"
                               r"(?:excellence|best|outstanding|innovation|category|summit|conclave|ceremony|awards?|\d{4}))", re.I)),
    ("l2_l3", re.compile(r"\b(?:become|became|emerged|declared|stood|is|as)\s+(?:the\s+)?L-?[2-9]\b|\bL-?[2-9]\s+bidder\b", re.I)),
    ("completion", re.compile(r"\b(?:completion\s+certificate|successfully\s+completed|commissioning\s+of|commercial\s+operation|"
                              r"\bcod\b|commenced\s+(?:commercial\s+)?(?:production|operations?))\b", re.I)),
]

NEGATIVE_ONLY_IF_NO_POSITIVE = {"completion", "prize_award", "regulatory_order", "judicial_order"}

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
    for name, rx in HARD_NEGATIVES:
        m = rx.search(body)
        if m:
            negs.append((name, m.group(0)[:80]))
    stage, stage_txt = detect_stage(f"{meta}\n{head_text[:2500]}")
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
    if strong_negs and not (annexure or (official and pos)):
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
