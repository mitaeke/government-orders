"""Awarder registry: the YAML files in ``data/awarders/`` → validated entries → database rows.

The registry is the reviewed, version-controlled record of who awards orders: names and aliases,
the parent hierarchy (Ministry of Railways → Northern Railway), state or country, and
effective-dated shareholdings with their sources.  State governments are generated from the
gazetteer (``gov-<state-slug>``).  :func:`load_registry` validates everything (unknown parents,
holders, kinds, states and countries, holdings over 100% are errors); :func:`sync_registry`
writes it to the ``awarders`` tables, keyed by ``key``, so ids stay stable across reloads.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

import yaml
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from govorders.config import PACKAGE_DATA_DIR
from govorders.pipeline.resolve.geo import Gazetteer, gazetteer, slugify
from govorders.util.names import norm_name

REGISTRY_DIR = PACKAGE_DATA_DIR / "awarders"
GEO_DIR = PACKAGE_DATA_DIR / "geo"

# Government by type: ownership does not depend on shareholdings.
GOVT_BY_TYPE = {"central_govt", "state_govt", "ministry", "department", "armed_force", "police", "statutory",
                "autonomous", "local_body", "psu_bank", "psu_insurer"}
# Government companies by kind: government unless recorded holdings say otherwise.
GOVT_COMPANY_KINDS = {"cpse", "spse", "govt_jv"}
FOREIGN_KINDS = {"foreign_govt", "foreign_soe", "multilateral", "foreign_company"}
OTHER_KINDS = {"company", "cooperative", "non_profit"}
KINDS = GOVT_BY_TYPE | GOVT_COMPANY_KINDS | FOREIGN_KINDS | OTHER_KINDS
# central_govt / state_govt / govt_entity: a government holder named without a registry key (counts in full);
# look_through: a holder whose own ownership decides (the default for keyed holders);
# fi_portfolio: a financial investor's portfolio stake (counts only with the toggle);
# foreign_sovereign: a foreign state's stake (never Indian government); private: everyone else.
HOLDER_KINDS = {"central_govt", "state_govt", "govt_entity", "look_through", "fi_portfolio", "foreign_sovereign", "private"}
OWNERSHIPS = {"GOVERNMENT", "GOVT_LINKED", "PRIVATE", "UNKNOWN"}
ENTRY_FIELDS = {"key", "name", "kind", "aliases", "parent", "state", "country", "sector", "cin", "isin", "holdings",
                "umbrella", "ambiguous", "verified", "source", "notes", "ownership"}
HOLDING_FIELDS = {"holder", "holder_name", "kind", "pct", "from", "to", "source", "verified"}
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class RegistryError(ValueError):
    """The registry files are inconsistent; every problem found is listed."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("registry is invalid:\n  " + "\n  ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Holding:
    holder_key: str | None
    holder_name: str
    kind: str
    pct: float
    start: date | None = None
    end: date | None = None
    source: str | None = None
    verified: bool = False

    def active(self, on: date) -> bool:
        return (self.start is None or self.start <= on) and (self.end is None or on <= self.end)


@dataclass
class Entry:
    key: str
    name: str
    kind: str
    file: str
    aliases: list[str] = field(default_factory=list)
    parent: str | None = None
    state: str | None = None
    country: str | None = None
    sector: str | None = None
    cin: str | None = None
    isin: str | None = None
    holdings: list[Holding] = field(default_factory=list)
    umbrella: bool = False
    ambiguous: list[str] = field(default_factory=list)
    verified: bool = False
    source: str | None = None
    notes: str | None = None
    ownership: str | None = None  # explicit override (cooperatives, non-profits)

    @property
    def domicile(self) -> str:
        if self.kind in FOREIGN_KINDS or (self.country and self.country != "India"):
            return "INTERNATIONAL"
        return "DOMESTIC"

    def names(self) -> list[str]:
        return list(dict.fromkeys([self.name, *self.aliases]))


