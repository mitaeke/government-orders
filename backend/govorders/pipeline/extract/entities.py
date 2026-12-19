"""Awarder (and end-client / recipient) extraction from narrative text.

Spans are cut with deterministic boundary rules: an awarder name starts after a trigger
("received … from", "declared L1 by", "<X> has awarded …") and ends at the first boundary
token (" for ", " worth ", " valued ", ",", "(" …).  Appositives that follow the name
("…, a Government of India Enterprise") are kept separately as *class hints*.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from govorders.util.names import acronym, norm_name

ORDER_NOUN = (
    r"(?:(?:new|repeat|additional|large|major|significant|prestigious|export|domestic|international|"
    r"work|purchase|supply|service|services|EPC|turnkey|O&M|AMC|framework|rate|maintenance)\s+)*"
    r"(?:orders?|contracts?|LoAs?|LOAs?|LoIs?|LOIs?|NOAs?|letters?\s+of\s+(?:award|intent|indent|acceptance|engagement)"
    r"(?:\s*\((?:LoA|LOA|LoI|LOI|NOA)\))?|work\s+orders?|purchase\s+orders?|POs?|mandates?|projects?|tenders?|"
    r"agreements?|assignments?|award|engagement|notification\s+of\s+award)"
)

# whole verb forms only: "secur\w*" also matched "Security", "receiv\w*" "receivables", "bag\w*" "baggage"
RECEIVE_VERB = (r"(?:receiv(?:e|es|ed|ing)|reciev(?:e|es|ed|ing)|recived|bag(?:s|ged|ging)?|secur(?:e|es|ed|ing)|won|wins?|winning|obtain(?:s|ed|ing)?|"
                r"grab(?:s|bed|bing)?|clinch(?:es|ed|ing)?|been\s+awarded|been\s+issued|been\s+given|been\s+placed|got|gets|"
                r"accept(?:s|ed|ing|ance)?)")

# Tokens that end an awarder span (case-insensitive, matched at word boundaries).
BOUNDARY = re.compile(
    r"\s+(?:for|worth|valued|valuing|amounting|aggregating|totalling|totaling|of\s+(?:Rs|INR|₹|USD|approx|value|worth)|"
    r"towards|vide|via|under|dated|dt\.?|on\s+(?:\d|account)|in\s+(?:respect|the\s+state|connection|relation|terms)|"
    r"at\s+(?:a|an|the)\b|to\s+(?:the\s+)?(?:company|supply|execute|design|provide|undertake|carry|set|build|develop|construct)|"
    r"which|who|that|having|with\s+(?:a|an|the)\s+(?:value|contract|order|total)|through|by\s+way|amounting|"
    r"under\s+(?:the|its)|wherein|whereby|as\s+(?:per|part)|including|inclusive|exclusive|excluding|bearing|"
    r"pursuant|in\s+accordance|subject\s+to|against|regarding|related|relating|concerning|issued|having|"
    r"approx\w*|appx|respected\s+(?:sir|madam|sirs)|dear\s+(?:sir|madam|sirs)|sir\s*/\s*madam|kind(?:ly)?\s+attn)\b"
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
    r"\b(government|govt\.?|ministry|ministries|psu|psus|public[\s-]+sector|maharatna|navratna|miniratna|"
    r"cpse|cpses|central\s+public|state[\s-]owned|state\s+government|central\s+government|government\s+of\s+india|"
    r"goi|union\s+of\s+india|statutory|municipal|corporation\s+of|nigam|railways?|defence|"
    r"indian\s+army|indian\s+navy|indian\s+air\s+force|armed\s+forces|police|commissionerate|"
    r"public\s+undertaking|government\s+undertaking|govt\.?\s+undertaking|government\s+enterprise|"
    r"psu\s+bank|public\s+sector\s+bank|sovereign|state\s+utility|discom|transco|genco|power\s+utilit)\w*\b",
    re.I,
)
# Weak hints ("Department", "Board", "Authority") count only when the name is not a company name.
GOVT_WEAK_HINT_RE = re.compile(r"\b(department|board|authority|directorate|commission|council|mandal|samiti|parishad)\b", re.I)
COMPANY_SUFFIX_RE = re.compile(
    r"\b(limited|ltd\.?|pvt\.?|private|llp|inc\.?|llc|plc|gmbh|ag|s\.?a\.?|b\.?v\.?|pte|fze|fzco|w\.?l\.?l\.?|"
    r"corporation|corp\.?|company|co\.|bank|industries|enterprises)\b",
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


# Words that table cells break in two when a name wraps ("Governme nt of Andhra Pradesh", "Corporatio n"): rejoined.
_SPLIT_WORDS = (
    "government", "corporation", "limited", "private", "development", "department", "authority", "infrastructure",
    "municipal", "international", "engineering", "construction", "electricity", "distribution", "transmission",
    "organisation", "organization", "administration", "directorate", "commissioner", "maharashtra", "telangana",
    "karnataka", "rajasthan", "gujarat", "uttarakhand", "chhattisgarh", "jharkhand", "pradesh",
    "railway", "railways", "industries", "industrial", "projects", "technologies", "technology", "solutions",
    "services", "systems", "energy", "renewable", "highways", "national", "kalyan", "nigam", "vidyut", "company",
)
_SPLIT_WORD_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w[:i]) + " " + re.escape(w[i:]) for w in _SPLIT_WORDS
                        for i in range(1, len(w)) if min(i, len(w) - i) >= 1 and not (i == 1 and w[1:] in _SPLIT_WORDS))
    + r")\b", re.I)
# words run together without spaces ("MinistryOfExternalAffairs")
_GLUED_RE = re.compile(r"\b(?:[A-Z][a-z]+){3,}\b")
_SMALL_WORDS = {"Of": "of", "And": "and", "The": "the", "For": "for", "In": "in", "On": "on", "To": "to", "At": "at"}


# a capital letter set apart from the rest of its word ("R eliance Industries"), not "A Kumar" or "B and C"; "A"
# and "I" are words of their own ("A banking institution in India" describes a buyer it does not name)
_LONE_INITIAL_RE = re.compile(r"\b([B-HJ-Z]) (?!(?:and|the|of|ltd|limited|private|pvt|for|to|in|at|on|by|or)\b)"
                              r"([a-z]{3,})\b")


def repair_name(name: str) -> str:
    """Undo layout damage in a name: a word broken across a cell line ("Governme nt", "K ALYAN", "R eliance"), or
    words run together ("MinistryOfExternalAffairs")."""
    t = _SPLIT_WORD_RE.sub(lambda m: m.group(0).replace(" ", ""), name or "")
    t = _LONE_INITIAL_RE.sub(r"\1\2", t)

    def unglue(m: re.Match) -> str:
        parts = re.findall(r"[A-Z][a-z]+", m.group(0))
        if len(parts) < 4 and not any(p in _SMALL_WORDS for p in parts[1:]):
            return m.group(0)  # a brand ("MakeMyTrip"), not words run together
        return " ".join([parts[0], *(_SMALL_WORDS.get(p, p) for p in parts[1:])])
    return _GLUED_RE.sub(unglue, t)


def clean_entity(text: str) -> str:
    t = re.sub(r"\s+", " ", text or "").strip(" .,:;-–\"'")
    t = re.sub(r"^(?:m/s\.?|messrs\.?|m/s)\s*", "", t, flags=re.I)
    t = re.sub(r"^(?:the\s+)(?=[A-Z])", "", t)
    t = re.sub(r"\s*\(\s*(?:the\s+)?[\"']?(?:client|customer|employer|purchaser|buyer|owner|authority)[\"']?\s*\)\s*$", "", t, flags=re.I)
    return repair_name(t.strip(" .,:;-–\"'"))


ACRONYM_PAREN_RE = re.compile(r"^\s*\(\s*([A-Z][A-Za-z0-9&.\-]{1,14})\s*\)")
DESCRIPTIVE_RE = re.compile(
    r"(enterprise|undertaking|company|psu|government|govt|ministry|corporation|subsidiary|maharatna|navratna|miniratna|"
    r"entity|organisation|organization|body|authority|unit|public sector|state|central|jv|joint venture|owned)",
    re.I,
)


def _cut(text: str, start: int, masked: str | None = None) -> tuple[str, int, str]:
    """Cut an entity span starting at ``start``; returns (span, end, appositive).

    A following acronym in brackets ("… Ltd (BIAL)") stays part of the name; a descriptive
    bracket or comma appositive ("(A wholly owned subsidiary of REC Limited)", ", a Government
    of India Enterprise") is returned separately as a class hint.  ``masked`` (the text with
    abbreviation periods masked, same length) decides where the span ends, so "M/s. Pune
    Municipal Corporation" is not cut at "M/s.".
    """
    rest = (masked if masked is not None else text)[start:start + 260]
    m = BOUNDARY.search(rest)
    end = start + (m.start() if m else len(rest))
    span = text[start:end]
    appositive = ""
    if m and m.group(0).strip().startswith("("):
        am = ACRONYM_PAREN_RE.match(text[end:end + 20])
        if am:
            span = span + " (" + am.group(1) + ")"
            end = end + am.end()
            after = text[end:end + 200]
            dm = re.match(r"\s*\(([^()]{3,150})\)", after)
            if dm and DESCRIPTIVE_RE.search(dm.group(1)):
                appositive = dm.group(1)
        else:
            dm = re.match(r"\s*\(([^()]{3,150})\)", text[end:end + 200])
            if dm and DESCRIPTIVE_RE.search(dm.group(1)):
                appositive = dm.group(1)
    elif m and m.group(0).strip().startswith(","):
        tail = text[end + 1:end + 160]
        am = re.match(r"\s*((?:a|an|the)\s+[^,.;()]{3,120}?)(?:,|\.|;|\(|\s+for\s|\s+worth\s|$)", tail, re.I)
        if am and DESCRIPTIVE_RE.search(am.group(1)):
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


_ABBREV_RE = re.compile(
    r"\b(?:Rs|No|Nos|Ltd|Pvt|Co|Crs?|approx|Approx|Mr|Ms|Mrs|Dr|St|Govt|Dept|viz|Sr|Jr|Inc|Corp|Bros|Engg|Intl|Admn|"
    r"Dy|Asst|Addl|Jt|Exe|Div|Dist|Hon|Ld|w\.e\.f|i\.e|e\.g|etc|U\.S|U\.K|M/s|Messrs|Smt|Shri)\.")


def _mask_abbrev_periods(text: str) -> str:
    """Replace periods that do not end a sentence ("Rs. 320 Crs.", "₹767.54", "Pvt. Ltd.") with '·'
    (same length, so match positions map back to the original text)."""
    t = re.sub(r"(?<=\d)\.(?=\d)", "·", text)
    t = _ABBREV_RE.sub(lambda m: m.group(0)[:-1] + "·", t)
    t = re.sub(r"\b([A-Z])\.(?=\s?[A-Z]\.)", r"\1·", t)  # initials "H.G. Infra", "L.T."
    t = re.sub(r"(?<=\b[A-Z])\.(?=\s?[A-Z][a-z])", "·", t)
    return t


# "from <place> to <place>" (a road or river stretch, a route): " to " before a capitalised word, inside the span
_ROUTE_RE = re.compile(r"\s(?-i:to)\s+(?-i:[A-Z])")


def find_awarders(text: str) -> list[EntityMention]:
    out: list[EntityMention] = []
    if not text:
        return out
    masked = _mask_abbrev_periods(text)
    for name, rx in TRIGGERS:
        for m in rx.finditer(masked):
            span, end, appo = _cut(text, m.end(), masked)
            if name in ("from", "order_from") and _ROUTE_RE.search(span):
                continue  # "development of Mula river from Wakad bypass to Sangvi Bridge": a stretch, not a buyer
            ent = finish_name(clean_entity(span))
            if _plausible_entity(ent):
                out.append(EntityMention(ent, m.end(), end, name, appo, _sentence(text, m.start())))
    for m in ACTIVE_RE.finditer(masked):
        raw = text[m.start("ent"):m.end("ent")]
        # keep the tail after the last sentence/clause start
        raw = re.split(r"(?:\.\s|;|\bthat\b|\bwhich\b|\bthe\s+company\b)", raw, flags=re.I)[-1]
        ent = finish_name(clean_entity(raw))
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


_LABEL_WORDS_RE = re.compile(
    r"\b(?:domestic\s*/\s*international|nature\s+of|whether|significant\s+terms|broad\s+consideration|time\s+period|"
    r"name\s+of\s+the\s+entity|particulars|annexure)\b|\|",
    re.I,
)
_MONTH_RE = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|"
    r"nov(?:ember)?|dec(?:ember)?)\b\.?\s*(?:\d|,)|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)",
    re.I,
)


def _plausible_entity(ent: str) -> bool:
    if not ent or len(ent) < 2 or len(ent) > 160:
        return False
    if LISTED_SELF_RE.match(ent) or _STOP_ENTITIES.match(ent):
        return False
    if not re.search(r"[A-Za-z]{2}", ent):
        return False
    if _LABEL_WORDS_RE.search(ent) or _MONTH_RE.search(ent) or re.search(r"\bdate\b|\bCIN\b|\bL\d{5}[A-Z]{2}", ent, re.I):
        return False
    words = ent.split()
    if len(words) > 22:
        return False
    if len(words) == 1 and ent[:1].islower():
        return False  # "material", "regulatory"
    # "the authority", "the said party": no proper token and not a generic descriptor
    return is_generic_descriptor(ent) or any(_is_proper_token(w) for w in words)


# ---------------------------------------------------------------------------------------------
# Generic descriptors ("a leading EPC company") vs names
# ---------------------------------------------------------------------------------------------

_DETERMINER_START_RE = re.compile(
    r"^(?:(?:a|an)(?=\s+[A-Za-z])(?!\s+(?-i:[A-Z])(?:\s|$))|one\s+of(?:\s+(?:the|its|our|india'?s|india’s))?|some|two|three|several|multiple|various|certain|"
    r"(?:india|india'?s|india’s)\s+(?:leading|largest|top|biggest|premier|major)|leading|reputed|reputable|renowned|"
    r"prominent|esteemed|prestigious|marquee|well[\s-]known|top|large|major|big|premier|existing|repeat|new|"
    r"another|other)\b",
    re.I,
)
GENERIC_WORDS = {
    "entity", "entities", "company", "companies", "client", "clients", "customer", "customers", "party", "parties",
    "player", "players", "firm", "firms", "group", "organisation", "organization", "corporate", "corporates",
    "contractor", "contractors", "developer", "developers", "manufacturer", "manufacturers", "oem", "oems",
    "epc", "ipp", "ipps", "mnc", "psu", "psus", "cpse", "fmcg", "it", "ites", "ndt", "bfsi", "o&m", "t&d",
    "private", "public", "sector", "domestic", "international", "overseas", "foreign", "global", "multinational",
    "listed", "unlisted", "indian", "india", "leading", "reputed", "renowned", "prominent", "large", "major",
    "maharatna", "navratna", "miniratna", "intermittent", "independent", "power", "producer", "producers",
    "provider", "providers", "service", "services", "industry", "industries", "business", "house", "conglomerate",
    "infrastructure", "construction", "government", "govt", "undertaking", "enterprise", "body", "agency",
    "and", "of", "the", "a", "an", "in", "for", "&", "/", "-", "based", "middle", "east", "eastern", "gulf",
    # a sector named as the buyer: "Private Sector Engineering Company", "Renewable Energy Company"
    "engineering", "electrical", "electricals", "automotive", "automobile", "steel", "cement", "chemical",
    "chemicals", "textile", "textiles", "logistics", "mining", "solar", "renewable", "renewables", "energy",
}


def _is_proper_token(w: str) -> bool:
    t = w.strip("()[],.;:'\"’")
    if not t or not t[0].isalpha():
        return False
    if t.lower() in GENERIC_WORDS:
        return False
    return t[0].isupper()


ROLE_NOUNS = {
    "developer", "developers", "company", "companies", "player", "players", "manufacturer", "manufacturers", "provider",
    "providers", "supplier", "suppliers", "contractor", "contractors", "customer", "customers", "client", "clients",
    "entity", "entities", "firm", "firms", "agency", "agencies", "utility", "utilities", "operator", "operators",
    "producer", "producers", "trader", "traders", "dealer", "dealers", "distributor", "distributors", "exporter",
    "importer", "integrator", "integrators", "organisation", "organization", "group", "conglomerate", "major", "oem",
    "body", "institution", "undertaking", "house", "brand", "retailer", "chain", "bank", "lender", "insurer",
}
_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:limited|ltd|llp|llc|inc|plc|gmbh|pte|fze|fzco|w\.?l\.?l|s\.?a|b\.?v|ag|corporation|corp|co\.)\b\.?", re.I)
_DESCRIPTOR_RULES = (
    re.compile(r"^(?:[\w&.\-]+\s+){0,3}?[\w&.\-]+[\s-]based\b", re.I),  # "Ahmedabad based …", "US-based …"
    re.compile(r"\b(?:sector|industry|segment|market|space|domain|vertical)s?$", re.I),  # "Indian Defence Sector"
    re.compile(r"\b(?:body|entity|organi[sz]ation|agency|institution|undertaking|authority|department|enterprise|"
               r"company)\s+(?:under|of|owned\s+by|controlled\s+by)\s+(?:the\s+|a\s+)?(?:state|central|union|"
               r"government|govt)\b", re.I),  # "Autonomous body under State Government"
    # "Public-Sector Oil Marketing Company", "State-owned power utility": who owns it, not who it is
    re.compile(r"^(?:public[\s-]+sector|state[\s-]+owned|government[\s-]+owned|govt\.?[\s-]+owned|central[\s-]+psu|psu|"
               r"cpse)\s+(?:[A-Za-z&]+[\s-]+){0,3}(?:company|companies|undertaking|enterprise|entity|utility|"
               r"utilities|corporation|bank|refiner(?:y|ies)|omc)s?$", re.I),
    # "Canadian Company's Indian counterpart", "a European OEM's Indian subsidiary": a relation, not a name
    re.compile(r"\b(?:company|companies|client|customer|oem|group|firm|player)['’]s?\s+(?:[\w-]+\s+){0,2}"
               r"(?:counterpart|subsidiary|arm|affiliate|unit|entity|partner)\b", re.I),
)
_LEGAL_ONLY_RE = re.compile(r"^(?:(?:private|public|pvt\.?|limited|ltd\.?|company|co\.?|llp|corporation|corp\.?|"
                            r"incorporated|inc\.?)\s*)+$", re.I)


# adjectives that also begin names: "New Mangalore Port Authority", "New Delhi Municipal Council", "Major Port …"
_NAME_ADJECTIVES = {"new", "top", "large", "major", "big", "premier"}


def _names_after_adjective(t: str, m: re.Match) -> bool:
    """A capitalised name-beginning adjective followed by a capitalised, non-generic word starts a name."""
    word = m.group(0)
    if word.lower() not in _NAME_ADJECTIVES or not word[:1].isupper():
        return False
    nxt = t[m.end():].split()
    return bool(nxt) and nxt[0][:1].isupper() and nxt[0].strip("()[],.;:'\"’").lower() not in GENERIC_WORDS


def is_generic_descriptor(name: str) -> bool:
    """True for descriptions that do not identify the awarder: 'Private Entity', 'EPC Company',
    'a leading renewable energy player', 'one of the Maharatna Companies', 'AI foundation model
    developer', 'Ahmedabad based … traders', 'Indian Defence Sector', 'Autonomous body under State
    Government', 'Private Limited Company'."""
    t = re.sub(r"\s+", " ", (name or "")).strip(" .,:;-–\"'")
    t = re.sub(r"\bo\s+f\b", "of", t)  # OCR letter spacing "one o f"
    if not t:
        return False
    dm = _DETERMINER_START_RE.match(t)
    if (dm and not _names_after_adjective(t, dm)) or _LEGAL_ONLY_RE.match(t):
        return True
    if any(rx.search(t) for rx in _DESCRIPTOR_RULES) and not _LEGAL_SUFFIX_RE.search(t):
        return True
    words = [w for w in re.split(r"[\s/]+", t) if w]
    # every token generic, or lower-case (proper names are capitalised)
    if all((w.strip("()[],.;:'\"’").lower() in GENERIC_WORDS) or not w[:1].isupper() for w in words):
        return True
    # a role noun described in lower-case words: "AI foundation model developer"
    last = words[-1].strip("()[],.;:'\"’").lower()
    lower_words = sum(1 for w in words[:-1] if w[:1].islower())
    return last in ROLE_NOUNS and lower_words >= 2 and not _LEGAL_SUFFIX_RE.search(t)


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
    elif GOVT_WEAK_HINT_RE.search(text) and not COMPANY_SUFFIX_RE.search(text):
        h.govt = True
        h.reasons.append(f"govt_weak:{GOVT_WEAK_HINT_RE.search(text).group(0)}")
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


