"""PDF → :class:`DocText` (layout-aware, normalised, quality-scored)."""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Callable

from govorders.pipeline.pdftext.layout import build_lines, inline_kv, mark_table_lines, table_kv, text_kv
from govorders.pipeline.pdftext.model import DocText, KeyValue, Line, PageText, Segment, Table
from govorders.pipeline.pdftext.normalize import (
    CID_RE,
    apply_cid_map,
    decide_cid_map,
    join_lines,
    normalize_text,
)

log = logging.getLogger(__name__)

MAX_PAGES = 30
_WORD_RE = re.compile(r"[A-Za-z]{3,}")
_VOWEL_RE = re.compile(r"[aeiouyAEIOUY]")
_LATIN1_JUNK = re.compile(r"[À-ÿ]")


class PdfReadError(RuntimeError):
    pass


def _page_quality(text: str, cid_count: int, n_words: int) -> float:
    """1.0 = clean text layer, 0.0 = no usable text (OCR candidate)."""
    if n_words == 0 or len(text.strip()) < 20:
        return 0.0
    words = _WORD_RE.findall(text)
    if not words:
        return 0.2
    novowel = sum(1 for w in words if not _VOWEL_RE.search(w)) / len(words)
    junk = len(_LATIN1_JUNK.findall(text)) / max(1, len(text))
    cid_ratio = cid_count / max(1, n_words)
    q = 1.0 - min(1.0, 1.5 * novowel) * 0.6 - min(1.0, 20 * junk) * 0.6 - min(1.0, 4 * cid_ratio) * 0.5
    return max(0.0, min(1.0, q))


def read_pdf(
    content: bytes,
    *,
    is_label_start: Callable[[str], bool] | None = None,
    max_pages: int = MAX_PAGES,
) -> DocText:
    import pdfplumber

    if not content[:1024].lstrip().startswith(b"%PDF"):
        raise PdfReadError("not a PDF")
    if is_label_start is None:
        from govorders.pipeline.extract.labels import is_label_start as _ils

        is_label_start = _ils
    try:
        pdf = pdfplumber.open(io.BytesIO(content))
    except Exception as exc:  # pdfminer raises a zoo of exception types
        msg = f"{type(exc).__name__}: {exc}"
        return DocText(pages=[], kv=[], narrative="", full_text="", n_pages=0,
                       encrypted="password" in msg.lower() or "encrypt" in msg.lower(), error=msg)
    warnings: list[str] = []
    raw_pages: list[tuple[int, float, float, list[dict], list[Table], int]] = []
    with pdf:
        n_pages = len(pdf.pages)
        if n_pages > max_pages:
            warnings.append(f"truncated to {max_pages} of {n_pages} pages")
        for page in pdf.pages[:max_pages]:
            try:
                words = page.extract_words(x_tolerance=1.5, y_tolerance=2.5, keep_blank_chars=False,
                                           use_text_flow=False, extra_attrs=["size"])
            except Exception as exc:
                warnings.append(f"page {page.page_number}: words failed: {exc}")
                words = []
            tables: list[Table] = []
            try:
                for t in page.find_tables():
                    rows = t.extract()
                    if rows and len(rows) >= 1 and max(len(r) for r in rows) >= 2:
                        tables.append(Table(page=page.page_number, bbox=tuple(t.bbox), rows=rows, source="ruled"))
            except Exception as exc:
                warnings.append(f"page {page.page_number}: tables failed: {exc}")
            n_images = len(page.images) if hasattr(page, "images") else 0
            raw_pages.append((page.page_number, float(page.width), float(page.height), words, tables, n_images))

    # ---- CID ligature repair (document-wide vote) ------------------------------------------
    all_words = [w["text"] for _, _, _, words, _, _ in raw_pages for w in words]
    clean_vocab = {w.lower() for w in all_words if w.isalpha() and len(w) >= 3}
    cid_map, unresolved = decide_cid_map(all_words, extra_vocab=clean_vocab)
    unresolved_count = 0

    pages: list[PageText] = []
    for page_no, width, height, words, tables, n_images in raw_pages:
        cid_count = sum(len(CID_RE.findall(w["text"])) for w in words)
        for w in words:
            if "(cid:" in w["text"]:
                fixed = apply_cid_map(w["text"], cid_map)
                unresolved_count += fixed.count("�")
                w["text"] = fixed
            w["text"] = normalize_text(w["text"])
        words = [w for w in words if w["text"]]
        lines = build_lines(words, page_no)
        for tb in tables:
            tb.rows = [[normalize_text(apply_cid_map(c or "", cid_map).replace("\n", " ")) for c in row]
                       for row in tb.rows]
        mark_table_lines(lines, tables)
        text = "\n".join(ln.text for ln in lines)
        q = _page_quality(text, sum(ln.text.count("�") for ln in lines), len(words))
        if q < 0.5 and n_images:
            warnings.append(f"page {page_no}: low text quality ({q:.2f}) with images — OCR candidate")
        pages.append(PageText(number=page_no, width=width, height=height, lines=lines, tables=tables,
                              char_count=sum(len(w["text"]) for w in words), cid_count=cid_count, quality=q))

    return assemble(pages, n_pages=n_pages if raw_pages else 0, is_label_start=is_label_start,
                    cid_map=cid_map, unresolved=unresolved_count, warnings=warnings)


