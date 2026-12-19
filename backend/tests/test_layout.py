"""Regression tests for annexure layout reading, built from real filings (fixtures/layout/*.json hold the
reader's lines or tables of the page, exactly as pdfplumber produced them)."""

import json
from pathlib import Path

from govorders.pipeline.extract.labels import is_label_start, match_label
from govorders.pipeline.pdftext.layout import table_kv, text_kv
from govorders.pipeline.pdftext.model import Line, Segment, Table

FIX = Path(__file__).parent / "fixtures" / "layout"


def _lines(name: str) -> list[Line]:
    data = json.loads((FIX / name).read_text())["data"]
    out = []
    for d in data:
        segs = [Segment(text=s["text"], x0=s["x0"], x1=s["x1"], after_bar=s["after_bar"],
                        words=[tuple(w) for w in s["words"]]) for s in d["segments"]]
        out.append(Line(page=d["page"], text=d["text"], x0=d["x0"], x1=d["x1"], top=d["top"], bottom=d["bottom"],
                        size=d["size"], segments=segs))
    return out


def _tables(name: str) -> list[Table]:
    data = json.loads((FIX / name).read_text())["data"]
    return [Table(page=t["page"], bbox=tuple(t["bbox"]), rows=t["rows"], source=t["source"]) for t in data]


def _fields(kvs) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for kv in kvs:
        m = match_label(kv.label)
        if m:
            out.setdefault(m.field, []).append(kv.values[0] if kv.values else "")
    return out


def test_header_line_and_centred_serials_are_not_records():
    # Refex: "S. | Particulars | Details" over the annexure, with serials centred on wrapped labels
    kvs = text_kv(_lines("refex_header_centred_serial.json"), is_label_start, match_label)
    f = _fields(kvs)
    assert f["awarder"][0] == "A Maharatna Public Sector Undertaking under the Ministry of Power"
    assert not any("Particulars" in kv.label or "Details" in " ".join(kv.values) for kv in kvs)
    # "b. awarded in brief" continues "significant terms and conditions of order(s)/ contract(s)"
    terms = [kv for kv in kvs if (m := match_label(kv.label)) and m.field == "terms"]
    assert terms[0].label.endswith("awarded in brief")
    assert "Slab-wise Rate Contract for Pond Ash transportation" in terms[0].values[0]
    assert f["consideration"][0] == "INR 28.16 Crores (incl. GST)"


def test_centre_aligned_value_keeps_its_first_word():
    # Artefact: the value column boundary comes from the gutter, not the left edge of the values
    f = _fields(text_kv(_lines("artefact_centred_values.json"), is_label_start, match_label))
    assert any("National Highways Authority of India" in v for v in f["awarder"])


def test_wrapped_centred_value_is_not_split_into_the_label():
    f = _fields(text_kv(_lines("nila_centred_values.json"), is_label_start, match_label))
    assert any(v.startswith("Shree Infracon Private Limited") for v in f["awarder"])


def test_label_echo_and_duplicated_grid():
    # Texmaco: the awarder cell repeats the label around the name
    kvs = [kv for t in _tables("texmaco_label_echo.json") for kv in table_kv(t, match_label)]
    f = _fields(kvs)
    assert f["awarder"][0].strip() == "IVC Logistics Limited"


def test_values_vertically_centred_over_several_label_rows():
    # Silver Touch: each value sits above its label rows; it must be paired with the right label
    kvs = [kv for t in _tables("silver_touch_values_above_labels.json") for kv in table_kv(t, match_label)]
    f = _fields(kvs)
    assert f["awarder"][0].startswith("Gujarat Urja Vikas Nigam Limited (GUVNL), Vadodara")
    assert f["terms"][0].startswith("Turnkey design, supply, implementation")
    assert f["domestic_intl"] == ["Domestic"]
    assert f["nature"][0].startswith("Identity and access management infrastructure")
    assert f["period"][0].startswith("Service period:- implementation and rollout within 12 months")


def test_unit_in_its_own_sparse_column_is_kept():
    # Innovators: "INR 59.37 | Crores" — the unit column is too sparse to be a value column
    kvs = [kv for t in _tables("innovators_unit_column.json") for kv in table_kv(t, match_label)]
    cons = _fields(kvs)["consideration"]
    assert any("59.37" in v and "Crore" in v for v in cons)


def test_a_column_of_colons_between_labels_and_values_is_dropped():
    """Newgen: "Parameters | : | Remark" — the ":" column is no value column, so the values stay in column one."""
    rows = [["Parameters", ":", "Remark"],
            ["Name of the entity awarding the order(s)/contract (s)", ":", "eProcess International Ghana Limited"],
            ["Nature of order(s) / contract(s);", ":", "Software License, implementation and Annual Support services"],
            ["Broad consideration or size of the order(s)/contract(s);", ":", "USD 5,636,000/-"],
            ["Whether the promoter/ promoter group / group companies have any interest", ":", "No"]]
    kvs = table_kv(Table(page=1, bbox=(0, 0, 500, 300), rows=rows, source="ruled"), match_label)
    got = {kv.label.split()[0]: kv.values for kv in kvs}
    assert got["Name"] == ["eProcess International Ghana Limited"]
    assert got["Broad"] == ["USD 5,636,000/-"]