@dataclass
class Registry:
    entries: dict[str, Entry]
    version: str
    gaz: Gazetteer
    warnings: list[str] = field(default_factory=list)

    def get(self, key: str | None) -> Entry | None:
        return self.entries.get(key) if key else None

    def ancestors(self, key: str) -> list[str]:
        """``key`` and its parents up to the root (cycle-safe)."""
        out: list[str] = []
        k: str | None = key
        while k and k not in out and k in self.entries:
            out.append(k)
            k = self.entries[k].parent
        return out

    def related(self, a: str, b: str) -> bool:
        """One is an ancestor of the other (Northern Railway and the Ministry of Railways)."""
        return a == b or a in self.ancestors(b) or b in self.ancestors(a)

    def state_umbrella(self, key: str) -> Entry | None:
        """The state government an entry sits under, if any."""
        for k in self.ancestors(key):
            e = self.entries[k]
            if e.kind == "state_govt":
                return e
        return None


# ---------------------------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------------------------
def _registry_files(directory: Path) -> list[Path]:
    return sorted(p for p in directory.glob("*.yaml") if p.is_file())


def registry_version(directory: Path = REGISTRY_DIR, geo_dir: Path = GEO_DIR) -> str:
    h = hashlib.sha256()
    for p in [*_registry_files(directory), *_registry_files(geo_dir)]:
        h.update(p.name.encode())
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:16]


def _as_date(v, problems: list[str], where: str) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except ValueError:
        problems.append(f"{where}: bad date {v!r}")
        return None


def _str_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    return [str(x) for x in v if x is not None and str(x).strip()]


def state_government_entries(gaz: Gazetteer) -> list[Entry]:
    """``gov-<slug>`` umbrella entries for every state and union territory."""
    out: list[Entry] = []
    for st in gaz.states:
        names = [st.name, *[a for a in st.aliases if len(a) > 3 and not a.isupper()]]
        aliases: list[str] = []
        for n in names:
            aliases += [f"Government of {n}", f"{n} Government", f"State Government of {n}", f"{n} State Government",
                        f"Govt of {n}", f"Govt. of {n}", f"{n} Govt", f"Govt. of {n} State", f"Government of the State of {n}"]
            if st.ut:
                aliases += [f"Union Territory of {n}", f"UT of {n}", f"Administration of {n}", f"{n} Administration",
                            f"UT Administration of {n}", f"Union Territory Administration of {n}"]
        if st.name == "Delhi":
            aliases += ["GNCTD", "Government of NCT of Delhi", "Government of National Capital Territory of Delhi",
                        "Govt. of NCT of Delhi", "GNCT of Delhi", "Government of the National Capital Territory of Delhi"]
        out.append(Entry(key=f"gov-{st.slug}", name=f"Government of {st.name}", kind="state_govt", file="geo/india.yaml",
                         aliases=list(dict.fromkeys(aliases)), state=st.name, umbrella=True, verified=True))
    return out


