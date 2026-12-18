"""What a filing itself says about who owns the awarder.

Filings often say it in so many words: "Webel Technology Limited (A Govt. of West Bengal Undertaking)", "Kerala
Minerals and Metals Ltd., a Government of Kerala undertaking", "Vikram Sarabhai Space Centre (VSSC), a key centre of
the Indian Space Research Organisation", "Armament Research & Development Establishment (ARDE), a laboratory of the
DRDO", or tag the cell "M/s Munish Sharma Govt Cont (Domestic-Private)".  Such a statement is the filing's own record
and beats a guess from the shape of a name ("… Limited" → private).

A statement counts only when it stands right after the awarder's own name (its legal form and its acronym may come
between): a letter also describes other bodies ("NBCC, a wholly owned subsidiary of the Company", "for NHAI, a
Government of India undertaking"), and those words are never taken for the awarder's.  The text searched is the cell
that names the awarder, the subject and headline, and the letter's text as stored (lower-case words).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_WORD_RE = re.compile(r"[a-z0-9]+")
_LEGAL = {"ltd", "limited", "pvt", "private", "llp", "pte", "plc", "inc", "co", "company", "corp", "corporation"}
_SKIP_INITIAL = {"and", "of", "the", "for", "in", "m", "s"}
_FILLER = {"ltd", "limited", "pvt", "private", "llp", "which", "is", "being", "that", "hereinafter", "itself", "india"}

# the statements, read on lower-case words; each starts right after the name and its fillers
_OWNED_BY = (r"(?:undertaking|enterprise|company|companies|organisation|organization|psu|pse|body|corporation|"
             r"navratna|navaratna|miniratna|maharatna|owned|concern|entity)")
_GOV_OF = re.compile(rf"^(?:an? |the )?(?:govt|government) of (?P<g>[a-z]+(?: [a-z]+){{0,2}}?) {_OWNED_BY}\b")
_GOV_ADJ = re.compile(rf"^(?:an? |the )?(?P<g>[a-z]+(?: [a-z]+){{0,2}}?) (?:state )?(?:govt|government) {_OWNED_BY}\b")
_PSU = re.compile(r"^(?:an? |the )?(?P<kind>(?:(?:central|state|defence|defense|union) )?(?:govt |government )?"
                  r"(?:public sector (?:undertaking|enterprise|company|bank)|psu|pse|cpse|spse|"
                  r"(?:schedule [a-d] |category [i1]+ )?(?:navratna|navaratna|maharatna|miniratna|mini ratna)))\b")
_GOVT_BODY = re.compile(r"^(?:an? |the )?(?:govt|government) (?:of india )?(?:undertaking|enterprise|company|"
                        r"organisation|organization|department|body)\b")
_PART_OF = re.compile(r"^(?:an? |the )?(?:key |premier |leading |major |wholly owned |constituent |unit )?"
                      r"(?P<rel>subsidiary|unit|division|laboratory|lab|centre|center|establishment|wing|arm|"
                      r"constituent) (?:company )?(?:of|under) (?:the )?(?P<parent>[a-z0-9]+(?: [a-z0-9]+){0,7})")
# "a Navratna CPSE under the Ministry of Power": a body word must come first ("L&T under the Ministry of Jal Shakti's
# mission" says nothing about L&T)
_MINISTRY = re.compile(r"^(?:an? |the )?(?:[a-z]+ ){0,3}?(?:psu|pse|cpse|undertaking|enterprise|company|organisation|"
                       r"organization|body|department|establishment|agency) (?:functioning |working )?under (?:the )?"
                       r"(?:administrative control of (?:the )?)?(?P<parent>ministry of [a-z]+(?: [a-z]+){0,3})")
# a cell's own tag: "(Domestic-Private)", "(Private)", "(Export-Private)", "(Domestic - Govt)"
_TAG = re.compile(r"\(\s*(?:(?P<d>domestic|export|international|indian|foreign)\s*[-–/]?\s*)?(?P<o>private|pvt|govt\.?|"
                  r"government|psu)\s*\)", re.I)


@dataclass(frozen=True)
class Statement:
    """A statement found after the awarder's name: its kind and the words that said it."""
    kind: str  # "government" | "psu" | "part_of" | "ministry" | "private"
    phrase: str
    gov: str | None = None  # "west bengal", "india", "kerala" ("a Government of <gov> undertaking")
    parent: str | None = None  # "defence research and development organisation drdo" ("a laboratory of <parent>")
    psu: str | None = None  # "central public sector undertaking", "navratna"
    domicile: str | None = None  # a cell tag's "Domestic" / "Export"

    @property
    def company(self) -> bool:
        """The statement calls the awarder a company or undertaking (not a department)."""
        return self.kind == "psu" or bool(re.search(r"\b(?:undertaking|enterprise|compan(?:y|ies)|psu|pse|corporation|"
                                                    r"navratna|navaratna|miniratna|maharatna|owned|concern)\b", self.phrase))


def words(text: str | None) -> str:
    return " ".join(_WORD_RE.findall((text or "").lower()))


