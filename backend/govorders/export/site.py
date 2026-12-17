"""The published copy of the full dashboard app (``govorders site-build``).

The React app in ``frontend/``, built in its static mode (``npm run build:static`` → ``frontend/dist-static``),
answers its own API requests in the browser from the exported data (``govorders.export.appdata``). This module
puts the two together:

* ``site/``: the app with its data beside it, for any static host (GitHub Pages): ``data/bundle.json`` with the
  fresh orders (what the page opens on), ``data/history.json`` with the older ones and
  ``data/history-details-<year>.json``, loaded only when a page asks for older days or opens an older order;
* ``orderwatch-dashboard.html``: the same app as one file, its script, styles and the fresh orders' data inside,
  that opens from a phone's or computer's files with no server and no network (it says the historical orders
  are on the website).
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from govorders.config import REPO_ROOT

APP_DIR = REPO_ROOT / "frontend" / "dist-static"
SINGLE_FILE = "orderwatch-dashboard.html"
_SCRIPT = re.compile(r'<script type="module" crossorigin src="\./(assets/[^"]+\.js)"></script>')
_STYLE = re.compile(r'<link rel="stylesheet" crossorigin href="\./(assets/[^"]+\.css)">')


def _inline_json(obj) -> str:
    # inside <script> only "<" could end the element early: escape every one (valid JSON, same value)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")


def _inline_js(js: str) -> str:
    # "</script" would end the element and "<!--" could start an HTML comment state inside it; both escapes
    # keep the code's meaning in strings, regular expressions and template literals
    return js.replace("</script", "<\\/script").replace("<!--", "<\\!--")


def build_site(bundle_path: Path, out: Path, *, app_dir: Path = APP_DIR) -> dict:
    bundle_path, out, app_dir = Path(bundle_path), Path(out), Path(app_dir)
    index = app_dir / "index.html"
    if not index.exists():
        raise FileNotFoundError(f"{index} is missing: build the app first (cd frontend && npm run build:static)")
    from govorders.export.appdata import split_bundle

    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    main, history, details = split_bundle(bundle)
    site = out / "site"
    if site.exists():
        shutil.rmtree(site)
    shutil.copytree(app_dir, site)
    data_dir = site / "data"
    data_dir.mkdir()
    files = {"bundle.json": main, **({"history.json": history} if history else {}), **details}
    sizes = {}
    for name, obj in files.items():
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        (data_dir / name).write_text(text, encoding="utf-8")
        sizes[name] = len(text.encode())
    (site / ".nojekyll").write_text("", encoding="utf-8")  # serve the files as they are
    bundle = main

    html = index.read_text(encoding="utf-8")
    m_js, m_css = _SCRIPT.search(html), _STYLE.search(html)
    if not m_js or not m_css:
        raise ValueError("the built index.html does not load one script and one stylesheet (check vite.config.ts)")
    js = (app_dir / m_js.group(1)).read_text(encoding="utf-8")
    css = (app_dir / m_css.group(1)).read_text(encoding="utf-8")
    html = html.replace(m_css.group(0), f"<style>{css}</style>")
    html = html.replace(m_js.group(0), "")
    data = f'<script type="application/json" id="ow-bundle">{_inline_json(bundle)}</script>'
    # the data first, then the app (a module script runs after the document is parsed either way)
    html = html.replace("</body>", f"{data}\n<script type=\"module\">{_inline_js(js)}</script>\n</body>")
    (out / SINGLE_FILE).write_text(html, encoding="utf-8")
    return {"site": str(site), "file": str(out / SINGLE_FILE), "orders": len(bundle["events"]),
            "historical_orders": len(history["events"]) if history else 0, "data_bytes": sizes,
            "file_bytes": (out / SINGLE_FILE).stat().st_size}


__all__ = ["APP_DIR", "SINGLE_FILE", "build_site"]
