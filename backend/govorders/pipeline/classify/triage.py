"""Metadata-level triage of announcements (before any document is fetched).

Recall-oriented: it decides which attachments are worth fetching and classifying.  The
precise order / not-order decision is made later on the document text
(:mod:`govorders.pipeline.classify.document`).

Tiers
-----
``order``   official order subject/sub-category (BSE "Award of Order / Receipt of Order",
            "Bagging/receiving of order(s) or contract(s)", NSE "Bagging/Receiving of
            orders/contracts", and their ``-XBRL`` twins);
``hint``    the subject, headline or description mentions an order-like keyword;
``generic`` an uninformative subject ("General Updates", "Press Release", "Disclosure under
            Regulation 30" …) — misfiled orders hide here, so these are fetched too;
``skip``    a specific non-order topic (results, NAV, board meetings, trading window …).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache

import yaml

from govorders.config import PACKAGE_DATA_DIR


class Tier(StrEnum):
    ORDER = "order"
    HINT = "hint"
    GENERIC = "generic"
    SKIP = "skip"


@dataclass(frozen=True)
class Triage:
    tier: Tier
    reason: str
    xbrl: bool = False


@dataclass(frozen=True)
class _Rules:
    official: list[re.Pattern]
    hint: list[re.Pattern]
    generic: list[re.Pattern]
    skip: list[re.Pattern]
    hint_veto: list[re.Pattern]


def _compile(items: list[str]) -> list[re.Pattern]:
    return [re.compile(p, re.I) for p in items]


@lru_cache
def rules() -> _Rules:
    data = yaml.safe_load((PACKAGE_DATA_DIR / "classify" / "triage.yaml").read_text(encoding="utf-8"))
    return _Rules(
        official=_compile(data["official"]),
        hint=_compile(data["hint"]),
        generic=_compile(data["generic"]),
        skip=_compile(data["skip"]),
        hint_veto=_compile(data.get("hint_veto", [])),
    )


def _norm(*parts: str | None) -> str:
    text = " | ".join(p for p in parts if p)
    text = text.replace("_", " ")
    return re.sub(r"\s+", " ", text).strip()


def _first(patterns: list[re.Pattern], text: str) -> re.Pattern | None:
    for p in patterns:
        if p.search(text):
            return p
    return None


def triage_text(subject: str, detail: str = "", category: str = "") -> Triage:
    """Triage from a subject line (+ headline/description and exchange category)."""
    r = rules()
    subj = _norm(category, subject)
    full = _norm(category, subject, detail)
    xbrl = bool(re.search(r"-\s*XBRL\b", subject or "", re.I))
    if p := _first(r.official, subj):
        return Triage(Tier.ORDER, f"official:{p.pattern}", xbrl)
    hint = _first(r.hint, full)
    veto = _first(r.hint_veto, full)
    if hint and not veto:
        return Triage(Tier.HINT, f"hint:{hint.pattern}", xbrl)
    if p := _first(r.skip, subj):
        return Triage(Tier.SKIP, f"skip:{p.pattern}", xbrl)
    if p := _first(r.generic, subj):
        # A generic subject whose detail clearly names a non-order topic is skipped.
        if detail and (q := _first(r.skip, _norm(detail))):
            return Triage(Tier.SKIP, f"generic+skip-detail:{q.pattern}", xbrl)
        return Triage(Tier.GENERIC, f"generic:{p.pattern}", xbrl)
    if hint and veto:
        return Triage(Tier.GENERIC, f"hint-vetoed:{veto.pattern}", xbrl)
    return Triage(Tier.SKIP, "unlisted-subject", xbrl)


def triage_bse_row(row: dict) -> Triage:
    category = " / ".join(x for x in (row.get("CATEGORYNAME"), row.get("SUBCATNAME")) if x and x.strip() not in ("-", "None"))
    detail = _norm(row.get("HEADLINE"), row.get("MORE"))
    return triage_text(row.get("NEWSSUB") or "", detail, category)


def triage_nse_item(subject: str, description: str = "") -> Triage:
    return triage_text(subject or "", description or "")
