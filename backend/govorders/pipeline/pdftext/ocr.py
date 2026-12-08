"""OCR for pages without a usable text layer (Tesseract via its CLI; no network, no LLM).

Pages are rendered with pypdfium2, recognised by Tesseract (``eng`` + ``hin`` when installed) and
returned as word boxes in PDF points, in the same shape as pdfplumber words, so the normal line /
segment / annexure logic applies unchanged.
"""

from __future__ import annotations

import csv
import io
import logging
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

log = logging.getLogger(__name__)

DPI = 300


@lru_cache
def tesseract_path(cmd: str | None = None) -> str | None:
    return cmd if cmd and Path(cmd).exists() else shutil.which(cmd or "tesseract")


@lru_cache
def available_langs(cmd: str) -> tuple[str, ...]:
    try:
        out = subprocess.run([cmd, "--list-langs"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return ()
    return tuple(x.strip() for x in out.splitlines()[1:] if x.strip())


def ocr_page_words(pdf_bytes: bytes, page_index: int, *, cmd: str | None = None, timeout_s: int = 120) -> list[dict]:
    """OCR one page; returns pdfplumber-like word dicts (x0, x1, top, bottom in points)."""
    exe = tesseract_path(cmd)
    if not exe:
        raise RuntimeError("tesseract not installed")
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        page = doc[page_index]
        bitmap = page.render(scale=DPI / 72.0, grayscale=True)
        img = bitmap.to_pil()
    finally:
        doc.close()
    langs = available_langs(exe)
    lang = "+".join(x for x in ("eng", "hin") if x in langs) or "eng"
    with tempfile.TemporaryDirectory() as td:
        png = Path(td) / "page.png"
        img.save(png)
        proc = subprocess.run([exe, str(png), "stdout", "-l", lang, "--psm", "4", "tsv"],
                              capture_output=True, text=True, timeout=timeout_s)
    if proc.returncode != 0:
        raise RuntimeError(f"tesseract failed: {proc.stderr[:200]}")
    scale = 72.0 / DPI
    words: list[dict] = []
    reader = csv.DictReader(io.StringIO(proc.stdout), delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in reader:
        try:
            if row.get("level") != "5":
                continue
            text = (row.get("text") or "").strip()
            conf = float(row.get("conf") or -1)
            if not text or conf < 30:
                continue
            left, top, width, height = (int(row[k]) for k in ("left", "top", "width", "height"))
        except (KeyError, ValueError, TypeError):
            continue
        words.append({
            "text": text, "x0": left * scale, "x1": (left + width) * scale, "top": top * scale,
            "bottom": (top + height) * scale, "size": height * scale, "conf": conf,
        })
    return words