def load_registry(directory: Path = REGISTRY_DIR, *, gaz: Gazetteer | None = None) -> Registry:
    gaz = gaz or gazetteer()
    problems: list[str] = []
    warnings: list[str] = []
    entries: dict[str, Entry] = {e.key: e for e in state_government_entries(gaz)}
    raw_holdings: dict[str, list[tuple[dict, str]]] = {}

    for path in _registry_files(directory):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        defaults = dict(doc.get("defaults") or {})
        blocks: list[tuple[dict, list]] = [(defaults, doc.get("entries") or [])]
        for g in doc.get("groups") or []:
            st = g.get("state")
            gd = dict(defaults)
            if st:
                if gaz.state(st) is None:
                    problems.append(f"{path.name}: unknown group state {st!r}")
                else:
                    gd.update(state=gaz.state(st).name, parent=f"gov-{gaz.state(st).slug}")
            gd.update(g.get("defaults") or {})
            blocks.append((gd, g.get("entries") or []))
        for dflt, items in blocks:
            for i, raw in enumerate(items):
                where = f"{path.name}#{i}"
                if not isinstance(raw, dict):
                    problems.append(f"{where}: entry is not a mapping")
                    continue
                unknown = set(raw) - ENTRY_FIELDS
                if unknown:
                    problems.append(f"{where}: unknown fields {sorted(unknown)}")
                d = {**dflt, **raw}
                key = str(d.get("key") or "").strip()
                where = f"{path.name}:{key or i}"
                if not key or not _KEY_RE.match(key):
                    problems.append(f"{where}: missing or malformed key")
                    continue
                if key in entries:
                    problems.append(f"{where}: duplicate key (also in {entries[key].file})")
                    continue
                kind = str(d.get("kind") or "")
                if kind not in KINDS:
                    problems.append(f"{where}: unknown kind {kind!r}")
                own = d.get("ownership")
                if own is not None and own not in OWNERSHIPS:
                    problems.append(f"{where}: unknown ownership {own!r}")
                state = d.get("state")
                if state is not None and gaz.state(state) is None:
                    problems.append(f"{where}: unknown state {state!r}")
                country = d.get("country")
                if country is not None and country != "India" and gaz.country(country) is None:
                    problems.append(f"{where}: unknown country {country!r}")
                e = Entry(key=key, name=str(d.get("name") or "").strip(), kind=kind, file=path.name,
                          aliases=_str_list(d.get("aliases")), parent=d.get("parent") or None,
                          state=gaz.state(state).name if state and gaz.state(state) else None,
                          country=country or None, sector=d.get("sector") or None, cin=d.get("cin") or None,
                          isin=d.get("isin") or None, umbrella=bool(d.get("umbrella")),
                          ambiguous=_str_list(d.get("ambiguous")), verified=bool(d.get("verified")),
                          source=d.get("source") or None, notes=d.get("notes") or None, ownership=own)
                if not e.name:
                    problems.append(f"{where}: missing name")
                if e.parent == key:
                    problems.append(f"{where}: is its own parent")
                for amb in e.ambiguous:
                    if amb not in e.names():
                        problems.append(f"{where}: ambiguous alias {amb!r} is not one of its names")
                entries[key] = e
                raw_holdings[key] = [(h, where) for h in (d.get("holdings") or [])]

    # second pass: parents and holdings refer to keys that now all exist
    for key, e in entries.items():
        if e.parent and e.parent not in entries:
            problems.append(f"{e.file}:{key}: unknown parent {e.parent!r}")
        for h, where in raw_holdings.get(key, []):
            if not isinstance(h, dict):
                problems.append(f"{where}: holding is not a mapping")
                continue
            unknown = set(h) - HOLDING_FIELDS
            if unknown:
                problems.append(f"{where}: holding has unknown fields {sorted(unknown)}")
            hk = h.get("holder") or None
            if hk is not None and hk not in entries:
                problems.append(f"{where}: unknown holder {hk!r}")
                continue
            if hk is None and not h.get("holder_name"):
                problems.append(f"{where}: holding without holder or holder_name")
                continue
            kind = h.get("kind") or ("look_through" if hk else None)
            if kind not in HOLDER_KINDS:
                problems.append(f"{where}: holding kind {kind!r} unknown (holder_name needs an explicit kind)")
                continue
            try:
                pct = float(h.get("pct"))
            except (TypeError, ValueError):
                problems.append(f"{where}: holding pct {h.get('pct')!r} is not a number")
                continue
            if not 0 < pct <= 100:
                problems.append(f"{where}: holding pct {pct} outside (0, 100]")
            start, end = _as_date(h.get("from"), problems, where), _as_date(h.get("to"), problems, where)
            if start and end and end < start:
                problems.append(f"{where}: holding ends before it starts")
            name = str(h.get("holder_name") or (entries[hk].name if hk else ""))
            e.holdings.append(Holding(holder_key=hk, holder_name=name, kind=kind, pct=pct, start=start, end=end,
                                      source=h.get("source") or None, verified=bool(h.get("verified"))))
        # holdings must not exceed 100% on any day (checked at every boundary date)
        days = {d for hh in e.holdings for d in (hh.start, hh.end) if d} | {date.today()}
        for day in days:
            tot = sum(hh.pct for hh in e.holdings if hh.active(day))
            if tot > 100.5:
                problems.append(f"{e.file}:{key}: holdings total {tot:.2f}% on {day}")
    # parent cycles
    for key in entries:
        seen: list[str] = []
        k: str | None = key
        while k and k in entries:
            if k in seen:
                problems.append(f"parent cycle: {' -> '.join([*seen, k])}")
                break
            seen.append(k)
            k = entries[k].parent
    if problems:
        raise RegistryError(sorted(set(problems)))
    return Registry(entries=entries, version=registry_version(directory), gaz=gaz, warnings=warnings)


