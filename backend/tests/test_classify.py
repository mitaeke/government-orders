import pytest

from govorders.pipeline.classify.document import POSITIVE_RE, classify_document
from govorders.pipeline.extract.fields import detect_stage_scoped

ANNEX = {"awarder", "consideration", "nature", "period", "domestic_intl", "terms"}


@pytest.mark.parametrize(
    "headline,kind",
    [
        ("Receipt of order from Regional office of EPFO, Ambattur", "negative:regulatory_order"),
        ("Please find enclosed herewith Intimation for Order from GST received.", "negative:tax_order"),
        ("Receipt of Final order passed by Hon'ble Joint Commissioner (Appeals)", "negative:judicial_order"),
        ("PFA Intimation of Adjudication Orders received from the Registrar of Companies, Goa", "negative:tax_order"),
    ],
)
def test_negatives_in_headline_override_order_subject(headline, kind):
    d = classify_document(subject="Award of Order / Receipt of Order", headline=headline, tier="order",
                          text="We wish to inform that the Company has received an order.")
    assert d.decision == "not_order" and d.kind == kind


def test_order_annexure_wins_over_body_noise():
    d = classify_document(subject="Bagging/Receiving of orders/contracts", headline="", tier="order",
                          text="received award of Rs. 28,16,00,000/- (incl. GST) No\norder", annexure_fields=ANNEX)
    assert d.decision == "order"


def test_l2_is_not_an_order():
    d = classify_document(subject="Bagging/receiving of order(s) or contract(s)",
                          headline="MSTC Limited has become L2 Bidder for conducting SWMA E-Auction", tier="order",
                          text="", annexure_fields=ANNEX)
    assert d.decision == "not_order" and d.kind == "negative:l2_l3"


def test_stage_ignores_as_amended_boilerplate():
    st, _ = detect_stage_scoped(meta="Intimation of Receipt of Purchase Order",
                                body="Regulation 30 of the SEBI (LODR) Regulations, 2015, as amended. We have received a PO.")
    assert st == "PO"


def test_stage_amendment_needs_an_amended_order():
    st, _ = detect_stage_scoped(meta="Amendment to the Letter of Award received from NHAI")
    assert st == "AMENDMENT"
    st, _ = detect_stage_scoped(meta="L&T Wins (Major*) Order for Bengaluru Airport Expansion")
    assert st == "CONTRACT"


def test_stage_l1_from_headline():
    st, _ = detect_stage_scoped(meta="H.G. Infra Engineering Limited has been declared as L-1 bidder by the REC Power")
    assert st == "L1"


# ---- regressions from the audit of auto-accepted items (real subjects, headlines and letter text) ----

OFFICIAL = "Announcement under Regulation 30 (LODR)-Award_of_Order_Receipt_of_Order"


@pytest.mark.parametrize(
    "subject,headline,text,kind",
    [
        # Dilip Buildcon: a completion certificate for an old project, with a project table that looks like an annexure
        ("Received Provisional Completion Certificate For Urga-Pathalgaon Highways Limited",
         "In continuation to our previous announcements …",
         "we are pleased to inform you that Dilip Buildcon Limited has received Provisional Completion Certificate for "
         "the project mentioned below: Project | Mode | Project Cost", "negative:completion_certificate"),
        # GACL: share purchase / shareholders' agreements for a captive power project
        ("Execution Of Share Purchase Agreement, Shareholders' Agreement, Power Consumption Agreement & Other",
         "We would like to inform you that the Company has executed Share Purchase Agreement and Shareholders Agreement",
         "the Company has executed Share Purchase Agreement", "negative:corporate_action"),
        ("Intimation Of Investment In Subsidiary Company", "Intimation of Investment in Subsidiary Company.",
         "the Company hereby informs that it has made an investment in its subsidiary", "negative:corporate_action"),
        # VVIP: a half-year results release that mentions orders
        ("Announcement under Regulation 30 (LODR)-Press Release / Media Release",
         'press release issued by the company titled "VVIP Infratech Limited reports robust H1 FY27 results, order book',
         "pertaining to the financial performance and business updates of the Company for the half year ended "
         "September 30, 2026. The Company received a Letter of Acceptance", "negative:results_update"),
    ],
)
def test_events_that_are_not_orders_despite_an_annexure(subject, headline, text, kind):
    d = classify_document(subject=subject, headline=headline, tier="generic", text=text, annexure_fields=ANNEX)
    assert (d.decision, d.kind) == ("not_order", kind)


@pytest.mark.parametrize(
    "headline,text",
    [
        # Seamec: the company gave a subcontract
        ("Intimation on Letter of Award to M/s. Adsun Offshore Diving Contractors Pvt. Limited for providing Diving "
         "Services", "we wish to inform you that the Company has issued Letter of Award to M/s. Adsun"),
        ("Please find as attached",
         "we wish to inform you that the Company has awarded Letter of Award to M/s. Adsun Offshore Diving Contractors "
         "Pvt Ltd. for providing Diving related services on board of Vessel SEAMEC II"),
        # CESC: its subsidiary awarded a power supply contract to a vendor
        ("Noida Power Company Limited, a CESC subsidiary has issued LOA to ReNew Private Limited",
         "ReNew Private Limited has today accepted the Letter of Award issued by Noida Power Company Limited"),
    ],
)
def test_orders_the_company_placed_are_outbound(headline, text):
    d = classify_document(subject="Announcement under Regulation 30 (LODR) - Awarding of order(s) or contract(s)",
                          headline=headline, tier="order", text=text,
                          annexure_fields={"consideration", "domestic_intl", "period", "terms"})
    assert d.direction == "outbound" and d.decision == "not_order"


