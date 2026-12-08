"""Annexure label → canonical field mapping (rules first, fuzzy variants as fallback)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import yaml
from rapidfuzz import fuzz

from govorders.config import PACKAGE_DATA_DIR


def fold_label(text: str) -> str:
    t = (text or "").lower()
    t = t.replace("’", "'").replace("‘", "'")
    t = re.sub(r"\(s\)", "s", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


@dataclass(frozen=True)
class FieldSpec:
    name: str
    rules: tuple[tuple[re.Pattern, float], ...]
    variants: tuple[str, ...]


# Specific labels first: "Whether … awarded by domestic/international entity" must not be read
# as the awarder, and "… nature of interest …" (promoter question) must not be read as nature.
FIELD_PRIORITY = (
    "ignore", "domestic_intl", "promoter_interest", "related_party", "outbound_party", "recipient", "end_client",
    "awarder", "terms", "consideration", "period", "order_date", "reference", "nature", "location",
)


@lru_cache
def lexicon() -> tuple[FieldSpec, ...]:
    data = yaml.safe_load((PACKAGE_DATA_DIR / "extract" / "label_lexicon.yaml").read_text(encoding="utf-8"))
    out = []
    names = sorted(data["fields"], key=lambda n: FIELD_PRIORITY.index(n) if n in FIELD_PRIORITY else 99)
    for name in names:
        spec = data["fields"][name]
        out.append(FieldSpec(
            name=name,
            rules=tuple(
                (re.compile(r["re"]), float(r.get("score", 1.0))) if isinstance(r, dict) else (re.compile(r), 1.0)
                for r in spec.get("rules", [])
            ),
            variants=tuple(fold_label(v) for v in spec.get("variants", [])),
        ))
    return tuple(out)


@dataclass(frozen=True)
class LabelMatch:
    field: str
    score: float  # 1.0 rule match, else fuzzy score in [0, 1]
    how: str


def match_label(label: str) -> LabelMatch | None:
    f = fold_label(label)
    if not f or len(f) < 3:
        return None
    for spec in lexicon():
        for rx, score in spec.rules:
            if rx.search(f):
                if spec.name == "ignore":
                    return None
                return LabelMatch(spec.name, score, f"rule:{rx.pattern}")
    best: LabelMatch | None = None
    for spec in lexicon():
        if spec.name == "ignore":
            continue
        for v in spec.variants:
            # token_sort (not token_set): a fragment of a long label must not score 100
            if len(f) < 0.6 * len(v):
                continue
            s = fuzz.token_sort_ratio(f, v) / 100.0
            if s >= 0.86 and (best is None or s > best.score):
                best = LabelMatch(spec.name, s, f"fuzzy:{v}")
    return best


_LABEL_STARTS: tuple[str, ...] = (
    "name of the entity", "name of entity", "name of the company", "name of the awarding", "name of awarding",
    "name of the client", "name of client", "name of the customer", "name of customer", "name of the party",
    "significant terms", "whether order", "whether the order", "whether contract", "whether domestic",
    "nature of", "time period", "broad consideration", "whether the promoter", "whether promoter",
    "whether the order s contract s would", "size of", "order value", "contract value", "value of",
    "date of", "scope of", "period of", "duration", "consideration", "customer", "client", "awarded by",
    "name of the project", "name of work", "description", "location", "execution period", "completion period",
)


def is_label_prefix(text: str) -> bool:
    """Strict: does ``text`` begin with one of the common annexure label openings?"""
    f = fold_label(text)
    return bool(f) and f.startswith(_LABEL_STARTS)


def is_label_start(text: str) -> bool:
    """Does ``text`` begin like an annexure label?  (Used to learn whitespace columns.)"""
    f = fold_label(text)
    if not f:
        return False
    if f.startswith(_LABEL_STARTS):
        return True
    m = match_label(text)
    return bool(m and m.score >= 0.99 and len(f) <= 120)
