import pytest

from govorders.pipeline.classify.document import POSITIVE_RE, classify_document, letter_subject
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


# -- review queue m1.4: disclosures that are not orders ------------------------------------------
TRUST = "Reg 23(5)(i): Disclosure of material issue"


@pytest.mark.parametrize("subject,headline,text", [
    # an InvIT's investor presentation: "placed orders worth ₹9K crs" is its own capex
    (TRUST, "Altius Telecom Infrastructure Trust has informed the Exchange regarding Disclosure of material issue",
     "November 12, 2026\nSub: Investor Presentation for Altius Telecom Infrastructure Trust\n\n"
     "We are glad to present the investor presentation. We have already placed orders worth ₹9K crs for capex."),
    # a REIT's half-yearly report under Regulation 23(3)
    (TRUST, "Embassy Office Parks REIT has informed the Exchange regarding Disclosure of material issue",
     "Subject: Submission of Half Yearly Report of Embassy Office Parks REIT for the half year ended September 30, "
     "2026\n\nPursuant to Regulation 23(3) we enclose the report. Leased to a US GCC tenant."),
    # results press releases and presentations
    ("Announcement under Regulation 30 (LODR)-Press Release / Media Release", "Q2 FY2027 - Press Release",
     "The company received orders worth Rs 120 crore during the quarter."),
    ("Earning Presentation Of Q2/H1/FY2027 Is Attached Herewith", "Earning Presentation is attached herewith",
     "Order inflow of Rs 450 crore; we received orders from NHAI and others."),
    ("Corporate Presentation-November 2026", "Corporate Presentation- November 2026",
     "We have received repeat orders from marquee customers."),
    # a takeover open offer and a call on partly paid shares
    ("Letter of Offer", "Letter of Offer",
     "LETTER OF OFFER\nThis letter of offer is sent to you as a public shareholder of the Target Company. "
     "The Acquirer has agreed to acquire shares; the offer price is Rs 21 per share."),
    ("Notice For Payment Of Second And Final Call", "Notice for payment of call money",
     "Holders of partly paid-up shares are requested to pay the call; the board has accepted the proposal."),
])
def test_disclosures_that_mention_orders_are_not_orders(subject, headline, text):
    d = classify_document(subject=subject, headline=headline, tier="generic", text=text,
                          annexure_fields={"consideration", "terms"})
    assert d.decision == "not_order", d.reasons


def test_regulatory_action_annexure_is_not_an_order_annexure():
    # Star Health: "in receipt of an order … passed by" with the SEBI annexure for actions by authorities
    d = classify_document(
        subject="Announcement Under Regulation 30 Of SEBI (Listing Obligations And Disclosure Requirements)",
        headline="Disclosure under Regulation 30", tier="generic",
        text="We hereby submit that the company is in receipt of an order dated November 20, 2026 received "
             "from the Deputy Commissioner of State Tax.",
        annexure_fields={"awarder", "nature", "consideration"},
        annexure_text="Name of the authority: Deputy Commissioner of State Tax\nNature and details of the action(s) "
                      "taken or order(s) passed: demand of tax\nDetails of the violation(s)/contravention(s) committed: "
                      "alleged excess input tax credit\nImpact on financial, operation or other activities: nil")
    assert d.decision == "not_order" and d.kind == "negative:regulatory_action"


def test_letter_subject_with_order_language_keeps_the_order():
    d = classify_document(subject="Disclosure under Regulation 30", headline="Disclosure under Regulation 30",
                          tier="generic", annexure_fields=ANNEX,
                          text="Sub: Receipt of Letter of Award from NTPC Limited\n\nWe are pleased to inform that the "
                               "Company has received a Letter of Award from NTPC Limited for Rs 45 crore.")
    assert d.decision == "order"


