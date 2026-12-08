"""Layout analysis: words → lines → segments; ruled tables; whitespace-aligned label/value rows."""

from __future__ import annotations

import re
import statistics
from collections.abc import Iterable

from govorders.pipeline.pdftext.model import KeyValue, Line, Segment, Table

SERIAL_RE = re.compile(
    r"^\(?(?:\d{1,2}(?:\.\d{1,2})?|[a-z]|[ivx]{1,5}|[A-Z])[\.\)]?\)?$"
)


def is_serial(text: str) -> bool:
    t = text.strip()
    return bool(t) and len(t) <= 6 and bool(SERIAL_RE.match(t))


def build_lines(words: list[dict], page_no: int) -> list[Line]:
    """Cluster pdfplumber words into lines (by vertical position) and split into segments."""
    if not words:
        return []
    words = sorted(words, key=lambda w: (round(w["top"], 1), w["x0"]))
    rows: list[list[dict]] = []
    for w in words:
        h = max(1.0, w["bottom"] - w["top"])
        placed = False
        # look at the last few rows (words of one line may arrive slightly out of order)
        for row in reversed(rows[-4:]):
            ref = row[0]
            rh = max(1.0, ref["bottom"] - ref["top"])
            overlap = min(ref["bottom"], w["bottom"]) - max(ref["top"], w["top"])
            if overlap >= 0.5 * min(h, rh):
                row.append(w)
                placed = True
                break
        if not placed:
            rows.append([w])
    lines: list[Line] = []
    for row in rows:
        row.sort(key=lambda w: w["x0"])
        sizes = [float(w.get("size") or (w["bottom"] - w["top"])) for w in row]
        size = statistics.median(sizes) if sizes else 10.0
        gap_limit = max(7.0, 1.15 * size)
        segs: list[Segment] = []
        cur: list[dict] = [row[0]]
        for prev, w in zip(row, row[1:]):
            if w["x0"] - prev["x1"] > gap_limit:
                segs.append(_segment(cur))
                cur = [w]
            else:
                cur.append(w)
        segs.append(_segment(cur))
        text = " ".join(s.text for s in segs)
        lines.append(
            Line(
                page=page_no,
                text=text,
                x0=min(w["x0"] for w in row),
                x1=max(w["x1"] for w in row),
                top=min(w["top"] for w in row),
                bottom=max(w["bottom"] for w in row),
                size=size,
                segments=segs,
            )
        )
    lines.sort(key=lambda ln: (ln.top, ln.x0))
    return lines


def _segment(words: list[dict]) -> Segment:
    return Segment(text=" ".join(w["text"] for w in words), x0=words[0]["x0"], x1=words[-1]["x1"])


def mark_table_lines(lines: list[Line], tables: Iterable[Table]) -> None:
    for t in tables:
        x0, top, x1, bottom = t.bbox
        for ln in lines:
            cy = (ln.top + ln.bottom) / 2
            cx = (ln.x0 + ln.x1) / 2
            if top - 1 <= cy <= bottom + 1 and x0 - 2 <= cx <= x1 + 2:
                ln.in_table = True


# ---------------------------------------------------------------------------------------------
# Label/value pairs from ruled tables
# ---------------------------------------------------------------------------------------------

HEADER_WORDS = re.compile(
    r"^(s\.?\s*no\.?|sl\.?\s*no\.?|sr\.?\s*no\.?|sl\.?|sr\.?|no\.?|particulars?|details?( of events?.*)?|description|"
    r"information of such events?.*|disclosure|remarks?|item|requirement|parameters?|nature of information|"
    r"details? of (the )?(order|event|contract)s?|response|information|status|events?)\s*$",
    re.I,
)


def _clean_cell(c: str | None) -> str:
    if not c:
        return ""
    return re.sub(r"\s+", " ", c.replace("\n", " ")).strip()


