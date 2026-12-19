import pytest

from govorders.pipeline.extract.entities import (
    RECIPIENT_RE,
    awarder_hints,
    clean_cin,
    clean_entity,
    descriptor_problem,
    entity_list,
    find_awarders,
    find_end_client,
    is_generic_descriptor,
    name_problem,
    parse_awarder_cell,
    recipient_from_cell,
    recipient_owned_by,
    same_org,
)


@pytest.mark.parametrize(
    "text",
    ["Private Entity", "Reputed domestic logistics company", "Leading renewable energy player", "EPC Company",
     "one of the Maharatna Companies", "an Intermittent Contractor", "A listed power transmission and distribution EPC company",
     "India's leading FMCG company", "One of the Multinational Cyber Security company.", "Leading Renewable EPC Company",
     "one o f India's Fa st Moving Consumer Goods (FMCG)", "reputed clients"],
)
def test_generic_descriptors(text):
    assert is_generic_descriptor(text)


@pytest.mark.parametrize(
    "text",
    ["Metal Scrap India", "Baker Hughes", "Oil India Limited", "Coal India Limited", "Power Grid Corporation of India Limited",
     "Uno Minda Limited", "International Finance Corporation", "Government of Maharashtra"],
)
def test_names_are_not_generic(text):
    assert not is_generic_descriptor(text)


def test_awarder_cell_appositive_and_end_client():
    a = parse_awarder_cell("Solar Energy Corporation of India Limited (SECI) (A Government of India Enterprise) - Client "
                           "Organisation: Jawahar Navodaya Vidyalayas (JNV), Ladakh")
    assert a.name == "Solar Energy Corporation of India Limited (SECI)"
    assert a.appositives == ["A Government of India Enterprise"]
    assert a.end_client == "Jawahar Navodaya Vidyalayas (JNV)"


def test_awarder_cell_subcontract():
    a = parse_awarder_cell("KMC Constructions Limited for execution of EPC Contract from South Coast Railway Zone")
    assert a.name == "KMC Constructions Limited" and a.end_client == "South Coast Railway Zone"


@pytest.mark.parametrize(
    "cell,name,unit",
    [
        ("HDFC Bank Limited, Infrastructure Department, Andheri (East), Mumbai- 400059", "HDFC Bank Limited",
         "Infrastructure Department, Andheri (East), Mumbai- 400059"),
        ("Directorate of Economics and Statistics, Government of Chhattisgarh",
         "Directorate of Economics and Statistics, Government of Chhattisgarh", ""),
        ("MAHARASHTRA STATE POWER GENERATION COMPANY LIMITED, KORADI THERMAL POWER STATION",
         "MAHARASHTRA STATE POWER GENERATION COMPANY LIMITED", "KORADI THERMAL POWER STATION"),
        ("Tata Memorial Centre - Advanced Centre for Treatment, Research & Education in Cancer (ACTREC)",
         "Tata Memorial Centre - Advanced Centre for Treatment, Research & Education in Cancer (ACTREC)", ""),
        ("M/s. Compact Builders & Developers Private Limited order /contract", "Compact Builders & Developers Private Limited", ""),
    ],
)
def test_awarder_cell_unit_split(cell, name, unit):
    a = parse_awarder_cell(cell)
    assert (a.name, a.unit) == (name, unit)


@pytest.mark.parametrize(
    "cell",
    ["The Company cannot disclose the name of the Customer on account of confidentiality.",
     "Domestic customer -Wester Railway (Pipe Division) Name withheld due to contractual confidentiality",
     "Not disclosed", "Received order from a renowned Independent Power producers/EPC Players"],
)
def test_awarder_cell_undisclosed(cell):
    assert parse_awarder_cell(cell).undisclosed


def test_find_awarders_across_abbreviation_periods():
    t = "BEML Limited has received a Letter of Award valued around Rs. 320 Crs. from Coal India Limited for supply"
    assert find_awarders(t)[0].text == "Coal India Limited"
    t = "has secured a significant order valued at approximately ₹767.54 crore from the Ministry of Defence for the"
    assert find_awarders(t)[0].text == "Ministry of Defence"


