"""Awarder registry, matcher, rule cascade, ownership look-through and the resolver."""

from datetime import date
from pathlib import Path

import pytest

from govorders.pipeline.resolve.matcher import Matcher
from govorders.pipeline.resolve.ownership import entity_class, govt_share
from govorders.pipeline.resolve.registry import RegistryError, load_registry
from govorders.pipeline.resolve.resolver import Resolver, section_of
from govorders.pipeline.resolve.rules import classify_cin, classify_descriptor, classify_name, decode_cin

REG = load_registry()
M = Matcher(REG)
R = Resolver(REG)
D = date(2026, 11, 15)


def key(name):
    m = M.match(name)
    return m.key if m else None


# -- the registry files ----------------------------------------------------------------------------
def test_registry_is_valid_and_generates_state_governments():
    assert len(REG.entries) > 700
    assert REG.entries["gov-uttar-pradesh"].kind == "state_govt"
    assert REG.entries["gov-dadra-and-nagar-haveli-and-daman-and-diu"].umbrella
    assert REG.ancestors("icf") == ["icf", "mor", "goi"]
    assert REG.state_umbrella("gj-getco").key == "gov-gujarat"


def _write(tmp_path: Path, text: str) -> Path:
    d = tmp_path / "awarders"
    d.mkdir()
    (d / "test.yaml").write_text(text, encoding="utf-8")
    return d


def test_registry_validation_lists_every_problem(tmp_path):
    d = _write(tmp_path, """
entries:
  - {key: a, name: A Ltd, kind: company, parent: nowhere}
  - {key: b, name: B Ltd, kind: company, holdings: [{holder: missing, pct: 30}]}
  - {key: c, name: C Ltd, kind: company, holdings: [{holder: gov-gujarat, pct: 70}, {holder_name: X, kind: private, pct: 40}]}
  - {key: d, name: D Ltd, kind: spaceship}
  - {key: e, name: E Ltd, kind: company, state: Atlantis}
""")
    with pytest.raises(RegistryError) as exc:
        load_registry(d)
    text = "\n".join(exc.value.problems)
    for needle in ("unknown parent 'nowhere'", "unknown holder 'missing'", "holdings total 110.00%",
                   "unknown kind 'spaceship'", "unknown state 'Atlantis'"):
        assert needle in text


def test_cycle_guard_and_fi_toggle(tmp_path):
    d = _write(tmp_path, """
entries:
  - {key: x, name: X Ltd, kind: company, holdings: [{holder: y, pct: 40}, {holder: gov-gujarat, pct: 10}]}
  - {key: y, name: Y Ltd, kind: company, holdings: [{holder: x, pct: 60}]}
  - {key: z, name: Z Ltd, kind: company, holdings: [{holder: gov-gujarat, pct: 20}, {holder_name: LIC, kind: fi_portfolio, pct: 8}]}
""")
    reg = load_registry(d)
    s = govt_share(reg, "x", D)
    assert s.pct == pytest.approx(10 + 40 * 0 / 100)  # Y's only holder is X: the cycle is cut, not followed
    z = entity_class(reg, "z", D)
    assert (z.govt_pct, z.govt_pct_fi, z.ownership) == (20, 28, "PRIVATE")
    assert section_of(z.domicile, z.ownership, z.subclass, z.govt_pct, z.govt_pct_fi) == "private"
    assert section_of(z.domicile, z.ownership, z.subclass, z.govt_pct, z.govt_pct_fi, include_fi=True) == "government"


