"""A company's TTM and balance sheet from its results filing (govorders/resultspdf.py) and the run that reads them
(govorders/financials.py). The statements are built from the lines of real filings: KEC International's and Larsen &
Toubro's results for the quarter to September 2026 (₹ crore), G R Infraprojects' balance sheet (₹ lakh, a scan whose
text breaks figures apart: "1 1,49,379.68") and Loyal Equipments' first quarter (a quarter's and its year to date's
columns side by side)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from govorders.db.base import get_engine, init_db
from govorders.db.models import Company, CompanyFinancials, OrderEvent, QuarterlyResult
from govorders.financials import Financials, due_quarter, previous_quarter, quarter_before, statement_page
from govorders.pipeline.pdftext.model import Line, Segment
from govorders.resultspdf import (
    Anchor,
    balance_sheet,
    document_statements,
    parse_figure,
    read_ttm,
    statements_on,
    ttm_columns,
    unit_confirmed,
)

CR = Decimal(10) ** 7
KEC_COLS = [312, 364, 417, 469, 521, 573]


# -- building pages as the PDF reader gives them --------------------------------------------------------------------------
def _words(text: str, x0: float, per_char: float = 4.4) -> list[tuple[str, float, float]]:
    out, x = [], x0
    for w in text.split(" "):
        out.append((w, x, x + per_char * len(w)))
        x += per_char * (len(w) + 1)
    return out


def _line(top: float, label: str, figures: list[str | None], cols: list[float]) -> Line:
    """A statement's line: its label from the left margin, each figure right-aligned at its column. A figure given
    as "1 |1,49,379.68" is two touching words (a scan's text broken apart)."""
    segs = [Segment(text=label, x0=48, x1=48 + 4.4 * len(label), words=_words(label, 48))] if label else []
    for fig, right in zip(figures, cols, strict=False):
        if fig is None:
            continue
        parts = fig.split("|")
        width = 4.4 * sum(len(p) for p in parts)
        x, words = right - width, []
        for p in parts:
            words.append((p, x, x + 4.4 * len(p)))
            x += 4.4 * len(p)
        segs.append(Segment(text=" ".join(parts), x0=right - width, x1=right, words=words))
    text = " ".join(s.text for s in segs)
    return Line(page=1, text=text, x0=segs[0].x0 if segs else 0, x1=segs[-1].x1 if segs else 0, top=top,
                bottom=top + 7, size=7, segments=segs)


def _page(number: int, head: list[str], rows: list[tuple[str, list[str | None]]], cols: list[float]):
    lines = [_line(20 + 9 * i, h, [], cols) for i, h in enumerate(head)]
    top = 20 + 9 * len(head) + 10
    for label, figs in rows:
        lines.append(_line(top, label, figs, cols))
        top += 8
    return SimpleNamespace(number=number, lines=lines)


KEC_HEAD = ["KEC International Limited", "Statement of unaudited consolidated financial results for the quarter and "
            "half year ended September 30, 2026", "(Rs. in crore)",
            "Particulars Quarter ended Half year ended Year ended"]
KEC_ROWS = [
    ("1 Revenue from operations", ["5,467.71", "5,023.54", "6,091.56", "10,491.25", "11,114.44", "23,505.54"]),
    ("2 Other income", ["13.27", "13.94", "4.63", "27.21", "10.01", "50.33"]),
    ("3 Total Income (1+2)", ["5,480.98", "5,037.48", "6,096.19", "10,518.46", "11,124.45", "23,555.87"]),
    ("(i) Cost of materials consumed", ["2,400.28", "2,247.46", "3,111.22", "4,647.74", "5,572.03", "11,571.46"]),
    ("(v) Finance costs", ["190.66", "164.03", "171.49", "354.69", "322.61", "663.60"]),
    ("(vi) Depreciation and amortisation expense", ["53.01", "50.82", "50.57", "103.83", "96.43", "197.38"]),
    ("Total expenses", ["5,440.10", "4,947.58", "5,883.21", "10,387.68", "10,752.97", "22,707.95"]),
    ("5 Profit before exceptional items and tax (3-4)", ["40.88", "89.90", "212.98", "130.78", "371.48", "847.92"]),
    ("6 Exceptional items", ["-", "-", "-", "-", "-", "58.78"]),
    ("7 Profit after exceptional items and before tax (5-6)",
     ["40.88", "89.90", "212.98", "130.78", "371.48", "789.14"]),
    ("Total tax expense", ["11.14", "17.28", "52.23", "28.41", "86.14", "183.55"]),
    ("9 Profit for the period (7-8)", ["29.74", "72.62", "160.75", "102.37", "285.34", "605.59"]),
    ("10 Other comprehensive income", ["111.81", "(7.84)", "78.93", "103.97", "129.72", "489.89"]),
    ("Paid up equity share capital (Face value Rs 2 each)", ["53.24", "53.24", "53.24", "53.24", "53.24", "53.24"]),
]
# BSE's four quarters to September 2026, summed (₹): what the TTM columns must give
KEC_ANCHOR = Anchor(period_end=date(2026, 9, 30), basis="consolidated", revenue=Decimal("22882.35") * CR,
                    pbt=Decimal("548.44") * CR, pbt_before_exceptional=Decimal("607.22") * CR,
                    net_profit=Decimal("422.61") * CR, finance_costs=Decimal("695.68") * CR,
                    depreciation=Decimal("204.78") * CR,
                    quarter_revenues=tuple(Decimal(v) * CR for v in ("5467.71", "5023.54", "5800.00", "6591.10")))


def kec(head=KEC_HEAD, rows=KEC_ROWS):
    [st] = statements_on(_page(6, head, rows, KEC_COLS))
    return st


# -- figures -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("token,value", [
    ("1,23,456.78", "123456.78"), ("1,234,567.00", "1234567.00"), ("(1,234.56)", "-1234.56"), ("-52.19", "-52.19"),
    ("484727,31", "484727.31"),  # a decimal point printed as a comma
    ("-", "0"), ("Nil", "0"),
])
def test_well_formed_figures(token, value):
    assert parse_figure(token).value == Decimal(value)


