"""Classification by rule, for awarders the registry does not know.

* :func:`decode_cin` — an Indian CIN's ownership code is a deterministic marker: ``GOI`` a central
  government company, ``SGC`` a state government company (its two-letter code gives the state).
* :func:`classify_name` — an ordered cascade over a name: foreign governments, central and state
  government patterns, local bodies, officer designations, police and defence, government-type bodies,
  co-operatives, banks, foreign and Indian company suffixes.  "Pvt Ltd" never decides on its own when a
  government marker is present (Meja Urja Nigam Private Limited is a CPSE joint venture).
* :func:`classify_descriptor` — for undisclosed awarders ("a leading Maharatna PSU", "a Middle-East
  client"), read only the head of the description: "traders to Discoms" describes traders, not Discoms.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from govorders.pipeline.resolve.geo import Gazetteer, gazetteer

CIN_FULL_RE = re.compile(r"^(?P<listed>[LU])(?P<nic>\d{5})(?P<state>[A-Z]{2})(?P<year>\d{4})(?P<code>[A-Z]{3})(?P<serial>\d{6})$")


@dataclass
class RuleClass:
    domicile: str  # DOMESTIC | INTERNATIONAL | UNKNOWN
    ownership: str  # GOVERNMENT | GOVT_LINKED | PRIVATE | UNKNOWN
    subclass: str
    rule: str
    confidence: str  # high | medium | low
    state: str | None = None
    country: str | None = None
    reasons: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------------------------
# CIN
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class CinInfo:
    cin: str
    listed: bool
    state: str | None
    year: int
    code: str


def decode_cin(cin: str | None, gaz: Gazetteer | None = None) -> CinInfo | None:
    m = CIN_FULL_RE.match((cin or "").strip().upper())
    if not m:
        return None
    gaz = gaz or gazetteer()
    st = gaz.by_cin.get(m.group("state"))
    return CinInfo(cin=m.group(0), listed=m.group("listed") == "L", state=st.name if st else None,
                   year=int(m.group("year")), code=m.group("code"))


def classify_cin(cin: str | None, gaz: Gazetteer | None = None) -> RuleClass | None:
    info = decode_cin(cin, gaz)
    if info is None:
        return None
    if info.code == "GOI":
        return RuleClass("DOMESTIC", "GOVERNMENT", "cpse", "cin:GOI", "high", state=info.state)
    if info.code == "SGC":
        return RuleClass("DOMESTIC", "GOVERNMENT", "spse", "cin:SGC", "high", state=info.state)
    if info.code == "NPL":
        return RuleClass("DOMESTIC", "UNKNOWN", "non_profit", "cin:NPL", "medium", state=info.state)
    if info.code == "FTC":  # subsidiary of a foreign company, incorporated in India
        return RuleClass("DOMESTIC", "PRIVATE", "private_company", "cin:FTC", "medium", state=info.state)
    # PLC / PTC / OPC / FLC / ULL / ULT / GAP / GAT: not a government company under its CIN, but a
    # government minority (24-50%) cannot be read from it
    return RuleClass("DOMESTIC", "PRIVATE", "private_company", f"cin:{info.code}", "medium", state=info.state,
                     reasons=["class:inferred_from_cin"])


# ---------------------------------------------------------------------------------------------
# names
# ---------------------------------------------------------------------------------------------
def _rx(p: str) -> re.Pattern:
    return re.compile(p, re.I)


_GOVT_WORDS = _rx(r"\b(?:government|govt\.?|ministry|ministerio|minist[eè]re|ministerium|department|directorate|"
                  r"authority|agency|commission|council|office\s+of|municipality|state\s+of|republic\s+of|kingdom\s+of|"
                  r"federal|national\s+(?:oil|electricity|power|water|highway|railway)s?)\b")
_FOREIGN_SOE = _rx(r"\b(?:state[\s-]owned|national\s+oil\s+company|sovereign)\b")
_CENTRAL = _rx(
    r"\b(?:government\s+of\s+india|govt\.?\s+of\s+india|g\.?o\.?i\.?|union\s+of\s+india|central\s+government|"
    r"president\s+of\s+india|ministry\s+of|indian\s+(?:army|navy|air\s+force|coast\s+guard|railways?)|"
    r"army|navy|naval|air\s+force|military|defence\s+(?:estates?|research|establishment)|ordnance|"
    r"garrison\s+engineer|commander\s+works\s+engineer|chief\s+works\s+engineer|cwe|"
    r"command(?:\s+hospital)?\b|cantonment|border\s+roads|"
    r"railways?\b|rly\b|divisional\s+railway\s+manager|construction\s+organi[sz]ation|"
    r"kendriya\s+vidyalaya|navodaya|central\s+(?:public\s+works|armed\s+police|reserve|industrial\s+security|"
    r"bureau|board\s+of|ground\s+water|water\s+commission|electricity\s+authority|university)|"
    r"directorate\s+general|controller\s+general|comptroller|national\s+(?:highways?|informatics|institute\s+of)|"
    r"indian\s+institute\s+of|all\s+india\s+institute|isro|drdo|dae\b|space\s+applications?)\b")
_STATE_GOVT = _rx(r"\b(?:state\s+government|government\s+of\s+(?:the\s+)?state|govt\.?\s+of\s+(?:the\s+)?state|"
                  r"state\s+govt\.?|rajya\s+sarkar|sarkar)\b")
_LOCAL = _rx(r"\b(?:municipal\s+(?:corporation|council|committee|board)|municipality|nagar\s+(?:nigam|palika|panchayat|"
             r"parishad)|zil?la\s+(?:parishad|panchayat)|gram\s+panchayat|panchayat\s+samiti|panchayat|cantonment\s+board|"
             r"corporation\s+of\s+(?:greater\s+)?[A-Z][a-z]+|city\s+corporation|urban\s+local\s+body|"
             r"improvement\s+trust|smart\s+city)\b")
_STATUTORY = _rx(r"\b(?:development\s+authority|metropolitan\s+(?:region\s+)?development|urban\s+development|"
                 r"housing\s+board|water\s+supply\s+(?:and|&)\s+sewerage\s+board|jal\s+(?:board|nigam|sansthan)|"
                 r"electricity\s+board|maritime\s+board|port\s+(?:trust|authority)|industrial\s+development\s+corporation|"
                 r"road\s+transport\s+corporation|state\s+transport|pollution\s+control\s+board|"
                 r"regulatory\s+commission|university)\b")
_OFFICER = _rx(
    r"\b(?:executive\s+engineer|superintending\s+engineer|chief\s+engineer|garrison\s+engineer|"
    r"commander\s+works\s+engineer|chief\s+works\s+engineer|divisional\s+railway\s+manager|"
    r"chief\s+(?:materials|administrative)\s+(?:manager|officer)|controller\s+of\s+stores|divisional\s+stores\s+depot|"
    r"district\s+(?:magistrate|collector)|collector(?:ate)?\b|deputy\s+commissioner|block\s+development\s+officer|"
    r"project\s+director|project\s+implementation\s+unit|piu\b|principal\s+secretary|additional\s+chief\s+secretary|"
    r"secretary\s+to\s+(?:the\s+)?government|director\s+general|director\s+of\s+(?:health|medical|school|public)|"
    r"commissioner\s+of|commissione?r?ate|commissionrate|tehsildar|sub[\s-]divisional|circle\s+officer)\b")
_POLICE = _rx(r"\b(?:police|armed\s+police|home\s+guards?|fire\s+(?:and|&)\s+emergency|fire\s+services|prisons?|jail)\b")
_DEFENCE = _rx(r"\b(?:army|navy|naval|air\s+force|military|defence|ordnance|cantonment|garrison|regiment|battalion|"
               r"command\b|coast\s+guard)")
_GOVT_BODY = _rx(r"\b(?:board|authority|commission|directorate|department|deptt?\.?|nigam|mandal|sangathan|pradhikaran|"
                 r"samiti|parishad|mission|secretariat|vibhag|sansthan|prakalp)\b")
_STATE_PSU = _rx(r"\b(?:state\s+(?:\w+\s+){0,4}(?:corporation|company|board|agency|federation)|"
                 r"(?:power|electricity|vidyut|urja|bijli)\s+(?:\w+\s+){0,3}(?:corporation|company|nigam|board|agency)|"
                 r"(?:transmission|distribution|generation)\s+(?:corporation|company)|"
                 r"(?:industrial|infrastructure|road|housing|tourism|mineral|agro|forest|police\s+housing|medical\s+services|"
                 r"irrigation|water\s+resources|urban\s+infrastructure|skill)\s+(?:\w+\s+){0,2}development\s+corporation|"
                 r"medical\s+services\s+corporation|vikas\s+nigam|rajya|energy\s+development\s+agency)\b")
# "... Warana SSK Ltd": a Sahakari Sakhar Karkhana (co-operative sugar factory); initials alone ("SSK Infra") are not
_COOP = _rx(r"\b(?:co[\s-]?operative|cooperative|sahakari|federation\s+of\s+co|sakhar\s+karkhana)\w*\b|"
            r"\bs\.?\s?s\.?\s?k\.?\s+(?:ltd|limited)\b")
_GRAMIN = _rx(r"\b(?:gramin\s+bank|grameen\s+bank|gramya\s+bank|regional\s+rural\s+bank)\b")
_BANK = _rx(r"\bbank\b")
_FOREIGN_SUFFIX = _rx(
    r"(?:\b(?:l\.?l\.?c|w\.?l\.?l|p\.?j\.?s\.?c|q\.?p\.?s\.?c|q\.?s\.?c|s\.?a\.?o\.?g|s\.?a\.?o\.?c|gmbh|g\.?m\.?b\.?h|"
    r"s\.?p\.?a|s\.?r\.?l|s\.?a\.?s|b\.?v|n\.?v|a\.?/?s|a\.?b|o\.?y\.?j|pte\.?\s*ltd|pte|sdn\.?\s*bhd|bhd|pty\.?\s*ltd|pty|"
    r"k\.?k|co\.,?\s*ltd|inc|corp|fze|fzco|fz[\s-]?llc|fzc|dmcc|e\.?s\.?t|s\.?a\.?r\.?l|kft|s\.?a)\b\.?|\(pty\)\s*ltd\b\.?)\s*$")
# a short parenthesis closing a name: its acronym or brand ("Visa Worldwide Pte. Ltd (Visa)", "... Limited (VPPL)")
_TRAILING_PAREN = re.compile(r"\s*\((?:[^()]{1,24})\)\s*$")
# "Govt contractor" is a private business that works for the government, not the government
_GOVT_TRADE = _rx(r"\b(?:govt\.?|government)\s+(?:approved\s+|registered\s+|class[\s-]?[a-z0-9]{1,3}\s+)?"
                  r"(?:contractors?|cont\b\.?|suppliers?|vendors?|licensee)")
# a state named by its short form at the start of a name: "U.P. Power Transmission Corporation", "MP Jal Nigam"
# ("UK" is left out: it is the United Kingdom more often than Uttarakhand)
_STATE_ABBREV = {"up": "Uttar Pradesh", "mp": "Madhya Pradesh", "ap": "Andhra Pradesh", "hp": "Himachal Pradesh",
                 "tn": "Tamil Nadu", "wb": "West Bengal", "jk": "Jammu and Kashmir"}
_STATE_ABBREV_RE = _rx(r"^(?:the\s+)?(?P<ab>u\.?\s?p|m\.?\s?p|a\.?\s?p|h\.?\s?p|t\.?\s?n|w\.?\s?b|j\s?&\s?k)\.?\s+(?=\w)")
# what a state's own companies are called: "Rajasthan Water Grid Corporation Limited", "Gujarat Urban Development
# Company Limited", "Maha Mumbai Metro Operation Corporation Limited" — a private company rarely is
_GOVT_LIKE_BODY = _rx(r"\b(?:corporation|nigam|vikas|udyog|mandal|metro|smart\s+city|port\s+project|water\s+grid|"
                      r"(?:urban|industrial|infrastructure|rail\s+infrastructure|tourism|mineral|housing|area|electronics\s+"
                      r"industry|agro\w*|forest|fisheries|handlooms?|handicrafts?|warehousing|seeds?)\s+development|"
                      r"(?:power|energy)\s+(?:transmission|distribution|generation|development)|technology\s+services|"
                      r"civil\s+supplies|transport\s+(?:corporation|services))\b")
_INDIAN_SUFFIX = _rx(r"\b(?:limited|ltd|private\s+limited|pvt\.?\s*ltd|pvt|llp)\b\.?\s*$")
# a legal form anywhere in the name; "Corporation" alone is not one (statutory corporations, municipal corporations)
_ANY_COMPANY = _rx(r"\b(?:limited|ltd|pvt|private\s+limited|llp|llc|inc|plc|gmbh|company|co\.)(?:\b|$)")
_FIRM_WORDS = _rx(r"\b(?:impex|traders|trading\s+co|enterprises|electricals|electronics|associates|brothers|bros\.?|"
                  r"exports?|imports?|engineers|engineering\s+works|constructions?|builders|developers|infratech|"
                  r"infracon|infra\s+projects|technologies|solutions|systems|hotels?|resorts?|textiles|garments|"
                  r"agencies|suppliers|&\s+co\.?|and\s+company)\s*$")
_GOVT_MARKER = _rx(r"\b(?:government|govt\.?|nigam|rajya|sarkar|(?:a\s+)?(?:govt\.?|government)\s+(?:of\s+\w+(?:\s+\w+)?\s+)?"
                   r"(?:undertaking|enterprise|company)|psu|cpse|public\s+sector)\b")
_GOVT_LIKE_COMPANY = _rx(r"\b(?:corporation\s+of\s+india|(?:of|for)\s+india\s+limited|national\s+\w+\s+corporation)\b")
_GROUP = _rx(r"\b(?:group|group\s+of\s+companies)\s*$")
_UNIT_ONLY = _rx(r"^(?:the\s+)?(?:client|customer|employer|owner|purchaser|buyer|authority|company)\.?$")


def classify_name(text: str, *, gaz: Gazetteer | None = None) -> RuleClass | None:
    """Ordered rule cascade over an awarder name the registry does not know."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t or _UNIT_ONLY.match(t):
        return None
    gaz = gaz or gazetteer()
    if _GOVT_TRADE.search(t):  # "M/s Munish Sharma Govt Cont[ractor]": a contractor to the government
        return RuleClass("DOMESTIC", "PRIVATE", "private_company", "rule:govt_contractor", "medium",
                         reasons=["class:inferred_private"])
    states = gaz.states_in(t)
    ab = _STATE_ABBREV_RE.match(t)
    if not states and ab is not None and not gaz.countries_in(t):
        rest = t[ab.end():]
        named = gaz.state(_STATE_ABBREV.get(re.sub(r"[^a-z]", "", ab.group("ab").lower())))
        if named is not None and any(p.search(rest) for p in (_STATE_PSU, _GOVT_LIKE_BODY, _GOVT_BODY, _LOCAL, _STATUTORY)):
            states = [named]  # "UP Power Transmission Corporation": the state's own body
    state = states[0].name if len(states) == 1 else None
    countries = gaz.countries_in(t)
    country = countries[0].name if len(countries) == 1 else None
    company = bool(_ANY_COMPANY.search(t))

    # 1. foreign governments and state-owned companies
    if countries and not states:
        if _GOVT_WORDS.search(t) and not company:
            return RuleClass("INTERNATIONAL", "GOVERNMENT", "foreign_govt", "rule:foreign_government", "medium",
                             country=country)
        if _FOREIGN_SOE.search(t):
            return RuleClass("INTERNATIONAL", "GOVERNMENT", "foreign_soe", "rule:foreign_soe", "medium", country=country)
    # 2. the Union government and its arms
    if _CENTRAL.search(t) and not (company and not _GOVT_MARKER.search(t)):
        sub = "central_govt"
        if _STATE_GOVT.search(t) or (state and re.search(r"\b(?:government|govt\.?)\s+of\b", t, re.I)
                                     and not re.search(r"\bof\s+india\b", t, re.I)):
            sub = "state_govt"
        return RuleClass("DOMESTIC", "GOVERNMENT", sub, "rule:central_government", "high" if not company else "medium",
                         state=state)
    # 3. a state government named explicitly
    if _STATE_GOVT.search(t) or (state and re.search(r"\b(?:government|govt\.?)\s+of\b", t, re.I)):
        sub = "spse" if company else "state_govt"
        return RuleClass("DOMESTIC", "GOVERNMENT", sub, "rule:state_government", "high" if not company else "medium",
                         state=state)
    # 4. local bodies and urban development authorities
    if _LOCAL.search(t):
        sub = "spse" if company else "local_body"
        return RuleClass("DOMESTIC", "GOVERNMENT", sub, "rule:local_body", "high" if not company else "medium",
                         state=state)
    if _STATUTORY.search(t) and not (company and not _GOVT_MARKER.search(t) and not _STATE_PSU.search(t)):
        return RuleClass("DOMESTIC", "GOVERNMENT", "statutory_body", "rule:statutory_body", "medium", state=state)
    # 5. officer designations ("Executive Engineer, PWD Division …")
    if _OFFICER.search(t) and not company:
        sub = "state_govt" if state else "government"
        return RuleClass("DOMESTIC", "GOVERNMENT", sub, "rule:officer", "medium", state=state)
    # 6. police (a state subject) and defence
    if _POLICE.search(t) and not company:
        return RuleClass("DOMESTIC", "GOVERNMENT", "state_govt" if state else "government", "rule:police", "medium",
                         state=state)
    if _DEFENCE.search(t) and not company:
        return RuleClass("DOMESTIC", "GOVERNMENT", "central_govt", "rule:defence", "medium", state=state)
    # 7. government-type bodies that are not companies; state undertakings by their function words
    if _GOVT_BODY.search(t) and not company and not countries:
        return RuleClass("DOMESTIC", "GOVERNMENT", "state_govt" if state else "government", "rule:government_body",
                         "medium", state=state)
    if _STATE_PSU.search(t) and not countries and (state or _GOVT_MARKER.search(t) or re.search(r"\bstate\b", t, re.I)):
        return RuleClass("DOMESTIC", "GOVERNMENT", "spse" if company else "state_govt", "rule:state_undertaking",
                         "medium", state=state)
    if _GOVT_MARKER.search(t) and not countries:
        return RuleClass("DOMESTIC", "GOVERNMENT", "government", "rule:government_marker", "medium", state=state)
    # 8. co-operatives: member-owned; government stakes vary
    if _COOP.search(t):
        return RuleClass("DOMESTIC" if not countries else "INTERNATIONAL", "UNKNOWN", "cooperative", "rule:cooperative",
                         "medium", state=state, country=country if countries else None)
    # 9. banks
    if _GRAMIN.search(t):
        return RuleClass("DOMESTIC", "GOVERNMENT", "statutory_body", "rule:regional_rural_bank", "high", state=state)
    if _BANK.search(t) and not countries:
        return RuleClass("DOMESTIC", "PRIVATE", "private_company", "rule:bank", "low", state=state,
                         reasons=["class:inferred_private"])
    # 10. company suffixes
    core = _TRAILING_PAREN.sub("", t) or t  # "Visa Worldwide Pte. Ltd (Visa)": the suffix before the brand
    if (_FOREIGN_SUFFIX.search(t) or _FOREIGN_SUFFIX.search(core)) and not states:
        return RuleClass("INTERNATIONAL", "PRIVATE", "foreign_private", "rule:foreign_suffix", "medium", country=country,
                         reasons=["class:inferred_private"])
    if countries and not states and company:
        return RuleClass("INTERNATIONAL", "PRIVATE", "foreign_private", "rule:foreign_country", "low", country=country,
                         reasons=["class:inferred_private"])
    if _GOVT_LIKE_COMPANY.search(t) or (states and _GOVT_LIKE_BODY.search(t)):
        # "Corporation of India Limited", or a state's name on a development / utility / metro corporation: the
        # registry knows the state companies it has; any other such name is not called private on its suffix
        return RuleClass("DOMESTIC", "UNKNOWN", "unknown", "rule:govt_like_company", "low", state=state,
                         reasons=["class:govt_like_name"])
    if _INDIAN_SUFFIX.search(t) or re.search(r"\b(?:limited|ltd\.?|pvt\.?|llp)\b", t, re.I):
        return RuleClass("DOMESTIC", "PRIVATE", "private_company", "rule:company_suffix", "medium", state=state,
                         reasons=["class:inferred_private"])
    if _GROUP.search(t):
        return RuleClass("DOMESTIC", "PRIVATE", "private_company", "rule:group", "low", state=state,
                         reasons=["class:inferred_private"])
    if _FIRM_WORDS.search(t) and not countries:
        return RuleClass("DOMESTIC", "PRIVATE", "private_company", "rule:firm_name", "low", state=state,
                         reasons=["class:inferred_private"])
    return None