# -- matching ----------------------------------------------------------------------------------------
@pytest.mark.parametrize(("name", "expected"), [
    ("MSETCL", "mh-msetcl"), ("MSEDCL", "mh-msedcl"),
    ("Maharashtra State Electricity Transmision Company Limited", "mh-msetcl"),  # fuzzy: a typo, same function
    ("SCR", "scr"), ("NCR", None),  # NCR is also the National Capital Region: never an alias
    ("North Central Railway", "ncr"), ("South Central Railway", "scr"), ("South Coast Railway", "scor"),
    ("North Centrel Railway", "ncr"),
    ("AndhraPradeshTechnologyServices", "ap-apts"), ("Cste/Project/West, NorthernRailway", "nr"),
    ("DIVISIONAL STORES DEPOT NORTH WESTERN RAILWAYS JODHPUR", "nwr"),
    ("Integral Coach Factory (ICF), Chennai, Indian Railways", "icf"),
    ("Assam Rifles Provisioning Branch, Ministry of Home Affairs, Government of India", "assamrifles"),
    ("GRSE, Kolkata", "grse"), ("CESC, Mysuru", "ka-cescmysore"), ("CESC", None),
    ("Tata Memorial Centre - ACTREC", "tmc"), ("Noida Power Company Limited", "npcl"),
    ("Vodafone Idea Telecom Infrastructure Limited", "vitil"), ("Meja Urja Nigam Private Limited", "meja"),
    ("Siemens AG", "siemensag"), ("Siemens Limited", "siemensindia"),
    ("Tata Power Western Odisha Distribution Ltd", "tpwodl"),
    ("KMC Constructions Limited", None), ("Tata Power Trading Company Limited", None),
])
def test_match(name, expected):
    assert key(name) == expected


def test_different_company_is_a_near_miss_not_a_match():
    m = M.match("ONGC Petro additions Limited")
    assert m.key is None and "ongc" in m.near_misses
    r = R.resolve(name="ONGC Petro additions Limited", on=D)
    assert r.ownership == "UNKNOWN" and any(x.startswith("class:contains_govt_name") for x in r.reasons)


def test_baskets():
    m = M.match("BPCL, HPCL, IOCL and MRPL")
    assert m.basket and set(m.candidates) == {"bpcl", "hpcl", "iocl", "mrpl"}
    r = R.resolve(name="Vadodara Municipal Corporation & Gujarat Metro Rail Corporation", on=D)
    assert (r.subclass, r.ownership, r.domicile) == ("basket", "GOVERNMENT", "DOMESTIC")
    assert section_of(r.domicile, r.ownership, r.subclass, r.govt_pct, r.govt_pct_fi) == "government"


def test_a_list_of_companies_is_a_basket_classed_by_all_of_them():
    # Marine Electricals' XBRL names three customers with one amount; only Cochin Shipyard is in the
    # registry, and the order must not be published as Cochin Shipyard's (a government order)
    r = R.resolve(name="Adaniconnex Private Limited", unit="Digital Edge DC (India) Pvt Ltd, Cochin Shipyard Limited",
                  on=D, stated_domicile="DOMESTIC")
    assert (r.subclass, r.ownership, r.key) == ("basket", "UNKNOWN", None) and "class:mixed_basket" in r.reasons
    assert section_of(r.domicile, r.ownership, r.subclass, r.govt_pct, r.govt_pct_fi) == "mixed"
    assert r.match["parts"] == ["Adaniconnex Private Limited", "Digital Edge DC (India) Pvt Ltd", "Cochin Shipyard Limited"]
    r = R.resolve(name="Hild Projects Private Limited and Tata Projects Limited", on=D, stated_domicile="DOMESTIC")
    assert (r.subclass, r.ownership) == ("basket", "PRIVATE")
    # one company with a unit, an address or a parent stays one awarder
    assert R.resolve(name="GMMCO Limited", unit="Survey No 17, Hayathnagar, Hyderabad, Telangana, 501505", on=D).subclass != "basket"
    assert R.resolve(name="Larsen & Toubro Limited", on=D).key == "lt"


def test_registry_additions_from_the_live_run():
    # a state solar park company, a NABARD/NCDC company and a Bhutanese state company's project company
    assert R.resolve(name="Rajasthan Solar Park Development Company Limited", on=D).ownership == "GOVERNMENT"
    r = R.resolve(name="Sahakar Sarathi Private Limited (SSPL)", on=D)
    assert (r.ownership, round(r.govt_pct)) == ("GOVERNMENT", 67)
    r = R.resolve(name="Dorjilung Hydro Power Limited (DHPL)", on=D)
    assert (r.domicile, r.ownership) == ("INTERNATIONAL", "GOVERNMENT")