@pytest.mark.parametrize("token", ["1.0288.05", "153,86,1", "1,2345.00", "3IJ77.74", "12,34,5678.00", ""])
def test_garbled_figures_are_not_read(token):
    assert parse_figure(token) is None


# -- TTM --------------------------------------------------------------------------------------------------------------
def test_the_ttm_columns_are_the_ones_giving_bse_revenue_and_each_line_is_checked():
    st = kec()
    assert (st.kind, st.basis, st.unit, len(st.columns), st.decimals) == ("pl", "consolidated", "crore", 6, 2)
    cols = ttm_columns(st, KEC_ANCHOR, year_end=False)
    assert cols == (3, 5, 4)  # half year to date + last year − last half year to date
    t = read_ttm(st, cols, KEC_ANCHOR)
    want = {"revenue": "22882.35", "other_income": "67.53", "pbt": "548.44", "pat": "422.62", "finance_costs": "695.68",
            "depreciation": "204.78", "pbt_before_exceptional": "607.22", "pat_owners": "422.62"}
    assert {k: str(v / CR) for k, v in t.lines.items()} == want
    assert set(t.checked) == set(want) and t.problems == []
    assert t.ebitda == Decimal("1507.68") * CR  # profit before exceptional items and tax + finance costs + depreciation


def test_a_combination_near_bse_revenue_is_not_taken():
    """KEC's quarter + year − last year's quarter came within 0.03% of BSE's TTM (₹0.66 crore off): the columns must
    give it to the rounding."""
    near = Anchor(period_end=date(2026, 9, 30), basis="consolidated", revenue=Decimal("22882.35") * CR
                  - Decimal("0.66") * CR / 2)
    assert ttm_columns(kec(), near, year_end=False) is None


def test_the_unit_is_confirmed_by_bse_figures():
    lakh = [h.replace("crore", "lakh") for h in KEC_HEAD]
    st = kec(head=lakh)
    assert st.unit == "lakh"
    assert ttm_columns(st, KEC_ANCHOR, year_end=False) is None  # a figure in crore read as lakh is a hundredth
    assert not unit_confirmed(st, KEC_ANCHOR) and unit_confirmed(kec(), KEC_ANCHOR)


