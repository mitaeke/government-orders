import pytest

from govorders.pipeline.extract.entities import (
    awarder_hints,
    find_awarders,
    find_end_client,
    is_generic_descriptor,
    parse_awarder_cell,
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