# ---------------------------------------------------------------------------------------------
# descriptions of undisclosed awarders
# ---------------------------------------------------------------------------------------------
_HEAD_CUT_RE = re.compile(r"\s+(?:to|for|in\s+the|in|with|towards|regarding|from|on\s+behalf\s+of|through|via|"
                          r"which|who|that|having|engaged|situated|located|based\s+in|headquartered|operating|offering|"
                          r"comprises?|comprising)\s+|[(;:•]|\.\s|\.$|\s[-–—]\s")
_LOC_AFTER_RE = re.compile(r"^\s*(?:(?:situated|located|based|headquartered|incorporated|operating)\s+)?in\s+(?:the\s+)?"
                           r"(?P<place>[A-Z][\w&.\- ]{1,40})")
_BOILERPLATE_RE = _rx(r"^\W*(?:the\s+|our\s+)?(?:company|identity|name|orders?\s+(?:have|has)\s+been|due\s+to|not\s+disclosed|"
                      r"confidential|masked|undisclosed|withheld|details?)\b")
_D_GOVT = _rx(
    r"\b(?:maharatna|navratna|miniratna|psus?|cpses?|spses?|public\s+sector|government|govt\.?|state[\s-]owned|"
    r"state[\s-]run|state\s+(?:utility|utilities|discoms?|power|electricity|transmission|undertaking|agency|"
    r"authority|corporation|government)|central\s+(?:government|ministry|agency|psu)|statutory|municipal|"
    r"ministry|ministries|department|discoms?|transcos?|gencos?|power\s+(?:utility|utilities)|electricity\s+boards?|"
    r"railways?|defen[cs]e\s+(?:ministry|establishment|organi[sz]ation|forces?|psu)|armed\s+forces|army|navy|"
    r"air\s+force|police|smart\s+city|development\s+authority|metro\s+rail\s+corporation|public\s+utility|"
    r"public\s+undertaking|sovereign|nationali[sz]ed\s+bank|public\s+sector\s+bank|local\s+body|urban\s+local|"
    r"autonomous\s+body|oil\s+marketing\s+compan(?:y|ies)|omcs?)\b")
