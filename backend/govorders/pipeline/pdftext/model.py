"""Data structures for extracted document text (layout-aware)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Segment:
    """A run of words on one line separated from its neighbours by a wide gap (a 'cell')."""

    text: str
    x0: float
    x1: float
    after_bar: bool = False  # split off a '|' (OCR'd table border)
    words: list[tuple[str, float, float]] = field(default_factory=list)  # (text, x0, x1) of each word


@dataclass
class Line:
    page: int  # 1-based
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    segments: list[Segment] = field(default_factory=list)
    in_table: bool = False
    in_kv: bool = False  # consumed as a label/value row (not prose)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.x0, self.top, self.x1, self.bottom)


@dataclass
class Table:
    page: int
    bbox: tuple[float, float, float, float]
    rows: list[list[str]]  # cell texts (multi-line cells joined with spaces)
    source: str  # "ruled" | "text"


@dataclass
class KeyValue:
    """A label/value pair from an annexure table (ruled or whitespace aligned)."""

    label: str
    values: list[str]  # one per value column (multi-order annexures have several)
    page: int
    serial: str = ""
    source: str = "ruled"
    bbox: tuple[float, float, float, float] | None = None


@dataclass
class PageText:
    number: int
    width: float
    height: float
    lines: list[Line]
    tables: list[Table]
    char_count: int = 0
    cid_count: int = 0
    quality: float = 1.0
    source: str = "pdfminer"  # "pdfminer" | "ocr"
    rotation: int = 0

    @property
    def text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)


@dataclass
class DocText:
    pages: list[PageText]
    kv: list[KeyValue]
    narrative: str  # normalised reading-order text, table regions rendered as "a | b" rows
    full_text: str  # normalised text of all lines (for hashing / containment / search)
    n_pages: int
    prose: str = ""  # narrative without tables and label/value rows (for narrative patterns)
    bands: dict[str, tuple[float, float | None]] = field(default_factory=dict)  # value-band legend (₹ Cr)
    encrypted: bool = False
    error: str | None = None
    cid_map: dict[str, str] = field(default_factory=dict)
    unresolved_cids: int = 0
    ocr_pages: list[int] = field(default_factory=list)
    ocr_failed: list[int] = field(default_factory=list)  # pages that needed OCR and could not get it
    warnings: list[str] = field(default_factory=list)

    @property
    def quality(self) -> float:
        if not self.pages:
            return 0.0
        return min(p.quality for p in self.pages)

    @property
    def has_text(self) -> bool:
        return any(p.char_count > 40 for p in self.pages)