def test_monthly_roll_up_is_an_aggregate():
    d = classify_document(subject=OFFICIAL, headline="Order(s) received during November 2026", tier="order",
                          text="NCC Limited has received orders totalling Rs. 4,483 crore during November 2026.")
    assert d.stage == "AGGREGATE_UPDATE"


def test_order_book_sentence_after_a_new_po_does_not_make_it_an_order_book_update():
    # Admach: the PO sentence is followed by "Our current order book is INR 80.52 Crores"
    text = ("we are pleased to inform you that Admach Systems Limited, has received a purchase order, the details of "
            "which are provided below:\nWe are pleased to acknowledge receipt of a purchase order from a domestic "
            "customer, valued at ₹ 174.168 lakhs (with GST), for the supply of the following equipment: NDT Equipment. "
            "Our current order book is INR 80.52 Crores (with GST).")
    d = classify_document(subject=OFFICIAL, headline="Admach Systems Limited has informed the Exchange regarding "
                          "receipt of Purchase Order.", tier="order", text=text, annexure_fields=ANNEX)
    assert (d.decision, d.stage) == ("order", "PO")
    # a press release "pertaining to Total Order Book" that announces a new order is that order
    d = classify_document(subject="Announcement under Regulation 30 (LODR)-Press Release / Media Release",
                          headline="Press Release pertaining to Total Order Book of the Company", tier="hint",
                          text="Admach Systems Limited Secures ₹97.04 Lakh Order. Admach Systems Limited has received "
                               "a purchase order worth ₹97.04 Lakhs (including GST) from a renowned domestic company.",
                          annexure_fields=ANNEX)
    assert (d.decision, d.stage) == ("order", "PO")


def test_empanelment_letter_stays_empanelment():
    d = classify_document(subject=OFFICIAL, headline="Intimation of receipt of award", tier="order",
                          text="this is to inform that the Company has received an letter of empanelment and rate "
                               "contract from Maharashtra State Electricity Distribution Company Limited",
                          annexure_fields=ANNEX)
    assert (d.decision, d.stage) == ("order", "EMPANELMENT")


# -- audit m1.3: borrowing, lending and business sales are not orders -----------------------------------
def test_loan_facilities_are_not_orders():
    # FX Multitech: the agreements annexure (terms, consideration, related party) looks like an order annexure
    d = classify_document(
        subject="Intimation Under Regulation 30 Of The SEBI (Listing Obligations And Disclosure Requirements) "
                "Regulations, 2015 - Utilization Of Unsecured Channel Financing Facility",
        headline="We wish to inform you that FX Multitech Limited has utilized the unsecured channel financing "
                 "facility sanctioned by ICICI Bank Limited.", tier="generic",
        text="• Lender: ICICI Bank Limited • Borrower: FX Multitech Limited • Nature of Loan: Unsecured Channel "
             "Financing Facility • Total Amount Sanctioned: ₹ 30,000,000/-",
        annexure_fields={"consideration", "promoter_interest", "related_party", "terms"})
    assert d.decision == "not_order"
    # IREDA: "Secures USD 100 Million ECB Facility from SBI" ("Security: … unsecured facility" is no "secured")
    d = classify_document(
        subject="Announcement under Regulation 30 (LODR)-Memorandum of Understanding /Agreements",
        headline="Disclosure under Regulation 30 of SEBI LODR Regulations, 2015-IREDA Secures USD 100 Million ECB "
                 "Facility from SBI", tier="generic",
        text="Lender: State Bank of India (SBI), IFSC Banking Unit, GIFT City Borrower: Indian Renewable Energy "
             "Development Agency Limited. Security: Not Applicable, as it is an unsecured facility",
        annexure_fields={"consideration", "period", "promoter_interest", "related_party", "terms"})
    assert d.decision == "not_order"
    # an export order funded by a Line of Credit is still an order
    d = classify_document(subject=OFFICIAL, headline="Receipt of order", tier="order",
                          text="The Company has received an order worth USD 20 million from the Ministry of Energy, "
                               "Kenya under the Line of Credit extended by EXIM Bank.", annexure_fields=ANNEX)
    assert d.decision == "order"


def test_security_is_not_a_receive_verb():
    assert not POSITIVE_RE.search("Security: Not Applicable, as it is an unsecured facility. Any other agreement")
    assert POSITIVE_RE.search("The Company has secured an order from NHAI")


def test_business_transfer_is_not_an_order():
    d = classify_document(subject="Business Transfer Agreement", headline="Business Transfer Agreement",
                          tier="generic", annexure_fields={"consideration", "terms", "awarder"},
                          text="The Company has received the full consideration from the Purchaser by NEFT of "
                               "₹1,00,000/- (Rupees One Lakh only). On the same date, the assets, assumed liabilities, "
                               "Specified Business Division were handed over to the Purchaser.")
    assert d.decision == "not_order"


def test_agreement_annexure_without_order_rows_goes_to_review():
    d = classify_document(subject="Intimation under Regulation 30", headline="Disclosure of agreement",
                          tier="generic", text="Details of the agreement are enclosed.",
                          annexure_fields={"consideration", "terms", "related_party"})
    assert d.decision == "uncertain"