def test_find_awarders_keeps_acronym_and_appositive():
    t = ("H.G. Infra Engineering Limited has been declared as L-1 bidder by the REC Power Development and Consultancy "
         "Limited (A wholly owned subsidiary of REC Limited) for Strengthening of Intra-State Transmission")
    m = find_awarders(t)[0]
    assert m.text == "REC Power Development and Consultancy Limited"
    assert m.appositive == "A wholly owned subsidiary of REC Limited"
    t = "The EPC order has been awarded by Bangalore International Airport Ltd (BIAL). The brownfield expansion"
    assert find_awarders(t)[0].text == "Bangalore International Airport Ltd (BIAL)"


def test_end_client_patterns():
    assert find_end_client("has secured orders from GRSE for two corvettes, with Indian Navy being the end customer.") == "Indian Navy"


def test_weak_govt_words_need_a_non_company_name():
    assert not awarder_hints("HDFC Bank Limited").govt
    assert awarder_hints("Public Works Department").govt
    assert awarder_hints("Sardar Sarovar Narmada Nigam Limited").govt


# ---- regressions from the audit of auto-accepted items (real annexure cells) ------------------------


@pytest.mark.parametrize(
    "cell,name,unit",
    [
        ("Furnishing Division, Integral Coach Factory Chennai, 600038.", "Integral Coach Factory Chennai",
         "Furnishing Division, 600038."),
        ('Shree Infracon Private Limited ["SIPL")', "Shree Infracon Private Limited (SIPL)", ""),
        ("International ~Refreshments (India) Private Limited", "International Refreshments (India) Private Limited", ""),
        ("GUJARAT ENERGY TRANSMISSION CORPORATION LIMITED Sardar Patel Vidyut Bhavan, Race Course, Vadodara",
         "GUJARAT ENERGY TRANSMISSION CORPORATION LIMITED", "Sardar Patel Vidyut Bhavan, Race Course, Vadodara"),
        ("Modern Floor Mills Pvt Ltd for Goodearth Capital Crest at Plot no. 15, Block B, Lawrence Road, Delhi",
         "Modern Floor Mills Pvt Ltd", ""),
        ("Naandi Infratech Private Limited approx", "Naandi Infratech Private Limited", ""),
        ("TP Northern Odisha Distribution Limited Respected Sir/Madam", "TP Northern Odisha Distribution Limited", ""),
        ('National Buildings Construction Corporation Limited" NBCC (India) Limited',
         "National Buildings Construction Corporation Limited", ""),
        ("Indian Oil Corporation Limited, Eastern Region Pipelines, Kolkata", "Indian Oil Corporation Limited",
         "Eastern Region Pipelines, Kolkata"),
        ("M/s.A. C.Kothari", "A. C.Kothari", ""),
        ("Ooredoo QPSC, a QAR ~42billion Qatari Public Shareholding Company", "Ooredoo QPSC", ""),
        ("Al Ghurair Construction LLC, Dubai, UAE", "Al Ghurair Construction LLC", "Dubai, UAE"),
    ],
)
def test_audit_awarder_cells(cell, name, unit):
    ac = parse_awarder_cell(cell)
    assert not ac.undisclosed
    assert ac.name == name
    assert ac.unit.strip() == unit


def test_cin_is_pulled_out_of_the_name():
    ac = parse_awarder_cell("Continual Renewable Energy Private Limited CIN: U29309PN2016PTC165381")
    assert ac.name == "Continual Renewable Energy Private Limited"
    assert ac.cin == "U29309PN2016PTC165381"
    assert clean_cin(" u29309pn2016ptc165381 ") == "U29309PN2016PTC165381"
    assert clean_cin("Not disclosed") is None and clean_cin("168314") is None


@pytest.mark.parametrize(
    "cell",
    [
        "AI foundation model developer",
        "Ahmedabad based renowed and electrical supplier traders to Discoms",
        "Indian Defence Sector",
        "Autonomous body under State Government",
        "Private Limited Company",
        "A Maharatna Public Sector Undertaking under the Ministry of Power",
        "***",
    ],
)
def test_audit_descriptors_are_undisclosed(cell):
    ac = parse_awarder_cell(cell)
    assert ac.undisclosed and ac.name is None
    assert descriptor_problem(ac.descriptor) is None


