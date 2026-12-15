"""The published copy of the dashboard answers exactly as the full app: its in-browser API
(frontend/src/static/server.ts) and the FastAPI app are asked the same ~600 questions over one database, built
here to hold the awkward cases (missing values, open-ended bands, thresholds, equal filing times, foreign
currencies, held and related-party orders). Also: the store the published copy keeps between runs."""

from __future__ import annotations

import random
import shutil
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.config import REPO_ROOT
from govorders.db.base import get_engine, init_db
from govorders.db.models import Awarder, Company, EventMarket, EventTag, OrderEvent
from govorders.export.appdata import _remap, merge_store

needs_node = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO_ROOT / "frontend" / "node_modules" / ".bin" / "esbuild").exists(),
    reason="needs node and frontend/node_modules (npm ci in frontend/)")

BASES = ["exact", "exact", "approx", "computed", "band", "range", "over", "upto", "undisclosed", None]
STAGES = ["LOA", "WORK_ORDER", "PO", "CONTRACT", "L1", "MOU", None]
SECTORS = ["railways", "roads", "power_td", "defence", None]
SCHEMES = ["kavach", "jal_jeevan", "rdss"]
REASONS = ["value:missing", "value:level_E2", "awarder:level_E2", "filing:annexure_without_order_rows",
           "filing:odd_thing", "dedup:possible_duplicate:x"]


