"""The dashboard web page that needs nothing but a browser (``govorders site-build``).

Its source is ``dashboard/site`` (``index.html``, ``runtime.js``, ``app.js``); its data the files the
scheduled run writes to ``dashboard/data``.  The build makes:

* ``site/``: the page with its data beside it, for any static host (GitHub Pages);
* ``orderwatch-dashboard.html``: the same page as one file, scripts and data inside, that opens from a
  phone's or computer's files with no server and no network.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from govorders.config import REPO_ROOT

SITE_DIR = REPO_ROOT / "dashboard" / "site"
SCRIPTS = ("runtime.js", "app.js")
DATA = ("orders", "coverage", "status")
SINGLE_FILE = "orderwatch-dashboard.html"
DATA_SLOT = "<!-- data -->"


def _inline_json(obj) -> str:
    # inside <script> only "<" could end the element early: escape every one (valid JSON, same value)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")


def build_site(data_dir: Path, out: Path, *, site_dir: Path = SITE_DIR) -> dict:
    data_dir, out, site_dir = Path(data_dir), Path(out), Path(site_dir)
    data = {}
    for name in DATA:
        path = data_dir / f"{name}.json"
        if not path.exists():
            if name == "status":
                data[name] = None
                continue
            raise FileNotFoundError(f"{path} is missing: run the export first")
        data[name] = json.loads(path.read_text(encoding="utf-8"))
    site = out / "site"
    if site.exists():
        shutil.rmtree(site)
    (site / "data").mkdir(parents=True)
    for name in ("index.html", *SCRIPTS):
        shutil.copyfile(site_dir / name, site / name)
    for name in DATA:
        if data[name] is not None:
            shutil.copyfile(data_dir / f"{name}.json", site / "data" / f"{name}.json")
    (site / ".nojekyll").write_text("", encoding="utf-8")  # serve the files as they are

    html = (site_dir / "index.html").read_text(encoding="utf-8")
    if DATA_SLOT not in html:
        raise ValueError(f"index.html has no {DATA_SLOT} slot for the data")
    for name in SCRIPTS:
        tag = f'<script src="{name}"></script>'
        if tag not in html:
            raise ValueError(f"index.html does not load {name}")
        js = (site_dir / name).read_text(encoding="utf-8").replace("</script", "<\\/script")
        html = html.replace(tag, f"<script>\n{js}\n</script>")
    html = html.replace(DATA_SLOT, f'<script type="application/json" id="ow-data">{_inline_json(data)}</script>')
    (out / SINGLE_FILE).write_text(html, encoding="utf-8")
    return {"site": str(site), "file": str(out / SINGLE_FILE), "orders": len(data["orders"]["rows"]),
            "file_bytes": (out / SINGLE_FILE).stat().st_size}


__all__ = ["SINGLE_FILE", "SITE_DIR", "build_site"]
