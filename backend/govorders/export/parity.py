"""Does the published app answer exactly as the full app does?  The in-browser API (frontend/src/static/server.ts)
and the FastAPI app are asked the same questions over the same database, and their answers compared.

``govorders static-parity`` runs it on any database; ``tests/test_static_parity.py`` runs it on a built one.
"""

from __future__ import annotations

import json
import math
import random
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote, urlencode

from govorders.config import REPO_ROOT

FRONTEND = REPO_ROOT / "frontend"
RUNNER = FRONTEND / "scripts" / "static-api-runner.mjs"
VOLATILE = {"as_of"}  # the time the answer was made
OPAQUE = {"next_cursor"}  # each side writes its own page markers: only whether there is a next page counts


def build_server(out: Path) -> Path:
    """Bundle the in-browser API for Node (esbuild, from the frontend's own toolchain)."""
    esbuild = FRONTEND / "node_modules" / ".bin" / "esbuild"
    if not esbuild.exists():
        raise FileNotFoundError("frontend/node_modules is missing: run `npm ci` in frontend/")
    subprocess.run([str(esbuild), str(FRONTEND / "src" / "static" / "server.ts"), "--bundle", "--platform=node",
                    "--format=esm", f"--outfile={out}", "--log-level=warning"], check=True)
    return out


