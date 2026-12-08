"""Content-addressed corpus store with an append-only manifest.

Layout (all under ``corpus_dir``, git-ignored)::

    manifest.jsonl                 one JSON object per stored file (url, sha256, size, ...)
    files/ab/abcdef....pdf         content-addressed blobs (sha256)
    raw/bse/ann/YYYY-MM-DD.json    BSE announcement rows for one IST day (all categories)
    raw/nse/rss/*.xml              NSE RSS snapshots
    raw/nse/pr/PRddmmyy.zip        NSE daily PR bundles
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path


def sniff_ext(content: bytes, content_type: str = "", url: str = "") -> str:
    head = content[:1024].lstrip()
    if head.startswith(b"%PDF"):
        return "pdf"
    if head[:2] == b"PK":
        return "zip"
    low = head.lower()
    if low.startswith(b"<?xml") or low.startswith(b"<xbrl") or b"<xbrli:xbrl" in low:
        return "xml"
    if low.startswith(b"<!doctype html") or low.startswith(b"<html") or b"<html" in low[:300]:
        return "html"
    if head[:4] in (b"\xd0\xcf\x11\xe0",):
        return "ole"  # legacy .doc/.xls
    if head[:3] == b"\xff\xd8\xff":
        return "jpg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    ct = content_type.lower()
    if "json" in ct:
        return "json"
    tail = url.rsplit("/", 1)[-1].lower()
    if "." in tail:
        return tail.rsplit(".", 1)[-1][:6]
    return "bin"


@dataclass
class ManifestEntry:
    url: str
    sha256: str
    size: int
    ext: str
    path: str
    source: str
    kind: str
    content_type: str = ""
    fetched_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    ref: dict = field(default_factory=dict)


class Corpus:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.root / "manifest.jsonl"
        self._lock = threading.Lock()
        self._by_url: dict[str, ManifestEntry] = {}
        self._failed: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if self.manifest_path.exists():
            for line in self.manifest_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("kind") == "failed":
                    self._failed[rec["url"]] = rec.get("ref", {}).get("error", "")
                    continue
                self._by_url[rec["url"]] = ManifestEntry(**rec)

    # -- queries ---------------------------------------------------------------------------
    def has(self, url: str) -> bool:
        return url in self._by_url

    def failed(self, url: str) -> bool:
        return url in self._failed

    def get(self, url: str) -> ManifestEntry | None:
        return self._by_url.get(url)

    def entries(self) -> list[ManifestEntry]:
        return list(self._by_url.values())

    def blob_path(self, entry: ManifestEntry) -> Path:
        return self.root / entry.path

    # -- writes ---------------------------------------------------------------------------------
    def store(
        self,
        url: str,
        content: bytes,
        *,
        source: str,
        kind: str,
        content_type: str = "",
        ref: dict | None = None,
    ) -> ManifestEntry:
        sha = hashlib.sha256(content).hexdigest()
        ext = sniff_ext(content, content_type, url)
        rel = Path("files") / sha[:2] / f"{sha}.{ext}"
        path = self.root / rel
        with self._lock:
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(path.suffix + ".tmp")
                tmp.write_bytes(content)
                tmp.replace(path)
            entry = ManifestEntry(
                url=url, sha256=sha, size=len(content), ext=ext, path=str(rel),
                source=source, kind=kind, content_type=content_type, ref=ref or {},
            )
            self._append(asdict(entry))
            self._by_url[url] = entry
        return entry

    def mark_failed(self, url: str, error: str, *, source: str) -> None:
        with self._lock:
            self._append({"url": url, "sha256": "", "size": 0, "ext": "", "path": "", "source": source,
                          "kind": "failed", "ref": {"error": error[:300]}})
            self._failed[url] = error

    def _append(self, rec: dict) -> None:
        with self.manifest_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def write_raw(self, rel: str | Path, content: bytes | str) -> Path:
        path = self.root / "raw" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        if isinstance(content, str):
            tmp.write_text(content, encoding="utf-8")
        else:
            tmp.write_bytes(content)
        tmp.replace(path)
        return path

    def raw_path(self, rel: str | Path) -> Path:
        return self.root / "raw" / rel