def assemble(
    pages: list[PageText],
    *,
    n_pages: int,
    is_label_start: Callable[[str], bool],
    cid_map: dict[str, str] | None = None,
    unresolved: int = 0,
    warnings: list[str] | None = None,
    ocr_pages: list[int] | None = None,
) -> DocText:
    """Build key/value pairs, narrative and full text from (possibly OCR'd) pages."""
    from govorders.pipeline.extract.labels import match_label

    kv: list[KeyValue] = []
    for p in pages:
        for t in p.tables:
            kv.extend(table_kv(t, match_label))
    core = {"awarder", "consideration", "nature", "period", "domestic_intl", "terms"}
    ruled_fields = {m.field for x in kv if (m := match_label(x.label))} & core
    all_lines = [ln for p in pages for ln in p.lines]
    if len(ruled_fields) < 2:
        # no ruled annexure: whitespace-aligned columns and inline "label: value" lines
        kv.extend(text_kv(all_lines, is_label_start))
        kv.extend(inline_kv(all_lines, match_label))
    _merge_page_continuations(kv)

    narrative_parts: list[str] = []
    for p in pages:
        emitted_tables: set[int] = set()
        buf: list[str] = []
        for ln in p.lines:
            if ln.in_table:
                for i, t in enumerate(p.tables):
                    if i in emitted_tables:
                        continue
                    x0, top, x1, bottom = t.bbox
                    if top - 1 <= (ln.top + ln.bottom) / 2 <= bottom + 1:
                        emitted_tables.add(i)
                        if buf:
                            narrative_parts.append(join_lines(buf))
                            buf = []
                        narrative_parts.append(_table_as_text(t))
                continue
            buf.append(ln.text)
        if buf:
            narrative_parts.append(join_lines(buf))
        for i, t in enumerate(p.tables):
            if i not in emitted_tables:
                narrative_parts.append(_table_as_text(t))
    narrative = "\n".join(x for x in narrative_parts if x.strip())
    full_text = "\n".join(ln.text for p in pages for ln in p.lines)
    return DocText(pages=pages, kv=kv, narrative=narrative, full_text=full_text, n_pages=n_pages,
                   cid_map=cid_map or {}, unresolved_cids=unresolved, warnings=warnings or [],
                   ocr_pages=ocr_pages or [])


def _table_as_text(t: Table) -> str:
    out = []
    for row in t.rows:
        cells = [c for c in row if c]
        if not cells:
            continue
        out.append(" | ".join(cells))
    return "\n".join(out)


def _merge_page_continuations(kv: list[KeyValue]) -> None:
    """A row whose label is empty on a new page continues the previous row."""
    i = 1
    while i < len(kv):
        cur, prev = kv[i], kv[i - 1]
        if not cur.label.strip() and cur.page == prev.page + 1:
            prev.values = [(a + " " + b).strip() for a, b in zip(prev.values, cur.values + [""] * len(prev.values))]
            del kv[i]
            continue
        i += 1


def lines_from_ocr(page_no: int, words: list[dict]) -> list[Line]:
    """Build lines from OCR word boxes (same dict shape as pdfplumber words)."""
    for w in words:
        w["text"] = normalize_text(w["text"])
    return build_lines([w for w in words if w["text"]], page_no)


__all__ = ["read_pdf", "assemble", "PdfReadError", "lines_from_ocr", "Segment"]
