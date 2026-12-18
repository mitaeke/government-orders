"""Regression tests for item assembly (annexure rows → order items), built from real filings."""

from decimal import Decimal

import pytest

from govorders.pipeline.extract.assemble import (
    E2,
    E3,
    ExtractionContext,
    ItemDraft,
    ValueInfo,
    _values_agree,
    apply_acceptance,
    assemble_items,
)
from govorders.pipeline.extract.xbrl import counterparty_facts
from govorders.pipeline.pdftext.model import KeyValue
from govorders.pipeline.runner import sanity_reasons

AWARDER = "Name of the entity awarding the order(s) / contract(s)"
VALUE = "Broad consideration or size of the order(s) / contract(s)"
NATURE = "Nature of order(s) / contract(s)"
DOMESTIC = "Whether order(s) / contract(s) have been awarded by domestic / international entity"


def kv(label, *values, page=1, source="ruled"):
    return KeyValue(label=label, values=list(values), page=page, source=source)


def ctx(headline="", subject="Announcement under Regulation 30 (LODR)-Award_of_Order_Receipt_of_Order"):
    return ExtractionContext(company_name="Test Company Limited", subject=subject, headline=headline, exchange="BSE")


def test_stacked_annexures_become_one_item_each():
    # Markolines: three annexures, one per LoA, stacked down three pages
    rows = [
        kv(AWARDER, "RKEC Projects Limited", page=1), kv(DOMESTIC, "Domestic", page=1),
        kv(VALUE, "₹1,20,28,26,390/- including applicable GST", page=2),
        kv(AWARDER, "RKEC Projects Limited", page=2), kv(DOMESTIC, "Domestic", page=2),
        kv(VALUE, "₹57,83,93,010/- including applicable GST", page=2),
        kv(AWARDER, "Ranastalam Anandapuram Road Limited", page=3), kv(DOMESTIC, "Domestic", page=3),
        kv(VALUE, "₹56,71,15,344/- including applicable GST..", page=3),
    ]
    items = assemble_items(rows, "", ctx(), stage="LOA", direction="inbound")
    assert [(it.awarder_name, it.value.amount) for it in items] == [
        ("RKEC Projects Limited", "1202826390"),
        ("RKEC Projects Limited", "578393010"),
        ("Ranastalam Anandapuram Road Limited", "567115344"),
    ]
    assert not any(it.needs_review for it in items)


def test_a_summary_and_its_annexure_are_one_order():
    # Vans: the order is stated inline on page 1 and again in the annexure on page 2
    rows = [
        kv("Name of the entity awarding the order", "Delhi Metro Rail Corporation Limited", source="inline"),
        kv("Broad consideration or size of the order", "Rs. 7,54,52,740/- (inclusive of all Duties and Taxes)",
           source="inline"),
        kv("Broad consideration or size of the", "Rs. 7,54,52,740/- (inclusive of all Duties and order(s) "
           "/contract(s) Taxes)", page=2, source="inline"),
        kv(AWARDER, "Delhi Metro Rail Corporation Limited /An order for Testing & Supply of Single Pole", page=2,
           source="text"),
    ]
    items = assemble_items(rows, "", ctx(), stage="CONTRACT", direction="inbound")
    assert len(items) == 1
    assert items[0].awarder_name == "Delhi Metro Rail Corporation Limited"
    assert items[0].value.amount == "75452740"


def test_awarder_rows_without_their_own_value_are_not_orders():
    rows = [
        kv(AWARDER, "Mumbai Metro Rail Corporation Limited"), kv(VALUE, "Rs. 25 Crore"),
        kv(AWARDER, "capability, expenditure milestones, board rights, information rights, tax", page=2),
    ]
    assert len(assemble_items(rows, "", ctx(), stage="LOA", direction="inbound")) == 1


@pytest.mark.parametrize(
    "headline,mismatch",
    [
        ("Receipt of New Orders Aggregating to Rs. 48.96 Crores from MEIL and NTPC.", False),  # BGR: the total
        ("Receipt of New Orders worth Rs. 38.50 Crores from MEIL", False),  # one of the orders
        ("Receipt of New Orders Aggregating to Rs. 60 Crores", True),
    ],
)
def test_headline_value_of_a_multi_order_filing(headline, mismatch):
    rows = [kv(AWARDER, "MEIL", "NTPC"), kv(VALUE, "Rs. 38.50 Crores", "Rs. 10.46 Crores"),
            kv(DOMESTIC, "Domestic", "Domestic")]
    items = assemble_items(rows, "", ctx(headline), stage="CONTRACT", direction="inbound")
    assert [it.value.amount for it in items] == ["385000000.00", "104600000.00"]
    assert all(("value:headline_total_mismatch" in it.review_reasons) is mismatch for it in items)