def test_narrative_awarder_tails_are_cut():
    names = [m.text for m in find_awarders(
        "Company received order from Naandi Infratech Private Limited approx of Rs.12.16 Crores towards supply")]
    assert "Naandi Infratech Private Limited" in names
    names = [m.text for m in find_awarders(
        "Receipt of rate contract from TP Northern Odisha Distribution Limited Respected Sir/Madam, we wish")]
    assert "TP Northern Odisha Distribution Limited" in names


@pytest.mark.parametrize(
    "name,problem",
    [
        ("Gujarat Urja Vikas Nigam Limited (GUVNL)", None),
        ("3M India Limited", None),
        ("Name of the entity awarding the IVC Logistics Limited", "implausible_name"),
        ("FURTHER ACTION / contact particulars", "implausible_name"),
        ("Noida Power Company Limited to", "dangling_name"),
        ("TP Northern Odisha Distribution Limited Respected Sir/Madam", "noise_in_name"),
        ("Shree Infracon Private Limited (SIPL", "unbalanced_name"),
    ],
)
def test_name_problem(name, problem):
    assert name_problem(name) == problem


def test_descriptor_problem_flags_sentence_fragments():
    assert descriptor_problem("capability, expenditure milestones, board rights, information rights, tax") == \
        "descriptor_unclear"
    assert descriptor_problem("Leading Renewable EPC Company") is None
    assert descriptor_problem("The Company cannot disclose the name of the Customer on account of confidentiality.") \
        is None


# -- m1.7: cells from the 8-11 Nov 2026 backfill ----------------------------------------------------
@pytest.mark.parametrize("cell,name,unit", [
    ("Office of the Principal Chief Materials Manager, CENTRAL RAILWAY", "CENTRAL RAILWAY",
     "Office of the Principal Chief Materials Manager"),  # Ameenji Rubber
    ("Office of the PCMM , East Coast Railway", "East Coast Railway", "Office of the PCMM"),
    ("Office of the Executive Engineer, Rural Works Division, Patna", "Office of the Executive Engineer",
     "Rural Works Division, Patna"),  # a unit follows, not the organisation: no swap
])
def test_an_office_designation_gives_way_to_the_organisation_after_it(cell, name, unit):
    r = parse_awarder_cell(cell)
    assert (r.name, r.unit) == (name, unit)


def test_an_ownership_qualified_role_is_a_descriptor_with_a_government_hint():
    r = parse_awarder_cell("Public-Sector Oil Marketing Company")  # Time Technoplast
    assert r.undisclosed and r.name is None
    assert awarder_hints("Public-Sector Oil Marketing Company").govt
    for generic in ("Public Sector Bank", "State-owned power utility", "PSU Bank"):
        assert is_generic_descriptor(generic), generic
    for named in ("Hindustan Petroleum Corporation Limited", "Public Sector Enterprises Department"):
        assert not is_generic_descriptor(named), named


@pytest.mark.parametrize("text,recipient", [
    # GPT Infraprojects: a lowercase "and" inside the subsidiary's name
    ("We are pleased to inform you that Alcon Builders and Engineers Private Limited, wholly owned subsidiary of "
     "GPT Infraprojects Limited (GPTINFRA) has been declared L1", "Alcon Builders and Engineers Private Limited"),
    ("intimation for Alcon Builders & Engineers Private Limited, Wholly Owned Subsidiary of GPT Infraprojects",
     "Alcon Builders & Engineers Private Limited"),
    # Fine Organic: a bracketed tag inside the name
    ("each issued by Fine Organic Industries (SEZ) Private Limited, Wholly Owned Subsidiary of the Company",
     "Fine Organic Industries (SEZ) Private Limited"),
    ("The steel business undertaking of Bhushan Power and Steel Limited (BPSL), a subsidiary of the Company",
     "Bhushan Power and Steel Limited"),
    ("Kinam Engineering Industries Private Limited, a wholly owned subsidiary of the Company, has received",
     "Kinam Engineering Industries Private Limited"),
])
def test_a_subsidiary_recipient_keeps_its_whole_name(text, recipient):
    m = RECIPIENT_RE.search(text)
    assert m and clean_entity(m.group("ent")) == recipient


def test_a_recipient_does_not_run_back_into_the_sentence():
    m = RECIPIENT_RE.search("we wish to inform you that ABOR Projects LLP, a joint venture (JV) entity formed between "
                            "Oriental Rail Infrastructure Limited and A B Composites Private Limited has received")
    assert m and m.group("ent") == "ABOR Projects LLP"


