"""Find the registry entry an awarder name refers to.

Steps, first hit wins: the whole name (exact alias, the same with spaces removed — "NorthernRailway" —,
or an acronym), then its segments ("Cste/Project/West, NorthernRailway", "GRSE, Kolkata"), then aliases
contained in it (Aho-Corasick, longest non-overlapping), then lists of awarders ("BPCL, HPCL, IOCL and
MRPL" → a basket), and last a fuzzy comparison (rapidfuzz ≥ 92) that requires the discriminating words
— directions, transmission/distribution/generation, states and cities, numbers — to agree, so that
MSETCL is never MSEDCL and North Central Railway never South Central Railway.

Acronyms match case-sensitively and by length: two letters only as the whole name, three letters as
the whole name, first segment or a parenthetical, four or more anywhere.  An alias registered to two
unrelated entities, or listed under ``ambiguous``, never matches on its own.  A company name that
merely *contains* another company's name ("Tata Power Western Odisha Distribution Ltd", "KMC
Constructions Ltd") is a different company: such hits are kept as near misses, not matches.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

import ahocorasick
from rapidfuzz import fuzz, process

from govorders.pipeline.resolve.registry import Registry
from govorders.util.names import LEGAL_SUFFIXES, norm_name

FUZZY_CUTOFF = 92.0
MIN_AUTOMATON_SINGLE = 7  # single-word aliases this long are also searched inside names

_MS_RE = re.compile(r"\bM\s*/\s*s\b\.?\s*", re.I)
_SEG_SPLIT_RE = re.compile(r"\s*(?:[,;|/]|\s[-–—]\s|:\s)\s*")
_PAREN_RE = re.compile(r"\(([^()]*)\)")
_LIST_SPLIT_RE = re.compile(r"\s*(?:[,;/+&]|\band\b|\s[-–—]\s)\s*", re.I)
_EDGE_PUNCT = " .,:;-–—'\"`“”‘’[]{}"

_DIRECTIONS = {
    "north": "north", "northern": "north", "uttar": "north", "south": "south", "southern": "south", "dakshin": "south",
    "dakshinanchal": "south", "east": "east", "eastern": "east", "poorv": "east", "purv": "east", "purva": "east",
    "purvanchal": "east", "west": "west", "western": "west", "paschim": "west", "pashchim": "west",
    "paschimanchal": "west", "pashchimanchal": "west", "central": "central", "madhya": "central",
    "madhyanchal": "central", "northeast": "northeast", "northeastern": "northeast", "northwest": "northwest",
    "northwestern": "northwest", "southeast": "southeast", "southwest": "southwest", "coast": "coast",
    "coastal": "coast", "frontier": "frontier", "upper": "upper", "lower": "lower", "greater": "greater",
}
_FUNCTIONS = {
    "transmission": "transmission", "prasaran": "transmission", "transco": "transmission",
    "distribution": "distribution", "vitaran": "distribution", "discom": "distribution",
    "generation": "generation", "utpadan": "generation", "genco": "generation", "trading": "trading",
    "holding": "holding", "renewable": "renewable", "renewables": "renewable", "green": "renewable",
    "solar": "solar", "hydro": "hydro", "thermal": "thermal", "nuclear": "nuclear", "gas": "gas", "oil": "oil",
    "metro": "metro", "port": "port", "airport": "airport", "bank": "bank", "insurance": "insurance",
    "finance": "finance", "housing": "housing", "railway": "railway", "highways": "highways",
}


_DISC_WORDS = {w: w for w in (*_DIRECTIONS, *_FUNCTIONS)}


def _near_disc_word(t: str) -> str:
    """A misspelt discriminating word ("Transmision", "Centrel") still counts as that word."""
    if len(t) < 6 or t.isdigit():
        return t
    best = process.extractOne(t, list(_DISC_WORDS), scorer=fuzz.ratio, score_cutoff=85.0)
    return best[0] if best else t


def match_key(s: str | None) -> str:
    """Normalised lookup form: lower case, punctuation-free, legal suffixes dropped, "railways" → "railway"."""
    k = norm_name(_MS_RE.sub(" ", s or ""), drop_legal=True)
    return re.sub(r"\brailways\b", "railway", k)


def full_key(s: str | None) -> str:
    """Like :func:`match_key` but keeping the legal form ("Siemens AG" vs "Siemens Limited")."""
    return re.sub(r"\brailways\b", "railway", norm_name(_MS_RE.sub(" ", s or "")))


def is_acronym(alias: str) -> bool:
    a = (alias or "").strip()
    return bool(a) and " " not in a and len(a) <= 10 and sum(c.isupper() for c in a) >= 2


def _letters(a: str) -> int:
    return sum(c.isalnum() for c in a)


def _mostly_upper(s: str) -> bool:
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 6 and sum(c.isupper() for c in letters) / len(letters) > 0.7


def _is_company_name(raw: str) -> bool:
    toks = norm_name(raw).split()
    return bool(toks) and toks[-1] in LEGAL_SUFFIXES


@dataclass
class Hit:
    key: str
    method: str
    alias: str
    score: float = 100.0
    span: tuple[int, int] | None = None  # token span in the match key (containment hits)
    segment: int | None = None


@dataclass
class Match:
    key: str | None  # the specific registry entry; None when only an umbrella (GoI, a state) or a list matched
    method: str
    alias: str = ""
    score: float = 100.0
    umbrella: str | None = None  # Government of India / a state government named in the text
    residual: str = ""  # the text without the umbrella mention (for the rules)
    candidates: list[str] = field(default_factory=list)  # several unrelated entities
    basket: bool = False  # a list of awarders ("BPCL, HPCL and IOCL")
    near_misses: list[str] = field(default_factory=list)  # names contained in a different company's name
    reasons: list[str] = field(default_factory=list)

    def as_json(self) -> dict:
        d = {"key": self.key, "method": self.method, "alias": self.alias, "score": round(self.score, 1)}
        for k in ("umbrella", "residual", "candidates", "basket", "near_misses", "reasons"):
            v = getattr(self, k)
            if v:
                d[k] = v
        return d


class Matcher:
    def __init__(self, reg: Registry) -> None:
        self.reg = reg
        self.exact: dict[str, set[str]] = defaultdict(set)
        self.full: dict[str, set[str]] = defaultdict(set)  # with the legal suffix: "siemens ag" ≠ "siemens limited"
        self.compact: dict[str, set[str]] = defaultdict(set)
        self.acr: dict[str, set[str]] = defaultdict(set)
        self.ambiguous_exact: set[str] = set()
        self.ambiguous_acr: set[str] = set()
        self.alias_of: dict[str, str] = {}  # index form → an alias as written (for the evidence)
        for e in reg.entries.values():
            amb = set(e.ambiguous)
            for alias in e.names():
                k = match_key(alias)
                if not k:
                    continue
                if alias in amb:  # "CESC": neither the acronym nor the plain name "CESC Limited" → "cesc" decides
                    self.ambiguous_exact.add(k)
                if is_acronym(alias):
                    for form in {alias, alias.upper()}:
                        self.acr[form].add(e.key)
                        self.alias_of.setdefault(form, alias)
                        if alias in amb:
                            self.ambiguous_acr.add(form)
                    if " " not in k:
                        continue  # single-word acronyms match only case-sensitively, by the rules above
                self.exact[k].add(e.key)
                self.alias_of.setdefault(k, alias)
                fk = full_key(alias)
                if fk != k:
                    self.full[fk].add(e.key)
                    self.alias_of.setdefault(fk, alias)
                if alias in amb:
                    self.ambiguous_exact.add(k)
                if " " in k:
                    self.compact[k.replace(" ", "")].add(e.key)
        # an alias form shared by two unrelated entities is ambiguous
        self.collisions: dict[str, list[str]] = {}
        for idx, amb in ((self.exact, self.ambiguous_exact), (self.acr, self.ambiguous_acr), (self.compact, None),
                         (self.full, None)):
            for k, keys in idx.items():
                if len(keys) > 1 and self._pick(keys) is None:
                    self.collisions[k] = sorted(keys)
                    if amb is not None:
                        amb.add(k)
        self.automaton = ahocorasick.Automaton()
        for k in self.exact:
            ntok = k.count(" ") + 1
            if ntok >= 2 or (len(k) >= MIN_AUTOMATON_SINGLE and not is_acronym(self.alias_of.get(k, ""))):
                self.automaton.add_word(f" {k} ", (k, ntok))
        self.automaton.make_automaton()
        self.fuzzy_choices = [k for k in self.exact if " " in k and len(k) >= 8 and k not in self.ambiguous_exact]
        self._disc_cache: dict[str, frozenset[str]] = {}

    # -- index lookups -----------------------------------------------------------------------------
    def _pick(self, keys: set[str]) -> str | None:
        """One entity, or the most specific of entities on one ancestor chain; None if unrelated."""
        if not keys:
            return None
        if len(keys) == 1:
            return next(iter(keys))
        ks = sorted(keys, key=lambda k: -len(self.reg.ancestors(k)))
        deepest = ks[0]
        chain = set(self.reg.ancestors(deepest))
        return deepest if all(k in chain for k in ks) else None

    def _full(self, k: str) -> str | None:
        return self._pick(self.full.get(k, set())) if k else None

    def _exact(self, k: str) -> str | None:
        if not k or k in self.ambiguous_exact:
            return None
        return self._pick(self.exact.get(k, set()))

    def _compact(self, k: str) -> str | None:
        c = k.replace(" ", "")
        if len(c) < 8 or c in self.ambiguous_exact:
            return None
        return self._pick(self.compact.get(c, set()))

    def _acronym(self, token: str) -> str | None:
        t = token.strip(_EDGE_PUNCT)
        if not t or t in self.ambiguous_acr:
            return None
        return self._pick(self.acr.get(t, set()))

    # -- matching ------------------------------------------------------------------------------------
    def whole(self, text: str) -> Hit | None:
        """The text as a whole is a registered name, the same name without spaces, or an acronym."""
        raw = _MS_RE.sub("", text or "").strip(_EDGE_PUNCT)
        if not raw:
            return None
        fk = full_key(raw)
        key = self._full(fk) if fk else None
        if key:
            return Hit(key, "exact", self.alias_of.get(fk, fk))
        k = match_key(raw)
        main = match_key(_PAREN_RE.sub(" ", raw))
        for cand, how in ((k, "exact"), (main, "exact")):
            key = self._exact(cand)
            if key:
                return Hit(key, how, self.alias_of.get(cand, cand))
        for cand in (k, main):
            key = self._compact(cand)
            if key:
                return Hit(key, "compact", cand)
        if " " not in raw:
            key = self._acronym(raw)
            if key:
                return Hit(key, "acronym", raw)
        else:  # an acronym and a legal suffix: "ONGC Ltd", "GAIL (India) Ltd", "BHEL Limited"
            words = raw.split()
            if len(words) > 1 and _only_legal_after(words[1:]):
                key = self._acronym(words[0])
                if key:
                    return Hit(key, "acronym", words[0].strip(_EDGE_PUNCT))
            # an acronym and the place of the unit: "BSF Jammu", "NTPC Dadri", "BHEL Haridwar"
            if len(words) > 1 and _letters(words[0]) >= 3 and is_acronym(words[0].strip(_EDGE_PUNCT)) \
                    and self.reg.gaz.is_place(" ".join(words[1:])):
                key = self._acronym(words[0])
                if key:
                    return Hit(key, "acronym_place", words[0].strip(_EDGE_PUNCT))
        return None

    def segments(self, text: str) -> list[tuple[str, bool]]:
        """Parts of a name split at , ; / | " - " and parentheses; True marks a parenthetical."""
        raw = _MS_RE.sub("", text or "")
        parens = _PAREN_RE.findall(raw)
        main = _PAREN_RE.sub(" , ", raw)
        out: list[tuple[str, bool]] = []
        for part in _SEG_SPLIT_RE.split(main):
            part = part.strip(_EDGE_PUNCT)
            if part:
                out.append((part, False))
        for p in parens:
            for part in _SEG_SPLIT_RE.split(p):
                part = part.strip(_EDGE_PUNCT)
                if part:
                    out.append((part, True))
        return out

    def _segment_hits(self, text: str) -> list[Hit]:
        segs = self.segments(text)
        if len(segs) <= 1:
            return []
        hits: list[Hit] = []
        first = True
        for i, (seg, paren) in enumerate(segs):
            h = self._segment_hit(seg, first=first and not paren, paren=paren)
            if not paren:
                first = False
            if h:
                h.segment = i
                hits.append(h)
        return hits

    def _segment_hit(self, seg: str, *, first: bool, paren: bool) -> Hit | None:
        k = match_key(seg)
        key = self._full(full_key(seg)) or self._exact(k) or self._compact(k)
        if key:
            return Hit(key, "segment", self.alias_of.get(k, seg))
        if " " not in seg.strip():
            n = _letters(seg)
            if n >= 4 or (n == 3 and (first or paren)):
                key = self._acronym(seg)
                if key:
                    return Hit(key, "segment_acronym", seg.strip(_EDGE_PUNCT))
        return None

    def _contained_hits(self, text: str) -> tuple[list[Hit], list[str]]:
        """Aliases inside the name; hits in a different company's name are returned as near misses."""
        raw = _MS_RE.sub("", text or "")
        k = match_key(raw)
        toks = k.split()
        if not toks:
            return [], []
        company = _is_company_name(raw)
        found: list[tuple[int, int, str]] = []  # token start, token end, index form
        padded = f" {k} "
        for end_char, (form, ntok) in self.automaton.iter(padded):
            start_char = end_char - len(form) - 1  # position of the leading space in padded
            start_tok = padded[: start_char + 1].count(" ") - 1
            found.append((start_tok, start_tok + ntok, form))
        # longest first, then leftmost; drop overlaps
        found.sort(key=lambda t: (-(t[1] - t[0]), t[0]))
        taken: list[tuple[int, int]] = []
        hits: list[Hit] = []
        near: list[str] = []
        for s, e, form in found:
            if any(s < te and ts < e for ts, te in taken):
                continue
            key = self._exact(form)
            if not key:
                continue
            taken.append((s, e))
            if company and e < len(toks):
                near.append(key)  # "Tata Power Western Odisha Distribution Ltd" is not Tata Power
                continue
            hits.append(Hit(key, "contained", self.alias_of.get(form, form), span=(s, e)))
        # acronyms written inside a longer name ("Chief Engineer, NHAI PIU Jaipur"); not in all-caps text
        if not _mostly_upper(raw):
            words = re.findall(r"[A-Za-z][A-Za-z0-9&.\-]*[A-Za-z0-9]", raw)
            last = len(words) - 1
            for i, w in enumerate(words):
                if _letters(w) < 4 or not is_acronym(w):
                    continue
                key = self._acronym(w)
                if not key:
                    continue
                if company and i < last and not _only_legal_after(words[i + 1:]):
                    near.append(key)
                    continue
                hits.append(Hit(key, "contained_acronym", w))
        return hits, list(dict.fromkeys(near))

    def _fuzzy(self, text: str) -> Hit | None:
        k = match_key(_PAREN_RE.sub(" ", _MS_RE.sub("", text or "")))
        if k.count(" ") < 1 or len(k) < 10:
            return None
        res = process.extract(k, self.fuzzy_choices, scorer=fuzz.ratio, score_cutoff=FUZZY_CUTOFF, limit=5)
        disc = self.discriminators(k)
        ok = [(form, score) for form, score, _ in res if self.discriminators(form) == disc and self._exact(form)]
        if not ok:
            return None
        best_form, best = ok[0]
        key = self._exact(best_form)
        rivals = [f for f, s in ok[1:] if s >= best - 1.0 and self._exact(f) != key]
        if rivals:
            return None
        return Hit(key, "fuzzy", self.alias_of.get(best_form, best_form), score=best)

    def discriminators(self, k: str) -> frozenset[str]:
        if k in self._disc_cache:
            return self._disc_cache[k]
        gaz = self.reg.gaz
        out = {f"state:{st.name}" for st in gaz.states_in(k)}
        out |= {f"country:{c.name}" for c in gaz.countries_in(k)}
        rest = gaz._state_rx.sub(" ", k)  # "Madhya Pradesh" is a state, not a direction
        for t in rest.split():
            t = _DISC_WORDS.get(t) or _near_disc_word(t)
            if t in _DIRECTIONS:
                out.add(f"dir:{_DIRECTIONS[t]}")
            elif t in _FUNCTIONS:
                out.add(f"fn:{_FUNCTIONS[t]}")
            elif t.isdigit() or re.fullmatch(r"[ivx]{1,4}", t):
                out.add(f"num:{t}")
        fs = frozenset(out)
        self._disc_cache[k] = fs
        return fs

    def _combine(self, hits: list[Hit]) -> tuple[list[Hit], list[Hit]]:
        """Split hits into specific entities (the most specific per ancestor chain) and umbrellas."""
        umb = [h for h in hits if self.reg.entries[h.key].umbrella]
        spec = [h for h in hits if not self.reg.entries[h.key].umbrella]
        keep: list[Hit] = []
        for h in spec:
            if any(o.key != h.key and h.key in self.reg.ancestors(o.key) for o in spec):
                continue  # an ancestor of another hit ("Ministry of Railways" next to "Northern Railway")
            if all(o.key != h.key for o in keep):
                keep.append(h)
        return keep, umb

    def match(self, name: str | None) -> Match | None:
        text = (name or "").strip()
        if not text:
            return None
        h = self.whole(text)
        if h:
            if self.reg.entries[h.key].umbrella:
                return Match(None, h.method, h.alias, umbrella=h.key)
            return Match(h.key, h.method, h.alias, h.score)
        seg_hits = self._segment_hits(text)
        cont_hits, near = self._contained_hits(text)
        spec, umb = self._combine([*seg_hits, *cont_hits])
        umbrella = umb[0].key if umb else None
        if len(spec) == 1:
            s = spec[0]
            m = Match(s.key, s.method, s.alias, s.score, near_misses=near)
            if umbrella and umbrella not in self.reg.ancestors(s.key):
                m.reasons.append(f"class:umbrella_conflict:{umbrella}")
            return m
        basket = self._basket(text)
        if basket:
            return basket
        if len(spec) > 1:
            return Match(None, "multiple", candidates=[h.key for h in spec], near_misses=near,
                         reasons=["awarder:multiple_candidates"])
        if umbrella:
            return Match(None, "umbrella", umb[0].alias, umbrella=umbrella, residual=self._residual(text, umb[0]),
                         near_misses=near)
        f = self._fuzzy(text)
        if f:
            if self.reg.entries[f.key].umbrella:
                return Match(None, "fuzzy", f.alias, f.score, umbrella=f.key)
            return Match(f.key, "fuzzy", f.alias, f.score, near_misses=near)
        if near:
            return Match(None, "near_miss", near_misses=near)
        return None

    def _basket(self, text: str) -> Match | None:
        parts = [p.strip(_EDGE_PUNCT) for p in _LIST_SPLIT_RE.split(_MS_RE.sub("", text)) if p.strip(_EDGE_PUNCT)]
        if len(parts) < 2:
            return None
        keys: list[str] = []
        for p in parts:
            h = self.whole(p)
            if h is None or self.reg.entries[h.key].umbrella:
                continue
            if h.key not in keys:
                keys.append(h.key)
        spec, _ = self._combine([Hit(k, "list", k) for k in keys])
        if len(spec) >= 2:
            return Match(None, "basket", candidates=[h.key for h in spec], basket=True)
        return None

    def _residual(self, text: str, umb: Hit) -> str:
        if umb.segment is not None:
            segs = self.segments(text)
            return ", ".join(s for i, (s, _) in enumerate(segs) if i != umb.segment)
        k = match_key(text).split()
        if umb.span:
            s, e = umb.span
            return " ".join(k[:s] + k[e:])
        return " ".join(k)


def _only_legal_after(words: list[str]) -> bool:
    return all(norm_name(w) in LEGAL_SUFFIXES or norm_name(w) in ("limited", "private", "india") for w in words)


__all__ = ["FUZZY_CUTOFF", "Hit", "Match", "Matcher", "is_acronym", "match_key"]