END_CLIENT_PATTERNS = [
    re.compile(r"\bwith\s+(?:the\s+)?(?P<ent>[A-Z][\w&.'’\- ]{2,80}?)\s+(?:being|as)\s+the\s+(?:end|ultimate|final)\s+(?:customer|client|user)"),
    re.compile(r"\b(?:end|ultimate|final)[\s-](?:customer|client|user)\s*(?:is|:|-|being)?\s*(?:the\s+)?(?P<ent>[A-Z][\w&.'’\- ]{2,80}?)(?:\s*\(|[,.;]|$)"),
    re.compile(r"\bclient\s+organi[sz]ation\s*[:\-]\s*(?P<ent>[A-Z][\w&.'’\- ]{2,80}?(?:\s*\([A-Z]{2,10}\))?)(?:[,.;]|$)"),
    re.compile(r"\bfor\s+(?:an?\s+|the\s+)?(?P<ent>[A-Z]{2,10})\s+project\b"),
    re.compile(r"\b(?:project|work|contract)s?\s+(?:of|from|awarded\s+by)\s+(?:the\s+)?(?P<ent>(?:[A-Z][A-Za-z&.]+\s+){0,6}(?:Railways?|Zone|Authority|Board|"
               r"Corporation|Nigam|Department|Ministry|Council|Commission|Limited|Ltd\.?)(?:\s*\([A-Z]{2,10}\))?)"),
]