def test_a_recipient_name_stops_at_a_legal_form():
    m = RECIPIENT_RE.search("entered a co-lending arrangement with M/s Jai Finance India Limited. ANSU Trade & Fiscals "
                            "Private Limited, a wholly owned subsidiary of the Company, will")
    assert m and clean_entity(m.group("ent")) == "ANSU Trade & Fiscals Private Limited"


def test_an_address_unit_is_not_a_recipient():
    # the copy-to line of a letter: "Unit No. 101" is an address, not "a unit of" the company
    assert RECIPIENT_RE.search("CC: India International Exchange (IFSC) Limited, Unit No. 101, 1st Floor, Signature "
                               "Building No. 13B, GIFT City") is None
    m = RECIPIENT_RE.search("Shree Cement Works Limited, a unit of the Company, has received")
    assert m and clean_entity(m.group("ent")) == "Shree Cement Works Limited"


def test_a_subsidiary_of_another_company_is_not_a_recipient():
    # the awarder, introduced as its parent's subsidiary (Solarworld, 2 Dec 2026)
    m = RECIPIENT_RE.search('we wish to inform that SJVN Green Energy Limited ("SGEL"), a wholly owned subsidiary of SJVN '
                            "Limited, vide its letter No. SGEL/C&SO/918, has declared the Commercial Operation")
    assert m and m.group("owner").strip() == "SJVN Limited"
    assert not recipient_owned_by(m.group("owner"), "Solarworld Energy Solutions Ltd")
    for owner, company in (("the Company, has received", "X Ltd"), ("the KTIL. The proposal", "Kaynes Technology India Ltd"),
                           ("ACME Solar Holdings Limited has executed", "ACME Solar Holdings Ltd"),
                           ("S.P Apparels Limited ", "S. P. Apparels Limited"), ("our Company", "X Ltd")):
        assert recipient_owned_by(owner, company), owner
    assert recipient_owned_by(None, "X Ltd")  # "X Limited, a wholly owned subsidiary, has received"
    m = RECIPIENT_RE.search("Fisha Rubber Limited (\"FRL\"), a wholly owned subsidiary company of SJ Corporation Limited to avail")
    assert m and recipient_owned_by(m.group("owner"), "SJ Corporation Ltd")


def test_a_labelled_recipient_is_the_name_alone():
    assert recipient_from_cell("Purvah Green Power Private Limited (Purvah), a subsidiary of CESC Limited", "CESC Ltd",
                               "Rajasthan Urja Vikas and IT Services Limited") == "Purvah Green Power Private Limited"
    assert recipient_from_cell("HCL Infotech Limited, wholly owned subsidiary, which is also a material subsidiary of the "
                               "Company", "HCL Infosystems Ltd", None) == "HCL Infotech Limited"
    assert recipient_from_cell("Fine Organic Industries (SEZ) Private Limited", "Fine Organic Industries Ltd",
                               None) == "Fine Organic Industries (SEZ) Private Limited"


def test_a_labelled_recipient_naming_the_awarder_or_the_company_is_dropped():
    # Capacite typed the awarder into "Name of the entity to which the order(s)/contract(s) is awarded"
    awarder = "City And Industrial Development Corporation Of Maharashtra Limited (CIDCO)"
    assert recipient_from_cell("City and Industrial Development Corporation of Maharashtra Limited (CIDCO)",
                               "Capacite Infraprojects Ltd", awarder) is None
    assert recipient_from_cell("Capacit'e Infraprojects Limited", "Capacite Infraprojects Ltd", awarder) is None
    for empty in ("Not Applicable", "NA", "N.A.", "-", "Nil", "The Company"):
        assert recipient_from_cell(empty, "Capacite Infraprojects Ltd", awarder) is None, empty
    assert same_org("SJVN Green Energy Limited", "SGEL") and same_org("NHAI", "National Highways Authority of India")
    assert not same_org("NLC India Renewables Limited", "NLC India Limited")


def test_initials_are_not_an_article():
    # Srinibas Pradhan: "Work Order Issued by: A P Construction, Engineers & Contractors" names a firm
    assert not is_generic_descriptor("A P Construction, Engineers & Contractors")
    c = parse_awarder_cell("A P Construction, Engineers & Contractors")
    assert not c.undisclosed and c.name.startswith("A P Construction")
    assert is_generic_descriptor("A leading EPC company") and is_generic_descriptor("A Navratna PSU")