def test_unitless_annexure_value_takes_the_unit_of_the_same_digits():
    rows = [kv(AWARDER, "National Highways Authority of India"), kv(VALUE, "Rs. 12.00 (approximately)")]
    narrative = "The Company has received a Letter of Award worth ₹12.00 crore from National Highways Authority of India."
    it = assemble_items(rows, narrative, ctx(), stage="LOA", direction="inbound")[0]
    assert Decimal(it.value.amount) == Decimal("120000000")
    assert any(f.startswith("unit_from_narrative:crore") for f in it.value.flags)
    it = assemble_items(rows, "", ctx(), stage="LOA", direction="inbound")[0]
    assert "value:unit_missing" in it.review_reasons


def test_label_echo_inside_the_awarder_cell():
    # Texmaco: the cell repeats the label around the name
    rows = [kv("Name of the entity awarding the order(s)/contract(s)",
               "Name of the entity awarding the IVC Logistics Limited order(s)/contract(s)"),
            kv(VALUE, "Rs. 362.85 Crore")]
    it = assemble_items(rows, "", ctx(), stage="CONTRACT", direction="inbound")[0]
    assert it.awarder_name == "IVC Logistics Limited"


def test_country_row_is_not_the_awarder():
    rows = [kv(AWARDER, "Global Hyperscaler (name withheld due to confidentiality)"),
            kv("Country in which counterparty exists", "India"), kv(VALUE, "Rs. 98 Crore")]
    it = assemble_items(rows, "", ctx(), stage="CONTRACT", direction="inbound")[0]
    assert it.awarder_undisclosed and it.awarder_name is None
    assert it.country == "India"


def test_masked_awarder_is_withheld_not_missing():
    # Kratikal: the awarder cell is "***"
    rows = [kv("Name of the entity placing the order / awarding the contract.", "***"),
            kv("Broad consideration / Contract value (Excluding applicable taxes)",
               "INR 64,00,000/- (Rupees Sixty-Four Lakh only)")]
    it = assemble_items(rows, "", ctx(), stage="PO", direction="inbound")[0]
    assert it.awarder_undisclosed and it.awarder_level == E3
    assert "awarder:missing" not in it.review_reasons


def test_implausible_awarder_name_goes_to_review():
    rows = [kv(AWARDER, "FURTHER ACTION / contact particulars"), kv(VALUE, "Rs. 5 Crore")]
    it = assemble_items(rows, "", ctx(), stage="PO", direction="inbound")[0]
    assert it.needs_review


def test_acceptance_rule_for_xbrl_items():
    ok = ItemDraft(stage="CONTRACT", direction="inbound")
    ok.value = ValueInfo(basis="exact", currency="INR", amount="128405400", level=E3, source="xbrl")
    ok.awarder_undisclosed, ok.awarder_descriptor, ok.awarder_level = True, "Leading Renewable EPC Company", E3
    assert apply_acceptance(ok).needs_review is False
    missing = ItemDraft(stage="CONTRACT", direction="inbound")
    missing.value = ValueInfo(basis="exact", currency="INR", amount="1296702", level=E3, source="xbrl")
    assert apply_acceptance(missing).review_reasons == ["awarder:missing"]
    zero = ItemDraft(stage="CONTRACT", direction="inbound")
    zero.value = ValueInfo(basis="undisclosed", undisclosed_reason="XBRL amount 0; Refer above", level=E2,
                           source="xbrl")
    zero.awarder_undisclosed, zero.awarder_descriptor, zero.awarder_level = True, "Not disclosed", E3
    assert apply_acceptance(zero).review_reasons == ["value:level_E2"]