def find_end_client(text: str) -> str | None:
    """For sub-contracts: '… with Indian Navy being the end customer', 'Client Organisation: JNV',
    '… for an NHAI project', '… EPC contract from South Coast Railway Zone'."""
    for rx in END_CLIENT_PATTERNS:
        m = rx.search(text or "")
        if m:
            ent = clean_entity(m.group("ent"))
            if _plausible_entity(ent) and not is_generic_descriptor(ent):
                return ent
    m = re.search(r"\bfor\s+(?P<ent>(?:[A-Z][A-Za-z&]+\s+){1,8}(?:Board|Authority|Corporation|Limited|Ltd\.?|Department|"
                  r"Council|Commission|Nigam|Mandal|Railways?|Company))\s*(?:\((?P<abbr>[A-Z]{2,10})\))?", text or "")
    if m:
        return clean_entity(m.group("ent") + (f" ({m.group('abbr')})" if m.group("abbr") else ""))
    return None


# ---------------------------------------------------------------------------------------------
# Annexure awarder cell
# ---------------------------------------------------------------------------------------------

EXPLICIT_UNDISCLOSED_RE = re.compile(
    r"\b(not\s+(?:being\s+)?disclos\w*|undisclosed|confidential\w*|cannot\s+(?:be\s+)?disclos\w*|can\s?not\s+disclos\w*|"
    r"not\s+at\s+liberty|withheld|non.?disclosure|commercially\s+sensitive|not\s+(?:be\s+)?(?:revealed|named)|"
    r"(?:name|identity)\s+(?:of\s+the\s+\w+\s+)?(?:is\s+)?(?:not\s+(?:being\s+)?(?:disclosed|revealed|mentioned)|confidential))\b|"
    r"^\s*(?:n\.?\s?a\.?|nil|-+|–)\s*$",
    re.I,
)
_ADDRESS_TAIL_RE = re.compile(
    r"\b(?:road|marg|street|floor|building|bhawan|bhavan|tower|nagar|sector[\s-]\d|plot|complex|estate|lane|"
    r"near|opp\.?|p\.?\s?o\.?|dist\.?|district|pin|\d{3}\s?\d{3})\b",
    re.I,
)
_WORK_NOUN_RE = re.compile(r"^(?:epc|o&m|the\s+)?\s*(?:contract|work|works|project|supply|order|tender|package|scope)s?\b", re.I)
_COMPLETE_HEAD_RE = re.compile(
    r"\b(?:limited|ltd\.?|pvt\.?\s*ltd\.?|llp|inc\.?|llc|plc|gmbh|corporation|corp\.?|company|bank|railways?|board|"
    r"authority|nigam|mandal|council|commission|ministry|department|directorate|engineer|officer|manager|commissioner|"
    r"director|division|office|circle|station|depot|zone|police|samiti|parishad|panchayat|university|institute|"
    r"hospital|trust|society|agency|centre|center|"
    r"q\.?p\.?s\.?c|q\.?s\.?c|saog|saoc|pjsc|k\.?s\.?c|b\.?s\.?c|w\.?l\.?l|fz-?llc|fze|fzco|spc|s\.?a\.?|n\.?v\.?|b\.?v\.?|ag|"
    r"pte|pty|sdn\.?\s+bhd|bhd|jsc|s\.?p\.?a|sarl|s\.?a\.?s|oy|ab|as|a/s|kk|co\.?)\.?(?:\s*\([A-Z][A-Za-z0-9&.\-]{1,14}\))?$",
    re.I,
)
_KEEP_AFTER_COMMA_RE = re.compile(r"^\s*(?:government|govt\.?|ministry|department|directorate|a\s+government|state\s+of)\b", re.I)


