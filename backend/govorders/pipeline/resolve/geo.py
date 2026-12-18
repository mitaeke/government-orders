"""Gazetteer of Indian states (with CIN codes and cities) and of other countries."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

import yaml

from govorders.config import PACKAGE_DATA_DIR


@dataclass(frozen=True)
class State:
    name: str
    slug: str
    cin_codes: tuple[str, ...]
    aliases: tuple[str, ...]
    cities: tuple[str, ...]
    ut: bool = False


@dataclass(frozen=True)
class Country:
    name: str
    aliases: tuple[str, ...]
    demonyms: tuple[str, ...]


@dataclass
class Gazetteer:
    states: list[State]
    countries: list[Country]
    regions: list[str]
    _state_rx: re.Pattern | None = field(default=None, repr=False)
    _city_rx: re.Pattern | None = field(default=None, repr=False)
    _country_rx: re.Pattern | None = field(default=None, repr=False)
    _demonym_rx: re.Pattern | None = field(default=None, repr=False)
    _region_rx: re.Pattern | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self._state_names: dict[str, State] = {}
        self._city_names: dict[str, State] = {}
        for st in self.states:
            for n in (st.name, *st.aliases):
                self._state_names[n.lower()] = st
            for c in st.cities:
                self._city_names[c.lower()] = st
        self._country_names: dict[str, Country] = {}
        self._demonyms: dict[str, Country] = {}
        for c in self.countries:
            for n in (c.name, *c.aliases):
                self._country_names[n.lower()] = c
            for d in c.demonyms:
                self._demonyms[d.lower()] = c
        self._state_rx = _names_rx(self._state_names)
        self._city_rx = _names_rx(self._city_names)
        # short all-caps country codes (US, UK, UAE, KSA) only match in capitals
        self._country_rx = _names_rx({k: v for k, v in self._country_names.items() if len(k) > 3})
        self._country_caps = {n: c for c in self.countries for n in (c.name, *c.aliases) if len(n) <= 3 or "." in n}
        self._demonym_rx = _names_rx(self._demonyms)
        self._region_rx = _names_rx({r.lower(): r for r in self.regions})
        self.by_cin = {code: st for st in self.states for code in st.cin_codes}
        self.by_name = {st.name: st for st in self.states}

    # -- Indian states ---------------------------------------------------------------------------
    def states_in(self, text: str, *, cities: bool = True) -> list[State]:
        """States named in ``text`` (or implied by a city), in order of appearance, deduplicated."""
        found: list[tuple[int, State]] = []
        for m in self._state_rx.finditer(text or ""):
            found.append((m.start(), self._state_names[m.group(0).lower()]))
        if cities:
            for m in self._city_rx.finditer(text or ""):
                found.append((m.start(), self._city_names[m.group(0).lower()]))
        out: list[State] = []
        for _, st in sorted(found, key=lambda t: t[0]):
            if st not in out:
                out.append(st)
        return out

    def state(self, name: str | None) -> State | None:
        if not name:
            return None
        return self._state_names.get(name.strip().lower()) or self.by_name.get(name.strip())

    def is_place(self, text: str | None) -> bool:
        """``text`` is nothing but the name of an Indian state or city ("Jammu", "Navi Mumbai")."""
        t = " ".join((text or "").lower().replace(",", " ").split())
        return bool(t) and (t in self._state_names or t in self._city_names)

    # -- other countries -------------------------------------------------------------------------
    def countries_in(self, text: str, *, demonyms: bool = False) -> list[Country]:
        """Foreign countries named in ``text``; demonyms ("Danish") only on request."""
        text = text or ""
        found: list[tuple[int, Country]] = []
        for m in self._country_rx.finditer(text):
            found.append((m.start(), self._country_names[m.group(0).lower()]))
        for name, c in self._country_caps.items():
            for m in re.finditer(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])", text):
                found.append((m.start(), c))
        if demonyms:
            for m in self._demonym_rx.finditer(text):
                found.append((m.start(), self._demonyms[m.group(0).lower()]))
        out: list[Country] = []
        for _, c in sorted(found, key=lambda t: t[0]):
            if c not in out:
                out.append(c)
        return out

    def country(self, name: str | None) -> Country | None:
        if not name:
            return None
        return self._country_names.get(name.strip().lower())

    def foreign_region_in(self, text: str) -> str | None:
        m = self._region_rx.search(text or "")
        return m.group(0) if m else None


def _names_rx(names: dict) -> re.Pattern:
    alts = sorted((re.escape(n) for n in names), key=len, reverse=True)
    if not alts:
        return re.compile(r"(?!x)x")
    return re.compile(r"(?<![A-Za-z])(?:" + "|".join(alts) + r")(?![A-Za-z])", re.I)


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


@lru_cache(maxsize=1)
def gazetteer() -> Gazetteer:
    india = yaml.safe_load((PACKAGE_DATA_DIR / "geo" / "india.yaml").read_text(encoding="utf-8"))
    world = yaml.safe_load((PACKAGE_DATA_DIR / "geo" / "countries.yaml").read_text(encoding="utf-8"))
    states = [State(name=s["name"], slug=slugify(s["name"]), cin_codes=tuple(s.get("cin") or ()),
                    aliases=tuple(s.get("aliases") or ()), cities=tuple(s.get("cities") or ()), ut=bool(s.get("ut")))
              for s in india["states"]]
    countries = [Country(name=c["name"], aliases=tuple(c.get("aliases") or ()), demonyms=tuple(c.get("demonyms") or ()))
                 for c in world["countries"]]
    return Gazetteer(states=states, countries=countries, regions=list(world.get("regions") or []))


__all__ = ["Country", "Gazetteer", "State", "gazetteer", "slugify"]