def test_xbrl_counterparty_group_facts():
    facts = counterparty_facts({
        "awarder": "Leading Renewable EPC Company", "counterparty_listed": False, "cin": "168314",
        "counterparty_in_listed_group": True, "counterparty_group_name": "The TATA Power Company Limited",
        "counterparty_group_relation": "Holding Company", "counterparty_group_symbol": "TATAPOWER",
    })
    assert facts == {"listed": False, "in_listed_group": True, "group_name": "The TATA Power Company Limited",
                     "group_relation": "Holding Company", "group_symbol": "TATAPOWER", "registration": "168314"}
    assert counterparty_facts({"cin": "Not disclosed"}) is None


@pytest.mark.parametrize(
    "a,b,agree",
    [
        (("approx", "100"), ("exact", "104"), True),
        (("approx", "100"), ("exact", "115"), None),
        (("approx", "100"), ("exact", "140"), False),
        (("over", "145"), ("exact", "150"), None),
        (("over", "145"), ("exact", "100"), False),
        (("upto", "100"), ("exact", "90"), None),
        (("upto", "100"), ("exact", "130"), False),
    ],
)
def test_values_agree(a, b, agree):
    va = ValueInfo(basis=a[0], currency="INR", amount=a[1], level=E3, source="annexure")
    vb = ValueInfo(basis=b[0], currency="INR", amount=b[1], level=E2, source="headline")
    assert _values_agree(va, vb) is agree


def test_sanity_reasons():
    assert sanity_reasons(97, mcap_cr=500) == ["value:implausibly_small"]
    assert sanity_reasons(2_000 * 10**7, mcap_cr=500) == ["value:exceeds_3x_mcap"]
    assert sanity_reasons(50 * 10**7, mcap_cr=500) == []
    assert sanity_reasons(None, mcap_cr=None) == []



# -- audit m1.3 ------------------------------------------------------------------------------------------
def test_order_date_ignores_circular_dates_and_stale_dates():
    from datetime import date

    from govorders.pipeline.extract.assemble import _narrative_order_date, plausible_order_date
    filed = date(2026, 11, 17)
    text = ("the details as required under SEBI Master Circular No. SEBI/HO/CFD/PoD2/CIR/P/0155 dated November 11, "
            "2024 are enclosed. The Company has received LoA No. NHAI/123 dated 14.11.2026 from NHAI")
    assert _narrative_order_date(text, filed) == date(2026, 11, 14)
    assert _narrative_order_date("Purchase Order No. 4500012 dt. 3rd November 2026 received", filed) == date(2026, 11, 3)
    # Newgen, Indobell, Seamec: the circular date became the order date and the FX date
    assert _narrative_order_date("received an order as per the SEBI circular dated July 13, 2023", filed) is None
    assert plausible_order_date(date(2023, 7, 13), filed) is None
    assert plausible_order_date(date(2026, 11, 18), filed) == date(2026, 11, 18)  # a day ahead: time zones
    assert plausible_order_date(date(2026, 11, 25), filed) is None


def test_money_payable_by_the_company_is_not_the_order_value():
    from govorders.pipeline.extract.assemble import _pick_value_from_text
    # Jungle Camps: an eco-tourism concession whose annual fee the company pays
    v, notes = _pick_value_from_text(
        "Annual Concession Fee of ₹19,25,000/- (Rupees Nineteen Lakh Twenty-Five Thousand Only) plus applicable "
        "taxes, payable by the Company to the Authority, with 3% annual escalation", level=E3, source="annexure")
    assert v is None and notes
    v, _ = _pick_value_from_text("Order value Rs 45 crore payable by the client in milestones", level=E3,
                                 source="annexure")
    assert v is not None and v.amount == "450000000"
    # Tata Power / SJVN: the per-MW rate is a unit price, the total is a yearly figure
    v, _ = _pick_value_from_text("Annual Fixed Charge of ~₹1.164 crore/ MW /Year with Annual Cycle loss of 24.61%. "
                                 "Total Annual Fixed Charge for 330 MW Capacity - ~₹384 crores.", level=E3,
                                 source="annexure")
    assert v is not None and v.amount == "3840000000" and v.periodic == "per_annum"