# -- ownership ----------------------------------------------------------------------------------------
@pytest.mark.parametrize(("k", "on", "pct", "own"), [
    ("nmial", D, 45.24, "GOVT_LINKED"),  # CIDCO 26 + MIAL 74 × AAI's 26%
    ("vitil", date(2025, 6, 1), 48.99, "GOVT_LINKED"),  # via Vodafone Idea, after the April 2025 conversion
    ("vitil", date(2024, 6, 1), 22.6, "PRIVATE"),
    ("vil", date(2023, 6, 1), 33.1, "GOVT_LINKED"),
    ("igl", D, 50.0, "GOVT_LINKED"), ("mgl", D, 42.5, "GOVT_LINKED"), ("petronet", D, 50.0, "GOVT_LINKED"),
    ("sabarmatigas", D, 99.88, "GOVERNMENT"), ("hpcl", D, 54.9, "GOVERNMENT"), ("idbi", D, 94.72, "GOVERNMENT"),
    ("npcl", D, 27.27, "GOVT_LINKED"), ("bial", D, 26.0, "GOVT_LINKED"), ("hzl", date(2024, 1, 1), 29.54, "GOVT_LINKED"),
    ("hzl", D, 27.92, "GOVT_LINKED"), ("ninl", date(2022, 1, 1), 93.71, "GOVERNMENT"), ("ninl", date(2023, 1, 1), 0.0, "PRIVATE"),
    ("hrrl", D, 100.0, "GOVERNMENT"), ("tatapower", D, 0.0, "PRIVATE"),
])
def test_ownership(k, on, pct, own):
    c = entity_class(REG, k, on)
    assert c.govt_pct == pytest.approx(pct, abs=0.01)
    assert c.ownership == own


def test_classes_by_type():
    assert entity_class(REG, "nhai", D).subclass == "statutory_body"
    assert entity_class(REG, "nr", D).subclass == "central_govt"
    assert entity_class(REG, "ar-dop", D).subclass == "state_govt"
    assert entity_class(REG, "sbi", D).subclass == "psu_bank"
    brahmos = entity_class(REG, "brahmos", D)  # DRDO 50.5%; the Russian 49.5% is foreign sovereign
    assert (brahmos.ownership, brahmos.govt_pct) == ("GOVT_LINKED", 50.5)
    aramco = entity_class(REG, "aramco", D)
    assert (aramco.domicile, aramco.ownership, aramco.subclass) == ("INTERNATIONAL", "GOVERNMENT", "foreign_soe")
    assert entity_class(REG, "worldbank", D).subclass == "multilateral"
    assert entity_class(REG, "saraswatbank", D).ownership == "PRIVATE"


def test_threshold_is_a_query_time_setting():
    c = entity_class(REG, "npcl", D)
    args = (c.domicile, c.ownership, c.subclass, c.govt_pct, c.govt_pct_fi)
    assert section_of(*args) == "government"
    assert section_of(*args, threshold=30) == "private"


# -- rules ---------------------------------------------------------------------------------------------
def test_cin_codes():
    assert decode_cin("U40109PN2005SGC158645").state == "Maharashtra"
    assert decode_cin("U12345TZ2000SGC123456").state == "Tamil Nadu"
    assert classify_cin("L74899DL1999GOI101707").subclass == "cpse"
    sgc = classify_cin("U40109PN2005SGC158645")
    assert (sgc.ownership, sgc.subclass, sgc.state) == ("GOVERNMENT", "spse", "Maharashtra")
    assert classify_cin("L17110MH1973PLC019786").ownership == "PRIVATE"
    assert decode_cin("not a cin") is None


