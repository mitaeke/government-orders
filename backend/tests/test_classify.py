import pytest

from govorders.pipeline.classify.document import classify_document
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
