"""Name normalisation shared by company and awarder matching."""

from __future__ import annotations

import re
import unicodedata

TOKEN_MAP = {
    "ltd": "limited", "pvt": "private", "corpn": "corporation", "corp": "corporation", "govt": "government",
    "gov": "government", "dept": "department", "deptt": "department", "intl": "international",
    "natl": "national", "engg": "engineering", "mfg": "manufacturing", "inds": "industries",
    "indl": "industrial", "devp": "development", "dev": "development", "mgmt": "management", "nigm": "nigam",
    "stn": "station", "rly": "railway", "rlys": "railways", "railwy": "railway", "div": "division",
    "authy": "authority", "assn": "association", "soc": "society", "coop": "cooperative", "co-op": "cooperative",
    "hosp": "hospital", "univ": "university", "inst": "institute", "lab": "laboratory", "labs": "laboratories",
    "pwr": "power", "elec": "electricity", "transmn": "transmission", "distn": "distribution",
    "maharastra": "maharashtra",
}
LEGAL_SUFFIXES = {"limited", "private", "plc", "inc", "incorporated", "llp", "llc", "pte", "sa", "ag", "gmbh", "bv",
                  "nv", "spa", "srl", "pjsc", "psc", "saog", "wll", "fze", "fzco", "fzc", "fzllc", "bhd", "sdn",
                  "pty", "kk", "co", "company"}
_MS_RE = re.compile(r"\bm\s*/\s*s\b\.?", re.I)
_APOS_RE = re.compile(r"[’'`´]")
_NON_ALNUM_RE = re.compile(r"[^0-9a-zऀ-ॿ]+")


def norm_name(s: str | None, *, drop_legal: bool = False) -> str:
    """Lower-case, punctuation-free, abbreviation-expanded form of an organisation name.

    ``drop_legal`` also removes trailing legal-form words ("limited", "private limited", "LLC"…).
    """
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s).lower()
    s = s.replace("&", " and ")
    s = _MS_RE.sub(" ", s)
    s = _APOS_RE.sub("", s)
    s = re.sub(r"\bco\s*-\s*op(?:erative)?\b", "cooperative", s)
    s = _NON_ALNUM_RE.sub(" ", s)
    toks = s.split()
    out: list[str] = []
    for i, t in enumerate(toks):
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if t == "co" and nxt in ("ltd", "limited", "pvt", "private", "plc", "inc", ""):
            t = "company"
        else:
            t = TOKEN_MAP.get(t, t)
        out.append(t)
    if out and out[0] == "the":
        out = out[1:]
    if drop_legal:
        while len(out) > 1 and out[-1] in LEGAL_SUFFIXES:
            out.pop()
    return " ".join(out)


def acronym(s: str) -> str:
    """Initial letters of the significant words ("Bangalore International Airport Limited" -> "BIAL")."""
    words = [w for w in re.split(r"[^A-Za-z]+", s or "") if w]
    stop = {"of", "and", "the", "for", "in", "on", "at", "to"}
    return "".join(w[0].upper() for w in words if w.lower() not in stop)