@pytest.mark.parametrize(("name", "own", "sub"), [
    ("Office of the Executive Engineer Raigarh Medium Irrigation Division", "GOVERNMENT", "state_govt"),
    ("Department of Local Infrastructure Development, Ministry of Infrastructure development, Nepal", "GOVERNMENT", "foreign_govt"),
    ("Municipal Corporation", "GOVERNMENT", "local_body"),
    ("Mosh Varaya Infrastructure Ltd", "PRIVATE", "private_company"),
    ("GAWGEE BROTHERS WHOLESALERS CO. LLC", "PRIVATE", "foreign_private"),
    ("State Agri Horticultural Development Co-operative Society Limited", "UNKNOWN", "cooperative"),
    ("Baroda Gujarat Gramin Bank", "GOVERNMENT", "statutory_body"),
])
def test_rule_cascade(name, own, sub):
    rc = classify_name(name)
    assert (rc.ownership, rc.subclass) == (own, sub)


def test_umbrella_with_residual():
    r = R.resolve(name="Directorate of Tourism, Government of Meghalaya", on=D)
    assert (r.key, r.ownership, r.subclass, r.state) == (None, "GOVERNMENT", "state_govt", "Meghalaya")
    r = R.resolve(name="Gujarat Alkalies and Chemicals Limited (A Government of Gujarat Undertaking)", on=D)
    assert (r.ownership, r.subclass, r.state) == ("GOVERNMENT", "spse", "Gujarat")


@pytest.mark.parametrize(("text", "dom", "own"), [
    # a sector alone does not say who owns the customer (and "to Discoms" is not the customer)
    ("Ahmedabad based renowned and electrical supplier traders to Discoms", "DOMESTIC", "UNKNOWN"),
    ("A Maharatna Public Sector Undertaking under the Ministry of Power", "DOMESTIC", "GOVERNMENT"),
    ("Indian arm of a global premium furniture manufacturer", "DOMESTIC", "UNKNOWN"),
    ("Indian arm of a multinational conglomerate", "DOMESTIC", "PRIVATE"),
    ("Overseas entity situated in Ghana (the Customer's name is withheld)", "INTERNATIONAL", "UNKNOWN"),
    ("Autonomous body under State Government", "DOMESTIC", "GOVERNMENT"),
    ("Ahmedabad-based Elite Global", "DOMESTIC", "UNKNOWN"),
])
def test_descriptors(text, dom, own):
    rc = classify_descriptor(text)
    assert (rc.domicile, rc.ownership) == (dom, own)


@pytest.mark.parametrize("text", ["The Company cannot disclose the name of the Customer on account of confidentiality",
                                  "a customer", "Domestic and International Customers.", "reputed clients",
                                  "A listed power transmission and distribution company", "EPC Company",
                                  "One of the leading IT Service Provider company"])
def test_uninformative_descriptors_are_not_private(text):
    rc = classify_descriptor(text)
    assert rc is None or rc.ownership == "UNKNOWN"


# -- the resolver --------------------------------------------------------------------------------------
def test_filing_statement_decides_domicile_unless_the_registry_knows():
    r = R.resolve(name="Hermes Networks Inc", stated_domicile="DOMESTIC", on=D)
    assert r.domicile == "DOMESTIC" and any("domicile_conflict" in x for x in r.reasons)
    r = R.resolve(name="NTPC Limited", stated_domicile="INTERNATIONAL", on=D)
    assert r.domicile == "DOMESTIC" and any("filing_says_international" in x for x in r.reasons)
    r = R.resolve(name=None, undisclosed=True, descriptor="One of the Multinational Cyber Security company.",
                  stated_domicile="INTERNATIONAL", on=D)
    assert (r.domicile, r.ownership, r.subclass) == ("INTERNATIONAL", "PRIVATE", "foreign_private")