def test_a_line_that_disagrees_with_bse_is_left_out():
    rows = [(label, figs if not label.startswith("9 Profit") else
             ["29.74", "72.62", "160.75", "112.37", "285.34", "605.59"]) for label, figs in KEC_ROWS]
    st = kec(rows=rows)
    t = read_ttm(st, ttm_columns(st, KEC_ANCHOR, year_end=False), KEC_ANCHOR)
    assert "pat" not in t.lines and "pat_owners" not in t.lines
    assert "pat does not agree with BSE's" in t.problems
    assert t.lines["pbt"] == Decimal("548.44") * CR  # the other lines stand


def test_the_year_column_at_the_year_end():
    anchor = Anchor(period_end=date(2026, 3, 31), basis="consolidated", revenue=Decimal("23505.54") * CR)
    assert ttm_columns(kec(), anchor, year_end=True) == (5,)


def test_a_quarter_and_its_year_to_date_side_by_side_are_one_answer():
    """Loyal Equipments' first quarter (₹ lakh): the quarter's column and the year to date's are the same."""
    cols = [314, 377, 441, 505, 572]
    head = ["Statement of Unaudited Financial Results for the Quarter ended 30.06.2026", "(₹ In Lakhs)"]
    rows = [("I Revenue from Operations", ["1884.84", "3048.55", "1133.18", "1884.84", "7897.84"]),
            ("II Other Income", ["11.29", "40.52", "24.82", "11.29", "99.47"]),
            ("III Total Income (I+II)", ["1896.12", "3089.07", "1158.00", "1896.12", "7997.31"]),
            ("Finance Costs", ["37.97", "101.25", "25.98", "37.97", "178.91"]),
            ("Total expenses (IV)", ["1725.55", "2696.08", "1057.04", "1725.55", "7124.03"]),
            ("Profit/(loss) before tax (V-VI)", ["170.57", "392.99", "100.95", "170.57", "873.28"]),
            ("Profit/(Loss) for the period (IX+XII)", ["137.64", "287.00", "101.32", "137.64", "673.37"])]
    [st] = statements_on(_page(4, head, rows, cols))
    assert st.basis is None and st.unit == "lakh"
    # BSE keeps ₹ million to two decimals: its four quarters may differ from the PDF's figures by ₹20,000
    anchor = Anchor(period_end=date(2026, 6, 30), basis="standalone",
                    revenue=Decimal("8649.50") * 10**5 + 12_000, pbt=Decimal("942.90") * 10**5,
                    net_profit=Decimal("709.69") * 10**5)
    cols_ = ttm_columns(st, anchor, year_end=False)
    assert cols_ in ((0, 4, 2), (3, 4, 2))
    t = read_ttm(st, cols_, anchor)
    assert t.lines["revenue"] == Decimal("8649.50") * 10**5 and t.lines["pat_owners"] == Decimal("709.69") * 10**5
    [doc] = document_statements([_page(4, head, rows, cols)])
    assert doc.basis == "standalone"  # no consolidated statement in the filing: the company's own


