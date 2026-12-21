"""PDF → :class:`DocText` (layout-aware, normalised, quality-scored)."""

from __future__ import annotations

import io
import logging
import re
from collections.abc import Callable

from govorders.pipeline.pdftext.layout import (
    CORE_FIELDS,
    band_legend,
    build_lines,
    inline_kv,
    mark_table_lines,
    merged_rows,
    table_kv,
    text_kv,
)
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
    ocr: bool = True,
    tesseract_cmd: str | None = None,
    max_ocr_pages: int = 6,
    tables: bool = True,
    pages: Callable[[str], bool] | None = None,
) -> DocText:
    """``tables``: look for ruled tables (slow on pages drawn with many lines; a results filing's statements are read
    from their lines without them). ``pages``: lay out only the pages whose plain text (pdfium's, fast) it accepts;
    the others are left out of the document (laying out a page whose drawing has millions of operations, such as a
    scan's text layer, takes seconds)."""
    import pdfplumber

    if not content[:1024].lstrip().startswith(b"%PDF"):
        raise PdfReadError("not a PDF")
    if is_label_start is None:
        from govorders.pipeline.extract.labels import is_label_start as _ils

        is_label_start = _ils
    warnings: list[str] = []
    raw_pages: list[tuple[int, float, float, list[dict], list[Table], int]] = []
    try:
        n_pages = _plumber_pages(pdfplumber, content, max_pages, raw_pages, warnings, tables=tables, wanted=pages)
    except Exception as exc:  # pdfminer raises a zoo of exception types
        msg = f"{type(exc).__name__}: {exc}"
        if "password" in msg.lower() or "encrypt" in msg.lower():
            return DocText(pages=[], kv=[], narrative="", full_text="", n_pages=0, encrypted=True, error=msg)
        # pdfminer rejects some files that other readers open ("No /Root object", broken font
        # dictionaries): read the words with pdfium instead (no ruled-table detection there)
        raw_pages.clear()
        try:
            n_pages = _pdfium_pages(content, max_pages, raw_pages)
        except Exception as exc2:
            return DocText(pages=[], kv=[], narrative="", full_text="", n_pages=0, encrypted=False,
                           error=f"{msg}; pdfium: {type(exc2).__name__}: {exc2}")
        warnings.append(f"pdfminer failed ({msg[:120]}); words read with pdfium")
        if n_pages > max_pages:
            warnings.append(f"truncated to {max_pages} of {n_pages} pages")
    return _finish(content, raw_pages, n_pages, warnings, is_label_start=is_label_start, ocr=ocr,
                   tesseract_cmd=tesseract_cmd, max_ocr_pages=max_ocr_pages)


def _plumber_pages(pdfplumber, content: bytes, max_pages: int, raw_pages: list, warnings: list[str], *,
                   tables: bool = True, wanted: Callable[[str], bool] | None = None) -> int:
    keep = _wanted_pages(content, max_pages, wanted) if wanted is not None else None
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        n_pages = len(pdf.pages)
        if n_pages > max_pages:
            warnings.append(f"truncated to {max_pages} of {n_pages} pages")
        for page in pdf.pages[:max_pages]:
            if keep is not None and page.page_number not in keep:
                continue
            try:
                words = page.extract_words(x_tolerance=1.5, y_tolerance=2.5, keep_blank_chars=False,
                                           use_text_flow=False, extra_attrs=["size"])
            except Exception as exc:
                warnings.append(f"page {page.page_number}: words failed: {exc}")
                words = []
            found: list[Table] = []
            try:
                for t in (page.find_tables() if tables else []):
                    rows = t.extract()
                    if rows and len(rows) >= 1 and max(len(r) for r in rows) >= 2:
                        found.append(Table(page=page.page_number, bbox=tuple(t.bbox), rows=rows,
                                           source="ruled_merged" if merged_rows(rows) else "ruled"))
            except Exception as exc:
                warnings.append(f"page {page.page_number}: tables failed: {exc}")
            n_images = len(page.images) if hasattr(page, "images") else 0
            raw_pages.append((page.page_number, float(page.width), float(page.height), words, found, n_images))
    return n_pages


