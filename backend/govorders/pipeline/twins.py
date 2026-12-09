"""Document twins: the same letter filed on both exchanges (or re-filed) is one source.

Twins are found by sha256 first; otherwise by the *body text* — the normalised text with the
addressee block ("To, BSE Limited … Scrip Code" vs "National Stock Exchange … Symbol"),
letterhead/contact lines and digital-signature stamps removed — compared by hash, then by
word-shingle overlap.
"""

from __future__ import annotations

import hashlib
import re

_DROP_LINE_RE = re.compile(
    r"^\s*(?:to,?|the\s+(?:general\s+)?manager|(?:dept\.?|department)\s+of\s+corporate|listing\s+(?:department|centre|compliance)|"
    r"corporate\s+relationship|bse\s+limited|national\s+stock\s+exchange|the\s+national\s+stock|phiroze|p\.?\s*j\.?\s*towers|"
    r"dalal\s+street|exchange\s+plaza|bandra|kurla|plot\s+no\.?\s*c|g\s*block|mumbai\s*[-–]?\s*400|fort,?\s+mumbai|"
    r"(?:bse\s+)?scrip\s+code|(?:nse\s+)?symbol|security\s+id|isin|series|scrip\s+id|dear\s+sir|dear\s+madam|"
    r"sir\s*/\s*madam|kind\s+attn|ref\s*:|reference\s*:|cin\s*[:\-]|corporate\s+identity|e-?mail|website|www\.|tel\b|"
    r"phone|fax|mob(?:ile)?\b|regd\.?\s+office|registered\s+office|corporate\s+office|digitally\s+signed|"
    r"date\s*:\s*\d{4}[.\-/]\d{2}[.\-/]\d{2}|reason\s*:|location\s*:|signature\s+not\s+verified|page\s+\d+\s+of\s+\d+)",
    re.I,
)
_WORD_RE = re.compile(r"[a-z0-9]+")


def body_text(full_text: str) -> str:
    """Normalised letter body for twin detection (lower-case words, addressee/letterhead removed)."""
    keep = [ln for ln in (full_text or "").splitlines() if ln.strip() and not _DROP_LINE_RE.match(ln)]
    return " ".join(_WORD_RE.findall(" ".join(keep).lower()))


def text_hash(body: str) -> str | None:
    return hashlib.sha256(body.encode()).hexdigest() if len(body) >= 80 else None


def shingles(body: str, k: int = 4) -> set[int]:
    words = body.split()
    if len(words) < k:
        return {hash(" ".join(words))} if words else set()
    return {hash(" ".join(words[i:i + k])) for i in range(len(words) - k + 1)}


def overlap(a: set[int], b: set[int]) -> tuple[float, float]:
    """(Jaccard, containment of the smaller in the larger)."""
    if not a or not b:
        return 0.0, 0.0
    inter = len(a & b)
    return inter / len(a | b), inter / min(len(a), len(b))
