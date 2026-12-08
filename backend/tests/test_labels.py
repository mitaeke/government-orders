import pytest

from govorders.pipeline.extract.labels import is_label_start, match_label


@pytest.mark.parametrize(
    "label,field",
    [
        ("Name of the entity awarding the order(s)/contract(s);", "awarder"),
        ("a) Name of the entity awarding the order(s)/contract(s);", "awarder"),
        ("Whether order(s) / contract(s) have been awarded by domestic/ international entity", "domestic_intl"),
        ("Whether domestic or international", "domestic_intl"),
        ("Significant terms and conditions of order(s)/contract(s) awarded in brief", "terms"),
        ("Nature of order(s) / contract(s);", "nature"),
        ("Time period by which the order(s)/contract(s) is to be executed", "period"),
        ("Broad consideration or size of the order(s)/contract(s);", "consideration"),
        ("Whether the promoter/ promoter group / group companies have any interest in the entity that awarded the "
         "order(s)/contract(s)? If yes, nature of interest and details thereof", "promoter_interest"),
        ("Whether the order(s)/contract(s) would fall within related party transactions? If yes, whether the same is "
         "done at \"arm's length\"", "related_party"),
        ("Project Cost Including GST (Rs. in Cr.)", "consideration"),
        ("Order received from", "awarder"),
        ("Name of the Client", "awarder"),
        ("Nane of the entlty awardlng the order(s)/contract(s)", "awarder"),  # OCR noise → fuzzy
    ],
)
def test_annexure_labels(label, field):
    m = match_label(label)
    assert m is not None and m.field == field


@pytest.mark.parametrize(
    "label",
    [
        "Nature of consideration",  # acquisition template row, not the order value
        "Details of any governmental or regulatory approvals required",
        "the entity that awarded the",  # a wrapped fragment must not fuzzy-match a long label
        "We enclose herewith a copy of Press Release that is being issued by the",
    ],
)
def test_not_labels(label):
    assert match_label(label) is None


def test_weak_template_labels_score_lower():
    assert match_label("Name of the target entity, details in brief such as size, turnover etc.").score < 0.95
    assert match_label("Total cost or contract amount involved").field == "consideration"


def test_label_start():
    assert is_label_start("Name of the entity awarding the")
    assert not is_label_start("Thanking you,")
