"""Resolve stage: who gave each order, and which dashboard section it belongs to.

For every order item: match the awarder name against the registry (or classify it by rule, by its
CIN, by the XBRL counterparty group, or — when the name is withheld — by its description), then set
the class columns: domicile, ownership, subclass, the government percentage as of the order date
(with and without financial investors' portfolio stakes), the source and confidence of the class,
state and country.  The section is decided at query time from these (threshold and toggle are user
settings).  Class doubts are recorded in ``awarder_match["reasons"]``; they do not send an item to
review — an awarder that cannot be classed lands in Mixed / Unclassified instead.

Domicile precedence: registry > the filing's own statement (domestic/international, counterparty
country) > CIN > rules > description.  A disagreement adds ``class:domicile_conflict``.
"""

from __future__ import annotations

import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from govorders.pipeline.extract.entities import entity_list
from govorders.pipeline.resolve.matcher import Match, Matcher
from govorders.pipeline.resolve.ownership import DEFAULT_THRESHOLD, entity_class
from govorders.pipeline.resolve.registry import Registry, default_registry, sync_registry
from govorders.pipeline.resolve.rules import RuleClass, classify_cin, classify_descriptor, classify_name
from govorders.pipeline.resolve.stated import Statement, cell_tag, find_statement, gov_level

log = logging.getLogger(__name__)

GOVT_OWNERSHIPS = ("GOVERNMENT", "GOVT_LINKED")
_HIGH_METHODS = {"exact", "compact", "acronym", "segment", "segment_acronym"}
# classes the filing's own statement does not override: a curated registry entry, the registrar's CIN, a reviewer
_DECIDED_SOURCES = ("registry", "review", "cin:")
_CENTRAL_PSU_WORDS = re.compile(r"\b(?:central|union|defence|defense|cpse|navratna|navaratna|maharatna|miniratna|mini ratna)\b")


@dataclass
class Resolution:
    key: str | None = None  # registry entry
    domicile: str = "UNKNOWN"
    ownership: str = "UNKNOWN"
    subclass: str = "unknown"
    govt_pct: float | None = None
    govt_pct_fi: float | None = None
    source: str | None = None
    confidence: str | None = None
    state: str | None = None
    country: str | None = None
    match: dict | None = None
    reasons: list[str] = field(default_factory=list)
    path: list[str] = field(default_factory=list)

    def as_json(self) -> dict:
        d = dict(self.match or {})
        d["class"] = {"domicile": self.domicile, "ownership": self.ownership, "subclass": self.subclass,
                      "source": self.source, "confidence": self.confidence}
        if self.path:
            d["ownership_path"] = self.path
        if self.reasons:
            d["reasons"] = list(dict.fromkeys([*d.get("reasons", []), *self.reasons]))
        return d


def _from_rule(rc: RuleClass, *, source: str | None = None) -> Resolution:
    return Resolution(domicile=rc.domicile, ownership=rc.ownership, subclass=rc.subclass, source=source or rc.rule,
                      confidence=rc.confidence, state=rc.state, country=rc.country, reasons=list(rc.reasons))


def _combine(parts: list[Resolution]) -> Resolution:
    """The class of a basket of awarders: government only when every one is, one shared ownership
    otherwise, and UNKNOWN for a mix."""
    doms = {p.domicile for p in parts}
    owns = {p.ownership for p in parts}
    r = Resolution(subclass="basket")
    r.domicile = doms.pop() if len(doms) == 1 else "UNKNOWN"
    if owns <= set(GOVT_OWNERSHIPS):
        r.ownership = "GOVERNMENT" if owns == {"GOVERNMENT"} else "GOVT_LINKED"
        pcts = [p.govt_pct for p in parts if p.govt_pct is not None]
        r.govt_pct = min(pcts) if len(pcts) == len(parts) else None
        fis = [p.govt_pct_fi for p in parts if p.govt_pct_fi is not None]
        r.govt_pct_fi = min(fis) if len(fis) == len(parts) else None
    elif len(owns) == 1:
        r.ownership = owns.pop()
    else:
        r.ownership = "UNKNOWN"
        r.reasons.append("class:mixed_basket")
    states = {p.state for p in parts}
    r.state = states.pop() if len(states) == 1 else None
    countries = {p.country for p in parts}
    r.country = countries.pop() if len(countries) == 1 else None
    return r