@dataclass
class AwarderCell:
    name: str | None = None  # the awarder's own name (head), when it is named
    unit: str = ""  # trailing unit / office / address ("Koradi Thermal Power Station", "Mumbai")
    appositives: list[str] = field(default_factory=list)  # "(A Government of India Enterprise)"
    end_client: str | None = None
    undisclosed: bool = False
    generic: bool = False
    descriptor: str = ""
    raw: str = ""
    cin: str | None = None  # Indian company identification number found in the cell
    multiple: bool = False  # another organisation follows the name ("… Overseas Limited Ayush International")


CIN_RE = re.compile(r"\b(?P<cin>[LU]\d{5}[A-Z]{2}\d{4}(?:PLC|PTC|GOI|SGC|FLC|FTC|GAP|GAT|NPL|ULL|ULT|OPC|NPL)\d{6})\b")
def clean_cin(value: object) -> str | None:
    """A CIN typed into a form field, or None ("NA", "Not disclosed", an LEI or other registration number)."""
    t = re.sub(r"\s+", "", str(value or "")).upper()
    return t if CIN_RE.fullmatch(t) else None


_CIN_LABEL_RE = re.compile(r"[\s,;(]*\b(?:CIN|Corporate\s+Identity\s+Number)\s*(?:No\.?|Number)?\s*[:\-]?\s*$", re.I)
_STRONG_SUFFIX_RE = re.compile(
    r"\b(?:(?:private|pvt\.?)\s+)?(?:limited|ltd\.?)(?![\w])|\b(?:llp|llc|inc\.|plc|gmbh|pte\.?\s+ltd\.?|fzco|fze|w\.l\.l\.?)(?![\w])",
    re.I)
