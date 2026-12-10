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

# The Regulation 30 citation ("… under Regulation 30 of the SEBI (Listing Obligations and Disclosure
# Requirements) Regulations, 2015") names SEBI in nearly every filing, orders included.  It is replaced
# by a neutral token before the negatives are searched, so that "order under Regulation 30 of SEBI"
# is not read as an order *of* SEBI.
_SEBI = r"(?:sebi|securities\s+(?:and|&)\s+exchange\s+board\s+of\s+india)"
LODR_CITATION_RE = re.compile(
    r"\b(?:the\s+)?" + _SEBI + r"\s*\(?\s*(?:listing\s+obligations?\s+(?:and|&)\s+disclosure\s+requirements?|lodr|"
    r"listing\s+regulations?|substantial\s+acquisition\s+of\s+shares\s+and\s+takeovers|sast|"
    r"prohibition\s+of\s+insider\s+trading|pit|issue\s+of\s+capital\s+and\s+disclosure\s+requirements|icdr)"
    r"\s*\)?(?:\s*\(\s*amendment\s*\))?(?:\s*regulations?)?(?:\s*,?\s*\d{4})?", re.I)


def scrub_citations(text: str) -> str:
    return LODR_CITATION_RE.sub(" LODR ", text or "")


COMPLETION_CERTIFICATE_RE = re.compile(
    r"\b(?:(?:provisional\s+|final\s+)?completion\s+certificate|certificate\s+of\s+(?:provisional\s+)?completion|"
    r"taking[\s-]over\s+certificate)\b", re.I)

# Borrowing and lending ("Utilization of Unsecured Channel Financing Facility", "IREDA secures USD 100
# million ECB facility from SBI"): their Reg 30 agreement annexure (terms, consideration, related party …)
# looks like an order annexure.  A "Line of Credit" that funds an export order is not matched.
LOAN_FACILITY_RE = re.compile(
    r"\b(?:loan|credit|financing|finance|borrowings?|ecb|overdraft|working[\s-]capital|term[\s-]loan|cash[\s-]credit|"
    r"channel[\s-]financ\w*|debt|refinanc\w*|bill\s+discounting|factoring)\s+(?:facility|facilities|agreements?|"
    r"arrangements?|sanction\w*|limits?)\b|"
    r"\bexternal\s+commercial\s+borrowings?\b|"
    r"\b(?:sanction|availment|utili[sz]ation|drawdown|disbursement)\s+of\s+(?:(?:an?|the)\s+)?(?:[\w-]+\s+){0,4}?"
    r"(?:loan|facility|facilities|borrowings?)\b|"
    r"\b(?:loan|facility|borrowing)\s+(?:of|aggregating|amounting)\b[^.]{0,60}?\b(?:sanctioned|availed|raised)\b",
    re.I)
# a loan annexure that is filled in: "Lender: ICICI Bank Limited • Borrower: FX Multitech Limited"
LENDER_BORROWER_RE = re.compile(r"\blender\s*(?:\(s\))?\s*[:\-–]\s*[A-Z].{0,400}?\bborrower\s*(?:\(s\))?\s*[:\-–]\s*[A-Z]|"
                                r"\bborrower\s*(?:\(s\))?\s*[:\-–]\s*[A-Z].{0,400}?\blender\s*(?:\(s\))?\s*[:\-–]\s*[A-Z]",
                                re.S)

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
    ("regulatory_order", re.compile(r"\b" + _REGULATOR + r"\b[^.|]{0,80}?\b(?:order|direction|notice|penalty|levied|imposed|damages|show\s+cause)\b|"
                                    + _BARE_ORDER + r"[^.|]{0,40}?\b(?:from|by|of)\s+(?:the\s+)?(?:[\w.,&'’-]+\s+){0,4}?" + _REGULATOR + r"\b",
                                    re.I)),
    ("arbitral_award", re.compile(r"\barbitra(?:l|tion|tor)\b[^.]{0,60}\baward|\baward\b[^.]{0,40}\barbitra", re.I)),
    ("prize_award", re.compile(r"\b(?:conferred|felicitated|honou?red|recogni[sz]ed|bestowed|won|received|receives|wins|bags)\b[^.]{0,80}?"
                               r"\b(?:award|awards|trophy|recognition|accolade|certification)\b(?:\s+(?:for|at|in|by|under)\s+(?:the\s+)?"
                               r"(?:excellence|best|outstanding|innovation|category|summit|conclave|ceremony|awards?|\d{4}))", re.I)),
    ("l2_l3", re.compile(r"\b(?:become|became|emerged|declared|stood|is|as)\s+(?:the\s+)?L-?[2-9]\b|\bL-?[2-9]\s+bidder\b", re.I)),
    ("completion_certificate", COMPLETION_CERTIFICATE_RE),
    ("completion", re.compile(r"\b(?:successfully\s+completed|commissioning\s+of|commercial\s+operation|"
                              r"\bcod\b|commenced\s+(?:commercial\s+)?(?:production|operations?))\b", re.I)),
    ("insurance_claim", re.compile(r"\binsurance\s+claim|\bclaim\s+(?:amount|settle\w*)\b", re.I)),
]