def _wanted_pages(content: bytes, max_pages: int, wanted: Callable[[str], bool]) -> set[int] | None:
    """The 1-based numbers of the pages whose plain text (pdfium's, fast) ``wanted`` accepts; None when pdfium cannot
    read the file (every page is then laid out)."""
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(content)
    except Exception:  # pdfium refuses some files pdfplumber opens
        return None
    try:
        keep = set()
        for index in range(min(len(doc), max_pages)):
            page = doc[index]
            textpage = page.get_textpage()
            try:
                if wanted(textpage.get_text_range()):
                    keep.add(index + 1)
            finally:
                textpage.close()
                page.close()
        return keep
    except Exception:
        return None
    finally:
        doc.close()


def plain_text(content: bytes, max_pages: int = MAX_PAGES) -> str | None:
    """The plain text of a PDF's pages (pdfium's, fast; no layout), or None when pdfium cannot read it."""
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(content)
    except Exception:  # pdfium refuses some files
        return None
    try:
        parts = []
        for index in range(min(len(doc), max_pages)):
            page = doc[index]
            textpage = page.get_textpage()
            try:
                parts.append(textpage.get_text_range())
            finally:
                textpage.close()
                page.close()
        return "\n".join(parts)
    except Exception:
        return None
    finally:
        doc.close()


