"""The dedup rule ladder and constrained clustering (pure functions over :class:`ItemView`).

Blocking: same company, within 7 days (each rule then applies its own window: 72 hours for two PDF
filings, 7 days for an XBRL copy or a revision).

Cannot-link (never merged, whatever else agrees): two items of the same announcement; values that
conflict on a comparable basis; two registry awarders that are not ancestor/descendant; two order-level
references of one type that differ; different stages (an L1 is not the LoA that follows it) — except for
two filings of the *same document* (only the subject they were filed under differs) and XBRL copies
(whose stage field is generic).  A reviewer's cannot-link is absolute.

Merge rules, in order:
  1. ``same_document``      — the same file (sha256), on one exchange or both.
  2. ``same_text``          — the same letter body (hash, or shingle containment ≥ 0.8 across exchanges,
                              ≥ 0.9 on one exchange) and a key that identifies the order (value, reference,
                              or awarder on the same date); across exchanges an identical body is enough.
  3. ``xbrl_copy``          — an XBRL filing and a PDF within 7 days whose value agrees (or, both values
                              undisclosed, whose awarder agrees within 2 days).
  4. ``cross_exchange_keys``— BSE and NSE filings with ≥ 2 agreeing keys, one of them the value or a reference.
  5. ``revision``           — a filing that says it revises/corrects another, on the same exchange within
                              7 days, with an identifying key.
  6. ``press_release_companion`` — a press release and the order filing it describes: a specific value
                              (≥ 4 significant digits) and another key agree, or the value alone when it
                              carries ≥ 6 significant digits.
  7. ``xbrl_parts``         — an order filing whose one row is the total of orders its XBRL copies list one by
                              one (Vinyas: "Domestic Customer Rs 28.16 Cr" = 22.09 + 6.07 Cr in two XBRL
                              filings): the sum of 2–4 unmatched XBRL amounts equals the filing's amount to
                              the precision it is stated in (≥ 3 significant digits), within 7 days, and no
                              other set of them does.  The event keeps the filing's total, counted once.
  Anything else with ≥ 2 agreeing keys (or one, on similar text) is flagged ``possible_duplicate`` for review.

Clusters are built by union-find over the edges in rule order; an edge is refused when any pair across
the two clusters is cannot-linked, so a cluster never holds two items of one announcement.  Results do
not depend on arrival order: items and edges are sorted deterministically.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from itertools import combinations

from govorders.pipeline.dedup.features import AWARD_STAGES, ItemView, PairFeatures, compare

PDF_WINDOW = timedelta(hours=72)
COMPANION_SOLO_DIGITS = 6  # value digits that let a press release merge on the value alone
LONG_WINDOW = timedelta(days=7)
XBRL_UNDISCLOSED_WINDOW = timedelta(days=2)

RULE_PRIORITY = {
    "reviewer_must": 0, "same_document": 1, "same_text": 2, "xbrl_copy": 3, "cross_exchange_keys": 4,
    "revision": 5, "press_release_companion": 6, "xbrl_parts": 7,
}
PARTS_MAX = 4  # XBRL copies that one total may be split over
PARTS_CANDIDATES = 10  # unmatched XBRL amounts searched per total
PARTS_MIN_DIGITS = 3  # significant digits a total needs (Rs 28.16 Cr: 4)


@dataclass
class Edge:
    a: int
    b: int
    rule: str
    features: PairFeatures
    extra: dict = field(default_factory=dict)  # rule-specific evidence shown with the merge

    @property
    def priority(self) -> int:
        return RULE_PRIORITY[self.rule]


@dataclass
class Flag:
    a: int
    b: int
    rule: str
    features: PairFeatures


@dataclass
class DedupResult:
    clusters: list[list[int]]  # item ids, each cluster sorted by time
    attach: dict[int, Edge] = field(default_factory=dict)  # item id → the edge that brought it in
    flags: list[Flag] = field(default_factory=list)  # possible duplicates across clusters
    refused: list[tuple[Edge, str]] = field(default_factory=list)  # edges blocked by a cannot-link


def _when(v: ItemView):
    return v.at


def candidate_pairs(items: Iterable[ItemView]) -> Iterable[tuple[ItemView, ItemView]]:
    """Pairs of the same company within :data:`LONG_WINDOW` (deterministic order)."""
    by_company: dict[int, list[ItemView]] = defaultdict(list)
    for v in items:
        if v.company_id is not None and v.at is not None:
            by_company[v.company_id].append(v)
    for cid in sorted(by_company):
        vs = sorted(by_company[cid], key=lambda x: x.sort_key)
        for i, a in enumerate(vs):
            for b in vs[i + 1:]:
                if b.at - a.at > LONG_WINDOW:
                    break
                if a.ann_id != b.ann_id:
                    yield a, b


def decide(a: ItemView, b: ItemView, f: PairFeatures) -> tuple[str, str] | None:
    """('merge' | 'flag', rule) for a pair, or None."""
    if f.same_announcement:
        return None
    if f.blocking_conflicts():
        return None
    dt = timedelta(seconds=f.dt_s) if f.dt_s is not None else LONG_WINDOW
    in_pdf_window = dt <= PDF_WINDOW
    if f.same_document:
        return "merge", "same_document"
    min_cont = 0.9 if f.same_exchange else 0.8
    if in_pdf_window and f.xbrl == "none" and (f.same_text or f.containment >= min_cont):
        if f.same_text or f.strong_positive():
            return "merge", "same_text"  # an identical letter body is the same filing
        return "flag", "possible_duplicate:same_text"
    if f.xbrl == "one":
        if f.value in ("agree", "agree_gst"):
            return "merge", "xbrl_copy"
        if f.value == "na" and f.awarder == "agree" and dt <= XBRL_UNDISCLOSED_WINDOW and _both_undisclosed(a, b):
            return "merge", "xbrl_copy"
        if f.positives() or (f.value == "na" and dt <= XBRL_UNDISCLOSED_WINDOW and _xbrl_without_value(a, b)):
            # e.g. L&T: the PDF gives a value band, its XBRL copy an amount of 0 and "Not disclosed"
            return "flag", "possible_duplicate:xbrl"
        return None
    if f.xbrl == "both":
        if f.value == "agree" and f.awarder in ("agree", "na") and dt <= XBRL_UNDISCLOSED_WINDOW:
            return "merge", "xbrl_copy"
        return None
    pos = f.positives()
    if not f.same_exchange and in_pdf_window and len(pos) >= 2 and ("value" in pos or "ref" in pos):
        return "merge", "cross_exchange_keys"
    if f.same_exchange and f.revision_pair:
        return "merge", "revision"
    if f.same_exchange and f.companion and in_pdf_window and f.value_specific:
        # a press release often names no awarder; a value stated to six or more significant
        # digits (US $ 49,51,158.554) is itself the second key
        if len(pos) >= 2 or f.value_digits >= COMPANION_SOLO_DIGITS:
            return "merge", "press_release_companion"
        return "flag", "possible_duplicate:companion"
    if len(pos) >= 2 or (pos and f.jaccard >= 0.5):
        return "flag", "possible_duplicate"
    return None


def _both_undisclosed(a: ItemView, b: ItemView) -> bool:
    return all((v.value_basis in (None, "undisclosed")) or not v.amount for v in (a, b))


def _xbrl_without_value(a: ItemView, b: ItemView) -> bool:
    """The XBRL copy carries no amount and the PDF gives none or only a band."""
    x, p = (a, b) if a.is_xbrl else (b, a)
    x_none = x.value_basis in (None, "undisclosed") or not x.amount
    return x_none and (p.value_basis in (None, "undisclosed", "band", "range") or not p.amount)


class _UF:
    def __init__(self, ids: Iterable[int]):
        self.parent = {i: i for i in ids}
        self.members = {i: [i] for i in self.parent}

    def find(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a: int, b: int) -> int:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        if len(self.members[ra]) < len(self.members[rb]):
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.members[ra] += self.members.pop(rb)
        return ra


def cluster(items: list[ItemView], *, related: Callable[[str, str], bool] | None = None,
            must_link: set[frozenset[int]] | None = None,
            cannot_link: set[frozenset[int]] | None = None) -> DedupResult:
    must_link = must_link or set()
    cannot_link = cannot_link or set()
    by_id = {v.item_id: v for v in items}
    cache: dict[frozenset[int], PairFeatures] = {}

    def feats(x: int, y: int) -> PairFeatures:
        k = frozenset((x, y))
        if k not in cache:
            a, b = sorted((by_id[x], by_id[y]), key=lambda v: v.sort_key)
            cache[k] = compare(a, b, related=related)
        return cache[k]

    edges: list[Edge] = []
    flags: list[Flag] = []
    for a, b in candidate_pairs(items):
        k = frozenset((a.item_id, b.item_id))
        if k in cannot_link:
            continue
        f = feats(a.item_id, b.item_id)
        if k in must_link:
            edges.append(Edge(a.item_id, b.item_id, "reviewer_must", f))
            continue
        d = decide(a, b, f)
        if d is None:
            continue
        kind, rule = d
        if kind == "merge":
            edges.append(Edge(a.item_id, b.item_id, rule, f))
        else:
            flags.append(Flag(a.item_id, b.item_id, rule, f))
    for k in must_link:  # reviewer links outside the blocking window
        x, y = sorted(k)
        if x in by_id and y in by_id and not any({e.a, e.b} == {x, y} for e in edges):
            edges.append(Edge(x, y, "reviewer_must", feats(x, y)))

    def edge_order(e: Edge):
        a, b = by_id[e.a], by_id[e.b]
        aligned = 0 if a.item_index == b.item_index else 1  # same document: item i ↔ item i
        return (e.priority, aligned, -len(e.features.positives()), e.features.dt_s or 0, a.sort_key, b.sort_key)

    edges.sort(key=edge_order)
    uf = _UF(by_id)
    # per cluster root: (exchange, pdf|xbrl) → the local group it holds
    slots: dict[int, dict[tuple[str, str], int]] = {}
    local = _UF(by_id)
    attach: dict[int, Edge] = {}
    refused: list[tuple[Edge, str]] = []
    # 1. PDF filings on one exchange (re-filings, revisions, companions) form filing groups;
    # 2. XBRL filings on one exchange that copy each other form XBRL groups;
    # 3. everything else (XBRL ↔ PDF, BSE ↔ NSE) joins groups, at most one PDF group and one XBRL group per
    #    exchange in a cluster — so two distinct orders with identical keys can never be chained into one
    #    event through a shared twin (their copy on the other exchange, or an XBRL copy)
    for phase in ("pdf_local", "xbrl_local", "attach"):
        for e in edges:
            a, b = by_id[e.a], by_id[e.b]
            same_exch = a.exchange == b.exchange
            if phase == "pdf_local":
                if not (same_exch and not a.is_xbrl and not b.is_xbrl):
                    continue
            elif phase == "xbrl_local":
                if not (same_exch and a.is_xbrl and b.is_xbrl):
                    continue
            elif same_exch and a.is_xbrl == b.is_xbrl:
                continue
            ra, rb = uf.find(e.a), uf.find(e.b)
            if ra == rb:
                continue
            reviewer = e.rule == "reviewer_must"
            why = _blocked(uf.members[ra], uf.members[rb], by_id, feats, cannot_link, reviewer=reviewer)
            sa = sb = None
            if not why and phase == "attach":
                sa = slots.get(ra) or _slots(uf.members[ra], by_id, local)
                sb = slots.get(rb) or _slots(uf.members[rb], by_id, local)
                taken = sorted(f"{x}:{k}" for x, k in set(sa) & set(sb))
                if taken and not reviewer:
                    why = f"slot_taken:{','.join(taken)}"
            if why:
                refused.append((e, why))
                continue
            joining = e.b if len(uf.members[rb]) <= len(uf.members[ra]) else e.a
            attach.setdefault(joining, e)
            if phase != "attach":
                local.union(e.a, e.b)
            root = uf.union(e.a, e.b)
            if phase == "attach":
                slots.pop(ra, None)
                slots.pop(rb, None)
                slots[root] = {**sb, **sa}

    _attach_parts(by_id, uf, attach, feats, cannot_link)

    clusters = []
    for root in sorted(uf.members, key=lambda r: min(by_id[i].sort_key for i in uf.members[r])):
        clusters.append(sorted(uf.members[root], key=lambda i: by_id[i].sort_key))
    root_of = {i: uf.find(i) for i in by_id}
    cross_flags = [fl for fl in flags if root_of[fl.a] != root_of[fl.b]]
    return DedupResult(clusters=clusters, attach=attach, flags=cross_flags, refused=refused)


def _point_inr(v: ItemView) -> int | None:
    """A single disclosed rupee amount (exact or approximate), else None."""
    if v.value_basis not in ("exact", "approx", "computed") or (v.currency or "INR") != "INR" or not v.amount:
        return None
    try:
        a = Decimal(str(v.amount))
    except ArithmeticError:
        return None
    return int(a) if a > 0 else None


def _attach_parts(by_id: dict[int, ItemView], uf: _UF, attach: dict[int, Edge], feats,
                  cannot_link: set[frozenset[int]]) -> None:
    """Rule 7 (``xbrl_parts``): join an order filing that states one total to the unmatched XBRL copies
    that itemise it, so the orders are not counted twice (once as the total, once one by one)."""
    totals: dict[int, list[tuple[int, int, ItemView]]] = defaultdict(list)  # company → (root, rupees, item)
    parts: dict[int, list[tuple[int, int, ItemView]]] = defaultdict(list)
    for root in sorted(uf.members, key=lambda r: min(by_id[i].sort_key for i in uf.members[r])):
        ms = sorted((by_id[i] for i in uf.members[root]), key=lambda m: m.sort_key)
        cid = ms[0].company_id
        if cid is None or ms[0].at is None:
            continue
        if all(m.is_xbrl for m in ms):
            vals = {_point_inr(m) for m in ms}
            if len(vals) == 1 and None not in vals:
                parts[cid].append((root, vals.pop(), ms[0]))
        elif not any(m.is_xbrl for m in ms):  # an award, never a roll-up of the month's orders
            with_value = [m for m in ms if _point_inr(m) and m.stage in AWARD_STAGES]
            if with_value:
                totals[cid].append((root, _point_inr(with_value[0]), with_value[0]))
    for cid, tlist in sorted(totals.items()):
        used: set[int] = set()
        for root, total, p in tlist:
            digits = str(total).rstrip("0")
            if len(digits) < PARTS_MIN_DIGITS:
                continue
            tol = 10 ** (len(str(total)) - len(digits)) // 2 + PARTS_MAX  # half the last stated digit
            cands = [(r, v, x) for r, v, x in parts.get(cid, []) if r not in used and v < total
                     and abs(x.at - p.at) <= LONG_WINDOW][:PARTS_CANDIDATES]
            found: list[tuple[tuple[int, int, ItemView], ...]] = []
            for k in range(2, min(PARTS_MAX, len(cands)) + 1):
                found += [c for c in combinations(cands, k) if abs(sum(v for _, v, _ in c) - total) <= tol]
                if len(found) > 1:
                    break
            if len(found) != 1:
                continue  # none, or two different sets of XBRL copies that add up: leave them apart
            combo = found[0]
            members = [*uf.members[uf.find(root)], *(i for r, _, _ in combo for i in uf.members[r])]
            if any(frozenset((i, j)) in cannot_link for i in members for j in members if i < j):
                continue
            extra = {"parts_total": total, "parts": [[x.item_id, v] for _, v, x in combo],
                     "parts_sum": sum(v for _, v, _ in combo), "tolerance": tol}
            for r, _v, x in combo:
                attach.setdefault(x.item_id, Edge(p.item_id, x.item_id, "xbrl_parts", feats(p.item_id, x.item_id), extra))
                uf.union(p.item_id, x.item_id)
                used.add(r)


def _slots(members: list[int], by_id: dict[int, ItemView], local: _UF) -> dict[tuple[str, str], int]:
    return {(by_id[i].exchange, "xbrl" if by_id[i].is_xbrl else "pdf"): local.find(i) for i in members}


def _blocked(ma: list[int], mb: list[int], by_id: dict[int, ItemView], feats, cannot_link: set[frozenset[int]],
             *, reviewer: bool) -> str | None:
    anns = {by_id[i].ann_id for i in ma}
    for j in mb:
        if by_id[j].ann_id in anns:
            return "same_announcement"
    for i in ma:
        for j in mb:
            if frozenset((i, j)) in cannot_link:
                return "reviewer_cannot"
            if reviewer:
                continue
            c = feats(i, j).blocking_conflicts()
            if c:
                return f"conflict:{by_id[i].item_id}-{by_id[j].item_id}:{','.join(c)}"
    return None


def choose_primary(members: list[ItemView]) -> ItemView:
    """The member whose fields the event shows: the latest revision, else the best-evidenced PDF filing."""
    revisions = [m for m in members if m.is_revision and not m.is_xbrl]
    if revisions:
        return max(revisions, key=lambda m: m.sort_key)
    return min(members, key=lambda m: (m.is_xbrl, m.needs_review, -m.value_level, -m.awarder_level,
                                       m.is_press_release, m.sort_key))


def role_of(member: ItemView, primary: ItemView, edge: Edge | None) -> str:
    if member.item_id == primary.item_id:
        return "primary"
    if member.is_xbrl and edge is not None and edge.rule == "xbrl_parts":
        return "xbrl_part"  # one of the orders the primary filing totals
    if member.is_xbrl:
        return "xbrl"
    if member.is_revision:
        return "revision"  # a corrected filing superseded by a later one
    if primary.is_revision:
        return "superseded"  # the filing the revision corrects
    if edge is not None and edge.rule == "press_release_companion":
        return "companion"
    return "twin"