_KEEP_TAIL_RE = re.compile(r"^(?:jv|j\.v\.|consortium|&|and\s+[A-Z]|\(\s*(?:india|jv|[A-Z]{2,12})\s*\))", re.I)
_DROP_TAIL_RE = re.compile(
    r"^(?:approx\w*\.?|about|around|only|etc\.?|respected\b|dear\b|sir\b|madam\b|kind\s+attn|"
    r"vide\b|dated\b|dt\.?\b|having\b|with\b|through\b|under\b|towards\b|on\s+behalf\b|being\b|which\b|who\b)",
    re.I)
_CONNECTOR_TAIL_RE = re.compile(r"^(?:for|at|in|from|of|to)\b", re.I)
_UNIT_HEAD_RE = re.compile(
    r"^(?:[\w&.\-]+\s+){0,4}(?:division|sub[\s-]?division|office|depot|circle|workshop|shop|section|branch|cell|wing|"
    r"plant|works|unit)$", re.I)
_OFFICE_OF_RE = re.compile(r"^office\s+of\s+(?:the\s+)?\S", re.I)  # "Office of the PCMM", "Office of the Chief Engineer"
# an officer's designation alone ("The Superintending Engineer", "Executive Engineer"): the office follows it
_OFFICER_HEAD_RE = re.compile(
    r"^(?:the\s+)?(?:(?:executive|superintending|chief|assistant|asst\.?|deputy|dy\.?|additional|addl\.?|junior|senior|"
    r"divisional|general|principal|district|project)\s+)*(?:engineer(?:[\s-]in[\s-]chief)?|manager|officer|director|"
    r"commissioner|secretary|collector|controller)$", re.I)
# a place, then the kind of body it names: "Navi Mumbai, Municipal Corporation, C.B.D. Belapur"
_BODY_OF_PLACE_RE = re.compile(
    r"^(?:municipal\s+(?:corporation|council|committee)|nagar\s+(?:nigam|palika|panchayat|parishad)|"
    r"(?:metropolitan\s+(?:region\s+)?)?development\s+authority|zil?la\s+(?:parishad|panchayat)|cantonment\s+board|"
    r"smart\s+city(?:\s+limited)?|port\s+(?:trust|authority))$", re.I)
# a cell that describes the customers instead of naming one ("In the state of Telangana household")
_DESCRIBES_RE = re.compile(r"^(?:in|at|across|within|throughout)\s+(?:the\s+|various\s+|several\s+|multiple\s+)?\w", re.I)
# a tail after a complete name that is itself a business name, not an office or address of the first
_ORG_TAIL_RE = re.compile(
    r"\b(?:international|industries|enterprises?|exports?|imports?|traders?|trading|overseas|foods?|agro|pharma\w*|"
    r"technolog(?:y|ies)|solutions|infra\w*|corporation|company|group|associates|brothers|holdings|ventures|"
    r"textiles|chemicals|systems|constructions?|builders|developers|engineers|logistics|impex)\s*\.?$", re.I)
_UNIT_WORD_RE = re.compile(
    r"\b(?:division|sub[\s-]?division|office|depot|circle|workshop|section|branch|wing|plant|works|unit|station|"
    r"zone|region|project|site|yard|directorate|headquarters|hq|camp|cantonment|department|dept)\b", re.I)
_QUAL_TAIL_RE = re.compile(r"[\s,;(]*(?:approx(?:imately|\.)?|appx\.?|etc\.?|only)\s*\)?\s*$", re.I)


def _sanitise(t: str) -> str:
    t = re.sub(r"[~^*#•§¶|]+", " ", t)
    t = t.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    t = re.sub(r"\(\s*[\"']+\s*([A-Za-z][A-Za-z0-9&.\-]{1,14})\s*[\"']*\s*\)", r"(\1)", t)  # ("SIPL") → (SIPL)
    t = re.sub(r"\[\s*[\"']*\s*([A-Za-z][A-Za-z0-9&.\-]{1,14})\s*[\"']*\s*[\])]", r"(\1)", t)  # ["SIPL") → (SIPL)
    if t.count('"') % 2 == 1:
        t = t.replace('"', " ")
    t = _balance_brackets(t)
    return re.sub(r"\s+", " ", t).strip()


def _balance_brackets(t: str) -> str:
    """Drop ')' without a matching '(' and '(' that is never closed."""
    keep = [True] * len(t)
    depth_stack: list[int] = []
    for i, ch in enumerate(t):
        if ch == "(":
            depth_stack.append(i)
        elif ch == ")":
            if depth_stack:
                depth_stack.pop()
            else:
                keep[i] = False
    for i in depth_stack:
        keep[i] = False
    return "".join(ch if k else " " for ch, k in zip(t, keep, strict=True))


def _split_legal_tail(head: str) -> tuple[str, str, bool]:
    """'GETCO LIMITED Sardar Patel Vidyut Bhavan' → ('GETCO LIMITED', 'Sardar Patel Vidyut Bhavan', False);
    'X Pvt Ltd for Goodearth …' → ('X Pvt Ltd', '', True) (a project, not a unit);  'X Limited approx' → ('X Limited', '', True)."""
    m = _STRONG_SUFFIX_RE.search(head)
    if not m:
        return head, "", False
    end = m.end()
    tail = head[end:]
    am = re.match(r"\s*\(([A-Za-z][A-Za-z0-9&.\-]{1,14})\)", tail)  # keep "(BIAL)", "(India)"
    if am:
        end += am.end()
        tail = head[end:]
    t = tail.strip(" ,;:-–.")
    if not t or _KEEP_TAIL_RE.match(t):
        return head, "", False
    if _DROP_TAIL_RE.match(t):
        return head[:end].strip(), "", True
    if _CONNECTOR_TAIL_RE.match(t):
        return head[:end].strip(), "", True
    if t[:1].isupper() or t[:1].isdigit():
        return head[:end].strip(), t, False
    return head[:end].strip(), "", True