_D_PRIVATE = _rx(
    r"\b(?:private|pvt\.?|privately|conglomerate|business\s+house|corporate\s+(?:house|client|customer|group)|mnc|"
    r"multinational|ipps?|independent\s+power\s+producers?|hyperscalers?|fmcg|fast\s+moving\s+consumer|"
    r"real\s+estate|c\s*&\s*i|commercial\s+(?:and|&)\s+industrial)\b")
_D_PRIVATE_WEAK = _rx(
    r"\b(?:manufacturers?|oems?|traders?|trading\s+compan\w+|suppliers?|epc\s+(?:company|companies|player|players|"
    r"contractor|contractors|major|firm)|contractors?|it\s+services?|service\s+provider|services\s+provider|"
    r"telecom\w*\s+(?:services\s+)?(?:provider|operator)|logistics\s+company|tyre|furniture|automobile|automotive|"
    r"pharma\w*|steel\s+(?:company|major|manufacturer|producer)|cement\s+(?:company|major|manufacturer)|"
    r"data\s+cent(?:re|er)|hospital\s+chain|retail\w*|foundation\s+model|software\s+company)\b")
# government words that also name a sector: a customer described by them may be a maker or contractor in it
_SECTOR_GOVT_TERMS = {"railway", "railways"}
_D_MAKER = _rx(r"\b(?:manufactur\w*|makers?|producers?|industry|industries|oems?|suppliers?|vendors?|contractors?|"
               r"builders?|fabricators?)\b")