@pytest.mark.parametrize("subject,headline,text", [
    # Updater Services: the letter's subject cites Regulation 30 of SEBI right after the headline's "Order"
    ("Announcement under Regulation 30 (LODR)-Award_of_Order_Receipt_of_Order",
     "Announcement under Regulation 30 (LODR)_Award of Order or Receipt of Order",
     "Sub: Intimation under Regulation 30 of the SEBI (Listing Obligations and Disclosure Requirements) "
     "Regulations, 2015\n\nDear Sir,\nWe are pleased to inform you that the Company has received an order from "
     "a leading private bank for facility management services."),
    # BEML
    ("Announcement under Regulation 30 (LODR) - Bagging/receiving of order(s)/contract(s)", "Receiving of Order",
     "Sub: Disclosure under Regulation 30 of SEBI (LODR) Regulations, 2015 - Receipt of order\n\nThis is to "
     "inform that BEML Limited has received an order from the Ministry of Defence for supply of vehicles."),
    # the letter-subject form of the same thing
    ("Award of Order / Receipt of Order", "Receipt of order",
     "Sub: Intimation of receipt of order under Regulation 30 of SEBI (LODR) Regulations, 2015\n\nWe are "
     "pleased to inform you that the Company has received a Letter of Acceptance from Northern Railway."),
])
def test_the_regulation_30_citation_is_not_a_regulatory_order(subject, headline, text):
    d = classify_document(subject=subject, headline=headline, tier="order", text=text)
    assert d.decision == "order", d.reasons


def test_an_order_of_sebi_is_still_a_regulatory_order():
    d = classify_document(subject="Disclosure under Regulation 30 of SEBI (LODR) Regulations, 2015",
                          headline="Order passed by SEBI", tier="generic",
                          text="Sub: Order passed by SEBI\n\nWe wish to inform that SEBI has passed an order "
                               "imposing a penalty of Rs 5 lakh on the Company.")
    assert d.decision == "not_order" and d.kind == "negative:regulatory_order", d.reasons


def test_wrapped_letter_subject_is_read_whole():
    text = ("Date: 08.12.2026\nTo, The Listing Department\n"
            "Subject: Intimation under Regulation 30 of SEBI (Listing Obligations and Disclosure\n"
            "Requirements) Regulations, 2015 - Incorporation of Wholly Owned Subsidiary in the UAE\n"
            "Dear Sir/Madam,\nWe hereby inform you that the company has made an investment in Forever Moksh "
            "Jewellery LLC, thereby making it a wholly owned subsidiary of the Company.")
    assert letter_subject(text).endswith("Incorporation of Wholly Owned Subsidiary in the UAE")
    d = classify_document(subject="General Updates", headline="Moksh Ornaments Limited has informed the Exchange "
                          "about General Updates", text=text)
    assert (d.decision, d.kind) == ("not_order", "negative:corporate_action")


def test_short_subject_does_not_swallow_the_body():
    text = "Sub: Receipt of order\nThe Company has received a Letter of Award from NHAI worth Rs. 120 crore.\n"
    assert letter_subject(text) == "Receipt of order"


@pytest.mark.parametrize("subject, headline", [
    ("Intimation Under Reg. 30 Of SEBI (LODR)",
     "Disclosure under Reg. 30 of SEBI (LODR) - Imposition of Fine or Penalty - Outcome"),
    ("Intimation Of Opening Of New Two-Wheeler Showroom By Resourceful Automobile Limited", ""),
    ("Press Release", 'Press Release on "TTK Prestige charts its next phase of growth with customer-centric product '
                      'innovations and launch of new products"'),
    ('Intimation Regarding Receipt Of "North Regional Anchor\' Award At The Flipfare Awards 2026', ""),
])
def test_more_non_order_subjects(subject, headline):
    d = classify_document(subject=subject, headline=headline, tier="generic",
                          text="We have received a favourable order. The Company has received the order.")
    assert d.decision == "not_order", d