@pytest.mark.parametrize(("headline", "narrative", "level", "basis", "amount"), [
    # Hirect: the letter says it, the exchange headline (typed separately) says the same figure
    ("Hirect receives a letter of acceptance for ~₹133.38 Crore Order from Chittaranjan Locomotive Works",
     "We are pleased to inform that the Company has received a Letter of Acceptance from Chittaranjan "
     "Locomotive Works for supply of IGBT based propulsion systems valued at ₹133.38 crore.", 3, "approx", "1333800000"),
    # the more precise figure is kept
    ("BEL receives orders worth Rs.619 Crore.",
     "Bharat Electronics Limited has received orders worth Rs. 618.75 crore from NTPC for radars.", 3, "exact",
     "6187500000"),
    # a different figure in the headline corroborates nothing
    ("XYZ bags order worth Rs 45 crore",
     "The Company has received an order worth Rs. 54 crore from NHAI for road works.", 2, None, None),
    # amount-in-words is not independent: E2 stays E2 without a typed source
    ("Intimation of receipt of order",
     "The Company has received an order worth Rs. 5,40,00,000 (Rupees Five Crore Forty Lakh only) from NHAI.",
     2, None, None),
])
def test_narrative_value_corroborated_by_the_exchange_headline(headline, narrative, level, basis, amount):
    items = assemble_items([], narrative, ctx(headline=headline), stage="LOA", direction="inbound")
    v = items[0].value
    assert v.level == level, (v, items[0].review_reasons)
    if basis:
        assert (v.basis, Decimal(v.amount)) == (basis, Decimal(amount))
        assert not any(r.startswith("value:level") for r in items[0].review_reasons)
    else:
        assert "value:level_E2" in items[0].review_reasons


def test_amount_errors_found_in_the_history_walk_of_october_2026():
    from govorders.pipeline.extract.amounts import find_amounts
    from govorders.pipeline.extract.assemble import _pick_value_from_text
    from govorders.pipeline.extract.fields import detect_direction

    # Time Technoplast: a decimal point set apart ("USD3 .68 Million") made USD 3 and ₹6.8 Cr of it, and the
    # rupee sign printed as "q"; the INR figure is ₹35 Cr with USD 3.68 million beside it
    am = find_amounts("q 35 Crores (Approx.) (USD3 .68 Million)")
    assert [(a.currency, a.value) for a in am] == [("INR", Decimal("350000000")), ("USD", Decimal("3680000.00"))]
    v, _ = _pick_value_from_text("q 35 Crores (Approx.) (USD3 .68 Million)", level=E3, source="annexure")
    assert v.currency == "USD" and v.amount_inr_stated == "350000000"
    # Arisinfra: "RM" (ringgit) read inside "term of 18", and the project's GDV read as the order's value
    assert [a.currency for a in find_amounts("an initial term of 18 months")] == []
    assert find_amounts("RM 12 million")[0].currency == "MYR"
    v, notes = _pick_value_from_text(
        "A Service Order has been received for providing DaaS services for \"Transcon Ramdev Plaza\", a commercial "
        "project in Santacruz (West), Mumbai, having an estimated GDV of ₹250 crores. The engagement is for an "
        "initial term of 18 months.", level=E3, source="annexure")
    assert v is None and any("GDV" in n for n in notes)
    # Jindal Drilling: a rig's effective day rate is not the order's value, in rupees or in its dollar equivalent
    v, _ = _pick_value_from_text("Effective Day Rate (EDR) of Rs. 51,99,293.21 equivalent to USD 54,633.36 for a "
                                 "period of 3 years", level=E3, source="annexure")
    assert v is not None and v.periodic == "per_day"
    # PVP Ventures: a Letter of Intent the company issued, to buy machines, is not an order it won
    assert detect_direction("Signing and Issuance of Letter of Intent to Elekta Solutions AB, Sweden, for the "
                            "proposed procurement of ten (10) linear accelerator systems")[0] == "outbound"
    assert detect_direction("The Company has received Letter of Intent from Vidarbha Irrigation Development "
                            "Corporation")[0] == "inbound"


# -- the history audit (Dec 2026) ---------------------------------------------------------------------------
def test_a_loan_agreement_row_is_not_the_order_value():
    """Seamec printed SEBI's annexure for agreements next to the order table: the row "In case of loan agreements,
    … total amount of loan …: NA" made the order look undisclosed though its consideration cell gives the value."""
    rows = [kv(AWARDER, "M/s. G R Infraprojects Limited"), kv(DOMESTIC, "Domestic"),
            kv("In case of loan agreements, details of lender/ borrower, nature of the loan, total amount of loan "
               "granted/taken, total amount outstanding", "NA"),
            kv(VALUE, "The total value of the subcontract is approximately USD 16.72 million exclusive of GST.")]
    it = assemble_items(rows, "", ctx(), stage="CONTRACT", direction="inbound")[0]
    assert (it.value.basis, it.value.currency, it.value.amount) == ("approx", "USD", "16720000.00")