NEGATIVE_ONLY_IF_NO_POSITIVE = {"completion", "prize_award", "regulatory_order", "insurance_claim", "completion_certificate"}

# Events that are not orders when the company's own subject/headline names them and says nothing of
# receiving an order — their disclosure annexures (target entity, consideration, period …) look like
# an order annexure.
META_NEGATIVES: list[tuple[str, re.Pattern]] = [
    ("completion_certificate", COMPLETION_CERTIFICATE_RE),
    ("corporate_action", re.compile(
        r"\b(?:share\s+(?:purchase|subscription)\s+agreement|shareholders?['’]?\s+agreement|"
        r"(?:investment|invest)\s+in\s+(?:the\s+|its\s+|a\s+)?(?:wholly[\s-]owned\s+|step[\s-]down\s+|material\s+)?subsidiar(?:y|ies)|"
        r"incorporation\s+of\s+(?:an?\s+)?(?:new\s+)?(?:wholly[\s-]owned\s+|step[\s-]down\s+)?(?:subsidiary|company|entity)|"
        r"acquisition\s+of\s+(?:\d+(?:\.\d+)?\s*%|(?:the\s+)?(?:equity|shares|stake|controlling|majority|business|undertaking))|"
        r"allotment\s+of\s+(?:\w+\s+){0,3}(?:shares|warrants|debentures|securities)|preferential\s+(?:issue|allotment)|"
        r"rights\s+issue|scheme\s+of\s+(?:amalgamation|arrangement|merger)|slump\s+sale|disinvestment|"
        r"business\s+transfer\s+agreement|transfer\s+of\s+(?:the\s+|its\s+)?(?:business|undertaking|division)|"
        r"sale\s+of\s+(?:the\s+|its\s+|a\s+)?(?:business|undertaking|division|(?:wholly[\s-]owned\s+)?subsidiary|stake))\b", re.I)),
    ("loan_facility", LOAN_FACILITY_RE),
    ("results_update", re.compile(
        r"\b(?:financial\s+(?:performance|results)|(?:un)?audited\s+(?:standalone\s+|consolidated\s+)?financial|"
        r"(?:half[\s-]year|quarter|year|period)\s+ended|earnings?\s+(?:call|presentation|release)|"
        r"(?:investors?|analysts?|corporate|company|strategy)\s+(?:presentation|meet(?:ing)?|day)|"
        r"(?:q[1-4]|h[12]|9m)\s*(?:fy\s?'?\d{2,4}\s*)?(?:financial\s+)?results|"
        # "Q2 FY2027 - Press Release", "Earning Presentation Of Q2/H1/FY2027", "H1 FY27 press release"
        r"(?:q[1-4]|h[12]|9m)(?:\s*/\s*(?:q[1-4]|h[12]|9m))*\s*(?:/\s*)?(?:fy|f\.y\.)\s?'?\d{2,4}|"
        r"monthly\s+business\s+update|business\s+update\s+for\s+the\s+(?:month|quarter))\b", re.I)),
    # other disclosures whose annexures or text mention orders, contracts and consideration
    ("other_disclosure", re.compile(
        r"\b(?:monitoring\s+agency|regulation\s+31\s*a\b|re-?classification\s+of\s+(?:the\s+)?(?:promoter|shareholding)|"
        r"esg\s+report|sustainability\s+report|business\s+responsibility|annual\s+report|integrated\s+report|"
        r"half[\s-]yearly\s+report|letter\s+of\s+offer|open\s+offer|"
        r"(?:first|second|third|final)(?:\s+and\s+final)?\s+call|call\s+money|reminder\s+notice|"
        r"search\s+(?:and\s+(?:seizure|survey)\s+)?operations?|"
        r"(?:us\s*)?fda\s+inspection|inspection\s+(?:by|of)\s+(?:the\s+)?(?:us\s*)?fda|establishment\s+inspection\s+report|"
        r"form\s+483|investigation\s+in\s+the\s+matter|product\s+launch|"
        r"launch(?:ed|es)?\s+(?:of\s+)?(?:a\s+|its\s+)?new\s+(?:insurance\s+)?products?|"
        r"opening\s+of\s+(?:a\s+|its\s+|the\s+)?(?:new\s+)?(?:[\w-]+\s+){0,2}?(?:showrooms?|stores?|outlets?|branch(?:es)?|"
        r"offices?|restaurants?|clinics?|dealerships?|warehouses?|experience\s+cent(?:er|re)s?)|"
        r"\bawards?\s+(?:at|in)\s+(?:the\s+)?[\w&'’ .-]{2,60}?\bawards\b|"
        r"credit\s+rating|trading\s+window|record\s+date|dividend|newspaper\s+(?:publication|advertisement)|"
        r"postal\s+ballot|(?:achieves?|achieved|declaration\s+of|declared)\s+commercial\s+operation)\b", re.I)),
    # the LODR category names of fines and actions by authorities, when the company's own subject uses them
    ("regulatory_action", re.compile(
        r"\bimposition\s+of\s+(?:any\s+)?fines?\s+(?:or|and|/)\s+penalt|"
        r"\bactions?\s*(?:\(s\))?\s+(?:taken|initiated)\s+or\s+orders?\s*(?:\(s\))?\s+passed\b|"
        r"\bcompounding\s+order\b|\border[\s-]+in[\s-]+appeal\b|\bshow[\s-]+cause\s+notice\b", re.I)),
]

