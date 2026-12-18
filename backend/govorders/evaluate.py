"""Compare pipeline output with hand-audited labels (``eval/labels/*.yaml``).

Three outcomes matter, in this order:

* a **silent error** is an item the pipeline auto-accepts that differs from its label on a
  published field: the one outcome the design forbids;
* a **regression** is a correction (a filing the pipeline once got wrong) whose wrong answer is
  published again;
* a **held** item is one the label calls an order but the pipeline sends to review: safe, but
  lost coverage until someone reviews it.

Rupee values compare within ±0.5 % when the amount is in a foreign currency (the conversion rate is
the only moving part); everything else compares exactly, except that a label may list several stages
when the filing itself calls the instrument by several names (subject "work order", text "letter of
intent", annexure "LOA"): any listed stage is then right.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.models import Announcement, OrderItem

FX_TOLERANCE = 0.005


@dataclass
class Report:
    labels: int = 0
    confirmed: int = 0
    silent_errors: list[tuple[str, list[str]]] = field(default_factory=list)
    held: list[tuple[str, list[str]]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    corrections: int = 0
    regressions: list[tuple[str, str]] = field(default_factory=list)
    absent: bool = False  # none of the file's filings is in this database (another corpus): nothing was checked

    @property
    def ok(self) -> bool:
        return self.absent or (not self.silent_errors and not self.regressions)

    def silent_rate(self) -> tuple[float, float, float, int]:
        """Silent errors among the labelled orders the pipeline published: rate and 95% Wilson interval."""
        n = self.confirmed + len(self.silent_errors)
        k = len(self.silent_errors)
        lo, hi = wilson(k, n)
        return (k / n if n else 0.0), lo, hi, n

    def summary(self) -> str:
        rate, lo, hi, n = self.silent_rate()
        return (f"labels={self.labels} confirmed={self.confirmed} silent_errors={len(self.silent_errors)} "
                f"held={len(self.held)} missing={len(self.missing)} corrections={self.corrections} "
                f"regressions={len(self.regressions)} silent_rate={100 * rate:.1f}% "
                f"(95% CI {100 * lo:.1f}-{100 * hi:.1f}%, n={n})")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for k successes in n trials (0, 0 when n is 0)."""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def _dec(v) -> Decimal | None:
    if v is None:
        return None
    try:
        return Decimal(str(v))
    except InvalidOperation:
        return None


def _diff_item(label: dict, it: OrderItem) -> list[str]:
    out: list[str] = []

    def cmp(name: str, want, got) -> None:
        if want != got:
            out.append(f"{name}: label {want!r}, published {got!r}")

    want_stage = label.get("stage")
    if isinstance(want_stage, list):  # the filing names the same instrument several ways: any of them is right
        if it.stage not in want_stage:
            out.append(f"stage: label one of {want_stage!r}, published {it.stage!r}")
    else:
        cmp("stage", want_stage, it.stage)
    if "counts_as_inflow" in label:
        cmp("counts_as_inflow", label["counts_as_inflow"], bool(it.counts_as_inflow))
    aw = label.get("awarder") or {}
    if aw.get("undisclosed"):
        cmp("awarder_undisclosed", True, bool(it.awarder_undisclosed))
        cmp("awarder_descriptor", aw.get("descriptor"), it.awarder_descriptor)
    else:
        cmp("awarder_undisclosed", False, bool(it.awarder_undisclosed))
        cmp("awarder_name", aw.get("name"), it.awarder_name)
    for k, v in (label.get("class") or {}).items():
        cmp(k, v, getattr(it, k))
    v = label.get("value") or {}
    cmp("basis", v.get("basis"), it.value_basis)
    if v.get("basis") != "undisclosed":
        cmp("currency", v.get("currency"), it.currency)
        cmp("amount", _dec(v.get("amount")), _dec(it.amount))
        cmp("amount_high", _dec(v.get("amount_high")), _dec(it.amount_high))
        foreign = (v.get("currency") or "INR") != "INR"
        for k, got in (("inr_min", it.value_inr_min), ("inr_max", it.value_inr_max)):
            want = v.get(k)
            if foreign and want and got:
                if abs(got - want) > FX_TOLERANCE * want:
                    out.append(f"{k}: label {want}, published {got} (beyond ±{FX_TOLERANCE:.1%})")
            else:
                cmp(k, want, got)
    return out


def evaluate(session: Session, labels_path: str | Path) -> Report:
    data = yaml.safe_load(Path(labels_path).read_text(encoding="utf-8"))
    rep = Report()
    ann_ids = {(a.exchange, a.exch_id): a for a in session.scalars(select(Announcement))}
    listed = [*(data.get("items") or []), *(data.get("corrections") or [])]
    wanted = [(x["exchange"], str(x["exch_id"])) for x in listed]
    if wanted and not any(w in ann_ids for w in wanted):
        rep.labels, rep.absent = len(data.get("items") or []), True  # labels of a corpus this database does not hold
        return rep
    items: dict[int, dict[int, OrderItem]] = {}
    for it in session.scalars(select(OrderItem)):
        items.setdefault(it.announcement_id, {})[it.item_index] = it

    for label in data.get("items") or []:
        rep.labels += 1
        key = f"{label['exchange']} {label['exch_id']} [{label.get('item', 0)}] {label.get('company', '')}"
        a = ann_ids.get((label["exchange"], str(label["exch_id"])))
        it = items.get(a.id, {}).get(label.get("item", 0)) if a is not None else None
        if a is None or it is None or a.decision not in ("order", "review"):
            rep.missing.append(key)
            continue
        diffs = _diff_item(label, it)
        if it.needs_review or a.decision != "order":
            rep.held.append((key, list(it.review_reasons or []) or [f"decision {a.decision}"]))
        elif diffs:
            rep.silent_errors.append((key, diffs))
        else:
            rep.confirmed += 1

    for c in data.get("corrections") or []:
        rep.corrections += 1
        key = f"{c['exchange']} {c['exch_id']} {c.get('company', '')}"
        a = ann_ids.get((c["exchange"], str(c["exch_id"])))
        if a is None:
            rep.regressions.append((key, "filing not in the database"))
            continue
        accepted = [it for it in items.get(a.id, {}).values() if not it.needs_review] if a.decision == "order" else []
        if c.get("decision") == "not_order" and accepted:
            rep.regressions.append((key, f"published as an order again ({c.get('note', '')})"))
        elif c.get("value") in ("undisclosed_in_filing", "periodic"):
            with_value = [it for it in accepted if it.value_basis != "undisclosed"]
            if with_value:
                why = f"published with value {with_value[0].amount} again ({c.get('note', '')})"
                rep.regressions.append((key, why))
    return rep