def _pdfium_pages(content: bytes, max_pages: int, raw_pages: list) -> int:
    """Word boxes from pdfium's text layer, in pdfplumber's dict shape (top-left origin)."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(content)
    try:
        n_pages = len(doc)
        for index in range(min(n_pages, max_pages)):
            page = doc[index]
            width, height = page.get_size()
            textpage = page.get_textpage()
            words: list[dict] = []
            cur: dict | None = None
            for ci in range(textpage.count_chars()):
                ch = textpage.get_text_range(ci, 1)
                if not ch or ch.isspace() or ch == "\ufffe":
                    cur = None
                    continue
                left, bottom, right, top = textpage.get_charbox(ci)
                size = float(pdfium.raw.FPDFText_GetFontSize(textpage.raw, ci)) or (top - bottom)
                y0, y1 = height - top, height - bottom
                gap_ok = cur is not None and left - cur["x1"] < 0.3 * max(size, 1.0) and abs(y0 - cur["top"]) < 0.5 * max(size, 1.0)
                if gap_ok:
                    cur["text"] += ch
                    cur["x1"] = max(cur["x1"], right)
                    cur["top"], cur["bottom"] = min(cur["top"], y0), max(cur["bottom"], y1)
                else:
                    cur = {"text": ch, "x0": left, "x1": right, "top": y0, "bottom": y1, "size": size}
                    words.append(cur)
            n_images = sum(1 for _ in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
            raw_pages.append((index + 1, float(width), float(height), words, [], n_images))
            textpage.close()
            page.close()
    finally:
        doc.close()
    return n_pages


def _finish(content: bytes, raw_pages: list, n_pages: int, warnings: list[str], *, is_label_start, ocr: bool,
            tesseract_cmd: str | None, max_ocr_pages: int) -> DocText:
    # ---- CID ligature repair (document-wide vote) ------------------------------------------
    all_words = [w["text"] for _, _, _, words, _, _ in raw_pages for w in words]
    clean_vocab = {w.lower() for w in all_words if w.isalpha() and len(w) >= 3}
    cid_map, _unresolved = decide_cid_map(all_words, extra_vocab=clean_vocab)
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

    ocr_pages: list[int] = []
    ocr_failed: list[int] = []
    if ocr:
        from govorders.pipeline.pdftext import ocr as ocrmod

        todo = [p for p in pages if p.quality < 0.35][:max_ocr_pages]
        if todo and ocrmod.tesseract_path(tesseract_cmd):
            for p in todo:
                try:
                    words = ocrmod.ocr_page_words(content, p.number - 1, cmd=tesseract_cmd)
                except Exception as exc:  # the page stays as it was; the reading is marked incomplete
                    warnings.append(f"page {p.number}: OCR failed: {exc}")
                    ocr_failed.append(p.number)
                    continue
                lines = lines_from_ocr(p.number, words)
                text = "\n".join(ln.text for ln in lines)
                q = _page_quality(text, 0, len(words))
                if q > p.quality:
                    p.lines, p.tables, p.source, p.quality = lines, [], "ocr", q
                    p.char_count = sum(len(w["text"]) for w in words)
                    ocr_pages.append(p.number)
        elif todo:
            warnings.append("pages without text layer; OCR unavailable")
    return assemble(pages, n_pages=n_pages if raw_pages else 0, is_label_start=is_label_start,
                    cid_map=cid_map, unresolved=unresolved_count, warnings=warnings, ocr_pages=ocr_pages,
                    ocr_failed=ocr_failed)


def assemble(
    pages: list[PageText],
    *,
    n_pages: int,
    is_label_start: Callable[[str], bool],
    cid_map: dict[str, str] | None = None,
    unresolved: int = 0,
    warnings: list[str] | None = None,
    ocr_pages: list[int] | None = None,
    ocr_failed: list[int] | None = None,
) -> DocText:
    """Build key/value pairs, narrative and full text from (possibly OCR'd) pages."""
    from govorders.pipeline.extract.labels import match_label

    kv: list[KeyValue] = []
    bands: dict = {}
    legend_tables: set[int] = set()
    for p in pages:
        keep_tables = []
        for t in p.tables:
            legend = band_legend(t)
            if legend:
                bands.update(legend)
                legend_tables.add(id(t))
                keep_tables.append(t)
                continue
            if t.source == "ruled_merged":
                # rows not separated by rules: read its lines as a whitespace-aligned annexure instead
                _, top, _, bottom = t.bbox
                for ln in p.lines:
                    cy = (ln.top + ln.bottom) / 2
                    if top - 1 <= cy <= bottom + 1:
                        ln.in_table = False
                continue
            keep_tables.append(t)
            kv.extend(table_kv(t, match_label))
        p.tables = keep_tables
    ruled_fields = {m.field for x in kv if (m := match_label(x.label))} & CORE_FIELDS
    all_lines = [ln for p in pages for ln in p.lines]
    # inline "label: value" lines, then (without a ruled annexure) whitespace-aligned columns
    kv.extend(inline_kv(all_lines, match_label, is_label_start))
    if len(ruled_fields) < 2:
        kv.extend(text_kv(all_lines, is_label_start, match_label))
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
                    _, top, _, bottom = t.bbox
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
    prose_parts: list[str] = []
    for p in pages:
        buf = [ln.text for ln in p.lines if not ln.in_table and not ln.in_kv]
        if buf:
            prose_parts.append(join_lines(buf))
    prose = "\n".join(x for x in prose_parts if x.strip())
    full_text = "\n".join(ln.text for p in pages for ln in p.lines)
    return DocText(pages=pages, kv=kv, narrative=narrative, full_text=full_text, n_pages=n_pages, prose=prose,
                   bands=bands, cid_map=cid_map or {}, unresolved_cids=unresolved, warnings=warnings or [],
                   ocr_pages=ocr_pages or [], ocr_failed=ocr_failed or [])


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
            prev.values = [(a + " " + b).strip() for a, b in zip(prev.values, cur.values + [""] * len(prev.values), strict=False)]
            del kv[i]
            continue
        i += 1


def lines_from_ocr(page_no: int, words: list[dict]) -> list[Line]:
    """Build lines from OCR word boxes (same dict shape as pdfplumber words)."""
    for w in words:
        w["text"] = normalize_text(w["text"])
    return build_lines([w for w in words if w["text"]], page_no)


__all__ = ["PdfReadError", "Segment", "assemble", "lines_from_ocr", "read_pdf"]