# The annexure SEBI prescribes for actions by authorities ("name of the authority; nature and details
# of the action taken or order passed; date of receipt; details of the violation; impact on financial,
# operation or other activities") maps onto awarder / nature / consideration like an order annexure.
REGULATORY_ACTION_RE = re.compile(
    r"name\s+of\s+the\s+(?:authority|regulator)|details\s+of\s+(?:the\s+)?violations?|contraventions?|"
    r"impact\s+on\s+(?:the\s+)?financial,?\s+operations?|date\s+of\s+receipt\s+of\s+(?:the\s+)?(?:direction|order)|"
    r"nature\s+and\s+details\s+of\s+the\s+actions?", re.I)

# The letter's own subject line: often specific where the exchange subject is generic
# ("Disclosure under Regulation 30" → "Sub: Investor presentation for Q2 FY 2026-27").
LETTER_SUBJECT_RE = re.compile(r"(?im)^[ \t]*(?:sub(?:ject)?|re)\s*[:.\-–]\s*(\S.{4,})$")
# a subject wrapped onto the next lines continues until a blank line or the letter body starts
_SUBJECT_STOP_RE = re.compile(
    r"^\s*(?:$|dear\b|sir\b|madam\b|respected\b|ref(?:erence)?\b|with\s+(?:reference|regard)\b|pursuant\b|"
    r"in\s+(?:terms|compliance|accordance|continuation)\b|we\b|this\b|the\s+(?:company|board)\b|our\b|further\b|"
    r"kindly\b|please\b|as\s+per\b|enclosed\b|attached\b|scrip\b|symbol\b|isin\b|security\s+(?:code|id)\b)", re.I)
SUBJECT_WRAP_MIN = 55  # a line this long that does not end a sentence probably wrapped


