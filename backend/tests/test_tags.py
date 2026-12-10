"""Sector and scheme tagging: the awarder prior, keywords by source, precision guards."""

import pytest

from govorders.enrich.tags import TagInput, default_tagger


@pytest.mark.parametrize("inp, sector", [
    (TagInput(nature="Supply of 968 sets of 1 in 12 BG Weldable CMS Crossing for 60E1 Rail",
              awarder="North Western Railway", awarder_sector="Railways"), "railways"),
    (TagInput(nature="Construction of Depot cum Workshop including Civil works",
              awarder="Gurugram Metro Rail Limited", awarder_sector="Metro & Regional Rail"), "metro"),
    (TagInput(nature="Work Order for operation and collection of user fee at Baiti Kala Fee Plaza.",
              awarder="National Highways Authority of India", awarder_sector="Roads"), "roads"),
    (TagInput(nature="BESS system supply, system integration, installation", awarder_sector="Renewables"), "renewables"),
    (TagInput(nature="Supply of routers and switches"), "telecom"),
    (TagInput(nature="NewgenONE lowcode platform, Enterprise Content Management, Managed Cloud services",
              awarder="CreditAccess Grameen Ltd", awarder_sector="Finance"), "it_services"),
    (TagInput(nature="Supply of Yellow Maize"), "agri_food"),
    (TagInput(nature="Sale of Distribution transformers of different capacities of 11/0.433 kV class."), "power_td"),
    (TagInput(nature="Supply of 2 sets of Universal Vertical Launcher"), "defence"),
    (TagInput(nature="Purchase Order"), None),  # no evidence: unclassified rather than guessed
])
def test_sector(inp, sector):
    assert default_tagger().tag(inp).sector == sector


def test_guards_against_lookalikes():
    t = default_tagger()
    # "Metro Rail" is not a railway order; "pressure vessels" are not ships; bank guarantees are not banking
    assert "railways" not in {s.key for s in t.tag(TagInput(awarder="Rajasthan Metro Rail Corporation")).sectors}
    assert t.tag(TagInput(nature="Fabrication of pressure vessels and heat exchangers")).sector != "ports_ships"
    assert t.tag(TagInput(nature="Performance Bank Guarantee of 10% to be submitted")).sector is None


def test_schemes_need_an_explicit_mention():
    t = default_tagger()
    res = t.tag(TagInput(nature="Supply of smart meters under RDSS", headline="Order under Jal Jeevan Mission"))
    assert {s.key for s in res.schemes} == {"rdss", "jjm"}
    assert t.tag(TagInput(nature="Supply of drinking water pipes")).schemes == []
    # acronyms are case-sensitive: "udan" in running text is not the UDAN scheme
    assert t.tag(TagInput(body="the flight udan was delayed")).schemes == []
    assert [s.key for s in t.tag(TagInput(body="airport works under UDAN")).schemes] == ["udan"]


def test_evidence_is_kept():
    res = default_tagger().tag(TagInput(nature="Kavach works", awarder_sector="Railways"))
    top = res.sectors[0]
    assert top.key == "railways" and "awarder sector: Railways" in top.evidence
    assert any(e.startswith("nature: ") for e in top.evidence)