def test_the_owners_share_with_non_controlling_interests():
    """L&T: profit before and after its share of joint ventures, then the owners' and the minority's shares; BSE's
    net profit is the whole (after the joint ventures)."""
    cols = [347, 391, 434, 478, 521, 565]
    head = ["Larsen & Toubro Limited", "Statement of Consolidated Unaudited Financial Results", "(₹ crore)"]
    rows = [
        ("Revenue from operations", ["78749.94", "67941.74", "67983.53", "146691.68", "131662.45", "285874.36"]),
        ("Other income (net)", ["2306.26", "2376.73", "1384.28", "4682.99", "2741.06", "5760.68"]),
        ("Total income", ["81056.20", "70318.47", "69367.81", "151374.67", "134403.51", "291635.04"]),
        ("Finance cost of financial services business and finance lease activity",
         ["1968.86", "2032.66", "1706.83", "4001.52", "3413.18", "6995.34"]),
        ("Finance costs", ["472.94", "538.67", "762.81", "1011.61", "1544.42", "2848.82"]),
        ("Depreciation, amortisation, impairment and obsolescence",
         ["1036.91", "1032.28", "1091.77", "2069.19", "2125.07", "4364.75"]),
        ("Total expenses", ["73415.14", "63396.21", "63031.70", "136811.35", "122207.87", "263936.79"]),
        ("Profit before exceptional items and tax (1-2)",
         ["7641.06", "6922.26", "6336.11", "14563.32", "12195.64", "27698.25"]),
        ("Exceptional items (loss)", [None, None, None, None, None, "(1722.44)"]),
        ("Profit before tax (3+4)", ["7641.06", "6922.26", "6336.11", "14563.32", "12195.64", "25975.81"]),
        ("Net profit after tax (5-6)", ["5915.15", "4982.85", "4687.09", "10898.00", "9012.66", "19159.40"]),
        ("Share in profit/(loss) after tax of joint ventures/associates",
         ["34.00", "5.18", "(9.08)", "39.18", "(16.48)", "(205.52)"]),
        ("Net profit after tax including share in profit/(loss) of joint ventures/associates",
         ["5949.15", "4988.03", "4678.01", "10937.18", "8996.18", "18953.88"]),
        ("Attributable to owners of the Company", ["5202.10", "4122.85", "3926.09", "9324.95", "7543.28", "16083.99"]),
        ("Non-controlling interests", ["747.05", "865.18", "751.92", "1612.23", "1452.90", "2869.89"]),
        ("Other comprehensive income (net of tax)", ["(311.94)", "837.81", "(489.54)", "525.87", "669.37", "(406.50)"]),
        ("Attributable to owners of the Company", ["(323.93)", "617.51", "(268.08)", "293.58", "889.22", "185.98"]),
        ("Non-controlling interests", ["11.99", "220.30", "(221.46)", "232.29", "(219.85)", "(592.48)"]),
    ]
    [st] = statements_on(_page(11, head, rows, cols))
    anchor = Anchor(period_end=date(2026, 9, 30), basis="consolidated", revenue=Decimal("300903.54") * CR,
                    pbt=Decimal("28343.49") * CR, pbt_before_exceptional=Decimal("30065.93") * CR,
                    net_profit=Decimal("20894.89") * CR)
    t = read_ttm(st, ttm_columns(st, anchor, year_end=False), anchor)
    assert t.lines["pat"] == Decimal("20894.88") * CR  # the row after the joint ventures' share (BSE's)
    assert t.lines["pat_owners"] == Decimal("17865.66") * CR and "pat_owners" in t.checked
    assert t.lines["finance_costs"] == Decimal("2316.01") * CR  # not the financial services business's
    assert "finance_costs" not in t.checked  # BSE did not have it for every quarter: one row, kept unchecked


# -- the balance sheet ----------------------------------------------------------------------------------------------
GR_HEAD = ["G R Infraprojects Limited", "Standalone Statement of Assets and Liabilities", "₹ in Lakhs",
           "As at 30 September 2026 As at 31 March 2026"]
GR_ROWS = [
    ("(a) Property, plant and equipment", ["89,442.87", "94,886.88"]),
    ("(iii) Cash and cash equivalents", ["18,529.51", "65,627.69"]),
    ("(iv) Bank balances other than (iii) above", ["2,651.05", "1,074.27"]),
    ("(c) Other assets", ["1|,69,115.92", "1,29,084.41"]),
    ("Total Assets", ["1|1,49,379.68", "10,97,441.25"]),
    ("(a) Equity share capital", ["4,838.04", "4,838.04"]),
    ("(b) Other equity", ["9|,18,632.12", "8,82,061.64"]),
    ("Total Equity", ["9|,23,470.16", "8,86,899.68"]),
    ("(i) Borrowings", ["21,500.00", "22,258.68"]),
    ("(ii) Lease liabilities", ["377.55", "178.73"]),
    ("(i) Borrowings", ["12,492.66", "1,186.23"]),
    ("Total Equity and Liabilities", ["1|1,49,379.68", "10,97,441.25"]),
]


def gr(rows=GR_ROWS):
    [st] = statements_on(_page(8, GR_HEAD, rows, [482, 553]))
    return st


def test_the_balance_sheet_with_figures_a_scan_broke_apart():
    st = gr()
    assert (st.kind, st.basis, st.unit) == ("bs", "standalone", "lakh")
    b = balance_sheet(st)
    lakh = Decimal(10) ** 5
    assert b.problems == [] and b.ok
    assert b.book_value == Decimal("923470.16") * lakh  # share capital + other equity
    assert b.borrowings == Decimal("33992.66") * lakh  # non-current + current, without lease liabilities
    assert b.cash == Decimal("21180.56") * lakh  # cash and cash equivalents + other bank balances
    assert b.total_assets == Decimal("1149379.68") * lakh