def name_variants(name: str) -> list[str]:
    """The forms in which a letter writes the awarder's name: in full, without its legal form, and its acronym
    (from the name's own parenthesis, or its initials)."""
    raw = re.sub(r"^\s*m\s*/\s*s\.?\s*", "", name or "", flags=re.I)
    paren = [words(p) for p in re.findall(r"\(([^()]{2,15})\)", raw)]
    base = words(re.sub(r"\([^()]*\)", " ", raw))
    toks = base.split()
    while toks and toks[0] == "the":
        toks = toks[1:]
    out = []
    full = " ".join(toks)
    if len(full) >= 4:
        out.append(full)
    core = list(toks)
    while core and core[-1] in _LEGAL:
        core = core[:-1]
    if len(core) >= 2 and " ".join(core) != full:
        out.append(" ".join(core))
    for p in paren:
        if 3 <= len(p) <= 12 and " " not in p and not p.isdigit():
            out.append(p)
    return list(dict.fromkeys(out))


def acronyms(name: str) -> set[str]:
    """Initials a letter may put after the name ("Kerala Minerals and Metals Ltd" → kmml, kmm)."""
    toks = [t for t in words(re.sub(r"\([^()]*\)", " ", name or "")).split() if t not in _SKIP_INITIAL]
    out = {words(p) for p in re.findall(r"\(([^()]{2,15})\)", name or "")}
    if len(toks) >= 2:
        out.add("".join(t[0] for t in toks))
        core = [t for t in toks if t not in _LEGAL]
        if len(core) >= 2:
            out.add("".join(t[0] for t in core))
    return {a for a in out if a and " " not in a}


def _after(text: str, variant: str) -> list[str]:
    """The words following each whole-word occurrence of ``variant`` in ``text`` (at most 24 words)."""
    out = []
    for m in re.finditer(rf"(?<![a-z0-9]){re.escape(variant)}(?![a-z0-9])", text):
        out.append(" ".join(text[m.end():m.end() + 220].split()[:24]))
    return out


def _strip_fillers(rest: str, own: set[str]) -> str:
    toks = rest.split()
    i = 0
    while i < len(toks) and i < 6 and (toks[i] in _FILLER or toks[i] in own):
        i += 1
    return " ".join(toks[i:])


def statement_after(rest: str) -> Statement | None:
    """The ownership statement at the start of ``rest`` (lower-case words), if any."""
    for rx, kind in ((_GOV_OF, "government"), (_GOV_ADJ, "government"), (_PSU, "psu"), (_GOVT_BODY, "government"),
                     (_PART_OF, "part_of"), (_MINISTRY, "ministry")):
        m = rx.match(rest)
        if not m:
            continue
        g = m.groupdict()
        gov = g.get("g")
        if kind == "government" and rx in (_GOV_OF, _GOV_ADJ) and gov_level(gov) is None:
            continue  # "a non government organisation", "a [word] government company" that names no government
        if rx is _GOVT_BODY:
            gov = "india" if "of india" in m.group(0) else None
        return Statement(kind=kind, phrase=m.group(0).strip(), gov=gov, parent=g.get("parent"),
                         psu=g.get("kind") if kind == "psu" else None)
    return None


_CENTRAL_WORDS = {"india", "indian", "central", "union", "centre"}
_STATE_SHORT = {"up": "Uttar Pradesh", "mp": "Madhya Pradesh", "ap": "Andhra Pradesh", "hp": "Himachal Pradesh",
                "tn": "Tamil Nadu", "wb": "West Bengal", "jk": "Jammu and Kashmir", "uk": "Uttarakhand",
                "tg": "Telangana", "ts": "Telangana", "gnctd": "Delhi", "nct of delhi": "Delhi"}


def gov_level(g: str | None) -> tuple[str, str | None] | None:
    """("central", None), ("state", <state name>) or None for the government a statement names."""
    from govorders.pipeline.resolve.geo import gazetteer

    g = (g or "").strip()
    if not g:
        return None
    toks = g.split()
    if toks[-1] in _CENTRAL_WORDS:
        return "central", None
    if g in _STATE_SHORT:
        return "state", _STATE_SHORT[g]
    if g in ("state", "the state"):
        return "state", None
    st = gazetteer().state(g)
    if st is None:
        found = gazetteer().states_in(g, cities=False)
        st = found[0] if len(found) == 1 and len(toks) <= 3 else None
    return ("state", st.name) if st is not None else None


def find_statement(name: str | None, texts: list[str | None]) -> Statement | None:
    """The first ownership statement right after the awarder's name in ``texts`` (raw strings, any case)."""
    if not name:
        return None
    variants = name_variants(name)
    if not variants:
        return None
    own = acronyms(name)
    for text in texts:
        t = words(text)
        if not t:
            continue
        for v in variants:
            for rest in _after(t, v):
                st = statement_after(_strip_fillers(rest, own))
                if st is not None:
                    return st
    return None


def cell_tag(raw: str | None) -> Statement | None:
    """The ownership tag a disclosure table puts in the awarder's cell ("(Domestic-Private)")."""
    m = _TAG.search(raw or "")
    if not m:
        return None
    o = m.group("o").lower().rstrip(".")
    d = (m.group("d") or "").lower()
    dom = "DOMESTIC" if d in ("domestic", "indian") else ("INTERNATIONAL" if d else None)
    return Statement(kind="private" if o in ("private", "pvt") else "government", phrase=m.group(0), domicile=dom)


__all__ = ["Statement", "acronyms", "cell_tag", "find_statement", "name_variants", "statement_after", "words"]