def test_a_list_of_companies_stays_whole():
    c = parse_awarder_cell("Adaniconnex Private Limited,Digital Edge DC (India) Pvt Ltd,Cochin Shipyard Limited")
    assert (c.name, c.unit) == ("Adaniconnex Private Limited, Digital Edge DC (India) Pvt Ltd, Cochin Shipyard Limited", "")
    assert entity_list("M/s. ABC Private Limited and M/s. XYZ Limited") == ["ABC Private Limited", "XYZ Limited"]
    # the filing's own wording stays: "and" is not rewritten
    assert parse_awarder_cell("Yokohama Private Limited and WSFX Global Pay Limited").name == \
        "Yokohama Private Limited and WSFX Global Pay Limited"
    for one in ("Larsen & Toubro Limited", "Tata Projects Limited, Mumbai",
                "Afcons Infrastructure Limited & Vijay Mishra Construction Pvt Ltd (JV)",
                "Adani Infra (India) Limited, a subsidiary of Adani Enterprises Limited",
                "GMMCO Limited, Survey No 17, Hayathnagar, Hyderabad, Telangana, 501505"):
        assert entity_list(one) is None, one


def test_a_list_is_found_behind_a_descriptive_bracket():
    # Pasupati Acrylon: the three oil marketing companies were published as BPCL alone, the others as its "unit"
    cell = ('Bharat Petroleum Corporation Limited (BPCL), Indian Oil Corporation Limited (IOCL) and Hindustan '
            'Petroleum Corporation Limited (HPCL) (hereinafter collectively referred as "Oil Marketing Companies" '
            'or "OMCs").')
    c = parse_awarder_cell(cell)
    assert c.name == ("Bharat Petroleum Corporation Limited (BPCL), Indian Oil Corporation Limited (IOCL) and "
                      "Hindustan Petroleum Corporation Limited (HPCL)") and c.unit == ""


def test_older_filings_do_not_misname_the_buyer():
    """Defects found in an audit of 2019-2025 filings (the history walk)."""
    from govorders.pipeline.extract.entities import find_awarders, name_problem

    # J. Kumar 2024: "M/s." ended the span, and a river stretch "from Wakad bypass to Sangvi Bridge" was the buyer;
    # "recieved" (sic) is a receive verb
    t = ('The Company has recieved "Work Order" from M/s. Pune Municipal Corporation for the project: Developement '
         'of Mula river from Wakad bypass to Sangvi Bridge (stretch 1, 2 & 3).')
    assert {m.text for m in find_awarders(t)} == {"Pune Municipal Corporation"}
    assert not find_awarders("order for the road from Wakad bypass to Sangvi Bridge")
    # Waaree 2025: the awarder field held a sentence about the company
    assert name_problem("The Company is engaged in development and implementation of Renewable Energy Project")
    assert name_problem("Company today")
    assert name_problem("IS Steel Ltd") is None and name_problem("Indian Oil Corporation Limited") is None
    # L&T 2021: a PDF's fake bold read every word twice, behind "from the"
    assert name_problem("from the the Rural Rural Water Water Supply Supply and and Sanitation Sanitation Department")
    assert name_problem("Rural Rural Water Water Supply Department") == "noise_in_name"
    assert name_problem("Walla Walla Council") is None and name_problem("The Indian Navy") is None
    # Integra 2023: three buyers on separate lines of one cell, joined into one name with the last as its "unit"
    c = parse_awarder_cell("Himalayan Bio Organic Foods Sarveshwar Overseas Limited Ayush International")
    assert c.multiple
    for one in ("GETCO LIMITED Sardar Patel Vidyut Bhavan", "Indian Oil Corporation Limited Panipat Refinery",
                "Maharashtra State Power Generation Company Limited Koradi Thermal Power Station"):
        assert not parse_awarder_cell(one).multiple, one


def test_an_office_is_not_moved_behind_a_town():
    # ARSS 2026: "Office of the Superintending Engineer Kataka (R&B) Division No.1, Kataka" named the buyer "Kataka"
    c = parse_awarder_cell("Office of the Superintending Engineer Kataka (R&B) Division No.1, Kataka")
    assert c.name.startswith("Office of the Superintending Engineer") and c.unit == "Kataka"
    assert parse_awarder_cell("Office of the PCMM, East Coast Railway").name == "East Coast Railway"
    assert parse_awarder_cell("Office of the Chief Engineer, NHAI").name == "NHAI"
    assert parse_awarder_cell("Furnishing Division, Integral Coach Factory Chennai").name == "Integral Coach Factory Chennai"