class Resolver:
    def __init__(self, reg: Registry | None = None, *, threshold: float = DEFAULT_THRESHOLD) -> None:
        self.reg = reg or default_registry()
        self.matcher = Matcher(self.reg)
        self.threshold = threshold

    # -- the registry ------------------------------------------------------------------------------
    def _from_entry(self, key: str, on: date, m: Match | None = None) -> Resolution:
        e = self.reg.entries[key]
        cls = entity_class(self.reg, key, on, threshold=self.threshold)
        conf = "high" if (m is None or m.method in _HIGH_METHODS) else "medium"
        if cls.basis == "holdings" and not cls.verified and conf == "high":
            conf = "medium"  # the class rests on shareholding figures not yet checked against a source
        r = Resolution(key=key, domicile=cls.domicile, ownership=cls.ownership, subclass=cls.subclass,
                       govt_pct=cls.govt_pct, govt_pct_fi=cls.govt_pct_fi, source="registry", confidence=conf,
                       state=e.state, country=e.country or ("India" if cls.domicile == "DOMESTIC" else None),
                       match=m.as_json() if m else {"key": key, "method": "key"}, path=cls.path)
        if r.state is None and cls.domicile == "DOMESTIC":
            umb = self.reg.state_umbrella(key)
            r.state = umb.state if umb else None
        return r

    def _from_umbrella(self, m: Match, on: date) -> Resolution:
        r = self._from_entry(m.umbrella, on, m)
        r.key = None  # an umbrella names the government, not the body that awarded the order
        r.source = "registry:umbrella"
        rc = classify_name(m.residual, gaz=self.reg.gaz) if m.residual else None
        umb = self.reg.entries[m.umbrella]
        is_state = umb.kind == "state_govt"
        if rc is not None and rc.ownership == "GOVERNMENT" and rc.domicile != "INTERNATIONAL":
            sub = rc.subclass
            if sub in ("government", "central_govt", "state_govt"):
                sub = "state_govt" if is_state else "central_govt"
            elif sub == "cpse" and is_state:
                sub = "spse"
            r.subclass = sub
        elif rc is not None and rc.rule in ("rule:company_suffix", "rule:firm_name", "rule:govt_like_company"):
            r.subclass = "spse" if is_state else "cpse"  # "X Limited (A Government of Gujarat Undertaking)"
        return r

    def _from_basket(self, keys: list[str], on: date, m: Match) -> Resolution:
        r = _combine([self._from_entry(k, on) for k in keys])
        r.source, r.confidence, r.match = "registry:basket", "high", m.as_json()
        return r

    def _from_list(self, names: list[str], on: date) -> Resolution:
        """Several companies named in one field (each a complete name): each is resolved on its own and
        the order is a basket, government only when every awarder is."""
        parts = [self.resolve_name(n, on) or Resolution() for n in names]
        r = _combine(parts)
        keys = [p.key for p in parts]
        r.source = "registry:basket" if all(keys) else "list"
        r.confidence = "high" if all(keys) else ("medium" if "UNKNOWN" not in {p.ownership for p in parts} else "low")
        r.match = {"key": None, "method": "list", "parts": names, "candidates": [k for k in keys if k]}
        r.reasons += [x for p in parts for x in p.reasons if x.startswith("class:")]
        return r

    # -- one awarder ---------------------------------------------------------------------------------
    def resolve_name(self, name: str, on: date, *, unit: str | None = None) -> Resolution | None:
        names = entity_list(", ".join(x for x in (name, unit) if x))
        if names:
            return self._from_list(names, on)
        m = self.matcher.match(name)
        if (m is None or not (m.key or m.basket or m.umbrella)) and unit:
            mu = self.matcher.match(unit)
            if mu is not None and (mu.key or mu.umbrella):
                mu.method = f"unit:{mu.method}"
                m = mu
        if m is not None and m.key:
            r = self._from_entry(m.key, on, m)
            r.reasons += m.reasons
            return r
        if m is not None and m.basket:
            return self._from_basket(m.candidates, on, m)
        if m is not None and m.umbrella:
            return self._from_umbrella(m, on)
        rc = classify_name(name, gaz=self.reg.gaz)
        if m is not None and m.candidates:  # several unrelated registry bodies named: class only if they agree
            b = self._from_basket(m.candidates, on, m)
            b.subclass, b.source, b.confidence = "unknown", "registry:candidates", "low"
            b.reasons.append("awarder:multiple_candidates")
            if b.ownership != "UNKNOWN":
                return b
        if rc is None:
            return None
        r = _from_rule(rc)
        r.match = m.as_json() if m else {"key": None, "method": "rule"}
        if r.subclass == "government" and not r.state and unit:
            # "Director General of Police" + unit "Mumbai, Maharashtra": a state body
            states = self.reg.gaz.states_in(unit)
            if len(states) == 1:
                r.subclass, r.state = "state_govt", states[0].name
                r.reasons.append("class:state_from_unit")
        if m is not None and m.near_misses and rc.ownership == "PRIVATE":
            govt_near = [k for k in m.near_misses
                         if entity_class(self.reg, k, on, threshold=self.threshold).ownership in GOVT_OWNERSHIPS]
            if govt_near:  # "HPCL Rajasthan Refinery Limited": a company named after a government company
                r.ownership, r.subclass, r.confidence = "UNKNOWN", "unknown", "low"
                r.reasons.append(f"class:contains_govt_name:{','.join(govt_near)}")
        return r

    def resolve_group(self, facts: dict | None, on: date) -> Resolution | None:
        """An XBRL counterparty that belongs to a listed group ("Holding Company: NTPC Limited")."""
        if not facts or not facts.get("in_listed_group"):
            return None
        group = str(facts.get("group_name") or "").strip()
        if not group:
            return None
        m = self.matcher.match(group)
        if m is None or not m.key:
            rc = classify_name(group, gaz=self.reg.gaz)
            if rc is None or rc.ownership == "UNKNOWN":
                return None
            r = _from_rule(rc, source=f"xbrl_group:{rc.rule}")
            r.confidence = "low"
        else:
            r = self._from_entry(m.key, on, m)
            r.key, r.source, r.confidence = None, "xbrl_group", "medium"
            if r.ownership == "GOVT_LINKED":  # a subsidiary's own government share cannot be read off the group's
                r.ownership, r.subclass, r.govt_pct, r.govt_pct_fi = "UNKNOWN", "unknown", None, None
                r.reasons.append("class:group_govt_linked")
            elif r.ownership == "GOVERNMENT" and r.subclass in ("cpse", "spse", "govt_jv", "govt_company"):
                r.govt_pct = r.govt_pct_fi = None  # a government company's subsidiary is one (Companies Act s.2(45))
        r.match = {"key": None, "method": "xbrl_group", "group": group, "relation": facts.get("group_relation")}
        return r

    # -- the filing's own statement ---------------------------------------------------------------------
    def from_statement(self, st: Statement, on: date) -> Resolution | None:
        """The class a statement gives ("a Government of Kerala undertaking", "a laboratory of the DRDO",
        "(Domestic-Private)"), or None when it names nothing the registry or gazetteer knows."""
        reasons = [f"class:filing_states:{st.phrase[:80]}"]
        if st.kind == "private":
            return Resolution(domicile=st.domicile or "UNKNOWN", ownership="PRIVATE",
                              subclass="foreign_private" if st.domicile == "INTERNATIONAL" else "private_company",
                              source="filing:stated", confidence="high", reasons=reasons)
        if st.kind in ("part_of", "ministry"):
            words = (st.parent or "").split()
            for n in range(len(words), 0, -1):  # the longest run of words that names a registry body
                m = self.matcher.match(" ".join(words[:n]))
                if m is not None and m.key:
                    p = self._from_entry(m.key, on, m)
                    if p.ownership == "UNKNOWN":
                        return None
                    sub = p.subclass
                    if p.ownership == "GOVERNMENT" and st.kind == "part_of" and st.company and sub in (
                            "central_govt", "state_govt", "government", "statutory_body", "local_body"):
                        sub = "spse" if p.state else "cpse"  # a company of a government body is a government company
                    rel = " ".join(words[:n])
                    return Resolution(domicile=p.domicile, ownership=p.ownership, subclass=sub, govt_pct=p.govt_pct,
                                      govt_pct_fi=p.govt_pct_fi, source="filing:stated", confidence="high",
                                      state=p.state, country=p.country, path=[m.key, *p.path],
                                      reasons=[f"class:filing_states:{st.phrase.split(' of ')[0][:40]} of {rel}",
                                               f"class:part_of:{m.key}"])
            return None
        if st.kind == "psu":
            text = st.psu or st.phrase
            sub = "cpse" if _CENTRAL_PSU_WORDS.search(text) else ("spse" if "state" in text else "government")
            return Resolution(domicile="DOMESTIC", ownership="GOVERNMENT", subclass=sub, source="filing:stated",
                              confidence="high", reasons=reasons)
        level = gov_level(st.gov) if st.gov else None
        if level is None:
            sub, state = ("government", None)
        elif level[0] == "central":
            sub, state = ("cpse" if st.company else "central_govt"), None
        else:
            sub, state = ("spse" if st.company else "state_govt"), level[1]
        return Resolution(domicile=st.domicile or "DOMESTIC", ownership="GOVERNMENT", subclass=sub,
                          source="filing:stated", confidence="high", state=state, reasons=reasons)

    def _with_statement(self, r: Resolution | None, name: str | None, raw: str | None,
                        texts: list[str | None] | Callable[[], list[str | None]] | None, on: date) -> Resolution | None:
        """Apply what the filing says about the awarder where neither the registry, a CIN nor a reviewer decided."""
        if r is not None and r.ownership != "UNKNOWN" and (r.source or "").startswith(_DECIDED_SOURCES):
            return r
        st = cell_tag(raw)
        if st is None and name:
            more = texts() if callable(texts) else (texts or [])
            st = find_statement(name, [raw, *more])
        s = self.from_statement(st, on) if st is not None else None
        if s is None:
            return r
        if r is not None and r.ownership == s.ownership:  # they agree: keep the rule's detail, note the statement
            r.reasons += s.reasons
            r.confidence = "high"
            if r.subclass in ("government", "unknown") and s.subclass not in ("government", "unknown"):
                r.subclass, r.state = s.subclass, r.state or s.state
            return r
        if r is not None and r.ownership != "UNKNOWN":
            s.reasons.append(f"class:stated_overrides:{r.source}")
        s.match = (r.match if r is not None else None) or {"key": None, "method": "stated"}
        if r is not None and s.domicile == "UNKNOWN":
            s.domicile, s.country = r.domicile, r.country
        if r is not None and not s.state and r.state and s.domicile == "DOMESTIC":
            s.state = r.state
        return s

    def resolve(self, *, name: str | None, unit: str | None = None, undisclosed: bool = False,
                descriptor: str | None = None, raw: str | None = None, cin: str | None = None,
                stated_domicile: str | None = None, stated_country: str | None = None,
                hints: dict | None = None, on: date | None = None,
                texts: list[str | None] | Callable[[], list[str | None]] | None = None) -> Resolution:
        """``texts``: the filing's subject, headline and letter text (or a function giving them, called only when
        the registry has not decided), searched for what the filing says about the awarder's owner."""
        on = on or date.today()
        facts = (hints or {}).get("counterparty") if hints else None
        r: Resolution | None = None
        if name:
            r = self.resolve_name(name, on, unit=unit)
        cin_rc = classify_cin(cin, self.reg.gaz) if cin else None
        # an Indian CIN is the registrar's own record: GOI/SGC decide; PLC/PTC only fill a gap
        if cin_rc is not None and (r is None or r.source not in ("registry", "registry:basket", "list")) and (
                cin_rc.ownership == "GOVERNMENT" or r is None or r.ownership == "UNKNOWN"):
            prev = r
            r = _from_rule(cin_rc, source=cin_rc.rule)
            r.match = (prev.match if prev else None) or {"key": None, "method": "cin"}
            if prev is not None and prev.ownership not in ("UNKNOWN", r.ownership):
                r.reasons.append(f"class:cin_overrides:{prev.source}")
        if r is None or (r.ownership == "UNKNOWN" and r.subclass != "basket"):  # a group names one counterparty
            g = self.resolve_group(facts, on)
            if g is not None:
                r = g
        if r is None and (undisclosed or not name):
            rc = classify_descriptor(descriptor or raw or "", gaz=self.reg.gaz)
            if rc is not None:
                r = _from_rule(rc, source=rc.rule)
                r.match = {"key": None, "method": "descriptor"}
        if name or raw:
            r = self._with_statement(r, name, raw, texts, on)
        if r is None:
            r = Resolution(source=None, confidence=None, match={"key": None, "method": "none"})
            if name:
                r.reasons.append("class:unresolved_name")
        self._apply_stated_domicile(r, stated_domicile, stated_country)
        if r.domicile == "DOMESTIC":
            r.country = "India"
        return r

    def _apply_stated_domicile(self, r: Resolution, stated: str | None, country: str | None) -> None:
        gaz = self.reg.gaz
        c = gaz.country(country) if country else None
        india = bool(country) and str(country).strip().lower() in ("india", "republic of india", "bharat")
        said = stated if stated in ("DOMESTIC", "INTERNATIONAL") else None
        if said is None and (c is not None or india):
            said = "INTERNATIONAL" if c is not None else "DOMESTIC"
        if said is None:
            return
        if (r.source == "registry" and said == "INTERNATIONAL" and r.domicile == "DOMESTIC" and r.ownership == "PRIVATE"
                and (r.match or {}).get("method") == "contained"):
            # "Tata Consultancy Services N.V, Belgium" with the filing's "International": a foreign subsidiary of
            # the Indian company whose name it contains, not that company
            r.reasons.append(f"class:foreign_subsidiary_of:{r.key}")
            r.key, r.source, r.confidence = None, "registry:foreign_subsidiary", "medium"
            r.domicile, r.subclass, r.state = "INTERNATIONAL", "foreign_private", None
            r.country = c.name if c is not None else None
            return
        if r.source in ("registry", "registry:umbrella", "registry:basket"):
            if r.domicile not in ("UNKNOWN", said):
                r.reasons.append(f"class:domicile_conflict:filing_says_{said.lower()}")
            return
        if r.domicile not in ("UNKNOWN", said):
            r.reasons.append(f"class:domicile_conflict:{r.source}_says_{r.domicile.lower()}")
        r.domicile = said
        if r.source is None:  # only the filing's own statement is known
            r.source, r.confidence = "filing", "high"
        if said == "INTERNATIONAL":
            if c is not None:
                r.country = c.name
            if r.subclass == "private_company":
                r.subclass = "foreign_private"
            elif r.subclass in ("cpse", "spse", "government", "state_govt", "central_govt", "statutory_body",
                                "local_body"):
                r.subclass = "foreign_soe" if r.subclass in ("cpse", "spse") else "foreign_govt"
            r.state = None
        else:
            if r.subclass == "foreign_private":
                r.subclass = "private_company"
            elif r.subclass in ("foreign_soe", "foreign_govt"):
                r.subclass = "government"
            r.country = "India"

    def end_client_ownership(self, end_client: str | None, on: date) -> str | None:
        if not end_client:
            return None
        r = self.resolve_name(end_client, on)
        return r.ownership if r is not None and r.ownership != "UNKNOWN" else None