def test_a_balance_sheet_that_does_not_add_up_is_not_used():
    rows = [(lbl, ["1|1,49,379.86", "10,97,441.25"] if lbl == "Total Assets" else figs) for lbl, figs in GR_ROWS]
    b = balance_sheet(gr(rows))
    assert not b.ok and b.problems == ["total assets do not equal total equity and liabilities"]
    rows = [(lbl, ["9|,18,623.12", "8,82,061.64"] if lbl == "(b) Other equity" else figs) for lbl, figs in GR_ROWS]
    b = balance_sheet(gr(rows))
    assert not b.ok and b.problems == ["share capital + other equity is not the owners' equity"]


def test_no_borrowings_line_is_no_borrowings_said_so():
    b = balance_sheet(gr([r for r in GR_ROWS if r[0] != "(i) Borrowings"]))
    assert b.ok and b.borrowings == 0 and b.notes == ["no borrowings line: taken as none"]


def test_the_pages_laid_out():
    assert statement_page("Revenue from operations ... Profit before tax")
    assert statement_page("Re venue from opera tions\nTotal expenses")  # a scan's text, oddly spaced
    assert statement_page("TOTAL ASSETS ... TOTAL EQUITY AND LIABILITIES")
    assert not statement_page("The order book stood at ₹ 41,000 crore; revenue grew 12%")


# -- quarters -----------------------------------------------------------------------------------------------------------
def test_quarters():
    assert quarter_before(date(2026, 11, 2)) == date(2026, 9, 30)
    assert quarter_before(date(2026, 9, 30)) == date(2026, 6, 30)
    assert previous_quarter(date(2026, 3, 31)) == date(2025, 12, 31)
    assert due_quarter(date(2026, 12, 21)) == date(2026, 9, 30)
    assert due_quarter(date(2026, 11, 10)) == date(2026, 6, 30)  # September's results are due on 14 November
    assert due_quarter(date(2026, 5, 20)) == date(2025, 12, 31)  # the year's are due 60 days after March
    assert due_quarter(date(2027, 3, 2), 12) == date(2026, 12, 31)  # a December year: 60 days after December


# -- the run ------------------------------------------------------------------------------------------------------------
def _quarter(end: date, revenue: str, pbt: str, pbe: str, net: str, fin: str, dep: str) -> str:
    """BSE's consolidated results for one quarter (₹ million), as it sends them."""
    m = lambda cr: f"{Decimal(cr) * 10:,.2f}"  # noqa: E731
    begin = previous_quarter(end) + timedelta(days=1)
    rows = [("Header", "Type", "Un-Audited"), ("Header", "Date Begin", begin.strftime("%d-%b-%y")),
            ("Header", "Date End", end.strftime("%d-%b-%y")), ("ColumnHeader", "Description", "Amount (Rs. million)"),
            ("Data", "Net Sales", m(revenue)), ("Data", "Other Income", "0.00"), ("Data", "Total Income", m(revenue)),
            ("Detail", "Finance Costs", "-" + m(fin)), ("Detail", "Depreciation and amortisation expense", "-" + m(dep)),
            ("Data", "Profit (+)/ Loss (-) from Ordinary Activities before Tax", m(pbt)), ("Data", "Net Profit", m(net)),
            ("Data", "Profit after Interest but before Exceptional Items", m(pbe))]
    return json.dumps([{"Description": d, "Amount": v, "RowType": k} for k, d, v in rows])


KEC_QUARTERS = {  # Q2 and Q1 as filed; Q3 and Q4 of last year make up the rest of the four quarters' sums
    date(2026, 9, 30): ("5467.71", "40.88", "40.88", "29.74", "190.66", "53.01"),
    date(2026, 6, 30): ("5023.54", "89.90", "89.90", "72.62", "164.03", "50.82"),
    date(2026, 3, 31): ("6591.10", "217.66", "276.44", "170.25", "170.99", "50.95"),
    date(2025, 12, 31): ("5800.00", "200.00", "200.00", "150.00", "170.00", "50.00"),
}


