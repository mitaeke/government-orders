"""Layout analysis: words → lines → segments; ruled tables; whitespace-aligned label/value rows."""

from __future__ import annotations

import itertools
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
        for prev, w in itertools.pairwise(row):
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
    # drop columns that are empty in (nearly) every row: spanning-cell artefacts, a header-only
    # "Sr. No." column split off from the serial column
    fill = [sum(1 for r in rows if r[ci]) for ci in range(ncols)]
    keep = [ci for ci in range(ncols) if fill[ci] and (fill[ci] > 2 or fill[ci] > 0.2 * len(rows) or ncols <= 2)]
    if len(keep) < ncols:
        rows = [[r[ci] for ci in keep] for r in rows]
        ncols = len(keep)
    if ncols < 2:
        return []

    first = [r[0] for r in rows if r[0]]
    serial_col = bool(first) and sum(is_serial(x) or x.lower() in ("s.no", "s. no.", "sl. no.", "sr. no.", "s no", "sl no", "sr no", "no.") for x in first) >= max(1, int(0.6 * len(first)))
    label_idx = 1 if serial_col and ncols >= 3 else 0

    # horizontal table?  (header row of labels, records below)
    header = rows[0]
    h_hits = sum(1 for c in header[label_idx:] if c and match_label(c))
    v_hits = sum(1 for r in rows if r[label_idx] and match_label(r[label_idx]))
    if h_hits >= 2 and h_hits > v_hits and len(rows) >= 2:
        records: list[list[str]] = []
        for r in rows[1:]:
            cells = r[label_idx:]
            if not any(cells):
                continue
            filled = sum(1 for c in cells if c)
            # a row continuing the previous record (cells wrapped into a second ruled row)
            if records and not cells[0] and filled <= max(1, len(cells) // 2):
                prev = records[-1]
                for ci in range(label_idx, ncols):
                    if r[ci]:
                        prev[ci] = (prev[ci] + " " + r[ci]).strip()
                continue
            records.append(list(r))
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
            prev.values = [(a + " " + b).strip() for a, b in zip(prev.values + [""] * len(values), values, strict=False)]
            continue
        out.append(KeyValue(label=label, values=list(values), page=table.page, serial=serial, source=table.source,
                            bbox=table.bbox))
    return out


INLINE_KV_RE = re.compile(
    r"^\s*(?:[\-•*«»·o>]\s*|\(?[a-z0-9ivx]{1,4}[\.\)]\s*)?(?P<label>[A-Za-z][^:|]{3,330}?)\s*(?:[:|]|;?\s+[-–]\s*|;\s*-\s*)\s*(?P<value>\S.*)$",
    re.S,
)
ITEM_START_RE = re.compile(r"^\s*(?:[\-•*«»·>]\s+|\(?(?:[a-z]|[ivx]{1,4}|\d{1,2})[\.\)]\s*)[A-Za-z]")
_NOT_A_LABEL_RE = re.compile(r"^(?:we|our|the\s+company|this|pursuant|dear|kindly|please|thanking|yours|issued\s+by|cin\b)", re.I)
_STOP_LINE_RE = re.compile(r"^\s*(?:yours\s+(?:faithfully|truly|sincerely)|thanking\s+you|for\s+and\s+on\s+behalf|for\s+[A-Z].*limited|place\s*:|date\s*:|encl)", re.I)


def inline_kv(lines: list[Line], match_label, is_label_start) -> list[KeyValue]:
    """'Name of the entity awarding the order: Delhi Metro Rail Corporation Limited' items.

    An item starts at a line with a serial/bullet marker and runs over the following lines that
    are set at normal line spacing (labels and values often wrap); a line without a marker is an
    item on its own.  The label is the text before the first separator (':', '|', ' - ').
    """
    items: list[list[Line]] = []
    cur: list[Line] | None = None
    for ln in lines:
        if ln.in_table or ln.in_kv:
            if cur:
                items.append(cur)
                cur = None
            continue
        if ITEM_START_RE.match(ln.text):
            if cur:
                items.append(cur)
            cur = [ln]
            continue
        if cur and not _STOP_LINE_RE.match(ln.text) and ln.page == cur[-1].page \
                and (ln.top - cur[-1].bottom) < 1.2 * max(ln.size, 6.0) and len(cur) < 12:
            cur.append(ln)
            continue
        if cur:
            items.append(cur)
            cur = None
        items.append([ln])
    if cur:
        items.append(cur)
    out: list[KeyValue] = []
    for item in items:
        text = " ".join(x.text for x in item)
        m = INLINE_KV_RE.match(text)
        if not m:
            continue
        first = item[0]
        if len(first.segments) > 1:
            # the label must end inside the segment where it starts; otherwise label and value sit in
            # separate columns (a two-column layout, read by text_kv)
            pos, seg_end = 0, None
            for sg in first.segments:
                end_pos = pos + len(sg.text)
                if pos <= m.start("label") <= end_pos:
                    seg_end = end_pos
                    break
                pos = end_pos + 1
            if seg_end is None or m.end("label") > seg_end + 2:
                continue
        lab = re.sub(r"\s+", " ", m.group("label")).strip(" ;")
        if _NOT_A_LABEL_RE.match(lab) or re.fullmatch(r"(?i)date|dated|place|ref(?:erence)?\.?(?:\s*no\.?)?", lab):
            continue
        lm = match_label(lab)
        if not lm or lm.score < 0.99 or not is_label_start(lab):
            continue
        for x in item:
            x.in_kv = True
        out.append(KeyValue(label=lab, values=[re.sub(r"\s+", " ", m.group("value")).strip()], page=item[0].page,
                            source="inline"))
    return out


def merged_rows(raw_rows: list[list[str | None]]) -> bool:
    """A ruled table whose rows were not all separated by rules: one cell holds the lines of two
    or more rows ("c.\nd." serials, two label openings in one label cell).  Such tables are read
    line by line (as a whitespace-aligned annexure) instead of cell by cell."""
    for r in raw_rows:
        for c in r:
            if c and len(c) > 200 and len({re.sub(r"\s+", " ", m.group(1).lower()) for m in _LABEL_OPENING_ANY_RE.finditer(c)}) >= 3:
                return True  # all labels in one cell
            if not c or "\n" not in c:
                continue
            parts = [p.strip() for p in c.split("\n") if p.strip()]
            if len(parts) >= 2 and all(is_serial(p) for p in parts):
                return True
            openings = {m.group(1).lower() for p in parts if (m := _LABEL_OPENING_RE.match(p))}
            if len(openings) >= 2:
                return True
    return False


_LABEL_OPENING_ANY_RE = re.compile(
    r"\b(name\s+of\s+(?:the\s+)?(?:entity|company)|significant\s+terms|whether\s+(?:the\s+)?order|time\s+period|"
    r"broad\s+consideration|nature\s+of\s+(?:the\s+)?(?:order|contract))", re.I)
# Openings that only ever begin an annexure label (never occur inside a wrapped one).
_LABEL_OPENING_RE = re.compile(
    r"^(?:[a-z0-9]{1,3}[.)]\s*)?(name of (?:the )?(?:entity|company)|significant terms|whether (?:the )?order|whether domestic|"
    r"whether (?:the )?promoter|time period|broad consideration|nature of (?:the )?(?:order|contract))",
    re.I,
)


# ---------------------------------------------------------------------------------------------
# Value-band legends ("Classification | Significant | Large …" / "Value in ₹ Cr | 1,000 to 2,500 …")
# ---------------------------------------------------------------------------------------------

BAND_NAME_RE = re.compile(r"^(significant|large|major|mega|ultra[\s-]?mega|small|medium|big|jumbo|marquee)\b", re.I)
_BAND_RANGE_RE = re.compile(
    r"^(?:(?:₹|rs\.?|inr)\s*)?(?P<lo>[\d,]+(?:\.\d+)?)\s*(?:to|-|–)\s*(?P<hi>[\d,]+(?:\.\d+)?)$|"
    r"^(?:>|above|more\s+than|over)\s*(?P<over>[\d,]+(?:\.\d+)?)$|^(?:<|below|less\s+than|up\s*to)\s*(?P<under>[\d,]+(?:\.\d+)?)$",
    re.I,
)


def band_legend(table: Table) -> dict[str, tuple[float, float | None]] | None:
    """Recognise a value-band legend table; returns {band: (min_cr, max_cr|None)} or None."""
    rows = [[_clean_cell(c) for c in r] for r in table.rows]
    names_row = ranges_row = None
    for r in rows:
        vals = [c for c in r if c]
        if sum(1 for c in vals if BAND_NAME_RE.match(c)) >= 3:
            names_row = [c for c in vals if BAND_NAME_RE.match(c)]
        elif sum(1 for c in vals if _BAND_RANGE_RE.match(c)) >= 3:
            ranges_row = [c for c in vals if _BAND_RANGE_RE.match(c)]
    if not names_row or not ranges_row or len(names_row) != len(ranges_row):
        return None
    out: dict[str, tuple[float, float | None]] = {}
    for name, rng in zip(names_row, ranges_row, strict=True):
        m = _BAND_RANGE_RE.match(rng)

        def num(g: str, m: re.Match = m) -> float:
            return float(m.group(g).replace(",", ""))

        key = name.lower().replace(" ", "-")
        if m.group("lo"):
            out[key] = (num("lo"), num("hi"))
        elif m.group("over"):
            out[key] = (num("over"), None)
        else:
            out[key] = (0.0, num("under"))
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
        width = max(1.0, sg.x1 - sg.x0)
        n = max(1, len(sg.text))
        pos = 0
        for k, p_raw in enumerate(sg.text.split("|")):
            p = p_raw.strip()
            if p:
                x0 = sg.x0 + width * (pos / n)
                out.append(Segment(text=p, x0=x0, x1=x0 + width * (len(p_raw) / n), after_bar=k > 0))
            pos += len(p_raw) + 1
    return out


def _split_straddling(segs: list[Segment], boundary: float) -> list[Segment]:
    """A segment that crosses the value-column boundary holds the end of the label and the
    start of the value (words set close together): split it at the boundary by word position."""
    out: list[Segment] = []
    for sg in segs:
        if not (sg.x0 < boundary - 6 < boundary + 6 < sg.x1) or " " not in sg.text:
            out.append(sg)
            continue
        words = sg.text.split(" ")
        width = sg.x1 - sg.x0
        n = len(sg.text)
        pos = 0
        left: list[str] = []
        right: list[str] = []
        for w in words:
            x = sg.x0 + width * (pos / n)
            (right if x >= boundary - 2 else left).append(w)
            pos += len(w) + 1
        if left:
            out.append(Segment(text=" ".join(left), x0=sg.x0, x1=boundary - 1))
        if right:
            out.append(Segment(text=" ".join(right), x0=boundary, x1=sg.x1, after_bar=True))
    return out


ANNEXURE_START_RE = re.compile(r"^\s*(?:annexure|annex|schedule|enclosure)\b|^\s*(?:s\.?\s*no|sr\.?\s*no|sl\.?\s*no)\.?\b.*\b(?:particulars|details)\b", re.I)
CORE_FIELDS = {"awarder", "consideration", "nature", "period", "domestic_intl", "terms"}


def text_kv(lines: list[Line], is_label_start, match_label=None) -> list[KeyValue]:
    """Find label/value rows in lines that are not inside ruled tables.

    ``is_label_start(text) -> bool`` says whether a text begins a known annexure label
    (from the label lexicon).  The value column boundary is learnt from the lines where a
    known label is followed by a value segment; continuation lines are assigned to the
    label or value column by their x position.  When the document has an "Annexure" heading
    only lines after it are considered; the block must yield at least two core fields.
    """
    if match_label is None:
        from govorders.pipeline.extract.labels import match_label as _ml

        match_label = _ml
    cand = [ln for ln in lines if not ln.in_table and not ln.in_kv]
    if not cand:
        return []
    starts = [i for i, ln in enumerate(cand) if ANNEXURE_START_RE.match(ln.text)]
    if starts:
        cand = cand[starts[0]:]
    # 1. learn the value-column x from rows "label   value"
    value_x: list[float] = []
    for ln in cand:
        segs = _split_bars(ln.segments)
        if len(segs) < 2:
            continue
        i0 = 1 if is_serial(segs[0].text) and len(segs) >= 3 else 0
        if is_label_start(segs[i0].text) and not _NOT_A_LABEL_RE.match(segs[i0].text):
            value_x.append(segs[i0 + 1].x0)
    if len(value_x) < 2:
        return []
    boundary = statistics.median(value_x) - 4.0
    label_x_min = min(ln.segments[0].x0 for ln in cand)

    out: list[KeyValue] = []
    used: list[list[Line]] = []
    cur: KeyValue | None = None
    started = False
    for ln in cand:
        segs = _split_straddling(_split_bars(ln.segments), boundary)
        serial = ""
        if segs and is_serial(segs[0].text) and segs[0].x1 < boundary:
            serial = segs[0].text
            segs = segs[1:]
        label_parts = [s.text for s in segs if not (s.x0 >= boundary or (s.after_bar and s.x0 >= boundary - 45))]
        value_parts = [s.text for s in segs if s.x0 >= boundary or (s.after_bar and s.x0 >= boundary - 45)]
        label = " ".join(label_parts).strip()
        value = " ".join(value_parts).strip()
        starts_label = bool(label) and not _NOT_A_LABEL_RE.match(label) and (bool(serial) or is_label_start(label))
        if starts_label:
            started = True
            cur = KeyValue(label=label, values=[value], page=ln.page, serial=serial, source="text")
            out.append(cur)
            used.append([ln])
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
        used[-1].append(ln)
    keep = [(kv, ls) for kv, ls in zip(out, used, strict=True) if kv.label]
    fields = {m.field for kv, _ in keep if (m := match_label(kv.label))}
    if len(fields & CORE_FIELDS) < 2:
        return []
    for _, ls in keep:
        for ln in ls:
            ln.in_kv = True
    return [kv for kv, _ in keep]