def build_db(url: str, *, n: int = 140, seed: int = 3, span_days: int = 520) -> None:
    from govorders.pipeline.resolve.registry import sync_registry

    rnd = random.Random(seed)
    eng = get_engine(url)
    init_db(eng)
    with Session(eng) as s:
        sync_registry(s)
        s.commit()
        awarders = list(s.scalars(select(Awarder).order_by(Awarder.id).limit(25)))
        companies = []
        for i in range(10):
            c = Company(name=f"Company {chr(65 + i)} Ltd", isin=f"INE{i:03d}A01010", nse_symbol=f"CO{i}",
                        bse_scrip=500100 + i, mcap_cr=100.0 * (i + 1), is_sme=i % 4 == 0)
            s.add(c)
            companies.append(c)
        s.flush()
        start = date(2025, 7, 1)
        t_shared = datetime(2026, 1, 15, 6, 30, tzinfo=UTC)  # two events filed at the same moment
        events = []
        for i in range(n):
            d = start + timedelta(days=rnd.randrange(span_days))
            basis = rnd.choice(BASES)
            lo = rnd.choice([3 * 10**6, 4 * 10**7, 2 * 10**8, 7 * 10**8, 3 * 10**9, 8 * 10**9, 6 * 10**10])
            vmin = vmax = vsort = None
            if basis in ("exact", "approx", "computed"):
                vmin = vmax = vsort = lo + rnd.randrange(10**6)
            elif basis in ("band", "range"):
                vmin, vmax = lo, lo * 3
                if rnd.random() < 0.3:
                    vmax = None
                vsort = (vmin + vmax) // 2 if vmax else vmin
            elif basis == "over":
                vmin, vmax, vsort = lo, None, lo
            elif basis == "upto":
                vmin, vmax, vsort = 0, lo, lo // 2
            dom = rnd.choice(["DOMESTIC"] * 6 + ["INTERNATIONAL", "UNKNOWN", None])
            own = rnd.choice(["GOVERNMENT", "GOVT_LINKED", "PRIVATE", "PRIVATE", "UNKNOWN", None])
            pct = rnd.choice([None, None, 26.0, 23.99, 49.5, 51.0, 33.333]) if own in ("GOVT_LINKED", "PRIVATE") else None
            a = rnd.choice(awarders + [None, None])
            held = rnd.random() < 0.3
            if i < 2:
                t = t_shared
            elif rnd.random() < 0.2:
                t = datetime(d.year, d.month, d.day, rnd.randrange(3, 14), rnd.randrange(60), rnd.randrange(60), tzinfo=UTC)
            else:
                t = datetime(d.year, d.month, d.day, rnd.randrange(3, 14), rnd.randrange(60), rnd.randrange(60),
                             rnd.randrange(1, 10**6), tzinfo=UTC)
            fy_year = d.year + 1 if d.month >= 4 else d.year
            ev = OrderEvent(
                key=f"k{i:04d}", company_id=rnd.choice(companies).id, company_name="", awarder_id=a.id if a else None,
                first_disseminated_at=t, ist_date=t.date() if i < 2 else d, fy=f"FY{fy_year % 100:02d}",
                fy_q=f"FY{fy_year % 100:02d}-Q{rnd.randrange(1, 5)}",
                headline=rnd.choice(["Order from Indian Railways", "Rail_way order 50% done", "Receipt of LoA", None]),
                on_bse=rnd.random() < 0.8, on_nse=rnd.random() < 0.6, has_xbrl=rnd.random() < 0.3,
                first_exchange=rnd.choice(["BSE", "NSE", None]), exchange_lag_s=rnd.choice([None, 30, 600, 7200, -60]),
                n_members=rnd.randrange(1, 4), dedup_rule=rnd.choice([None, "same_document", "xbrl_copy"]),
                materiality_pct=rnd.choice([None, 0.4, 1.0, 3.7, 12.0, 25.0]), sector=rnd.choice(SECTORS),
                value_basis=basis, currency=rnd.choice(["INR"] * 5 + ["USD", None]), amount=str(vmin) if vmin else None,
                gst=rnd.choice([None, "incl", "excl"]), value_inr_min=vmin, value_inr_max=vmax, value_inr_sort=vsort,
                value_level=rnd.choice([None, 2, 3, 4]), awarder_name=(a.name if a else rnd.choice([None, "Some Buyer Pvt Ltd"])),
                awarder_undisclosed=a is None and rnd.random() < 0.3,
                awarder_descriptor=rnd.choice([None, "A leading PSU", "Private client"]), domicile=dom, ownership=own,
                subclass=rnd.choice([None, "cpse", "state_govt", "central_govt"]), govt_pct=pct,
                govt_pct_fi=(pct + 5) if pct is not None else rnd.choice([None, 30.0]),
                class_source=rnd.choice([None, "registry", "rule:company_suffix", "descriptor:x"]),
                class_confidence=rnd.choice([None, "high", "low"]), state=rnd.choice([None, "Maharashtra", "Kerala"]),
                country=rnd.choice([None, "India", "Nigeria"]), end_client_ownership=rnd.choice([None, "GOVERNMENT"]),
                end_client=rnd.choice([None, "NHAI"]), stage=rnd.choice(STAGES), counts_as_inflow=rnd.random() < 0.8,
                related_party=rnd.choice([None, False, True]) if rnd.random() < 0.2 else None, needs_review=held,
                review_reasons=rnd.sample(REASONS, rnd.randrange(1, 3)) if held else [],
                provenance={"possible_duplicates": [{"event": "k0003", "rule": "same_text"}]} if held and i % 7 == 0 else {},
            )
            ev.company_name = next(c.name for c in companies if c.id == ev.company_id)
            s.add(ev)
            events.append(ev)
        s.flush()
        for ev in events:
            for sch in rnd.sample(SCHEMES, rnd.choice((0, 0, 1, 2))):
                s.add(EventTag(event_id=ev.id, kind="scheme", value=sch, score=1.0, evidence=["headline"]))
            if rnd.random() < 0.6:
                path = [[k, (ev.ist_date + timedelta(days=k)).isoformat(), 0.01, 0.005,
                         rnd.choice([None, round(rnd.uniform(-0.05, 0.05), 6), 0.0123, 0.0124])] for k in range(-5, 6)]
                s.add(EventMarket(event_id=ev.id, exchange="NSE", mcap_inr=10**10, t0=ev.ist_date,
                                  ar_t0=rnd.choice([None, 0.0123, -0.004]), car_0_5=rnd.choice([None, 0.02, -0.031, 0.0]),
                                  vol_ratio=1.5, complete=rnd.random() < 0.7, flags=[], path=path if rnd.random() < 0.8 else []))
        s.commit()