def letter_subject(text: str) -> str:
    """The "Sub:" line of a letter (first 3,000 characters), with its wrapped continuation, or ""."""
    head = (text or "")[:3000]
    m = LETTER_SUBJECT_RE.search(head)
    if not m:
        return ""
    parts = [m.group(1).strip()]
    for line in head[m.end():].split("\n")[1:4]:
        prev = parts[-1]
        if len(prev) < SUBJECT_WRAP_MIN or prev.endswith((".", ":")) or _SUBJECT_STOP_RE.match(line):
            break
        parts.append(line.strip())
    return re.sub(r"\s+", " ", " ".join(parts)).strip()[:300]


_SENT_END_RE = re.compile(r"\.(?=\s)|\n\s*\n|\||:\s*\n")


def _sentence_around(text: str, pos: int, reach: int = 400) -> str:
    """The sentence containing ``pos`` (bounded to ``reach`` characters either side)."""
    lo = max(0, pos - reach)
    starts = [m.end() for m in _SENT_END_RE.finditer(text, lo, pos)]
    s = starts[-1] if starts else lo
    m = _SENT_END_RE.search(text, pos, min(len(text), pos + reach))
    e = m.start() + 1 if m else min(len(text), pos + reach)
    return text[s:e]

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
    letter_sub = letter_subject(text)
    meta = f"{subject} | {headline}" + (f" | {letter_sub}" if letter_sub else "")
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
    neg_body, neg_meta = scrub_citations(body), scrub_citations(meta)
    for name, rx in HARD_NEGATIVES:
        m = rx.search(neg_body)
        if m:
            negs.append((name, m.group(0)[:80]))
        mm = rx.search(neg_meta)
        if mm:
            meta_negs.append((name, mm.group(0)[:80]))
    focus = (_sentence_around(body, pos.start()) if pos else "") + "\n" + (annexure_text or "")
    stage, _stage_txt = detect_stage_scoped(meta=meta, focus=focus, body=head_text[:2500])
    text_pos = POSITIVE_RE.search(head_text) if head_text else None
    if stage == "ORDER_BOOK_UPDATE" and annexure and text_pos:
        # "Press release pertaining to total order book" announcing a new order: the order, not the book
        focus = _sentence_around(head_text, text_pos.start()) + "\n" + (annexure_text or "")
        stage, _stage_txt = detect_stage_scoped(meta=meta, focus=focus, body=head_text[:2500],
                                                exclude=frozenset({"ORDER_BOOK_UPDATE"}))
        reasons.append("order_book_mention_with_new_order")
    direction, dir_txt = detect_direction(f"{meta}\n{head_text[:4000]}")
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
    if meta_negs and not annexure and meta_negs[0][0] not in ("completion", "prize_award", "completion_certificate"):
        return DocDecision("not_order", f"negative:{meta_negs[0][0]}", stage, direction, reasons + [f"neg_meta:{meta_negs}"])
    if not POSITIVE_RE.search(meta) or any(name == "completion_certificate" for name, _ in meta_negs):
        for name, rx in META_NEGATIVES:
            mm = rx.search(meta)
            if mm:
                return DocDecision("not_order", f"negative:{name}", stage, direction,
                                   reasons + [f"neg_meta:{name}:{mm.group(0)[:80]}"])
    reg = {m.group(0).lower() for m in REGULATORY_ACTION_RE.finditer(f"{annexure_text}\n{head_text}")}
    if len(reg) >= 2 and not OFFICIAL_SUBJECT_RE.search(meta):
        return DocDecision("not_order", "negative:regulatory_action", stage, direction,
                           reasons + [f"neg:regulatory_action:{sorted(reg)[:3]}"])
    lb = LENDER_BORROWER_RE.search(f"{annexure_text}\n{head_text}")
    if lb and "awarder" not in annexure_fields:
        return DocDecision("not_order", "negative:loan_agreement", stage, direction,
                           reasons + [f"neg:loan_agreement:{lb.group(0)[:80]}"])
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
    if annexure and annexure_fields & {"awarder", "domestic_intl"}:
        return DocDecision("order", kind, stage, direction, reasons + ["annexure_only"], "")
    if annexure:
        # "significant terms" and "consideration" are shared with the agreements annexure (loans, MoUs,
        # acquisitions): without the awarding-entity or domestic/international rows nothing says "order"
        return DocDecision("uncertain", kind, stage, direction, reasons + ["annexure_without_order_rows"])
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