def requests_for(bundle: dict, *, seed: int = 7, n_random: int = 40) -> list[tuple[str, str]]:
    """Questions that cover every endpoint and filter, drawn from the data itself."""
    ev = bundle["events"]
    rnd = random.Random(seed)

    def pick(field: str, k: int = 3) -> list:
        vals = sorted({e[field] for e in ev if e.get(field) not in (None, "")}, key=str)
        return rnd.sample(vals, min(k, len(vals)))

    companies = pick("company_id", 4)
    # a company only older orders name (on the website its record comes with their year's file), and an older order
    fresh_from = ((bundle.get("meta") or {}).get("fresh") or {}).get("from")
    if fresh_from:
        recent = {e.get("company_id") for e in ev if e["ist_date"] >= fresh_from}
        only_old = sorted({e["company_id"] for e in ev if e["ist_date"] < fresh_from and e.get("company_id")
                           and e["company_id"] not in recent})
        companies += [c for c in only_old[:1] if c not in companies]
    awarders = [a["key"] for a in bundle["awarders"]][:6]
    keys = pick("key", 6)
    if fresh_from:
        older = sorted(e["key"] for e in ev if e["ist_date"] < fresh_from)
        keys += [k for k in older[:1] if k not in keys]
    dates = sorted({e["ist_date"] for e in ev})
    states, countries, subclasses, stages = pick("state"), pick("country"), pick("subclass"), pick("stage")
    sectors = pick("sector") + ["none"]
    schemes = sorted({s for e in ev for s in e["schemes"]})[:3]
    words = [w for w in {(e["company_name"] or "").split(" ")[0].lower() for e in ev} if len(w) > 3][:3]
    mid = dates[len(dates) // 2] if dates else "2026-01-01"
    filters: list[dict] = [
        {}, {"review": "all"}, {"review": "review"}, {"review": "text"}, {"inflow_only": "true"},
        {"include_undisclosed": "false"},
        {"threshold": "10"}, {"threshold": "50"}, {"include_fi": "true"}, {"end_client": "true"},
        {"bands": "lt10"}, {"bands": "10-50,100-500"}, {"bands": "gt5k"}, {"bands": "50-100", "band_mode": "midpoint"},
        {"value_min_cr": "5", "value_max_cr": "250"}, {"value_min_cr": "1000"},
        {"bands": "lt10", "include_undisclosed": "false"},
        {"exchange": "bse"}, {"exchange": "nse"}, {"exchange": "both"}, {"exchange": "bse_only"},
        {"exchange": "nse_only"}, {"materiality_min": "1"}, {"materiality_max": "1"},
        {"materiality_min": "0.5", "materiality_max": "5"}, {"date_from": mid}, {"date_to": mid},
        {"date_from": dates[0] if dates else mid, "date_to": dates[-1] if dates else mid},
        {"q": "ltd"}, {"q": "rail"}, {"q": "%"}, {"q": "a_b"},
        *[{"section": s} for s in ("government", "private", "international", "mixed")],
        {"branch": "government"}, {"branch": "company"}, {"branch": "government", "section": "private"},
        {"branch": "government", "threshold": "60"}, {"branch": "company", "include_fi": "true"},
        *[{"state": x} for x in states], *[{"country": x} for x in countries],
        *[{"subclass": x} for x in subclasses], {"subclass": ",".join(subclasses)},
        *[{"stages": x} for x in stages], *[{"sector": x} for x in sectors], *[{"scheme": x} for x in schemes],
        *[{"company_id": str(c)} for c in companies], *[{"q": w} for w in words],
        {"section": "government", "threshold": "26", "include_fi": "true", "review": "all"},
        {"section": "private", "end_client": "true", "inflow_only": "true"},
    ]
    pool = [f for f in filters if f]
    for _ in range(n_random):  # combinations of two or three
        combo: dict = {}
        for f in rnd.sample(pool, rnd.choice((2, 3))):
            combo.update(f)
        filters.append(combo)
    out: list[tuple[str, str]] = [("GET", "/api/meta")]
    for f in filters:
        qs = urlencode(f)
        out += [("GET", f"/api/stats/summary?{qs}"), ("GET", f"/api/orders?{qs}&limit=500"),
                ("GET", f"/api/orders?{qs}&sort=value&limit=500"), ("GET", f"/api/stats/reaction?{qs}")]
    for f in filters[:24]:
        qs = urlencode(f)
        out += [("GET", f"/api/companies?{qs}&limit=500"), ("GET", f"/api/companies?{qs}&sort=events&limit=500"),
                ("GET", f"/api/companies?{qs}&sort=date&limit=7&offset=3"), ("GET", f"/api/awarders?{qs}&limit=500"),
                ("GET", f"/api/awarders?{qs}&resolved=false&limit=500")]
    for f in filters[:16] + [{"review": "text", "section": "government"}, {"review": "all", "bands": "100-500"}]:
        out.append(("GET", f"/api/schemes?{urlencode(f)}"))
    for bucket in ("day", "week", "month"):
        out.append(("GET", f"/api/stats/summary?bucket={bucket}"))
    out += [("WALK", "/api/orders?limit=7"), ("WALK", "/api/orders?sort=value&limit=9&review=all"),
            ("WALK", "/api/orders?limit=5&section=government&inflow_only=true")]
    for c in companies:
        out += [("GET", f"/api/companies/{c}"), ("GET", f"/api/companies/{c}?review=all&threshold=50")]
    # the order book: every branch, and the companies with financials read or an order book stated
    from govorders.export.appdata import from_columnar

    book = bundle.get("orderbook") or {}
    rows = from_columnar(book["rows"]) if book.get("rows") else []
    out += [("GET", "/api/orderbook"), ("GET", "/api/orderbook?branch=government"),
            ("GET", "/api/orderbook?branch=company"), ("GET", "/api/orderbook?branch=private")]
    special = [r["company"]["id"] for r in rows
               if r.get("fin_source") in ("pdf", "bse") or r.get("ob_kind") == "stated"]
    out += [("GET", f"/api/companies/{c}") for c in special[:16] if c not in companies]
    for a in awarders:
        out += [("GET", f"/api/awarders/{quote(a)}"), ("GET", f"/api/awarders/{quote(a)}?review=all")]
    for k in keys:
        out += [("GET", f"/api/orders/{k}"), ("GET", f"/api/orders/{k}?threshold=60&include_fi=true")]
    for d in (1, 7, 45, 800):
        out.append(("GET", f"/api/health/data?days={d}"))
    out += [("GET", "/api/review/stats"), ("GET", "/api/review/queue?kind=orders&limit=200"),
            ("GET", "/api/review/queue?kind=orders&reason=value:missing&limit=200"),
            ("GET", "/api/review/queue?kind=orders&reason=value&limit=200"),
            ("GET", "/api/review/queue?kind=orders&q=ltd&limit=200&offset=2"),
            ("GET", "/api/review/queue?kind=duplicates&limit=200"), ("GET", "/api/review/queue?kind=filings&limit=200"),
            ("GET", "/api/review/audit"), *[("GET", f"/api/review/orders/{k}/decisions") for k in keys[:2]],
            ("GET", "/api/orders/no-such-key"), ("GET", "/api/companies/999999999"),
            ("GET", "/api/orders?section=nowhere"), ("GET", "/api/orders?exchange=moon"),
            ("GET", "/api/orders?branch=state")]
    return out


def python_answers(client, requests: list[tuple[str, str]]) -> list[dict]:
    out = []
    for method, url in requests:
        if method == "WALK":
            out.append({"status": 200, "body": _walk(lambda u: client.get(u).json(), url)})
            continue
        r = client.request(method, url)
        out.append({"status": r.status_code, "body": r.json()})
    return out


def _walk(get, url: str) -> list:
    items, cursor = [], None
    while True:
        page = get(url + (f"&cursor={quote(cursor)}" if cursor else ""))
        items += page["items"]
        cursor = page["next_cursor"]
        if not cursor:
            return items


def static_answers(server_mjs: Path, bundle_path: Path, requests: list[tuple[str, str]],
                   split_dir: Path | None = None) -> list[dict]:
    """The in-browser API's answers (cursor walks done here, one Node process per walk).  With ``split_dir``,
    ``bundle_path`` is the website's main file, and each question is answered as the page answers it: from a
    fresh copy of it, with only the files that question asks for added from that folder."""
    plain = [(m, u) for m, u in requests if m != "WALK"]
    extra = [str(split_dir)] if split_dir is not None else []
    with tempfile.TemporaryDirectory() as tmp:
        req = Path(tmp) / "requests.json"
        req.write_text(json.dumps(plain))
        res = subprocess.run(["node", str(RUNNER), str(server_mjs), str(bundle_path), str(req), *extra], check=True,
                             capture_output=True, text=True)
        answers = iter(json.loads(res.stdout))

        def get_one(url: str) -> dict:
            req.write_text(json.dumps([["GET", url]]))
            r = subprocess.run(["node", str(RUNNER), str(server_mjs), str(bundle_path), str(req), *extra],
                               check=True, capture_output=True, text=True)
            return json.loads(r.stdout)[0]["body"]

        out = []
        for m, u in requests:
            out.append({"status": 200, "body": _walk(get_one, u)} if m == "WALK" else next(answers))
    return out


def _unordered(v: list) -> list:
    return sorted(v, key=lambda x: json.dumps(x, sort_keys=True))


def diff(a, b, path: str = "") -> list[str]:
    """Differences between two answers (floats equal to 1e-9; volatile keys and tie order of the review summary
    ignored)."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            if k in VOLATILE:
                continue
            if k not in a or k not in b:
                out.append(f"{path}.{k}: only in {'python' if k in a else 'static'}")
                continue
            va, vb = a[k], b[k]
            if k in OPAQUE:
                if (va is None) != (vb is None):
                    out.append(f"{path}.{k}: {va!r} vs {vb!r}")
                continue
            if k in ("by_reason", "by_kind") and isinstance(va, list) and isinstance(vb, list):
                va, vb = _unordered(va), _unordered(vb)
            out += diff(va, vb, f"{path}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: {len(a)} items in python, {len(b)} in static"]
        out = []
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            out += diff(x, y, f"{path}[{i}]")
            if len(out) > 20:
                break
        return out
    if isinstance(a, bool) or isinstance(b, bool):
        return [] if a is b else [f"{path}: {a!r} != {b!r}"]
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if a == b or math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12):
            return []
        return [f"{path}: {a!r} != {b!r}"]
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]


def run_parity(db_url: str, *, work: Path, seed: int = 7, split: bool = False) -> tuple[int, list[str]]:
    """Export the database as the published app would get it, ask both APIs, return (questions, differences).
    ``split``: the static side answers from the website's split files (fresh part, then the older parts added)."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

    from govorders.api.app import create_app
    from govorders.db.base import get_engine
    from govorders.export.appdata import build_bundle, database_store, split_bundle, write_bundle

    work.mkdir(parents=True, exist_ok=True)
    with Session(get_engine(db_url)) as s:
        bundle = build_bundle(s, database_store(s), remap=False)
    bundle_path = work / "bundle.json"
    split_dir = None
    if split:
        main, files = split_bundle(bundle)
        if not (main.get("parts") or {}).get("history"):
            raise ValueError("split parity needs orders older than the fresh window")
        split_dir = work / "split"
        for name, obj in files.items():
            write_bundle(split_dir / name, obj)  # as the site writes it
        write_bundle(bundle_path, main)
    else:
        write_bundle(bundle_path, bundle)
    server = build_server(work / "static-server.mjs")
    reqs = requests_for(bundle, seed=seed)
    py = python_answers(TestClient(create_app(db_url)), reqs)
    st = static_answers(server, bundle_path, reqs, split_dir)
    problems = []
    for (method, url), a, b in zip(reqs, py, st, strict=True):
        if a["status"] != b["status"]:
            problems.append(f"{method} {url}: status {a['status']} in python, {b['status']} in static "
                            f"({str(b['body'])[:200]})")
            continue
        if a["status"] != 200:
            continue  # both refused: the wording of errors may differ
        d = diff(a["body"], b["body"])
        if d:
            problems.append(f"{method} {url}:\n    " + "\n    ".join(d[:8]))
    return len(reqs), problems


__all__ = ["build_server", "diff", "python_answers", "requests_for", "run_parity", "static_answers"]