def test_buyer_names_from_the_october_2026_walk():
    from govorders.pipeline.extract.entities import is_generic_descriptor, name_problem

    # Knowledge Marine: "New" also begins names: the port authority was published as an undisclosed buyer
    assert not is_generic_descriptor("New Mangalore Port Authority")
    assert not is_generic_descriptor("New Delhi Municipal Council")
    assert is_generic_descriptor("New client") and is_generic_descriptor("New Customer")
    assert is_generic_descriptor("Large EPC Company") and is_generic_descriptor("a new customer")
    # Accord Transformer: a sector named as the buyer is a description, not a name
    assert is_generic_descriptor("Private Sector Engineering Company")
    assert is_generic_descriptor("Renewable Energy Company") and not is_generic_descriptor("Adani Green Energy Limited")
    # Magellanic Cloud, Welspun, KEC: a tender, a financial year or a headline's boast in the buyer's place
    assert name_problem("Maharashtra'S E-Surveillance Tender Covering 1")
    assert name_problem("Welspun USA facility during FY29")
    assert name_problem("PGCIL ~Largest-ever single order in India T&D")
    assert name_problem("Bank of Maharashtra") is None and name_problem("Pune Municipal Corporation") is None


# -- the history audit (Dec 2026): names damaged by layout, and cells that name no one ------------------------
def test_names_broken_by_the_layout_are_repaired():
    from govorders.pipeline.extract.entities import repair_name

    assert repair_name("Governme nt of Andhra Pradesh Samagra Shiksha") == "Government of Andhra Pradesh Samagra Shiksha"
    assert repair_name("K ALYAN TOLL INFRASTRUCTURE LTD") == "KALYAN TOLL INFRASTRUCTURE LTD"
    assert repair_name("MinistryOfExternalAffairs") == "Ministry of External Affairs"
    # what is not damaged stays as it is
    for ok in ("MakeMyTrip India Pvt Ltd", "Tamil Nadu Generation and Distribution Corporation", "Rail Vikas Nigam Limited"):
        assert repair_name(ok) == ok


def test_awarder_cells_with_an_officer_a_place_or_a_description():
    from govorders.pipeline.extract.entities import parse_awarder_cell

    a = parse_awarder_cell("Executive Engineer, Public Works Division, Nashik, Government of Maharashtra")
    assert (a.name, a.unit) == ("Public Works Division", "Executive Engineer, Nashik, Government of Maharashtra")
    a = parse_awarder_cell("The Superintending Engineer, Contracts & Monitoring Chennai Metropolitan Water Supply and "
                           "Sewerage Board")
    assert a.name.endswith("Chennai Metropolitan Water Supply and Sewerage Board")
    assert parse_awarder_cell("Navi Mumbai, Municipal Corporation, C.B.D. Belapur").name == "Navi Mumbai Municipal Corporation"
    a = parse_awarder_cell("In the state of Telangana household")
    assert a.name is None and a.undisclosed and a.descriptor == "In the state of Telangana household"
    assert parse_awarder_cell("Indian Railways").name == "Indian Railways"
    assert parse_awarder_cell("Canadian Company's Indian counterpart").undisclosed


@pytest.mark.parametrize(
    "cell",
    [
        "A banking institution in India*",  # 3i Infotech
        "A renowned domestic company in the NDT industry, offering NDT Equipment- X-Ray cabinet systems.",  # Admach
    ],
)
def test_an_article_is_not_a_letter_split_from_its_word(cell):
    """The repair of "R eliance" must not join "A banking" into one word: the cell describes a buyer it does not
    name."""
    ac = parse_awarder_cell(cell)
    assert ac.undisclosed and ac.name is None and ac.descriptor


def test_a_letter_split_from_its_word_is_joined_again():
    from govorders.pipeline.extract.entities import repair_name

    assert repair_name("R eliance Industries Limited") == "Reliance Industries Limited"
    assert repair_name("A Kumar and B and C Associates") == "A Kumar and B and C Associates"