class FakeBse:
    def __init__(self, quarters: dict, filings: list[dict] | None = None, fail: Exception | None = None):
        self.quarters, self.filings, self.fail, self.calls = quarters, filings, fail, []

    def announcements_page(self, day_from, day_to, page=1, *, category="-1", subcategory="-1", scrip=""):
        self.calls.append(("listing", scrip))
        if self.fail:
            raise self.fail
        rows = self.filings if self.filings is not None else [
            {"ATTACHMENTNAME": "kec-q2.pdf", "SUBCATNAME": "Financial Results", "DissemDT": "2026-11-02T21:11:18.42",
             "NEWSSUB": "Results for the quarter ended September 30, 2026"}]
        return SimpleNamespace(rows=rows, total=len(rows), raw=b"")

    def results_period(self, scrip, code, *, consolidated):
        self.calls.append((scrip, code, consolidated))
        from govorders.fundamentals import quarter_code
        for end, q in self.quarters.items():
            if consolidated and f"{quarter_code(end)}.00" == code:
                return _quarter(end, *q)
        return ""

    def download_attachment(self, row):
        self.calls.append(("pdf", row["ATTACHMENTNAME"]))
        return "https://www.bseindia.com/x.pdf", b"%PDF-1.4 results", "application/pdf"


@pytest.fixture()
def db(tmp_path):
    eng = get_engine(f"sqlite:///{tmp_path / 'f.db'}")
    init_db(eng)
    with Session(eng) as s:
        yield s


def _company(s: Session, name: str, scrip: int, day: date = date(2026, 12, 10), **kw) -> Company:
    c = Company(name=name, bse_scrip=scrip, **kw)
    s.add(c)
    s.flush()
    s.add(OrderEvent(key=f"{scrip}-0", company_id=c.id, company_name=name, ist_date=day, fy="FY27", fy_q="FY27-Q3",
                     needs_review=False, value_basis="exact", value_inr_min=10**9, value_inr_max=10**9,
                     value_inr_sort=10**9, amount="100", currency="INR"))
    s.commit()
    return c


NOW = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)
KEC_BS = [("(a) Property, plant and equipment", ["1,234.56", "1,200.00"]),
          ("Cash and cash equivalents", ["400.00", "350.00"]), ("Other bank balances", ["12.83", "10.00"]),
          ("Total assets", ["24,818.26", "23,000.00"]), ("Equity share capital", ["53.24", "53.24"]),
          ("Other equity", ["6,038.11", "5,900.00"]), ("Total equity", ["6,091.35", "5,953.24"]),
          ("Borrowings", ["2,020.78", "2,000.00"]), ("Borrowings", ["4,000.00", "3,500.00"]),
          ("Total equity and liabilities", ["24,818.26", "23,000.00"])]


def _kec_doc(_content):
    bs = _page(7, ["Consolidated Statement of Assets and Liabilities", "(Rs. in crore)", "As at"], KEC_BS, [469, 521])
    return SimpleNamespace(pages=[_page(6, KEC_HEAD, KEC_ROWS, KEC_COLS), bs])


def test_a_company_read_from_its_results_pdf(db):
    c = _company(db, "KEC International Limited", 532714)
    bse = FakeBse(KEC_QUARTERS)
    rep = Financials(db, bse, now=lambda: NOW, pdf_reader=_kec_doc).run(3600)
    assert (rep.companies, rep.read, rep.balance_sheets, rep.failed) == (1, 1, 1, 0)
    row = db.scalar(select(CompanyFinancials).where(CompanyFinancials.company_id == c.id))
    assert (row.period_end, row.status, row.ttm_source, row.ttm_basis, row.unit) == (
        date(2026, 9, 30), "read", "pdf", "consolidated", "crore")
    assert row.revenue_inr == 22882_35 * 10**5 and row.pat_owners_inr == 422_62 * 10**5
    assert row.finance_costs_inr == 695_68 * 10**5 and "finance_costs" in row.ttm_checked
    assert (row.book_value_inr, row.borrowings_inr, row.cash_inr) == (6091_35 * 10**5, 6020_78 * 10**5, 412_83 * 10**5)
    assert row.filed_at.replace(tzinfo=None) == datetime(2026, 11, 2, 21, 11, 18, 420000) - timedelta(hours=5, minutes=30)
    assert row.attachment == "kec-q2.pdf" and row.pages == "6, 7" and row.problems is None
    qs = db.scalars(select(QuarterlyResult).where(QuarterlyResult.company_id == c.id)).all()
    assert sorted(q.period_end for q in qs if q.status == "ok") == sorted(KEC_QUARTERS)
    # read: not asked again this week, nor once its quarter is the latest due
    assert Financials(db, bse, now=lambda: NOW + timedelta(days=30), pdf_reader=_kec_doc).plan() == []


