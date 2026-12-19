"""Read order items from the database, cluster them, and (re)write ``order_events``.

The whole corpus is re-clustered on every run, so events never depend on the order filings arrived
in.  Event keys are stable — the hash of the earliest member filing — and an event whose key changes
(a new, earlier twin; a merge of two events) leaves a redirect from its old key.
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from govorders.db.models import (
    Announcement,
    Awarder,
    Company,
    Document,
    EventRedirect,
    LinkConstraint,
    OrderEvent,
    OrderEventMember,
    OrderItem,
)
from govorders.pipeline.dedup.engine import RULE_PRIORITY, DedupResult, choose_primary, cluster, role_of
from govorders.pipeline.dedup.features import ItemView
from govorders.pipeline.dedup.listings import Filing, event_text, is_order_subject, row_is_xbrl, share_rows
from govorders.pipeline.resolve.registry import Registry, default_registry
from govorders.pipeline.twins import shingles

log = logging.getLogger(__name__)

DEDUP_VERSION = "d1.3"  # d1.3: BSE ghost copies folded; buyer class rules of the history audit
CRORE = Decimal(10) ** 7
_VALUE_COLS = ("value_basis", "currency", "amount", "amount_high", "amount_inr_stated", "gst", "band",
               "undisclosed_reason", "value_inr_min", "value_inr_max", "value_inr_sort", "fx_rate", "value_level",
               "value_source")
_CLASS_COLS = ("awarder_name", "awarder_unit", "awarder_undisclosed", "awarder_descriptor", "awarder_level",
               "domicile", "ownership", "subclass", "govt_pct", "govt_pct_fi", "class_source", "class_confidence",
               "state", "country", "end_client", "end_client_ownership")
_ORDER_COLS = ("stage", "counts_as_inflow", "nature", "period_months", "period_text", "domestic_intl",
               "related_party", "promoter_interest")
# NSE history rows (subject/description only) that announce an order
NSE_LISTING_TIERS = ("order", "hint")


def fy_of(d: date) -> tuple[str, str]:
    """Indian financial year and quarter: 9 Dec 2026 → ("FY27", "FY27-Q3")."""
    end_year = d.year + 1 if d.month >= 4 else d.year
    q = (d.month - 4) % 12 // 3 + 1
    fy = f"FY{end_year % 100:02d}"
    return fy, f"{fy}-Q{q}"


def event_key(v: ItemView) -> str:
    return hashlib.sha1(f"{v.exchange}:{v.exch_id}:{v.item_index}".encode()).hexdigest()[:20]


@dataclass
class DedupStats:
    items: int = 0
    events: int = 0
    multi: int = 0
    by_rule: dict[str, int] = field(default_factory=dict)
    both_exchanges: int = 0
    with_xbrl: int = 0
    flags: int = 0
    refused: int = 0
    redirects: int = 0
    nse_listings: int = 0
    ghosts: dict | None = None  # BSE ghost-code companies folded into the real company before clustering
    threads: dict | None = None  # filings of one order over time (govorders.pipeline.lifecycle)
    enrich: dict | None = None  # sector/scheme tags, materiality and price reaction (rebuilt with the events)

    def as_dict(self) -> dict:
        return dict(self.__dict__)


class DedupStage:
    def __init__(self, session: Session, reg: Registry | None = None):
        self.s = session
        self.reg = reg or default_registry()

    # -- load ---------------------------------------------------------------------------------------
    def load(self) -> tuple[list[ItemView], dict[int, OrderItem], dict[int, Announcement]]:
        rows = self.s.execute(
            select(OrderItem, Announcement, Document, Awarder.key)
            .join(Announcement, Announcement.id == OrderItem.announcement_id)
            .outerjoin(Document, Document.id == Announcement.document_id)
            .outerjoin(Awarder, Awarder.id == OrderItem.awarder_id)
        ).all()
        n_items: dict[int, int] = defaultdict(int)
        for _it, a, _d, _k in rows:
            n_items[a.id] += 1
        sh_cache: dict[int, set[int]] = {}
        views, items, anns = [], {}, {}
        for it, a, d, akey in rows:
            if d is not None and d.id not in sh_cache:
                sh_cache[d.id] = shingles(d.body_text or "")
            views.append(ItemView(
                item_id=it.id, ann_id=a.id, item_index=it.item_index, n_items=n_items[a.id], exchange=a.exchange,
                source=a.source, exch_id=a.exch_id, is_xbrl=bool(it.is_xbrl or a.is_xbrl), company_id=a.company_id,
                company_name=a.company_name, at=a.disseminated_at, ist_date=a.ist_date, subject=a.subject or "",
                headline=a.headline or "", tier=a.tier, document_id=a.document_id, sha256=d.sha256 if d else None,
                text_hash=d.text_hash if d else None, shingles=sh_cache.get(d.id, set()) if d else set(),
                stage=it.stage, value_basis=it.value_basis, currency=it.currency, amount=it.amount,
                amount_high=it.amount_high, gst=it.gst, value_inr_min=it.value_inr_min,
                value_inr_max=it.value_inr_max, value_level=it.value_level or 0, awarder_key=akey,
                awarder_name=it.awarder_name, awarder_undisclosed=bool(it.awarder_undisclosed),
                awarder_descriptor=it.awarder_descriptor, awarder_level=it.awarder_level or 0,
                refs=it.refs or [], order_date=it.order_date, needs_review=bool(it.needs_review),
            ))
            items[it.id] = it
            anns[a.id] = a
        return views, items, anns

    def constraints(self, views: list[ItemView]) -> tuple[set[frozenset[int]], set[frozenset[int]]]:
        """Reviewer links, mapped from (filing, position) to the current item rows.  A link to an item
        that no longer exists (the filing was re-split, or the item excluded) is skipped."""
        at = {(v.ann_id, v.item_index): v.item_id for v in views}
        must, cannot = set(), set()
        for lc in self.s.scalars(select(LinkConstraint)):
            a, b = at.get((lc.ann_a, lc.idx_a)), at.get((lc.ann_b, lc.idx_b))
            if a is None or b is None or a == b:
                continue
            (must if lc.kind == "must" else cannot).add(frozenset((a, b)))
        return must, cannot

    # -- run ----------------------------------------------------------------------------------------
    def run(self, *, enrich: bool = True) -> DedupStats:
        from govorders.ingest.announcements import repair_bse_ghosts

        # one company, one set of filings: BSE's ghost copies stored before they were recognised are folded in first
        ghosts = repair_bse_ghosts(self.s)
        views, items, anns = self.load()
        must, cannot = self.constraints(views)
        res = cluster(views, related=self.reg.related, must_link=must, cannot_link=cannot)
        stats = self.write(views, items, anns, res)
        stats.ghosts = ghosts if ghosts["companies"] else None
        from govorders.pipeline.lifecycle import link_threads

        self.s.flush()
        stats.threads = link_threads(self.s).as_dict()  # one order in several filings: its value counts once
        if enrich:  # events were rebuilt: their tags and market context are rebuilt with them
            from govorders.enrich.stage import EnrichStage

            stats.enrich = EnrichStage(self.s).run().as_dict()
        self.s.commit()
        return stats

    def write(self, views: list[ItemView], items: dict[int, OrderItem], anns: dict[int, Announcement],
              res: DedupResult) -> DedupStats:
        by_id = {v.item_id: v for v in views}
        stats = DedupStats(items=len(views), flags=len(res.flags), refused=len(res.refused))
        old_members: dict[str, set[int]] = defaultdict(set)
        for key, item_id in self.s.execute(
                select(OrderEvent.key, OrderEventMember.item_id).join(OrderEventMember)):
            old_members[key].add(item_id)
        companies = {c.id: c for c in self.s.scalars(select(Company).where(
            Company.id.in_({v.company_id for v in views if v.company_id is not None})))}

        for it in items.values():
            it.event_id = None
        self.s.execute(delete(OrderEventMember))
        self.s.execute(delete(OrderEvent))
        self.s.flush()

        key_of_item: dict[int, str] = {}
        events: list[tuple[OrderEvent, list[ItemView]]] = []
        for member_ids in res.clusters:
            members = [by_id[i] for i in member_ids]
            ev = self._event(members, items, anns, companies, res)
            self.s.add(ev)
            events.append((ev, members))
            for m in members:
                key_of_item[m.item_id] = ev.key
            stats.events += 1
            if len(members) > 1:
                stats.multi += 1
            stats.by_rule[ev.dedup_rule] = stats.by_rule.get(ev.dedup_rule, 0) + 1
        self.s.flush()
        for ev, members in events:
            for m in members:
                items[m.item_id].event_id = ev.id

        # possible duplicates across events go to review on both
        ev_by_key = {ev.key: ev for ev, _ in events}
        for fl in res.flags:
            ka, kb = key_of_item[fl.a], key_of_item[fl.b]
            for k, other in ((ka, kb), (kb, ka)):
                ev = ev_by_key[k]
                reasons = list(ev.review_reasons or [])
                tag = f"dedup:{fl.rule}:{other}"
                if tag not in reasons:
                    reasons.append(tag)
                ev.review_reasons = reasons
                ev.needs_review = True
                prov = dict(ev.provenance or {})
                prov.setdefault("possible_duplicates", []).append(
                    {"event": other, "rule": fl.rule, "features": fl.features.as_json(),
                     "items": [[by_id[fl.a].ann_id, by_id[fl.a].item_index], [by_id[fl.b].ann_id, by_id[fl.b].item_index]]})
                ev.provenance = prov

        stats.nse_listings = self._attach_nse_listings([ev for ev, _ in events])
        from govorders.review.queue import text_only

        for ev, members in events:
            stats.both_exchanges += int(ev.on_bse and ev.on_nse)
            stats.with_xbrl += int(ev.has_xbrl)
            ev.text_only = text_only(ev.needs_review, ev.review_reasons, inflow=ev.counts_as_inflow,
                                     filed_as_order=any(anns[m.ann_id].tier == "order" for m in members))
        stats.redirects = self._redirects(old_members, key_of_item)
        return stats

    # -- one event ------------------------------------------------------------------------------------
    def _event(self, members: list[ItemView], items: dict[int, OrderItem], anns: dict[int, Announcement],
               companies: dict[int, Company], res: DedupResult) -> OrderEvent:
        primary = choose_primary(members)
        first = members[0]  # members are sorted by time
        prow = items[primary.item_id]
        pann = anns[primary.ann_id]
        value_row = _best_value(primary, members, items)
        class_row = prow if (prow.awarder_name or prow.awarder_undisclosed or prow.ownership) else _best_awarder(
            members, items)
        ev = OrderEvent(key=event_key(first), company_id=pann.company_id,
                        company_name=(companies[pann.company_id].name if pann.company_id in companies
                                      else pann.company_name),
                        awarder_id=class_row.awarder_id, primary_item_id=prow.id)
        for col in _VALUE_COLS:
            setattr(ev, col, getattr(value_row, col))
        for col in _CLASS_COLS:
            setattr(ev, col, getattr(class_row, col))
        for col in _ORDER_COLS:
            setattr(ev, col, getattr(prow, col))
        ev.needs_review = bool(prow.needs_review or value_row.needs_review)
        ev.review_reasons = list(dict.fromkeys((prow.review_reasons or []) + (
            value_row.review_reasons or [] if value_row is not prow else [])))
        times = [m.at for m in members if m.at is not None]
        ev.first_disseminated_at = min(times) if times else None
        ev.ist_date = first.ist_date or anns[first.ann_id].ist_date
        ev.fy, ev.fy_q = fy_of(ev.ist_date)
        ev.headline = (pann.headline or pann.subject or "")[:2000]
        bse = [m for m in members if m.exchange == "BSE"]
        nse = [m for m in members if m.exchange == "NSE"]
        ev.on_bse, ev.on_nse = bool(bse), bool(nse)
        ev.has_xbrl = any(m.is_xbrl for m in members)
        ev.bse_announcement_id = bse[0].ann_id if bse else None
        ev.nse_announcement_id = nse[0].ann_id if nse else None
        ev.first_exchange = first.exchange
        tb = min((m.at for m in bse if m.at), default=None)
        tn = min((m.at for m in nse if m.at), default=None)
        ev.exchange_lag_s = int((tn - tb).total_seconds()) if tb and tn else None
        ev.n_members = len(members)
        rules = [res.attach[m.item_id].rule for m in members if m.item_id in res.attach]
        ev.dedup_rule = min(rules, key=_rule_rank) if rules else "single"
        company = companies.get(pann.company_id)
        if ev.value_inr_sort and company is not None and company.mcap_cr:
            ev.materiality_pct = round(float(Decimal(ev.value_inr_sort) / (Decimal(str(company.mcap_cr)) * CRORE)
                                             * 100), 3)
        ev.provenance = {
            "dedup_version": DEDUP_VERSION, "primary_item": prow.id,
            "value_from": value_row.id, "awarder_from": class_row.id,
        }
        ev.members = []
        for m in members:
            edge = res.attach.get(m.item_id)
            ev.members.append(OrderEventMember(
                item_id=m.item_id, role=role_of(m, primary, edge), rule=edge.rule if edge else None,
                features=({"with_item": edge.b if edge.a == m.item_id else edge.a, **edge.features.as_json(),
                           **edge.extra} if edge else None)))
        return ev

    # -- NSE history listings ----------------------------------------------------------------------------
    def _attach_nse_listings(self, events: list[OrderEvent]) -> int:
        """NSE PR-bundle rows (subject and description, no document) that say the company filed the order
        on NSE, linked to the company's BSE-only events.  Rows are shared out by filing — the events read
        from one BSE filing share NSE's one copy of it — under the rules of ``listings.share_rows``."""
        need = [ev for ev in events if not ev.on_nse and ev.company_id is not None]
        if not need:
            return 0
        cids = {ev.company_id for ev in need}
        lo = min(ev.ist_date for ev in need)
        hi = max(ev.ist_date for ev in need) + timedelta(days=1)
        rows = self.s.scalars(select(Announcement).where(
            Announcement.source == "nse_pr", Announcement.company_id.in_(cids),
            Announcement.ist_date >= lo, Announcement.ist_date <= hi,
            Announcement.tier.in_(NSE_LISTING_TIERS))).all()
        by_company: dict[int, list[Announcement]] = defaultdict(list)
        for r in rows:
            by_company[r.company_id].append(r)
        event_days: dict[int, set[date]] = defaultdict(set)
        for ev in events:
            if ev.company_id is not None:
                event_days[ev.company_id].add(ev.ist_date)
        need = [ev for ev in need if by_company.get(ev.company_id)]
        bse_ids = {ev.bse_announcement_id for ev in need if ev.bse_announcement_id}
        bse = {a.id: a for a in self.s.scalars(select(Announcement).where(Announcement.id.in_(bse_ids)))}
        keys = dict(self.s.execute(select(Awarder.id, Awarder.key).where(
            Awarder.id.in_({ev.awarder_id for ev in need if ev.awarder_id}))).all())
        filings: dict[int, dict[tuple, Filing]] = defaultdict(dict)
        for ev in sorted(need, key=lambda e: (e.first_disseminated_at is None, e.first_disseminated_at)):
            entry = self.reg.get(keys.get(ev.awarder_id)) if ev.awarder_id else None
            b = bse.get(ev.bse_announcement_id)
            f = filings[ev.company_id].setdefault((ev.ist_date, ev.bse_announcement_id or id(ev)), Filing(
                day=ev.ist_date, events=[], texts=[], order_subject=is_order_subject(b.subject if b else None)))
            f.events.append(ev)
            f.texts.append(event_text(ev, b, entry.names() if entry else ()))
        linked = 0
        for cid, by_key in filings.items():
            cands = sorted(by_company[cid], key=lambda r: (r.ist_date, (r.raw or {}).get("line", 0)))
            share_rows(list(by_key.values()), cands, event_days[cid])
            for f in by_key.values():
                if not f.rows:
                    continue
                for ev in f.events:
                    prov = dict(ev.provenance or {})
                    prov["nse_listing"] = {"announcements": [r.id for r in f.rows], "match": f.how}
                    ev.provenance = prov
                    ev.on_nse = True
                    if f.how != "same_day_multiple":
                        pdf = [r for r in f.rows if not row_is_xbrl(r)]
                        ev.nse_announcement_id = (pdf or f.rows)[0].id
                    if any(row_is_xbrl(r) for r in f.rows):
                        ev.has_xbrl = True
                    linked += 1
        return linked

    # -- stable keys ---------------------------------------------------------------------------------
    def _redirects(self, old_members: dict[str, set[int]], key_of_item: dict[int, str]) -> int:
        new_keys = set(key_of_item.values())
        n = 0
        now = datetime.now().astimezone()
        for old_key, members in old_members.items():
            if old_key in new_keys:
                continue
            targets = [key_of_item[i] for i in members if i in key_of_item]
            if not targets:
                continue  # its filings were reprocessed into new items: nothing to point at
            target = max(set(targets), key=lambda k: (targets.count(k), k))
            existing = self.s.get(EventRedirect, old_key)
            if existing is None:
                self.s.add(EventRedirect(old_key=old_key, new_key=target, at=now))
            else:
                existing.new_key, existing.at = target, now
            n += 1
        # follow chains: a → b, b → c  ⇒  a → c
        for r in self.s.scalars(select(EventRedirect).where(EventRedirect.new_key.not_in(new_keys))):
            nxt = self.s.get(EventRedirect, r.new_key)
            if nxt is not None and nxt.new_key in new_keys:
                r.new_key = nxt.new_key
        return n


def _rule_rank(rule: str) -> int:
    return RULE_PRIORITY.get(rule, 99)


def _best_value(primary: ItemView, members: list[ItemView], items: dict[int, OrderItem]) -> OrderItem:
    """The primary's value when it states one; otherwise the best-evidenced disclosed value (PDF before XBRL)."""
    prow = items[primary.item_id]
    if prow.value_basis not in (None, "undisclosed") or primary.is_revision:
        return prow
    disclosed = [m for m in members if items[m.item_id].value_basis not in (None, "undisclosed")]
    if not disclosed:
        return prow
    best = min(disclosed, key=lambda m: (m.is_xbrl, items[m.item_id].needs_review, -(m.value_level or 0), m.sort_key))
    return items[best.item_id]


def _best_awarder(members: list[ItemView], items: dict[int, OrderItem]) -> OrderItem:
    best = min(members, key=lambda m: (m.is_xbrl, -(m.awarder_level or 0), m.sort_key))
    return items[best.item_id]