_ORG_END_RE = re.compile(rf"(?:{_STRONG_SUFFIX_RE.pattern})\s*(?:\([^()]{{1,24}}\))?\s*\.?$", re.I)
_JV_END_RE = re.compile(r"(?:\(\s*j\.?v\.?\s*\)|\bj\.?v\.?|\bjoint\s+venture|\bconsortium)\s*\.?$", re.I)


def _org_name(name: str) -> bool:
    """A complete company name: capitalised, ending in a legal form, with words before it."""
    if not (name[:1].isupper() or name[:1].isdigit()) or len(name) > 120 or not _ORG_END_RE.search(name):
        return False
    head = _STRONG_SUFFIX_RE.sub(" ", re.sub(r"\([^()]*\)", " ", name))
    return bool(re.search(r"[A-Za-z]{2}", head)) and _plausible_entity(name)


def entity_list(text: str | None) -> list[str] | None:
    """Two or more complete company names in one awarder field ("Adaniconnex Private Limited,Digital Edge DC
    (India) Pvt Ltd,Cochin Shipyard Limited"; "X Limited and Y Limited"): the names; otherwise None.
    Every part must be a capitalised name ending in a legal form, so "Larsen & Toubro Limited", "GMMCO
    Limited, Survey No 17, …", "Adani Infra (India) Limited, a subsidiary of …" and a joint venture
    ("X Limited & Y Private Limited (JV)") are not lists."""
    t = re.sub(r"\s+", " ", text or "").strip(" ,;.")
    if not t or _JV_END_RE.search(t):
        return None
    stash: list[str] = []

    def keep(m: re.Match) -> str:
        stash.append(m.group(0))
        return f"\x00{len(stash) - 1}\x00"

    def restore(x: str) -> str:
        return re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], x)

    masked = re.sub(r"\([^()]*\)", keep, t)
    segs: list[str] = []
    for piece in re.split(r"\s*[,;]\s*", masked):
        start = 0
        for m in re.finditer(r"\s+(?:and|&)\s+", piece, re.I):
            if _ORG_END_RE.search(restore(piece[start:m.start()])):  # "and" after a complete name only
                segs.append(piece[start:m.start()])
                start = m.end()
        segs.append(piece[start:])
    names = [re.sub(r"^(?:m/s\.?|messrs\.?)\s*", "", restore(x).strip(" .:-"), flags=re.I) for x in segs]
    names = [n for n in names if n]
    if len(names) < 2 or not all(_org_name(n) for n in names):
        return None
    if len({norm_name(n) for n in names}) < len(names):
        return None  # the same name twice
    return names


_MASK_RE = re.compile(r"^[\s*#xX•.\-]*[*#xX•]{2,}[\s*#xX•.\-]*$")


def _is_place(text: str) -> bool:
    from govorders.pipeline.resolve.geo import gazetteer

    return gazetteer().is_place(text)