# ---------------------------------------------------------------------------------------------
# stage
# ---------------------------------------------------------------------------------------------
@dataclass
class ResolveStats:
    items: int = 0
    registry: int = 0
    rules: int = 0
    unknown: int = 0
    sections: dict = field(default_factory=dict)
    seconds: float = 0.0

    def __str__(self) -> str:
        return (f"resolve: items={self.items} registry={self.registry} rules={self.rules} unknown={self.unknown} "
                f"sections={self.sections} time={self.seconds:.1f}s")


def section_of(domicile: str | None, ownership: str | None, subclass: str | None, govt_pct: float | None,
               govt_pct_fi: float | None, *, threshold: float = DEFAULT_THRESHOLD, include_fi: bool = False) -> str:
    """Dashboard section: government | private | international | mixed (the API applies the same rule in SQL)."""
    if domicile == "INTERNATIONAL":
        return "international"
    if domicile != "DOMESTIC" or ownership in (None, "UNKNOWN"):
        return "mixed"
    if subclass == "basket" and ownership not in ("GOVERNMENT", "GOVT_LINKED", "PRIVATE"):
        return "mixed"
    pct = govt_pct_fi if include_fi else govt_pct
    if pct is not None:
        return "government" if pct >= threshold or pct >= 51 else "private"
    return "government" if ownership in GOVT_OWNERSHIPS else "private"