def test_a_pdf_that_does_not_read_leaves_bse_quarters(db):
    c = _company(db, "KEC International Limited", 532714)
    rep = Financials(db, FakeBse(KEC_QUARTERS), now=lambda: NOW,
                     pdf_reader=lambda b: SimpleNamespace(pages=[])).run(3600)
    assert (rep.read, rep.bse, rep.balance_sheets) == (0, 1, 0)
    row = db.scalar(select(CompanyFinancials).where(CompanyFinancials.company_id == c.id))
    assert (row.status, row.ttm_source, row.revenue_inr, row.pat_inr) == ("bse", "bse", 22882_35 * 10**5,
                                                                          422_61 * 10**5)
    assert row.pat_owners_inr is None  # a group's profit: BSE does not say the minority's share
    assert row.book_value_inr is None and row.problems == [
        "no statement of results read in the PDF (a scan without text?)"]


def test_no_quarters_on_bse_is_missing_and_asked_again_a_week_later(db):
    _company(db, "Shelter", 543963)
    bse = FakeBse({})
    rep = Financials(db, bse, now=lambda: NOW, pdf_reader=_kec_doc).run(3600)
    assert rep.missing == 1
    assert Financials(db, bse, now=lambda: NOW + timedelta(days=3)).plan() == []
    assert len(Financials(db, bse, now=lambda: NOW + timedelta(days=8)).plan()) == 1


def test_sme_and_delisted_companies_are_not_planned(db):
    _company(db, "An SME", 543001, is_sme=True)
    _company(db, "Gone", 500001, listing_status="delisted")
    _company(db, "Newest", 500002, day=date(2026, 12, 15))
    _company(db, "Older", 500003, day=date(2026, 1, 15))
    assert [c.name for c in Financials(db, FakeBse({}), now=lambda: NOW).plan()] == ["Newest", "Older"]


def test_the_run_stops_asking_when_bse_refuses(db):
    from govorders.sources.http import FetchError

    for i in range(12):
        _company(db, f"Co {i}", 500200 + i)
    bse = FakeBse({}, fail=FetchError("https://api.bseindia.com/x", "HTTP 403", 403))
    rep = Financials(db, bse, now=lambda: NOW).run(3600)
    assert len(bse.calls) == 5 and rep.failed == 5 and rep.left == 12
    assert "stopped: 5 calls in a row failed" in rep.summary()
    assert db.scalar(select(CompanyFinancials)) is None


def test_an_order_against_the_ttm_revenue_known_on_its_day(db):
    """The four quarters whose results were out by the order's day: September's from the day KEC filed them
    (2 November), June's before; a quarter without a listed day counts from the last day the rules allowed."""
    from govorders.enrich.stage import EnrichStage, EnrichStats
    from govorders.financials import ttm_known_on

    c = _company(db, "KEC International Limited", 532714, day=date(2026, 11, 20))
    revenue = {date(2025, 9, 30): 5000, date(2025, 12, 31): 5800, date(2026, 3, 31): 6591,
               date(2026, 6, 30): 5023, date(2026, 9, 30): 5467}
    filed = {date(2026, 9, 30): date(2026, 11, 2), date(2026, 6, 30): date(2026, 8, 10)}
    for q, cr in revenue.items():
        db.add(QuarterlyResult(company_id=c.id, basis="consolidated", period_end=q, status="ok",
                               revenue_inr=cr * 10**7, filed_on=filed.get(q)))
    db.commit()
    qs = {"consolidated": {r.period_end: r for r in db.scalars(select(QuarterlyResult))}}
    assert ttm_known_on(qs, date(2026, 11, 20)) == ((5467 + 5023 + 6591 + 5800) * 10**7, date(2026, 9, 30),
                                                     "consolidated")
    assert ttm_known_on(qs, date(2026, 11, 1)) == ((5023 + 6591 + 5800 + 5000) * 10**7, date(2026, 6, 30),
                                                    "consolidated")
    assert ttm_known_on(qs, date(2026, 8, 9)) is None  # March's TTM needs June 2025's quarter, not stored
    ev = db.scalar(select(OrderEvent).where(OrderEvent.company_id == c.id))
    st = EnrichStats()
    EnrichStage(db)._ttm_revenue([ev], st)
    assert (ev.ttm_end, ev.ttm_basis, st.with_ttm) == (date(2026, 9, 30), "consolidated", 1)
    assert ev.ttm_revenue_pct == round(10**9 / ((5467 + 5023 + 6591 + 5800) * 10**7) * 100, 2)