_D_INTL = _rx(r"\b(?:overseas|foreign|international|abroad|offshore|middle[\s-]east(?:ern)?|gcc|gulf|asean|"
              r"latin\s+america(?:n)?|north\s+america(?:n)?|south[\s-]east\s+asia(?:n)?|europe(?:an)?|africa(?:n)?)\b")
_D_GLOBAL = _rx(r"\bglobal\b")
_D_DOMESTIC = _rx(r"\b(?:indian|india[\s-]based|domestic|india)\b")
_D_INDIAN_ARM = _rx(r"\b(?:indian\s+(?:arm|subsidiary|unit|affiliate|counterpart|entity|partner)|"
                    r"india\s+(?:arm|subsidiary|unit|counterpart|entity)|subsidiary\s+in\s+india)\b")
_D_MIXED = _rx(r"\b(?:domestic|indian)\s+(?:and|&|as\s+well\s+as)\s+(?:international|overseas|foreign|export)|"
               r"(?:international|overseas)\s+(?:and|&)\s+domestic|multiple\s+(?:clients|customers)|various\s+(?:clients|customers)")


def descriptor_head(text: str) -> str:
    """The part of a description that describes the awarder itself."""
    t = re.sub(r"\s+", " ", text or "").strip()
    m = _HEAD_CUT_RE.search(t)
    return (t[: m.start()] if m else t).strip(" ,.")