def test_a_successful_bid_for_hotel_operations_is_still_an_order():
    d = classify_document(subject="Successful Bidder For Operation, Management And Maintenance Of Wildflower Hall "
                          "Hotel, Shimla", headline="as attached", tier="generic",
                          text="The Company has been declared the successful bidder for the operation, management and "
                               "maintenance of Wildflower Hall Hotel by the Government of Himachal Pradesh.")
    assert d.decision in ("order", "review")


def test_dates_never_take_the_day_from_today():
    # "by September, 2027" was the 10th on one run and the 11th the next: dateutil fills a missing day
    # from today's date. A deadline is the month's last day, any other date its first.
    from datetime import date

    from govorders.pipeline.extract.fields import parse_date, parse_period

    assert parse_date("September, 2027") == date(2027, 9, 1)
    assert parse_date("September, 2027", end=True) == date(2027, 9, 30)
    assert parse_date("2027", end=True) == date(2027, 12, 31)
    assert parse_date("15/03/2027") == date(2027, 3, 15) and parse_date("15/03/2027", end=True) == date(2027, 3, 15)
    p = parse_period("To be completed by September, 2027", date(2026, 11, 16))
    assert p.end_date == date(2027, 9, 30) and p.months == round((date(2027, 9, 30) - date(2026, 11, 16)).days / 30.44, 2)


def test_a_clause_that_refers_back_to_an_earlier_filing_does_not_give_the_stage():
    # EMS: "In continuation to our Intimation dated August 17th, 2026, regarding … Lowest bidder (L-1) Status …":
    # this filing is the Letter of Award
    st, _ = detect_stage_scoped(
        meta="In continuation to our intimation dated August 17th, 2026, we are pleased to inform about receipt of "
             "Letter of Award from Municipal Corporation Jodhpur for Sewerage Work",
        focus="In continuation to our Intimation dated August 17 th , 2026, regarding intimation of receipt of Lowest "
              "bidder (L-1) Status for the tender awarded by Municipal Corporation Jodhpur and Pursuant to Regulation 30")
    assert st == "LOA"
    st, _ = detect_stage_scoped(meta="Further to our intimation dated 2 Sep regarding receipt of LoA, we wish to inform "
                                     "that the contract has been terminated")
    assert st == "TERMINATION"
    # a new L1 filing is still an L1
    assert detect_stage_scoped(meta="Intimation regarding L-1 status for tender of NHAI")[0] == "L1"


def test_highest_bidder_status_is_a_bid_stage_and_h1_alone_is_not():
    assert detect_stage_scoped(meta="Intimation of Receipt of Highest Bidder (H-1) Status received from National "
                                    "Highways Authority of India")[0] == "L1"
    assert detect_stage_scoped(meta="H1 FY26 results", focus="received a work order")[0] == "WORK_ORDER"


def test_firm_orders_next_to_a_framework_agreement_are_orders():
    # Sterling and Wilson: "marquee orders worth ~INR 1,381 cr from Adani Green Energy; Signs a 5-year Strategic
    # Partnership Framework Agreement"
    st, _ = detect_stage_scoped(meta="Press Release", focus="SWREL announces marquee orders worth ~INR 1,381 cr from "
                                                            "Adani Green Energy Signs a 5-year Strategic Partnership "
                                                            "Framework Agreement")
    assert st != "RATE_CONTRACT"
    assert detect_stage_scoped(meta="Received a rate contract worth Rs 50 crore from IOCL")[0] == "RATE_CONTRACT"


def test_an_order_on_a_rate_contract_basis_stays_a_rate_contract():
    # Vectras: "secured a contract order amounting to approximately ₹13.93 crores" whose terms say "on an ARC basis":
    # the order itself is a rate contract (only a framework agreement signed beside firm orders is set aside)
    st, _ = detect_stage_scoped(meta="Intimation for receipt of Order", focus="the company has secured a contract order "
                                "amounting to approximately ₹13.93 crores. Construction of steel pipelines in CGD "
                                "projects in the western region on an ARC basis")
    assert st == "RATE_CONTRACT"