@lru_cache(maxsize=1)
def default_registry() -> Registry:
    return load_registry()


# ---------------------------------------------------------------------------------------------
# database sync
# ---------------------------------------------------------------------------------------------
@dataclass
class SyncStats:
    added: int = 0
    updated: int = 0
    removed: int = 0
    aliases: int = 0
    holdings: int = 0
    version: str = ""

    def __str__(self) -> str:
        return (f"registry {self.version}: added={self.added} updated={self.updated} removed={self.removed} "
                f"aliases={self.aliases} holdings={self.holdings}")


def sync_registry(session: Session, reg: Registry | None = None) -> SyncStats:
    """Write the registry to the database: upsert by key, replace aliases and holdings, and delete
    registry awarders that are no longer in the files (references to them are cleared first)."""
    from govorders.db.models import Awarder, AwarderAlias, AwarderShareholding, IngestState, OrderEvent, OrderItem
    from govorders.pipeline.resolve.matcher import is_acronym, match_key
    from govorders.pipeline.resolve.ownership import entity_class

    reg = reg or default_registry()
    st = SyncStats(version=reg.version)
    existing = {a.key: a for a in session.scalars(select(Awarder))}
    rows: dict[str, Awarder] = {}
    today = date.today()
    for key, e in reg.entries.items():
        row = existing.get(key)
        if row is None:
            row = Awarder(key=key)
            session.add(row)
            st.added += 1
        else:
            st.updated += 1
        cls = entity_class(reg, key, today)
        row.name, row.kind, row.domicile = e.name, e.kind, e.domicile
        row.ownership, row.subclass = cls.ownership, cls.subclass
        row.short_name = next((a for a in e.aliases if is_acronym(a)), None)
        row.state, row.country, row.cin, row.sector = e.state, e.country, e.cin, e.sector
        row.notes, row.source, row.verified = e.notes, "registry", e.verified
        row.aliases.clear()
        row.shareholdings.clear()
        rows[key] = row
    session.flush()
    for key, e in reg.entries.items():
        row = rows[key]
        row.parent_id = rows[e.parent].id if e.parent else None
        seen: set[str] = set()
        for alias in e.names():
            k = match_key(alias)
            if not k or k in seen:
                continue
            seen.add(k)
            row.aliases.append(AwarderAlias(alias=alias, alias_norm=k, is_acronym=is_acronym(alias)))
            st.aliases += 1
        for h in e.holdings:
            row.shareholdings.append(AwarderShareholding(
                holder_name=h.holder_name, holder_awarder_id=rows[h.holder_key].id if h.holder_key else None,
                holder_kind=h.kind, pct=h.pct, effective_from=h.start, effective_to=h.end, source=h.source,
                verified=h.verified))
            st.holdings += 1
    stale = [a for k, a in existing.items() if k not in reg.entries and a.source == "registry"]
    if stale:
        ids = [a.id for a in stale]
        session.execute(update(OrderItem).where(OrderItem.awarder_id.in_(ids)).values(awarder_id=None))
        session.execute(update(OrderEvent).where(OrderEvent.awarder_id.in_(ids)).values(awarder_id=None))
        session.execute(update(Awarder).where(Awarder.parent_id.in_(ids)).values(parent_id=None))
        session.execute(update(AwarderShareholding).where(AwarderShareholding.holder_awarder_id.in_(ids))
                        .values(holder_awarder_id=None))
        for a in stale:
            session.delete(a)
        st.removed = len(stale)
    state = session.get(IngestState, "registry_version") or IngestState(key="registry_version")
    state.value = {"version": reg.version, "entries": len(reg.entries)}
    state.updated_at = datetime.now().astimezone()
    session.merge(state)
    session.flush()
    return st


def norm_key(s: str) -> str:
    """Normalised form used for registry lookups (legal suffixes dropped)."""
    return norm_name(s, drop_legal=True)


__all__ = ["FOREIGN_KINDS", "GOVT_BY_TYPE", "GOVT_COMPANY_KINDS", "HOLDER_KINDS", "KINDS", "Entry", "Holding",
           "Registry", "RegistryError", "SyncStats", "default_registry", "load_registry", "registry_version",
           "slugify", "state_government_entries", "sync_registry"]