def _place_after_head(text: str, head: str) -> str | None:
    t = re.sub(r"\s+", " ", text or "").strip()
    rest = t[len(head):] if t.startswith(head) else ""
    m = _LOC_AFTER_RE.match(rest)
    return m.group("place") if m else None


def classify_descriptor(text: str, *, gaz: Gazetteer | None = None) -> RuleClass | None:
    """Class of an undisclosed awarder from its description, read only in the head (plus a place
    named right after it: "an entity based in Maharashtra", "overseas entity situated in Ghana")."""
    head = descriptor_head(text)
    if not head:
        return None
    gaz = gaz or gazetteer()
    if _D_MIXED.search(text or ""):
        return None  # several customers of different kinds
    place = _place_after_head(text, head) or ""
    scope = f"{head} {place}".strip()
    states = gaz.states_in(scope)
    countries = gaz.countries_in(scope, demonyms=True)
    region = gaz.foreign_region_in(scope)
    boiler = bool(_BOILERPLATE_RE.search(head))
    govt_terms = {re.sub(r"\s+", " ", m.group(0).lower()) for m in _D_GOVT.finditer(scope)}
    govt = bool(govt_terms)
    if govt and govt_terms <= _SECTOR_GOVT_TERMS and _D_MAKER.search(head):
        govt = False  # "Railway wagons manufacturing Industry": makers for the railways, not the railways
    private = bool(_D_PRIVATE.search(head))
    weak_private = bool(_D_PRIVATE_WEAK.search(head))
    if govt and private and govt_terms <= _SECTOR_GOVT_TERMS:
        govt = False  # "a private railway contractor": the sector word does not make the customer government
    if govt and private:
        return RuleClass("UNKNOWN", "UNKNOWN", "unknown", "descriptor:conflict", "low", reasons=["class:descriptor_conflict"])
    based_india = (bool(re.search(r"\b[\w.]+[\s-]based\b", head, re.I)) and bool(states)) or bool(re.search(
        r"\bindia\b|\bindian\b", place, re.I))
    if _D_INDIAN_ARM.search(scope):
        dom = "DOMESTIC"
    elif countries:
        dom = "INTERNATIONAL"
    elif based_india or states or _D_DOMESTIC.search(scope):
        dom = "DOMESTIC"
    elif region or _D_INTL.search(scope):
        dom = "INTERNATIONAL"
    elif _D_GLOBAL.search(head):
        dom = "INTERNATIONAL_WEAK"
    else:
        dom = "UNKNOWN"
    conf_dom = "low" if dom == "INTERNATIONAL_WEAK" else "medium"
    dom = "INTERNATIONAL" if dom == "INTERNATIONAL_WEAK" else dom
    country = countries[0].name if len(countries) == 1 else None
    state = states[0].name if len(states) == 1 else None
    if govt and not boiler:
        if dom == "INTERNATIONAL":
            sub = "foreign_soe" if re.search(r"\b(?:owned|run|company|utility|corporation|psu|enterprise)\b", head, re.I) \
                else "foreign_govt"
        elif re.search(r"\bstate\b", scope, re.I):
            sub = "spse" if re.search(r"\b(?:utility|utilities|corporation|company|undertaking|genco|discom|transco|psu)",
                                      head, re.I) else "state_govt"
        elif re.search(r"\b(?:maharatna|navratna|miniratna|cpses?|central\s+psu|oil\s+marketing|omcs?)\b", head, re.I):
            sub = "cpse"
        else:
            sub = "government"
        return RuleClass("DOMESTIC" if dom == "UNKNOWN" else dom, "GOVERNMENT", sub, "descriptor:government", "medium",
                         state=state, country=country)
    if private and not boiler:
        sub = "foreign_private" if dom == "INTERNATIONAL" else "private_company"
        conf = "medium" if dom != "UNKNOWN" else "low"
        return RuleClass(dom, "PRIVATE", sub, "descriptor:private", conf, state=state, country=country)
    if weak_private and not boiler:
        # "EPC company", "IT service provider", "a listed power transmission and distribution company": a sector
        # alone does not say who owns the customer (POWERGRID, NBCC, RailTel are in those sectors too)
        return RuleClass(dom, "UNKNOWN", "unknown", "descriptor:sector_only", "low", state=state, country=country,
                         reasons=["class:sector_only"])
    if dom != "UNKNOWN":
        return RuleClass(dom, "UNKNOWN", "unknown", "descriptor:domicile_only", conf_dom, state=state, country=country)
    return None


__all__ = ["CinInfo", "RuleClass", "classify_cin", "classify_descriptor", "classify_name", "decode_cin", "descriptor_head"]