class ResolveStage:
    def __init__(self, session: Session, *, reg: Registry | None = None, threshold: float = DEFAULT_THRESHOLD,
                 sync: bool = True) -> None:
        self.session = session
        self.reg = reg or default_registry()
        self.resolver = Resolver(self.reg, threshold=threshold)
        self.threshold = threshold
        if sync:
            self._ensure_registry()
        from govorders.db.models import Awarder

        self.ids = dict(session.execute(select(Awarder.key, Awarder.id)).all())
        self._bodies: OrderedDict[int, str] = OrderedDict()  # letter texts read recently (twins share one)

    def _body(self, doc_id: int | None) -> str:
        """The stored text of a filing's document (lower-case words), read when a statement is looked for."""
        from govorders.db.models import Document

        if doc_id is None:
            return ""
        if doc_id in self._bodies:
            self._bodies.move_to_end(doc_id)
            return self._bodies[doc_id]
        body = self.session.scalar(select(Document.body_text).where(Document.id == doc_id)) or ""
        self._bodies[doc_id] = body
        while len(self._bodies) > 64:
            self._bodies.popitem(last=False)
        return body

    def _ensure_registry(self) -> None:
        from govorders.db.models import IngestState

        st = self.session.get(IngestState, "registry_version")
        if st is None or (st.value or {}).get("version") != self.reg.version:
            log.info("registry changed: syncing %s", sync_registry(self.session, self.reg))
            self.session.flush()

    def run(self, *, ids: list[int] | None = None) -> ResolveStats:
        from govorders.db.models import Announcement, OrderItem

        t0 = time.monotonic()
        st = ResolveStats()
        # rows written before ``stated_country`` existed kept the filing's country in ``country``
        self.session.execute(update(OrderItem).where(OrderItem.stated_country.is_(None), OrderItem.awarder_match.is_(None),
                                                     OrderItem.country.is_not(None))
                             .values(stated_country=OrderItem.country))
        q = (select(OrderItem, Announcement.ist_date, Announcement.subject, Announcement.headline,
                    Announcement.document_id).join(Announcement, OrderItem.announcement_id == Announcement.id))
        if ids:
            q = q.where(OrderItem.announcement_id.in_(ids))
        sections: dict[str, int] = {}
        from govorders.review.overrides import awarder_overrides

        reviewed = awarder_overrides(self.session, ids)
        for it, ist_date, subject, headline, doc_id in self.session.execute(q).all():
            on = it.order_date or ist_date
            r = None
            ov = reviewed.get((it.announcement_id, it.item_index))
            if ov is not None and "awarder" in (((it.evidence or {}).get("_review") or {}).get("groups") or []):
                r = self.resolve_reviewed(ov, on)
            if r is None:
                r = self.resolver.resolve(name=it.awarder_name, unit=it.awarder_unit,
                                          undisclosed=it.awarder_undisclosed, descriptor=it.awarder_descriptor,
                                          raw=it.awarder_raw, cin=it.counterparty_cin,
                                          stated_domicile=it.domestic_intl, stated_country=it.stated_country,
                                          hints=it.awarder_hints, on=on,
                                          texts=lambda s=subject, h=headline, d=doc_id: [s, h, self._body(d)])
            self.apply(it, r, on)
            st.items += 1
            if r.source and r.source.startswith("registry"):
                st.registry += 1
            elif r.source:
                st.rules += 1
            if r.ownership == "UNKNOWN":
                st.unknown += 1
            sec = section_of(r.domicile, r.ownership, r.subclass, r.govt_pct, r.govt_pct_fi, threshold=self.threshold)
            sections[sec] = sections.get(sec, 0) + 1
        self.session.flush()
        st.sections = dict(sorted(sections.items()))
        st.seconds = time.monotonic() - t0
        return st

    def resolve_reviewed(self, ov: dict, on: date) -> Resolution | None:
        """A reviewer's awarder decision: a registry entry, or a class for an awarder the registry
        does not know.  None when the decision names neither (the name alone is then matched)."""
        key = ov.get("key")
        if key and key in self.reg.entries:
            r = self.resolver._from_entry(key, on)
            r.source, r.confidence = "review:registry", "high"
            r.match = {**(r.match or {}), "method": "review"}
            return r
        cls = ov.get("class")
        if cls:
            dom = cls.get("domicile") or "UNKNOWN"
            return Resolution(domicile=dom, ownership=cls.get("ownership") or "UNKNOWN",
                              subclass=cls.get("subclass") or "unknown", govt_pct=cls.get("govt_pct"),
                              govt_pct_fi=cls.get("govt_pct"), source="review", confidence="high",
                              state=cls.get("state"), country=cls.get("country") or ("India" if dom == "DOMESTIC" else None),
                              match={"key": None, "method": "review"})
        return None

    def apply(self, it, r: Resolution, on: date) -> None:
        it.awarder_id = self.ids.get(r.key) if r.key else None
        m = r.as_json()
        m["registry_version"] = self.reg.version
        it.awarder_match = m
        it.domicile, it.ownership, it.subclass = r.domicile, r.ownership, r.subclass
        it.govt_pct, it.govt_pct_fi = r.govt_pct, r.govt_pct_fi
        it.class_source, it.class_confidence = r.source, r.confidence
        it.state, it.country = r.state, r.country
        it.end_client_ownership = self.resolver.end_client_ownership(it.end_client, on)


__all__ = ["Resolution", "ResolveStage", "ResolveStats", "Resolver", "section_of"]