def table_kv(table: Table, match_label=None) -> list[KeyValue]:
    """Interpret a ruled table as label/value rows.

    Handles: an optional serial-number column; value cells split across spanning columns
    (collapsed); several value columns = several orders; horizontal tables (a header row of
    labels and one record per row), which are transposed into the same shape.
    """
    if match_label is None:
        from govorders.pipeline.extract.labels import match_label as _ml

        match_label = _ml
    rows = [[_clean_cell(c) for c in r] for r in table.rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    ncols = max(len(r) for r in rows)
    if ncols < 2:
        return []
    rows = [r + [""] * (ncols - len(r)) for r in rows]

    first = [r[0] for r in rows if r[0]]
    serial_col = bool(first) and sum(is_serial(x) or x.lower() in ("s.no", "s. no.", "sl. no.", "sr. no.", "s no", "sl no", "sr no", "no.") for x in first) >= max(1, int(0.6 * len(first)))
    label_idx = 1 if serial_col and ncols >= 3 else 0

    # horizontal table?  (header row of labels, records below)
    header = rows[0]
    h_hits = sum(1 for c in header[label_idx:] if c and match_label(c))
    v_hits = sum(1 for r in rows if r[label_idx] and match_label(r[label_idx]))
    if h_hits >= 2 and h_hits > v_hits and len(rows) >= 2:
        records = [r for r in rows[1:] if any(r[label_idx:])]
        out = []
        for ci in range(label_idx, ncols):
            lab = header[ci]
            if not lab:
                continue
            out.append(KeyValue(label=lab, values=[rec[ci] for rec in records], page=table.page,
                                source="ruled_h", bbox=table.bbox))
        return out

    kv_rows: list[tuple[str, str, list[str]]] = []
    for r in rows:
        label = r[label_idx]
        values = r[label_idx + 1:]
        serial = r[0] if serial_col else ""
        if not label and not any(values):
            continue
        if HEADER_WORDS.match(label or "") and all(HEADER_WORDS.match(v or "") or not v for v in values):
            continue  # header row
        kv_rows.append((serial, label, values))
    if not kv_rows:
        return []
    nvals = max(len(v) for _, _, v in kv_rows)
    if nvals > 1:
        distinct_rows = sum(1 for _, _, v in kv_rows if len({x for x in v if x}) >= 2)
        single_rows = sum(1 for _, _, v in kv_rows if len({x for x in v if x}) == 1)
        hdr_vals = [x for x in header[label_idx + 1:] if x and not HEADER_WORDS.match(x)]
        named_columns = len(set(hdr_vals)) >= 2
        consid = [v for _, lab, v in kv_rows if lab and re.search(r"consideration|value|amount|size", lab, re.I)]
        consid_multi = any(len({x for x in v if x}) >= 2 for v in consid)
        multi = named_columns or consid_multi or distinct_rows >= max(2, (distinct_rows + single_rows) * 0.6)
        if not multi:
            collapsed = []
            for serial, label, values in kv_rows:
                seen: list[str] = []
                for x in values:
                    if x and x not in seen and not any(x in y for y in seen):
                        seen = [y for y in seen if y not in x] + [x]
                collapsed.append((serial, label, [" ".join(seen)]))
            kv_rows = collapsed
    out: list[KeyValue] = []
    for serial, label, values in kv_rows:
        if not label and out:
            # continuation row (cell split across a page break or merged rows)
            prev = out[-1]
            prev.values = [(a + " " + b).strip() for a, b in zip(prev.values + [""] * len(values), values)]
            continue
        out.append(KeyValue(label=label, values=list(values), page=table.page, serial=serial, source=table.source,
                            bbox=table.bbox))
    return out


INLINE_KV_RE = re.compile(
    r"^\s*(?:[\-•*«»·o>]\s*|\(?[a-z0-9ivx]{1,4}[\.\)]\s*)?(?P<label>[A-Za-z][^:|]{3,140}?)\s*(?::|\||-\s|–)\s*(?P<value>\S.*)$"
)


def inline_kv(lines: list[Line], match_label) -> list[KeyValue]:
    """'Name of the entity awarding the order: Delhi Metro Rail Corporation Limited' lines."""
    out: list[KeyValue] = []
    for ln in lines:
        if ln.in_table:
            continue
        m = INLINE_KV_RE.match(ln.text)
        if not m:
            continue
        lab = m.group("label").strip()
        lm = match_label(lab)
        if not lm or lm.score < 0.99 or len(lab) > 150:
            continue
        out.append(KeyValue(label=lab, values=[m.group("value").strip()], page=ln.page, source="inline"))
    return out


# ---------------------------------------------------------------------------------------------
# Label/value pairs from whitespace-aligned layouts (no ruling lines)
# ---------------------------------------------------------------------------------------------

def _split_bars(segs: list[Segment]) -> list[Segment]:
    """OCR'd text layers draw table borders as '|': treat them as column separators."""
    out: list[Segment] = []
    for sg in segs:
        if "|" not in sg.text:
            out.append(sg)
            continue
        parts = [p.strip() for p in sg.text.split("|")]
        width = max(1.0, sg.x1 - sg.x0)
        n = max(1, len(sg.text))
        pos = 0
        for p_raw in sg.text.split("|"):
            p = p_raw.strip()
            if p:
                x0 = sg.x0 + width * (pos / n)
                out.append(Segment(text=p, x0=x0, x1=x0 + width * (len(p_raw) / n)))
            pos += len(p_raw) + 1
        del parts
    return out


def text_kv(lines: list[Line], is_label_start) -> list[KeyValue]:
    """Find label/value rows in lines that are not inside ruled tables.

    ``is_label_start(text) -> bool`` says whether a text begins a known annexure label
    (from the label lexicon).  The value column boundary is learnt from the lines where a
    known label is followed by a value segment; continuation lines are assigned to the
    label or value column by their x position.
    """
    cand = [ln for ln in lines if not ln.in_table]
    if not cand:
        return []
    # 1. learn the value-column x from rows "label   value"
    value_x: list[float] = []
    for ln in cand:
        segs = _split_bars(ln.segments)
        if len(segs) < 2:
            continue
        i0 = 1 if is_serial(segs[0].text) and len(segs) >= 3 else 0
        if is_label_start(segs[i0].text):
            value_x.append(segs[i0 + 1].x0)
    if len(value_x) < 2:
        return []
    boundary = statistics.median(value_x) - 4.0
    label_x_min = min(ln.segments[0].x0 for ln in cand)

    out: list[KeyValue] = []
    cur: KeyValue | None = None
    started = False
    for ln in cand:
        segs = _split_bars(ln.segments)
        serial = ""
        if segs and is_serial(segs[0].text) and segs[0].x1 < boundary:
            serial = segs[0].text
            segs = segs[1:]
        label_parts = [s.text for s in segs if s.x0 < boundary]
        value_parts = [s.text for s in segs if s.x0 >= boundary]
        label = " ".join(label_parts).strip()
        value = " ".join(value_parts).strip()
        starts_label = bool(label) and (bool(serial) or is_label_start(label))
        if starts_label:
            started = True
            cur = KeyValue(label=label, values=[value], page=ln.page, serial=serial, source="text")
            out.append(cur)
            continue
        if not started or cur is None:
            continue
        # A line far left with no value and not a known label ends the block when long.
        if label and not value and ln.x0 <= label_x_min + 1 and len(label) > 80:
            cur = None
            continue
        if label:
            cur.label = (cur.label + " " + label).strip()
        if value:
            cur.values[0] = (cur.values[0] + " " + value).strip()
    return [kv for kv in out if kv.label]
