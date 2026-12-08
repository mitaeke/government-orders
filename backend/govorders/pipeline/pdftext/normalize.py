"""Text normalisation and repair.

* **CID ligature repair** — PDFs produced by Word with Calibri often lack a usable ToUnicode
  entry for ligature glyphs, so pdfminer emits ``(cid:415)`` for "ti" ("Na(cid:415)onal"),
  ``(cid:414)`` for "tf" and ``(cid:425)`` for "tt".  The mapping differs between fonts, so
  for each document every code is decided by a *dictionary vote*: each candidate ligature
  is substituted in every word that contains the code and the candidate producing the most
  dictionary words wins (with a margin).  pdfium's text for the same glyphs uses odd code
  points (Ɵ, ƞ, Ʃ …) that are mapped the same way.
* rupee-sign artefacts (the Rupee Foradian backtick, private-use glyphs), Devanagari digits,
  typographic quotes/dashes, NFKC, whitespace.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache

from govorders.config import PACKAGE_DATA_DIR

CID_RE = re.compile(r"\(cid:(\d+)\)")
# letters and cid tokens forming one word
CID_WORD_RE = re.compile(r"(?:[A-Za-z]|\(cid:\d+\))+")

LIGATURES = ["ti", "tf", "tt", "ft", "fi", "fl", "ff", "ffi", "ffl", "fb", "fh", "fj", "fk", "th", "st", "ct", "Th"]
SINGLE_LETTERS = list("abcdefghijklmnopqrstuvwxyz")

# pdfium / ToUnicode code points that Word's Calibri export uses for ligature glyphs.
ODD_LIGATURE_CHARS = {
    "Ɵ": "ti",  # Ɵ
    "ƞ": "tf",  # ƞ
    "Ʃ": "tt",  # Ʃ
    "ƫ": "ft",  # ƫ (rare)
}

# Weak priors seen in Calibri exports; used only to break ties in the vote.
CID_PRIORS = {"415": "ti", "414": "tf", "425": "tt", "427": "ft", "332": "fi", "333": "fl"}

DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

_QUOTES = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
    " ": " ", " ": " ", " ": " ", " ": " ", " ": " ", "\u200b": "", "\u200c": "",
    "\u200d": "", "\ufeff": "", "­": "",
})


@lru_cache
def vocabulary() -> frozenset[str]:
    path = PACKAGE_DATA_DIR / "lexicon" / "words_en.txt"
    words: set[str] = set()
    if path.exists():
        for ln in path.read_text(encoding="utf-8").splitlines():
            w = ln.strip().lower()
            if w and not w.startswith("#"):
                words.add(w)
    return frozenset(words)


def _substitute(word: str, mapping: dict[str, str]) -> str | None:
    """Replace all cid tokens of ``word`` using ``mapping``; None if a code is unmapped."""
    out = []
    pos = 0
    for m in CID_RE.finditer(word):
        out.append(word[pos:m.start()])
        rep = mapping.get(m.group(1))
        if rep is None:
            return None
        out.append(rep)
        pos = m.end()
    out.append(word[pos:])
    return "".join(out)


def decide_cid_map(texts: list[str], extra_vocab: set[str] | None = None) -> tuple[dict[str, str], set[str]]:
    """Decide a mapping for every ``(cid:N)`` code appearing in ``texts``.

    Returns ``(mapping, unresolved_codes)``.
    """
    vocab = set(vocabulary())
    if extra_vocab:
        vocab |= {w.lower() for w in extra_vocab}
    words: Counter[str] = Counter()
    codes: set[str] = set()
    for t in texts:
        for w in CID_WORD_RE.findall(t):
            if "(cid:" in w:
                words[w] += 1
                codes.update(CID_RE.findall(w))
    if not codes:
        return {}, set()
    mapping: dict[str, str] = {}
    for _ in range(3):  # iterate so codes that co-occur can use each other's decisions
        changed = False
        for code in sorted(codes):
            scores: dict[str, int] = defaultdict(int)
            for cand in LIGATURES + SINGLE_LETTERS:
                trial = dict(mapping)
                trial[code] = cand
                for w in words:
                    if f"(cid:{code})" not in w:
                        continue
                    sub = _substitute(w, trial)
                    if sub and sub.lower() in vocab:
                        scores[cand] += 1  # distinct words, not occurrences
            if not scores:
                if code in CID_PRIORS and code not in mapping:
                    mapping[code] = CID_PRIORS[code]  # no dictionary evidence either way: use the prior
                    changed = True
                continue
            ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0] != CID_PRIORS.get(code)))
            best, best_n = ranked[0]
            second_n = ranked[1][1] if len(ranked) > 1 else 0
            single = len(best) == 1
            need = 3 if single else 1
            ok = best_n >= need and (best_n >= 2 * second_n or (best_n > second_n and best == CID_PRIORS.get(code)))
            if ok and mapping.get(code) != best:
                mapping[code] = best
                changed = True
        if not changed:
            break
    unresolved = codes - set(mapping)
    return mapping, unresolved


def apply_cid_map(text: str, mapping: dict[str, str]) -> str:
    if "(cid:" not in text:
        return text
    return CID_RE.sub(lambda m: mapping.get(m.group(1), "�"), text)


_RUPEE_BEFORE_DIGIT = re.compile(r"[`\ue000-\uf8ff](?=\s?\d)")
# A '%' or '¥' directly before an Indian-grouped number is a mis-mapped rupee glyph:
# "%7,54,52,740" / "¥ 27,36,000" (a percentage never precedes its number).
_GLYPH_BEFORE_INDIAN_NUMBER = re.compile(r"(?<![\d.])[%¥](?=\s?(?:\d{1,2},)?\d{1,2},\d{2},\d{3}\b)")
_RS_GLYPH = re.compile(r"(?<![A-Za-z])R\s?s\s?\.(?=\s?\d)")


def normalize_text(text: str) -> str:
    """Normalise one line/segment of PDF text (does not join lines)."""
    if not text:
        return ""
    for ch, rep in ODD_LIGATURE_CHARS.items():
        if ch in text:
            text = text.replace(ch, rep)
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_QUOTES).translate(DEVANAGARI_DIGITS)
    text = _RUPEE_BEFORE_DIGIT.sub("₹", text)
    text = _GLYPH_BEFORE_INDIAN_NUMBER.sub("₹", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


_HYPHEN_END = re.compile(r"([A-Za-z]{2,})-$")


def join_lines(lines: list[str]) -> str:
    """Join lines into a paragraph text, repairing end-of-line hyphenation."""
    vocab = vocabulary()
    out: list[str] = []
    for ln in lines:
        ln = ln.strip()
        if not ln:
            out.append("\n")
            continue
        if out and out[-1] not in ("\n",):
            prev = out[-1]
            m = _HYPHEN_END.search(prev)
            if m and ln[:1].islower():
                head = m.group(1)
                tail = re.match(r"[a-z]+", ln)
                joined = (head + (tail.group(0) if tail else "")).lower()
                if joined in vocab:
                    out[-1] = prev[:-1] + ln
                    continue
                out[-1] = prev + ln
                continue
        out.append(ln)
    text = ""
    for piece in out:
        if piece == "\n":
            text = text.rstrip(" ") + "\n"
        else:
            text += ("" if not text or text.endswith("\n") else "\n") + piece
    return text


def fold(text: str) -> str:
    """Aggressive folding for comparisons: lowercase alnum tokens separated by single spaces."""
    text = normalize_text(text).lower()
    text = re.sub(r"[^0-9a-zऀ-ॿ₹]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()
