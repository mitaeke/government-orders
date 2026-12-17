"""Sector and scheme tags for order events: deterministic weighted rules (``data/tags``).

The sector is the end market the order is for.  Evidence comes from the resolved awarder's
registry sector (a prior), the order's own description, the filing's headline, the letter
body and the names involved; each matched phrase is kept so the tag can be explained.
Schemes are tagged only on an explicit mention.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

from govorders.config import PACKAGE_DATA_DIR

TAGS_DIR = PACKAGE_DATA_DIR / "tags"

# how much a keyword found in each source counts, and the most one source can add
SOURCE_WEIGHT = {"nature": 1.0, "headline": 0.7, "awarder": 0.5, "company": 0.5, "body": 0.3}
SOURCE_CAP = {"awarder": 2.0, "company": 1.0, "body": 3.0}
BODY_CHARS = 6000
CACHE_MAX = 50_000  # tag results kept per distinct input (by content hash)


@dataclass(frozen=True)
class SectorRule:
    key: str
    label: str
    awarder_sectors: dict[str, float]
    keywords: tuple[tuple[float, re.Pattern[str]], ...]


@dataclass(frozen=True)
class SchemeRule:
    key: str
    label: str
    patterns: tuple[re.Pattern[str], ...]


@dataclass
class TagInput:
    nature: str = ""
    headline: str = ""
    body: str = ""
    awarder: str = ""
    company: str = ""
    awarder_sector: str | None = None

    def sources(self) -> list[tuple[str, str]]:
        return [("nature", self.nature or ""), ("headline", self.headline or ""), ("awarder", self.awarder or ""),
                ("company", self.company or ""), ("body", (self.body or "")[:BODY_CHARS])]

    def digest(self) -> str:
        h = hashlib.sha1(usedforsecurity=False)
        for _, text in self.sources():
            h.update(text.encode("utf-8", "replace"))
            h.update(b"\x00")
        h.update((self.awarder_sector or "").encode())
        return h.hexdigest()


@dataclass
class Scored:
    key: str
    score: float
    evidence: list[str] = field(default_factory=list)


@dataclass
class TagResult:
    sector: str | None
    sectors: list[Scored]  # the assigned sector first, then secondary ones
    schemes: list[Scored]


class Tagger:
    def __init__(self, tags_dir: Path = TAGS_DIR) -> None:
        sec = yaml.safe_load((tags_dir / "sectors.yaml").read_text(encoding="utf-8"))
        sch = yaml.safe_load((tags_dir / "schemes.yaml").read_text(encoding="utf-8"))
        self.min_score = float(sec.get("min_score", 2.0))
        self.secondary_ratio = float(sec.get("secondary_ratio", 0.6))
        self.sector_rules = [
            SectorRule(key=r["key"], label=r["label"],
                       awarder_sectors={k: float(v) for k, v in (r.get("awarder_sectors") or {}).items()},
                       keywords=tuple((float(w), re.compile(p, re.I)) for w, p in r.get("keywords") or []))
            for r in sec["sectors"]
        ]
        self.scheme_rules = [
            SchemeRule(key=r["key"], label=r["label"], patterns=tuple(re.compile(p, re.I) for p in r["patterns"]))
            for r in sch["schemes"]
        ]
        self.sector_labels = {r.key: r.label for r in self.sector_rules}
        self._cache: dict[str, TagResult] = {}
        self.scheme_labels = {r.key: r.label for r in self.scheme_rules}
        self.scheme_launched = {r["key"]: r.get("launched") for r in sch["schemes"]}

    def score_sectors(self, inp: TagInput) -> list[Scored]:
        sources = inp.sources()
        out: list[Scored] = []
        for rule in self.sector_rules:
            sc = Scored(rule.key, 0.0)
            prior = rule.awarder_sectors.get(inp.awarder_sector or "", 0.0)
            if prior:
                sc.score += prior
                sc.evidence.append(f"awarder sector: {inp.awarder_sector}")
            for src, text in sources:
                if not text:
                    continue
                add = 0.0
                for weight, rx in rule.keywords:
                    m = rx.search(text)
                    if m:
                        add += weight * SOURCE_WEIGHT[src]
                        sc.evidence.append(f"{src}: {m.group(0).strip()}")
                sc.score += min(add, SOURCE_CAP.get(src, add))
            if sc.score > 0:
                sc.score = round(sc.score, 2)
                out.append(sc)
        out.sort(key=lambda s: (-s.score, s.key))
        return out

    def find_schemes(self, inp: TagInput) -> list[Scored]:
        found: list[Scored] = []
        for rule in self.scheme_rules:
            ev: list[str] = []
            for src, text in inp.sources():
                if src == "company" or not text:
                    continue
                for rx in rule.patterns:
                    m = rx.search(text)
                    if m:
                        ev.append(f"{src}: {m.group(0).strip()}")
                        break
            if ev:
                found.append(Scored(rule.key, 1.0, ev))
        return found

    def tag(self, inp: TagInput) -> TagResult:
        """Tags for one order (cached by content: re-running over unchanged events is cheap)."""
        key = inp.digest()
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        res = self._tag(inp)
        if len(self._cache) >= CACHE_MAX:
            self._cache.clear()
        self._cache[key] = res
        return res

    def _tag(self, inp: TagInput) -> TagResult:
        scored = self.score_sectors(inp)
        keep: list[Scored] = []
        if scored and scored[0].score >= self.min_score:
            top = scored[0].score
            keep = [s for s in scored if s.score >= max(self.min_score, self.secondary_ratio * top)]
        return TagResult(sector=keep[0].key if keep else None, sectors=keep, schemes=self.find_schemes(inp))


@lru_cache(maxsize=1)
def default_tagger() -> Tagger:
    return Tagger()