def parse_awarder_cell(cell: str) -> AwarderCell:
    out = AwarderCell(raw=cell or "")
    t = re.sub(r"\s+", " ", cell or "").strip()
    if _MASK_RE.match(t) and not re.search(r"[A-Za-z]{2}", t.replace("x", "").replace("X", "")):
        out.undisclosed = True  # "***", "XXXX": the name is masked on purpose
        out.descriptor = f"masked ({t[:20]})"
        return out
    cm = CIN_RE.search(t)
    if cm:
        out.cin = cm.group("cin")
        t = (_CIN_LABEL_RE.sub("", t[:cm.start()]) + " " + t[cm.end():]).strip(" ,;:-")
    t = _sanitise(t)
    t = re.sub(r"^(?:m/s\.?|messrs\.?)\s*", "", t, flags=re.I)
    t = re.sub(r"^(?:(?:the\s+)?(?:company\s+has\s+)?(?:received|bagged|secured)\s+(?:an?\s+|the\s+)?(?:\w+\s+){0,2}?"
               r"(?:order|contract|loa|loi|work\s+order|purchase\s+order)s?\s+from|(?:order|contract)s?\s+received\s+from|from)\s+",
               "", t, flags=re.I)
    if not t:
        return out
    if _DESCRIBES_RE.match(t):
        out.undisclosed = True  # "In the state of Telangana household": who the customers are, not a name
        out.descriptor = t[:200]
        return out
    if EXPLICIT_UNDISCLOSED_RE.search(t):
        out.undisclosed = True
        out.descriptor = t[:200]
        out.end_client = find_end_client(t)
        return out
    # end client after "- Client Organisation:" / "for execution of … from X"
    main = t
    m = re.search(r"\s+[-–]\s+(?:client\s+organi[sz]ation|end\s+(?:client|customer|user))\s*[:\-]?\s*(?P<ec>.+)$", main, re.I)
    if m:
        out.end_client = clean_entity(re.split(r",\s", m.group("ec"))[0])
        main = main[:m.start()]
    m = re.search(r"\s+(?:for\s+(?:the\s+)?(?:execution|supply|construction|work|project|providing)\b|towards\s|under\s+(?:the\s+)?(?:project|contract))|"
                  r"\s*/\s*(?:an?\s+)?(?:order|contract|work\s+order|loa|po)\b|\s+(?:an?\s+)?(?:order|contract)\s+for\b", main, re.I)
    if m:
        tail = main[m.start():]
        if not out.end_client:
            for prep in ("from", "by", "of", "for"):
                for ec in re.finditer(rf"\b{prep}\s+(?:the\s+)?(?P<ent>(?:[A-Z][\w&.'’\-]*\s*){{1,8}}(?:\([A-Z]{{2,10}}\))?)", tail):
                    cand = clean_entity(ec.group("ent"))
                    if (_plausible_entity(cand) and not is_generic_descriptor(cand)
                            and not _WORK_NOUN_RE.match(cand)):
                        out.end_client = cand
                        break
                if out.end_client:
                    break
        main = main[:m.start()]
    # descriptive parentheticals → appositives; acronym parentheticals stay
    def _paren(mm: re.Match) -> str:
        inner = mm.group(1).strip()
        if re.fullmatch(r"[A-Z][A-Za-z0-9&.\-]{1,14}", inner):
            return f" ({inner})"
        out.appositives.append(inner)
        return " "
    main = re.sub(r"\s*\(([^()]{1,160})\)", _paren, main)
    main = re.sub(r"\s+", " ", main).strip(" ,;-–")
    if entity_list(main.rstrip(" .")):  # several awarders in one field: all of them, never one with the rest as "unit"
        out.name = re.sub(r"\s*,\s*", ", ", main.rstrip(" .")).strip(" ,;")
        return out
    # label fragments that wrapped into the value column ("… Private Limited order /contract")
    main = re.sub(r"(?i)\s+(?:the\s+)?(?:orders?|contracts?)(?:\s*/\s*(?:orders?|contracts?))?\s*[;:]?$", "", main)
    # unit / address tail after a comma (keep "…, Government of Chhattisgarh")
    parts = [x.strip() for x in main.split(",")]
    head = parts[0]
    rest: list[str] = []
    for k, ptxt in enumerate(parts[1:], start=1):
        if re.match(r"^(?:a|an)\s", ptxt, re.I) and DESCRIPTIVE_RE.search(ptxt):
            # ", a QAR 42 billion Qatari Public Shareholding Company": an appositive, not part of the name
            out.appositives.append(", ".join(parts[k:]))
            break
        if k == 1 and _BODY_OF_PLACE_RE.match(ptxt) and _is_place(head):
            head = head + " " + ptxt  # "Navi Mumbai" + "Municipal Corporation"
            continue
        if _KEEP_AFTER_COMMA_RE.match(ptxt):
            head = head + ", " + ptxt
            continue
        # split off a unit/address only after a complete name ("… Limited, Hyderabad"), or after an
        # office designation whose organisation follows ("Office of the PCMM, East Coast Railway")
        if (_COMPLETE_HEAD_RE.search(head) or _ADDRESS_TAIL_RE.search(", ".join(parts[k:]))
                or (k == 1 and _OFFICE_OF_RE.match(head) and not _UNIT_HEAD_RE.match(ptxt))):
            rest = parts[k:]
            break
        head = head + ", " + ptxt
    # appositive after comma ("SJVN Limited, a Joint Venture of …")
    if rest and re.match(r"^(?:a|an|the)\s", rest[0], re.I) and DESCRIPTIVE_RE.search(rest[0]):
        out.appositives.append(rest[0])
        rest = rest[1:]
    # a unit designation first ("Furnishing Division, Integral Coach Factory Chennai"): the
    # organisation is the next part
    # (an organisation, not a town: "Office of the Superintending Engineer Kataka (R&B) Division No.1, Kataka"
    # keeps the office; a single word moves only when it is an acronym such as NHAI)
    officer = bool(_OFFICER_HEAD_RE.match(head.strip()))
    if rest and (_UNIT_HEAD_RE.match(head.strip()) or _OFFICE_OF_RE.match(head.strip()) or officer) \
            and re.search(r"[A-Z][a-z]+|[A-Z]{2,}", rest[0]) \
            and (officer or not _UNIT_HEAD_RE.match(rest[0].strip())) \
            and not _ADDRESS_TAIL_RE.search(rest[0]) and not re.search(r"\d", rest[0]) \
            and (len(rest[0].split()) >= 2 or re.fullmatch(r"[A-Z][A-Z&.\-]{2,}", rest[0].strip())):
        # an officer's designation alone names nobody: "Executive Engineer, Public Works Division, Nashik" is that
        # division's officer, so the division is the name and the designation goes to the unit
        head, rest = rest[0], [head, *rest[1:]]
    head = _QUAL_TAIL_RE.sub("", head).strip()
    head, tail, dropped = _split_legal_tail(head)
    if dropped:
        rest = []  # the comma parts continue the dropped project/letter text ("… Pvt Ltd for X at Plot 15, Block B, …")
    elif tail and _STRONG_SUFFIX_RE.search(tail):
        out.appositives.append(tail)  # a second complete name ("… Corporation Limited NBCC (India) Limited")
    elif tail:
        if _ORG_TAIL_RE.search(tail) and not _UNIT_WORD_RE.search(tail) and not _ADDRESS_TAIL_RE.search(tail):
            out.multiple = True  # "Sarveshwar Overseas Limited Ayush International": two buyers, not a unit
        rest = [tail, *rest]
    out.unit = ", ".join(x for x in rest if x)
    head = clean_entity(head)
    if is_generic_descriptor(head):
        out.generic = True
        out.undisclosed = True
        out.descriptor = t[:200]
        out.unit = ""
        return out
    out.name = head
    return out


def finish_name(name: str) -> str:
    """Final trim for a name cut from running text: qualifier tails ("… Limited approx") and
    anything after a complete legal name ("… Limited Respected Sir/Madam", "… Limited Bhubaneswar")."""
    t = _QUAL_TAIL_RE.sub("", name or "").strip()
    head, _tail, _dropped = _split_legal_tail(t)
    return clean_entity(head)


_DANGLING_END_RE = re.compile(r"(?:\b(?:of|and|for|the|to|in|at|by|with|from|on)|&|/|-)\s*$", re.I)
_NOISE_IN_NAME_RE = re.compile(
    r"\b(?:respected|dear\s+sirs?|sir\s*/\s*madam|approx\w*|appx|kindly|herewith|enclosed|hereby|"
    r"intimate|inform\w*|pursuant|regulation|disclosure|largest|biggest|single\s+order)\b|~", re.I)
_DIGIT_LEAD_NAME_RE = re.compile(r"^\d+[A-Za-z][\w&.\-]*\s+[A-Z]")  # "3M India Limited", "20 Microns" stays plausible


# a sentence in the awarder's place ("The Company is engaged in development and implementation of …"): a verb
# or the listed company itself; a name has neither
_SENTENCE_NAME_RE = re.compile(
    r"^(?:the\s+)?(?:company|issuer|listed\s+entity)\b|\b(?-i:is|are|was|were|has\s+been|have\s+been|engaged\s+in|"
    r"will\s+be|shall\s+be|during)\b|"
    # a tender or a financial year in the buyer's place: "Maharashtra's E-Surveillance Tender", "… during FY29"
    r"\btenders?\b|\bFY\s?\d{2}\b", re.I)


# a PDF's fake bold (each word drawn twice) read as text: "the the Rural Rural Water Water Supply Supply"
_DOUBLED_WORD_RE = re.compile(r"\b([A-Za-z]{2,})\s+\1\b", re.I)
_LOWER_LEAD_RE = re.compile(r"^(?:from|the|of|and|for|to|by|with|in|on|at)\s", re.I)