def test_xbrl_group_and_cin():
    hints = {"counterparty": {"listed": False, "in_listed_group": True, "group_name": "The TATA Power Company Limited",
                              "group_relation": "Holding Company"}}
    r = R.resolve(name=None, undisclosed=True, descriptor="Leading Renewable EPC Company", hints=hints, on=D)
    assert (r.ownership, r.source) == ("PRIVATE", "xbrl_group")
    r = R.resolve(name="Some Energy Development Company Limited", cin="U40109PN2005SGC158645", on=D)
    assert (r.ownership, r.subclass, r.state, r.source) == ("GOVERNMENT", "spse", "Maharashtra", "cin:SGC")


def test_end_client_ownership():
    assert R.end_client_ownership("NHAI", D) == "GOVERNMENT"
    assert R.end_client_ownership(None, D) is None


def test_state_from_unit_for_generic_government_rules():
    r = R.resolve(name="Director General of Police", unit="Mumbai, Maharashtra", on=D)
    assert (r.ownership, r.subclass, r.state) == ("GOVERNMENT", "state_govt", "Maharashtra")
    r = R.resolve(name="Water Resources Department (WRD)", unit="Rajasthan", on=D)
    assert (r.ownership, r.subclass, r.state) == ("GOVERNMENT", "state_govt", "Rajasthan")


def test_an_acronym_with_a_legal_suffix_is_the_registered_entity():
    # "ONGC Ltd" (Maharashtra Seamless, 2022) fell to the company-suffix rule and was classed private
    for name, key in (("ONGC Ltd", "ongc"), ("ONGC Ltd.", "ongc"), ("GAIL Ltd", "gail"), ("BHEL Ltd", "bhel"),
                      ("SAIL Ltd", "sail"), ("IOCL Ltd", "iocl"), ("BPCL Limited", "bpcl"), ("NBCC Ltd", "nbcc")):
        hit = M.match(name)
        assert hit is not None and hit.key == key, name
    assert M.match("ABC Ltd") is None


# -- the history audit (Dec 2026): what the filing says, and names that only look private -----------------
def _res(name, **kw):
    return R.resolve(name=name, on=D, **kw)


def test_the_filing_s_own_ownership_statement_decides_an_awarder_the_registry_does_not_know():
    """"Acme Widgets Limited, a Government of Tripura undertaking": the statement right after the name decides; the
    same words after another body's name ("for NHAI, a Government of India undertaking") say nothing of the awarder."""
    r = _res("Acme Widgets Limited", texts=["order from acme widgets limited awl a government of tripura undertaking"])
    assert (r.ownership, r.subclass, r.state, r.source) == ("GOVERNMENT", "spse", "Tripura", "filing:stated")
    r = _res("Acme Widgets Limited", texts=["order from acme widgets limited for nhai a government of india undertaking"])
    assert (r.ownership, r.source) == ("PRIVATE", "rule:company_suffix")
    r = _res("Acme Widgets Limited", texts=["acme widgets limited a non government organisation"])
    assert r.ownership == "PRIVATE"
    assert _res("Acme Widgets Ltd", texts=["acme widgets ltd a navratna cpse"]).subclass == "cpse"
    assert _res("Acme Widgets Ltd", texts=["acme widgets ltd a state public sector undertaking"]).subclass == "spse"
    # texts may be a function, called only when the registry has not decided
    called = []
    r = _res("NTPC Limited", texts=lambda: called.append(1) or [])
    assert r.key == "ntpc" and not called


def test_a_unit_or_laboratory_of_a_registry_body_takes_its_class():
    r = _res("Foo Labs", texts=["received from foo labs a laboratory of the defence research and development "
                                "organisation drdo for the design"])
    assert (r.ownership, r.subclass, r.source) == ("GOVERNMENT", "central_govt", "filing:stated")
    assert "class:part_of:drdo" in r.reasons
    # a wholly owned subsidiary of a government-linked company is government-linked too, not a CPSE
    r = _res("Foo Exploration Services Pvt Ltd", raw="Foo Exploration Services Pvt Ltd, a wholly owned subsidiary of "
                                                     "Hindustan Zinc Ltd")
    assert r.ownership == reg_class("hzl").ownership and r.subclass != "cpse"