@needs_node
@pytest.mark.parametrize("span", [520, 40])  # month and day buckets
def test_the_published_copy_answers_as_the_api_does(tmp_path, span):
    from govorders.export.parity import run_parity

    url = f"sqlite:///{tmp_path / 'p.db'}"
    build_db(url, span_days=span)
    n, problems = run_parity(url, work=tmp_path / "work", seed=span)
    assert n > 500
    assert problems == [], "\n".join(problems[:10])


# -- the store kept between runs ----------------------------------------------------------------------------------
def rec(key, day, *, held=False):
    return {"key": key, "ist_date": day, "needs_review": held, "t_sort": f"{day}T05:00:00.000000"}


def store(*events):
    return {"events": list(events), "details": [{"key": e["key"], "filings": []} for e in events], "filings": []}


def test_the_store_keeps_older_events_carries_unread_published_ones_and_takes_the_rest_from_the_database():
    previous = store(rec("old", "2026-12-01"), rec("old-held", "2026-12-02", held=True), rec("nse-only", "2026-12-11"),
                     rec("stale-held", "2026-12-12", held=True), rec("gone", "2026-12-12"))
    live = store(rec("x-before", "2026-12-05"), rec("new", "2026-12-13"), rec("new-held", "2026-12-13", held=True),
                 rec("unpublished", "2026-12-13"))
    published = {"old", "nse-only", "new"}
    out, missing = merge_store(previous, live, live_from=date(2026, 12, 11), published_keys=published)
    keys = [e["key"] for e in out["events"]]
    # before live_from: the previous store (held ones too); from it: the database, and the carried published one
    assert sorted(keys) == ["new", "new-held", "nse-only", "old", "old-held"]
    assert keys == sorted(keys, key=lambda k: next(e["ist_date"] for e in out["events"] if e["key"] == k), reverse=True)
    assert [d["key"] for d in out["details"]] == keys
    assert missing == []
    _, missing = merge_store(previous, live, live_from=date(2026, 12, 11), published_keys=published | {"lost"})
    assert missing == ["lost"]


def test_events_from_another_database_get_this_databases_ids(tmp_path):
    from govorders.pipeline.resolve.registry import sync_registry

    eng = get_engine(f"sqlite:///{tmp_path / 'r.db'}")
    init_db(eng)
    with Session(eng) as s:
        sync_registry(s)
        s.add(Company(id=77, name="Alpha Ltd", isin="INE777A01010", nse_symbol="ALPHA", bse_scrip=500777))
        s.commit()
        a = s.scalars(select(Awarder).order_by(Awarder.id)).first()
        evs = [{"key": "a", "company_id": 5, "company_name": "Alpha Ltd", "t_sort": "2026-12-01T05:00:00.000000",
                "company_ref": {"isin": "INE777A01010", "nse_symbol": None, "bse_scrip": None}, "awarder_key": a.key},
               {"key": "b", "company_id": 9, "company_name": "Gone Ltd", "t_sort": "2026-12-01T04:00:00.000000",
                "company_ref": {"isin": "INE999Z01010", "nse_symbol": "GONE", "bse_scrip": "599999"}, "awarder_key": None}]
        _remap(s, evs)
    assert evs[0]["company_id"] == 77 and evs[0]["awarder_id"] == a.id
    assert evs[1]["company_id"] < 0 and evs[1]["awarder_id"] is None  # not listed here: an id of its own
    assert [e["id"] for e in sorted(evs, key=lambda e: e["t_sort"])] == [1, 2]