def test_a_balance_sheet_with_serials_left_of_its_columns_and_a_total_assets_line_that_does_not_read():
    """Pace Digitek: serial numbers stand in a column left of the figures. DEE: a stamp over the "Total assets" line
    (its text "ct o htaela avsys efatbsrication"): non-current + current assets stand in for it. The latest column
    is never one further right, whose totals are a year old."""
    rows = [("1 (a) Property, plant and equipment", ["1", "89,442.87", "94,886.88"]),
            ("(iii) Cash and cash equivalents", ["2", "18,529.51", "65,627.69"]),
            ("(iv) Bank balances other than (iii) above", ["3", "2,651.05", "1,074.27"]),
            ("Total Non-Current Assets", [None, "5,87,248.18", "5,43,760.38"]),
            ("Total Current Assets", [None, "5,62,131.50", "5,53,680.87"]),
            ("ct o htaela avsys efatbsrication", [None, "11,49,379.68", "10,97,441.25"]),
            ("(a) Equity share capital", [None, "4,838.04", "4,838.04"]),
            ("(b) Other equity", [None, "9,18,632.12", "8,82,061.64"]),
            ("Total Equity", [None, "9,23,470.16", "8,86,899.68"]),
            ("(i) Borrowings", [None, "21,500.00", "22,258.68"]),
            ("Total Equity and Liabilities", [None, "11,49,379.68", "10,97,441.25"])]
    [st] = statements_on(_page(8, GR_HEAD, rows, [90, 482, 553]))
    b = balance_sheet(st)
    assert b.ok and b.book_value == Decimal("923470.16") * 10**5 and b.total_assets == Decimal("1149379.68") * 10**5
    # the current total does not read: the year-old column is not taken instead
    rows[-1] = ("Total Equity and Liabilities 11 49 379 68", [None, None, "10,97,441.25"])
    [st] = statements_on(_page(8, GR_HEAD, rows, [90, 482, 553]))
    assert not balance_sheet(st).ok


def test_a_company_read_in_part_by_an_older_reader_is_read_again(db):
    c = _company(db, "KEC International Limited", 532714)
    rep = Financials(db, FakeBse(KEC_QUARTERS), now=lambda: NOW,
                     pdf_reader=lambda b: SimpleNamespace(pages=[])).run(3600)
    assert rep.bse == 1
    row = db.scalar(select(CompanyFinancials).where(CompanyFinancials.company_id == c.id))
    assert Financials(db, FakeBse(KEC_QUARTERS), now=lambda: NOW).plan() == []  # read this week, by this reader
    row.reader = "r1"
    db.commit()
    assert [x.id for x in Financials(db, FakeBse(KEC_QUARTERS), now=lambda: NOW).plan()] == [c.id]
    row.status = "read"  # a full read stands until the next quarter
    db.commit()
    assert Financials(db, FakeBse(KEC_QUARTERS), now=lambda: NOW).plan() == []


def test_a_statement_whose_page_does_not_say_its_basis_is_the_one_whose_figures_match(db):
    """Welspun Corp: "Statement of unaudited results", no basis on the page, in a filing with consolidated statements
    elsewhere. Its columns give BSE's consolidated quarters to the rounding: it is the consolidated statement."""
    c = _company(db, "KEC International Limited", 532714)
    head = [h.replace("consolidated ", "") for h in KEC_HEAD]
    other = _page(9, ["Notes to the consolidated financial results"], [("Segment revenue", ["1.00", "2.00", "3.00"])],
                  KEC_COLS[:3])

    def doc(_content):
        return SimpleNamespace(pages=[_page(6, head, KEC_ROWS, KEC_COLS), other])

    Financials(db, FakeBse(KEC_QUARTERS), now=lambda: NOW, pdf_reader=doc).run(3600)
    row = db.scalar(select(CompanyFinancials).where(CompanyFinancials.company_id == c.id))
    assert (row.ttm_source, row.ttm_basis, row.revenue_inr) == ("pdf", "consolidated", 22882_35 * 10**5)
