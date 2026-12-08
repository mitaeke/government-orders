"""Awarder (and end-client / recipient) extraction from narrative text.

Spans are cut with deterministic boundary rules: an awarder name starts after a trigger
("received … from", "declared L1 by", "<X> has awarded …") and ends at the first boundary
token (" for ", " worth ", " valued ", ",", "(" …).  Appositives that follow the name
("…, a Government of India Enterprise") are kept separately as *class hints*.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

ORDER_NOUN = (
    r"(?:(?:new|repeat|additional|large|major|significant|prestigious|export|domestic|international|"
    r"work|purchase|supply|service|services|EPC|turnkey|O&M|AMC|framework|rate|maintenance)\s+)*"
    r"(?:orders?|contracts?|LoAs?|LOAs?|LoIs?|LOIs?|NOAs?|letters?\s+of\s+(?:award|intent|indent|acceptance|engagement)"
    r"(?:\s*\((?:LoA|LOA|LoI|LOI|NOA)\))?|work\s+orders?|purchase\s+orders?|POs?|mandates?|projects?|tenders?|"
    r"agreements?|assignments?|award|engagement|notification\s+of\s+award)"
)

RECEIVE_VERB = r"(?:receiv\w*|bag\w*|secur\w*|won|wins?|winning|obtain\w*|grab\w*|clinch\w*|been\s+awarded|been\s+issued|been\s+given|been\s+placed|got|gets|accept\w*)"

# Tokens that end an awarder span (case-insensitive, matched at word boundaries).
BOUNDARY = re.compile(
    r"\s+(?:for|worth|valued|valuing|amounting|aggregating|totalling|totaling|of\s+(?:Rs|INR|₹|USD|approx|value|worth)|"
    r"towards|vide|via|under|dated|dt\.?|on\s+(?:\d|account)|in\s+(?:respect|the\s+state|connection|relation|terms)|"
    r"at\s+(?:a|an|the)\b|to\s+(?:the\s+)?(?:company|supply|execute|design|provide|undertake|carry|set|build|develop|construct)|"
    r"which|who|that|having|with\s+(?:a|an|the)\s+(?:value|contract|order|total)|through|by\s+way|amounting|"
    r"under\s+(?:the|its)|wherein|whereby|as\s+(?:per|part)|including|inclusive|exclusive|excluding|bearing|"
    r"pursuant|in\s+accordance|subject\s+to|against|regarding|related|relating|concerning|issued|having)\b"
    r"|\s*[,;:\(\)\[\]]|\s+-\s+|\.\s|\.$|\s+–\s+",
    re.I,
)

UNDISCLOSED_RE = re.compile(
    r"\b(not\s+(?:being\s+)?disclosed|undisclosed|confidential\w*|cannot\s+(?:be\s+)?disclose|"
    r"can\s?not\s+disclose|not\s+at\s+liberty|withheld|non.?disclosure|commercially\s+sensitive|"
    r"(?:name|identity)\s+(?:of\s+the\s+\w+\s+)?(?:is\s+)?(?:not\s+(?:being\s+)?(?:disclosed|revealed|mentioned)|confidential)|"
    r"(?:a|an|one\s+of\s+(?:the|its)?)\s+(?:leading|reputed|large|major|prominent|renowned|well[\s-]known|esteemed|"
    r"marquee|prestigious|existing|repeat|new|global|largest|biggest|top|fortune|multinational|"
    r"maharatna|navratna|miniratna|government|govt\.?|public\s+sector|private|psu|private\s+sector|domestic|"
    r"international|overseas|foreign|middle[\s-]east(?:ern)?|european|african|us[\s-]based|indian)\b)",
    re.I,
)

GOVT_HINT_RE = re.compile(
    r"\b(government|govt\.?|ministry|ministries|department|psu|psus|public\s+sector|maharatna|navratna|miniratna|"
    r"cpse|cpses|central\s+public|state[\s-]owned|state\s+government|central\s+government|government\s+of\s+india|"
    r"goi|union\s+of\s+india|statutory|municipal|corporation\s+of|nigam|board|authority|railways?|defence|"
    r"indian\s+army|indian\s+navy|indian\s+air\s+force|armed\s+forces|police|commissionerate|"
    r"public\s+undertaking|government\s+undertaking|govt\.?\s+undertaking|government\s+enterprise|"
    r"psu\s+bank|public\s+sector\s+bank|sovereign|state\s+utility|discom|transco|genco|power\s+utilit)\w*\b",
    re.I,
)
PRIVATE_HINT_RE = re.compile(
    r"\b(private|pvt\.?|privately|mnc|multinational|conglomerate|listed\s+company|corporate\s+house|"
    r"business\s+house|private\s+sector|leading\s+(?:indian\s+)?(?:corporate|conglomerate|business))\b",
    re.I,
)
INTL_HINT_RE = re.compile(
    r"\b(international|overseas|foreign|global|middle[\s-]east(?:ern)?|gcc|gulf|europe(?:an)?|africa(?:n)?|"
    r"asia(?:n)?|asean|latin\s+america(?:n)?|north\s+america(?:n)?|us[\s-]based|uk[\s-]based|american|"
    r"saudi|emirati|qatari|omani|kuwaiti|bahraini|bangladesh\w*|nepal\w*|sri\s+lank\w*|bhutan\w*|"
    r"myanmar|maldiv\w*|mauritius|kenya\w*|nigeria\w*|tanzania\w*|uganda\w*|ethiopia\w*|ghana\w*|"
    r"mozambique|zambia\w*|egypt\w*|morocc\w*|algeria\w*|iraq\w*|israel\w*|turk\w*|german\w*|french|"
    r"france|spain|spanish|ital\w*|netherlands|dutch|belgi\w*|swed\w*|norw\w*|denmark|danish|finland|"
    r"finnish|polish|poland|czech|austria\w*|swiss|switzerland|japan\w*|korea\w*|chin\w*|taiwan\w*|"
    r"singapore\w*|malaysia\w*|indonesia\w*|thai\w*|vietnam\w*|philippin\w*|australia\w*|canad\w*|"
    r"mexic\w*|brazil\w*|chile\w*|peru\w*|argentin\w*|colombia\w*|uae|ksa|usa|u\.s\.a\.|u\.s\.|uk|u\.k\.)\b",
    re.I,
)
SUBCONTRACT_RE = re.compile(
    r"\b(sub[\s-]?contract\w*|back[\s-]to[\s-]back|epc\s+(?:company|contractor|player|major|partner)|"
    r"intermittent\s+contractor|main\s+contractor|prime\s+contractor|contractor\s+of|from\s+(?:a|an|the)\s+contractor|"
    r"infrastructure\s+(?:company|major|player)|construction\s+(?:company|major))\b",
    re.I,
)
OFFICER_RE = re.compile(
    r"\b(executive\s+engineer|superintending\s+engineer|chief\s+engineer|garrison\s+engineer|commander\s+works\s+engineer|"
    r"chief\s+works\s+engineer|divisional\s+railway\s+manager|drm|divisional\s+stores\s+depot|controller\s+of\s+stores|"
    r"chief\s+materials\s+manager|principal\s+chief\s+materials\s+manager|deputy\s+chief\s+materials\s+manager|"
    r"sr\.?\s*dmm|dy\.?\s*cmm|cmm|collector|district\s+magistrate|commissioner|director\s+general|"
    r"project\s+director|piu|project\s+implementation\s+unit|chief\s+general\s+manager|general\s+manager\s*\(|"
    r"additional\s+director\s+general|ministry\s+of|directorate\s+of|zilla\s+parishad|gram\s+panchayat|"
    r"municipal\s+corporation|nagar\s+nigam|nagar\s+palika|panchayat|block\s+development\s+officer|"
    r"public\s+works\s+department|pwd|irrigation\s+department|water\s+resources\s+department|"
    r"jal\s+(?:shakti|nigam|board)|cpwd|mes\b|border\s+roads|bro\b)\b",
    re.I,
)

LISTED_SELF_RE = re.compile(r"^(?:the\s+)?(?:company|our\s+company|us|we|it|its?\s+(?:wholly[\s-]owned\s+)?subsidiar\w*)$", re.I)


@dataclass
class EntityMention:
    text: str
    start: int
    end: int
    pattern: str
    appositive: str = ""
    sentence: str = ""


@dataclass
class AwarderHints:
    undisclosed: bool = False
    descriptor: str = ""  # e.g. "a leading Maharatna PSU"
    govt: bool = False
    private: bool = False
    international: bool = False
    subcontract: bool = False
    officer: bool = False
    reasons: list[str] = field(default_factory=list)


def clean_entity(text: str) -> str:
    t = re.sub(r"\s+", " ", text or "").strip(" .,:;-–\"'")
    t = re.sub(r"^(?:m/s\.?|messrs\.?|m/s)\s*", "", t, flags=re.I)
    t = re.sub(r"^(?:the\s+)(?=[A-Z])", "", t)
    t = re.sub(r"\s*\(\s*(?:the\s+)?[\"']?(?:client|customer|employer|purchaser|buyer|owner|authority)[\"']?\s*\)\s*$", "", t, flags=re.I)
    return t.strip(" .,:;-–\"'")


def _cut(text: str, start: int) -> tuple[str, int, str]:
    """Cut an entity span starting at ``start``; returns (span, end, appositive)."""
    rest = text[start:start + 260]
    m = BOUNDARY.search(rest)
    end = start + (m.start() if m else len(rest))
    span = text[start:end]
    appositive = ""
    if m and m.group(0).strip().startswith(","):
        tail = text[end + 1:end + 160]
        am = re.match(r"\s*((?:a|an|the)\s+[^,.;()]{3,120}?)(?:,|\.|;|\(|\s+for\s|\s+worth\s|$)", tail, re.I)
        if am and re.search(r"(enterprise|undertaking|company|psu|government|ministry|corporation|subsidiary|"
                            r"maharatna|navratna|miniratna|entity|organisation|organization|body|authority|unit|"
                            r"public sector|state|central|jv|joint venture)", am.group(1), re.I):
            appositive = am.group(1)
    return span, end, appositive


TRIGGERS: list[tuple[str, re.Pattern]] = [
    # "received … from X"
    ("from", re.compile(rf"{RECEIVE_VERB}\b[^.;]{{0,220}}?\bfrom\s+", re.I)),
    # "order(s) … from X" (headline style "bags order worth Rs 100 Cr from NHAI")
    ("order_from", re.compile(rf"{ORDER_NOUN}\b[^.;]{{0,140}}?\bfrom\s+", re.I)),
    # "L1 … by X" / "lowest bidder in the tender of X"
    ("l1_by", re.compile(r"\b(?:L-?1|lowest|successful|preferred)\b[^.;]{0,80}?\b(?:by|of|from|floated\s+by|issued\s+by|invited\s+by)\s+", re.I)),
    # "LoA issued by X", "order placed by X", "awarded by X"
    ("by", re.compile(rf"{ORDER_NOUN}\b[^.;]{{0,100}}?\b(?:issued|placed|awarded|given|released|floated)\s+by\s+", re.I)),
    ("awarded_by", re.compile(r"\b(?:has|have)\s+been\s+(?:awarded|issued|given|placed)\b[^.;]{0,120}?\bby\s+", re.I)),
]

# "X has awarded/placed/issued (an order) (on|to) the Company"
ACTIVE_RE = re.compile(
    rf"(?P<ent>[A-Z][\w&.,'()\- ]{{2,160}}?)\s+(?:has|have)\s+(?:\w+\s+)?(?:awarded|placed|issued|given|released)\s+"
    rf"(?:an?\s+|the\s+)?(?:{ORDER_NOUN}\s+)?(?:\w+\s+){{0,6}}?(?:on|to)\s+(?:the\s+|our\s+)?(?:company|us|M/s)",
    re.I,
)


def find_awarders(text: str) -> list[EntityMention]:
    out: list[EntityMention] = []
    if not text:
        return out
    for name, rx in TRIGGERS:
        for m in rx.finditer(text):
            span, end, appo = _cut(text, m.end())
            ent = clean_entity(span)
            if _plausible_entity(ent):
                out.append(EntityMention(ent, m.end(), end, name, appo, _sentence(text, m.start())))
    for m in ACTIVE_RE.finditer(text):
        raw = m.group("ent")
        # keep the tail after the last sentence/clause start
        raw = re.split(r"(?:\.\s|;|\bthat\b|\bwhich\b|\bthe\s+company\b)", raw, flags=re.I)[-1]
        ent = clean_entity(raw)
        if _plausible_entity(ent):
            out.append(EntityMention(ent, m.start("ent"), m.end("ent"), "active", "", _sentence(text, m.start())))
    return out


def _sentence(text: str, pos: int) -> str:
    s = max(text.rfind(". ", 0, pos), text.rfind("\n\n", 0, pos))
    e = text.find(". ", pos)
    return text[s + 1 if s >= 0 else 0:e + 1 if e >= 0 else len(text)].strip()


_STOP_ENTITIES = re.compile(
    r"^(?:the\s+)?(?:company|exchange|stock\s+exchange|bse|nse|national\s+stock\s+exchange|sebi|board|date|time|"
    r"today|letter|email|e-mail|portal|website|tender|order|contract|client|customer|government|"
    r"listing\s+regulations?|regulation\s+\d+|annexure.*|time\s+to\s+time|the\s+date.*|date\s+of.*|"
    r"\d.*|rs\.?.*|inr.*|₹.*|its\s+.*|our\s+.*|this\s+.*|which.*|whom.*|said\s+.*)$",
    re.I,
)


def _plausible_entity(ent: str) -> bool:
    if not ent or len(ent) < 2 or len(ent) > 160:
        return False
    if LISTED_SELF_RE.match(ent) or _STOP_ENTITIES.match(ent):
        return False
    if not re.search(r"[A-Za-z]{2}", ent):
        return False
    words = ent.split()
    if len(words) > 22:
        return False
    return True


def awarder_hints(text: str) -> AwarderHints:
    """Class hints from an (often undisclosed) awarder description."""
    h = AwarderHints()
    if not text:
        return h
    if UNDISCLOSED_RE.search(text):
        h.undisclosed = True
        h.reasons.append("undisclosed")
    if GOVT_HINT_RE.search(text):
        h.govt = True
        h.reasons.append(f"govt:{GOVT_HINT_RE.search(text).group(0)}")
    if PRIVATE_HINT_RE.search(text):
        h.private = True
        h.reasons.append(f"private:{PRIVATE_HINT_RE.search(text).group(0)}")
    if INTL_HINT_RE.search(text):
        h.international = True
        h.reasons.append(f"intl:{INTL_HINT_RE.search(text).group(0)}")
    if SUBCONTRACT_RE.search(text):
        h.subcontract = True
        h.reasons.append(f"subcontract:{SUBCONTRACT_RE.search(text).group(0)}")
    if OFFICER_RE.search(text):
        h.officer = True
        h.govt = True
        h.reasons.append(f"officer:{OFFICER_RE.search(text).group(0)}")
    h.descriptor = text.strip()[:200]
    return h


END_CLIENT_RE = re.compile(
    r"\b(?:for|of)\s+(?:the\s+|an?\s+)?(?:project\s+of\s+|end[\s-]client\s+|client\s+)?(?P<ent>[A-Z][A-Za-z&.'\- ]{1,80}?"
    r"(?:\([A-Z]{2,10}\))?)\s*(?:project|,|\.|$|\s+at\s|\s+in\s)",
)


def find_end_client(text: str) -> str | None:
    """For sub-contracts: '… for KIADB, Bangalore' / 'for an NHAI project'."""
    for m in re.finditer(r"\bfor\s+(?:an?\s+|the\s+)?(?P<abbr>[A-Z]{2,10})\s+project\b", text):
        return m.group("abbr")
    m = re.search(r"\bfor\s+(?P<ent>(?:[A-Z][A-Za-z&]+\s+){1,8}(?:Board|Authority|Corporation|Limited|Ltd\.?|Department|"
                  r"Council|Commission|Nigam|Mandal|Railways?|Company))\s*(?:\((?P<abbr>[A-Z]{2,10})\))?", text)
    if m:
        return clean_entity(m.group("ent") + (f" ({m.group('abbr')})" if m.group("abbr") else ""))
    return None


RECIPIENT_RE = re.compile(
    r"(?P<ent>(?:[A-Z][\w&.\-]*\s+){1,10}(?:Limited|Ltd\.?|Private\s+Limited|Pvt\.?\s+Ltd\.?|LLP|Inc\.?|LLC|GmbH|"
    r"B\.?V\.?|S\.?A\.?|Pte\.?\s+Ltd\.?|FZE|FZCO|W\.?L\.?L\.?|JV|Consortium))\s*,?\s*(?:\(\s*[\"']?\w+[\"']?\s*\)\s*,?\s*)?"
    r"(?:a\s+|an\s+|the\s+)?(?:wholly[\s-]owned\s+|step[\s-]down\s+|material\s+|indian\s+|overseas\s+|foreign\s+)*"
    r"(?:subsidiary|joint\s+venture|jv|associate|arm|unit)\b",
    re.I,
)
SUBSIDIARY_RECEIVED_RE = re.compile(
    r"(?:wholly[\s-]owned\s+|step[\s-]down\s+|material\s+)*subsidiar(?:y|ies)\b[^.;]{0,120}?\b(?:has|have)\s+"
    r"(?:\w+\s+)?(?:received|bagged|secured|won|been\s+awarded)",
    re.I,
)
JV_SHARE_RE = re.compile(
    r"(?:share\s+of\s+(?:the\s+)?(?:company|[A-Z][\w&]+)\s+(?:in\s+the\s+(?:jv|joint\s+venture|consortium)\s+)?(?:is|being|of)\s+"
    r"(?P<pct>\d{1,3}(?:\.\d+)?)\s?%|(?P<pct2>\d{1,3}(?:\.\d+)?)\s?%\s+(?:share|stake)\s+(?:of\s+the\s+company\s+)?in\s+the\s+(?:jv|joint\s+venture|consortium))",
    re.I,
)