def reg_class(k):
    return entity_class(REG, k, D)


def test_a_disclosure_table_s_own_tag_decides():
    r = _res("M/s. Gawar Construction Limited", raw="M/s. Gawar Construction Limited (Domestic-Private)")
    assert (r.ownership, r.domicile) == ("PRIVATE", "DOMESTIC")
    r = R.resolve(name=None, raw="Major Power Producer (PSU)", undisclosed=True, descriptor="Major Power Producer (PSU)",
                  on=D)
    assert r.ownership == "GOVERNMENT"
    r = _res("HQ 50 BRTF", raw="HQ 50 BRTF (Domestic-Government)")
    assert r.ownership == "GOVERNMENT"


def test_names_that_only_look_government_or_private():
    # a contractor to the government is a private business
    rc = classify_name("M /s. Munish Sharma Govt Cont")
    assert (rc.ownership, rc.rule) == ("PRIVATE", "rule:govt_contractor")
    assert classify_name("Stanzin Tsultim Govt. Contractor").ownership == "PRIVATE"
    # a state's name on a development / water / metro corporation is not called private on its suffix
    rc = classify_name("Rajasthan Widget Grid Corporation Limited")
    assert (rc.ownership, rc.rule) == ("UNKNOWN", "rule:govt_like_company")
    assert classify_name("Maharashtra Seamless Limited").ownership == "PRIVATE"
    # a state's short form at the start of a state body's name
    rc = classify_name("UP Widget Transmission Corporation Limited")
    assert (rc.ownership, rc.subclass, rc.state) == ("GOVERNMENT", "spse", "Uttar Pradesh")
    rc = classify_name("UK Public Service Department")  # the United Kingdom, not Uttarakhand
    assert (rc.domicile, rc.ownership) == ("INTERNATIONAL", "GOVERNMENT")
    # a co-operative sugar factory (Sahakari Sakhar Karkhana), not initials of a private firm
    assert classify_name("Shree Tatyasaheb Kore Warana SSK Ltd").subclass == "cooperative"
    assert classify_name("SSK Constructions Private Limited").ownership == "PRIVATE"
    # a foreign legal form before a brand in brackets, and South Africa's "(Pty) Ltd"
    assert classify_name("Visa Worldwide Pte. Ltd (Visa)").domicile == "INTERNATIONAL"
    assert classify_name("Tsiko Africa Logistics (Pty) Ltd").domicile == "INTERNATIONAL"


def test_registry_units_named_with_a_place_and_foreign_subsidiaries():
    assert key("BSF Jammu") == "bsf" and key("BHEL JHANSI") == "bhel"
    assert key("Vikram Sarabhai Space Centre (VSSC)") == "isro-vssc"
    assert key("Armament Research & Development Establishment (ARDE)") == "drdo-arde"
    assert key("Webel Technology Limited") == "wb-webeltech" and key("Pawan Hans Ltd") == "pawanhans"
    assert reg_class("pawanhans").ownership == "GOVERNMENT"
    assert reg_class("elta").domicile == "INTERNATIONAL" and reg_class("elta").ownership == "GOVERNMENT"
    # "Tata Consultancy Services N.V, Belgium" with the filing's "International": TCS's Belgian subsidiary
    r = R.resolve(name="Tata Consultancy Services N.V", unit="Belgium", stated_domicile="INTERNATIONAL",
                  stated_country="Belgium", on=D)
    assert (r.domicile, r.ownership, r.subclass, r.country, r.key) == (
        "INTERNATIONAL", "PRIVATE", "foreign_private", "Belgium", None)


def test_makers_for_the_railways_are_not_the_railways():
    assert classify_descriptor("Railway wagons manufacturing Industry") is None
    assert classify_descriptor("Indian Railways").ownership == "GOVERNMENT"
    assert classify_descriptor("a zonal railway").ownership == "GOVERNMENT"