def name_problem(name: str | None) -> str | None:
    """Why a chosen awarder name cannot be published as-is (None when it looks like a name)."""
    if not name:
        return None
    if _SENTENCE_NAME_RE.search(name) or (_LOWER_LEAD_RE.match(name) and name[:1].islower()):
        return "implausible_name"
    if len(_DOUBLED_WORD_RE.findall(name)) >= 2:
        return "noise_in_name"
    if not _plausible_entity(name) and not (_DIGIT_LEAD_NAME_RE.match(name) and _STRONG_SUFFIX_RE.search(name)):
        return "implausible_name"
    if _DANGLING_END_RE.search(name):
        return "dangling_name"
    if _NOISE_IN_NAME_RE.search(name):
        return "noise_in_name"
    if name.count("(") != name.count(")"):
        return "unbalanced_name"
    return None


def descriptor_problem(desc: str | None) -> str | None:
    """Why the description of an undisclosed awarder cannot be published as one (None when it reads as
    one: "A Maharatna PSU", "Leading renewable EPC company", "masked (***)", "Not disclosed")."""
    t = re.sub(r"\s+", " ", desc or "").strip()
    if not t or t.startswith("masked (") or EXPLICIT_UNDISCLOSED_RE.search(t):
        return None
    words = t.split()
    if len(words) > 25 or t.count(",") >= 3 or ";" in t or _LABEL_WORDS_RE.search(t):
        return "descriptor_unclear"
    if (t[:1].islower() and not _DETERMINER_START_RE.match(t)
            and not any(w.strip("()[],.;:'\"").lower() in GENERIC_WORDS - {"and", "of", "the", "a", "an", "in", "for"}
                        for w in words)):
        return "descriptor_unclear"
    return None


# a word of a subsidiary's name: capitalised, a lowercase "and" or "&" between capitalised words
# ("Alcon Builders and Engineers"), or a short bracketed tag inside it ("Fine Organic Industries (SEZ)").
# A legal form ends a name, so it is never a word inside one: "… with Jai Finance India Limited. ANSU Trade
# & Fiscals Private Limited, a wholly owned subsidiary" names ANSU only.
_NAME_WORD = r"(?!(?i:limited|ltd|llp|inc|llc|gmbh|pvt)\b)[A-Z][\w&.\-]*"
_RECIPIENT_WORD = r"(?:" + _NAME_WORD + r"|&|and|\([A-Z][\w&.\-]*\))"
RECIPIENT_RE = re.compile(
    r"(?P<ent>(?-i:" + _NAME_WORD + r"\s+(?:" + _RECIPIENT_WORD + r"\s+){0,9})"
    r"(?:Limited|Ltd\.?|Private\s+Limited|Pvt\.?\s+Ltd\.?|LLP|Inc\.?|LLC|GmbH|"
    r"B\.?V\.?|S\.?A\.?|Pte\.?\s+Ltd\.?|FZE|FZCO|W\.?L\.?L\.?|JV|Consortium))\s*,?\s*(?:\(\s*[\"'“”]?\w+[\"'“”]?\s*\)\s*,?\s*)?"
    r"(?:a\s+|an\s+|the\s+)?(?:wholly[\s-]+owned\s+|step[\s-]down\s+|material\s+|indian\s+|overseas\s+|foreign\s+)*"
    r"(?:subsidiary|joint\s+venture|jv|associate|arm|unit(?=\s+of\b))\b"  # not "Unit No. 101" of an address
    r"(?:\s+(?:company|entity|concern))?(?:\s+of\s+(?P<owner>[^,;:()]{1,80}))?",
    re.I,
)
_SELF_OWNER_RE = re.compile(r"(?:our |your )?(?:companys?|listed (?:entity|company)|issuer|us|parent company|holding company)\b")


def recipient_owned_by(owner: str | None, company_name: str) -> bool:
    """Whether "X Limited, a subsidiary of <owner>" names a subsidiary of the listed company.

    No owner ("X Limited, a wholly owned subsidiary, has received …"), "the Company", the company's
    name or its initials ("a subsidiary of the KTIL") count; any other owner means X belongs to
    someone else, usually the awarder: "SJVN Green Energy Limited, a wholly owned subsidiary of
    SJVN Limited, has declared the Commercial Operation …".
    """
    if owner is None:
        return True
    o = norm_name(owner)
    if not o or _SELF_OWNER_RE.match(o):
        return True
    cn = norm_name(company_name, drop_legal=True)
    if cn and (o == cn or o.startswith(cn + " ")):
        return True
    initials = {acronym(company_name).lower(), acronym(cn).lower()} - {""}
    return len(o.split()[0]) >= 3 and o.split()[0] in initials


def same_org(a: str | None, b: str | None) -> bool:
    """The same organisation written twice: equal names once legal forms and a trailing bracketed
    acronym are dropped, or one is the other's initials, with or without the legal form ("SGEL" for
    "SJVN Green Energy Limited").  Stricter than ``names_agree``: "Fine Organic Industries (SEZ)
    Private Limited" is not "Fine Organic Industries Limited"."""
    def base(x: str) -> str:
        return re.sub(r"\s*\([^()]*\)\s*$", "", x or "")

    def initials(x: str) -> set[str]:  # with and without the legal form: "SGEL" and "SGE"
        return {acronym(norm_name(base(x))).lower(), acronym(norm_name(base(x), drop_legal=True)).lower()} - {""}

    ka, kb = norm_name(base(a or ""), drop_legal=True), norm_name(base(b or ""), drop_legal=True)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    return (" " not in ka and len(ka) >= 3 and ka in initials(b or "")) or (
        " " not in kb and len(kb) >= 3 and kb in initials(a or ""))


_NOT_STATED_RE = re.compile(r"n\.?\s*/?\s*a\.?|nil|none|not\s+(?:applicable|disclosed|available)|same\s+as\s+above|[-–—]+", re.I)
_CELL_APPOSITIVE_RE = re.compile(r"\s*[,;]\s*(?=(?:a|an|the|its|our|being|which|wholly|step|material)\b)", re.I)


def recipient_from_cell(text: str, company_name: str, awarder_name: str | None) -> str | None:
    """The recipient named in a labelled annexure row ("Name of the entity to which the order is
    awarded"): the name without its appositive ("Purvah Green Power Private Limited (Purvah), a
    subsidiary of CESC Limited" → "Purvah Green Power Private Limited").  None when the row names the
    listed company itself, or the awarder: some companies read the label as "awarded by" and type
    the awarder there.
    """
    cell = clean_entity(text)
    if not cell:
        return None
    m = RECIPIENT_RE.match(cell)
    if m:
        if not recipient_owned_by(m.group("owner"), company_name):
            return None
        name = clean_entity(m.group("ent"))
    else:
        name = clean_entity(_CELL_APPOSITIVE_RE.split(cell, maxsplit=1)[0])
    if not _plausible_entity(name) or is_generic_descriptor(name) or _NOT_STATED_RE.fullmatch(name):
        return None
    if same_org(name, company_name) or same_org(name, awarder_name):
        return None
    return name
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