def test_a_filing_with_an_order_placed_and_an_order_received_keeps_each_direction():
    """EMROCK: a procurement order it placed with a supplier, then the PPA it received from UGVCL, whose value cell
    counts electricity units ("462 lakh units") next to a yearly revenue: the supplier's table is outbound, and the
    PPA is held (a rate per year, not a contract value), never "Rs 4.62 Cr"."""
    rows = [kv("Name of the entity with whom order/contract is placed", "Greenpill Renewable Energy Limited"),
            kv(NATURE, "Procurement Order"), kv(VALUE, "Approx. Rs. 104.52Crores"),
            kv(AWARDER, "UTTAR GUJARAT VIJ COMPANY LIMITED (UGVCL)"), kv(NATURE, "Power Purchase Agreement"),
            kv(VALUE, "Approx minimum 77 lakhs unit generation @ Rs. 2.76 per unit will generate approx. Rs. 212.52 lakhs "
                      "Revenue per annum at each of six location aggregating Approximate minimum 462 lakh units "
                      "generation @2.76 per unit will generate approx. Rs. 1275.12 lakh per annum.")]
    placed, ppa = assemble_items(rows, "", ctx(), stage="CONTRACT", direction="outbound")
    assert placed.direction == "outbound" and "direction:outbound" in placed.review_reasons
    assert ppa.awarder_name.startswith("UTTAR GUJARAT") and ppa.direction == "inbound"
    assert ppa.needs_review and ppa.value.amount != "46200000"


def test_the_awarder_named_with_the_order_s_value_beats_a_headline_naming_another():
    """Desco: "New Orders totaling Rs. 2.84 Cr and LOI Received from Adani Total Gas" — the letter: "received new
    orders from Gail Gas Limited of Rs. 2,83,88,143.03"; the LOI is Adani's, the orders Gail Gas's."""
    text = ("we are pleased to inform you that the Company has received new orders from Gail Gas Limited of "
            "Rs. 2,83,88,143.03/- (Two Crore Eighty-Three Lakh Eighty-Eight Thousand One Hundred Forty-Three Rupees). "
            "Additionally, the company has also received Letter of Intent (LOI) from Adani Total Gas Limited for new "
            "orders, with a basic order value capped at Rs. 1.20 Crores.")
    it = assemble_items([], text, ctx("Intimation to BSE for New Orders totaling Rs. 2.84 Cr and LOI Received from "
                                      "Adani Total Gas Limited"), stage="CONTRACT", direction="inbound")[0]
    assert it.awarder_name == "Gail Gas Limited"


def test_one_total_for_orders_from_two_awarders_is_a_basket():
    """Wabag: "a ZLD DBO Order from GAIL, and O&M order of Industrial TTRO Plant from IOCL, aggregating to INR 360
    Crores approx." — the total belongs to both, not to GAIL."""
    head = ("WABAG Secures a Zero Liquid Discharge (ZLD) DBO Order from GAIL, and O&M order of Industrial TTRO Plant "
            "from IOCL, aggregating to INR 360 Crores approx.")
    it = assemble_items([], "", ctx(head), stage="CONTRACT", direction="inbound")[0]
    assert it.awarder_name == "GAIL, IOCL" and it.value.amount == "3600000000"


def test_a_name_and_its_acronym_are_one_awarder_not_two():
    # Capacite: the annexure's full name and the letter's "CIDCO" are one awarder; the full name stays
    rows = [kv(AWARDER, "City And Industrial Development Corporation Of Maharashtra Limited (CIDCO)"),
            kv(VALUE, "Rs. 100 Crores")]
    text = "The Company has received a Letter of Award from CIDCO of Rs. 100 Crores for the construction of housing."
    it = assemble_items(rows, text, ctx("Receipt of LoA from CIDCO"), stage="LOA", direction="inbound")[0]
    assert it.awarder_name.startswith("City And Industrial Development Corporation")
