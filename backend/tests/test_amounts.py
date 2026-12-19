from decimal import Decimal

import pytest

from govorders.pipeline.extract.amounts import find_amounts, scan_number_words, words_to_number
from govorders.pipeline.pdftext.normalize import normalize_text


def one(text, **kw):
    ams = find_amounts(text, **kw)
    assert ams, f"no amount in {text!r}"
    return ams[0]


@pytest.mark.parametrize(
    "text,value,currency",
    [
        ("Rs. 7,54,52,740/- (inclusive of all Duties and Taxes)", Decimal("75452740"), "INR"),
        ("INR 578.60 Cr (Including GST)", Decimal("5786000000"), "INR"),
        ("₹767.54 crore from the Ministry of Defence", Decimal("7675400000"), "INR"),
        ("Rs. 320 Crs. from Coal India Limited", Decimal("3200000000"), "INR"),
        ("approx. INR 84.79 Lakhs", Decimal("8479000"), "INR"),
        ("USD 200,000 (United States Dollars Two Hundred Thousand Only)", Decimal("200000"), "USD"),
        ("Rs.159.00 Crore from HDFC Bank", Decimal("1590000000"), "INR"),
        ("13.84 Million", None, None),
    ],
)
def test_amount_values(text, value, currency):
    ams = find_amounts(text)
    if value is None:
        return
    a = ams[0]
    assert a.value == value
    assert a.currency == currency


def test_slash_dash_rupees_without_currency_word():
    a = one("3,21,03,853/- (Rupees Three Crore Twenty-One Lakh Three Thousand Eight Hundred Fifty-Three Only)")
    assert a.currency == "INR" and a.value == Decimal("32103853")
    assert a.words_agree is True


def test_words_disagree_is_flagged():
    a = one("Rs. 67,78,200/- (Rupees Sixty Seven Lakh Seventy Eight Thousand Two Hundred Only)")
    assert a.value == Decimal("6778200") and a.words_agree is True
    b = one("Rs. 67,78,200/- (Rupees Sixty Seven Lakh Only)")
    assert b.words_agree is False


def test_gst_qualifiers():
    assert one("INR 28.16 Crores (incl. GST)").gst == "incl"
    assert one("Rs. 6.50 Crore exclusive of applicable Goods and Services Tax").gst == "excl"


def test_unit_price_is_not_value_context():
    ams = find_amounts("fixed tariff of INR 7.90/kWh for 92 months (approx. INR 84.79 Lakhs)")
    assert [a.value for a in ams][-1] == Decimal("8479000")


def test_rupee_glyph_artefacts():
    assert "₹ 32,28,480" in normalize_text("Total consideration % 32,28,480")
    assert "₹ 27,36,000" in normalize_text("basic value of ¥ 27,36,000")
    # a real percentage after a number stays a percentage
    assert "25%" in normalize_text("25% 2,50,000")


def test_words_to_number_indian_and_western():
    assert words_to_number("three crore twenty one lakh three thousand eight hundred fifty three") == 32103853
    assert words_to_number("two hundred thousand") == 200000
    assert words_to_number("one billion two hundred million") == 1_200_000_000


def test_scan_number_words_long_phrase():
    phrase = scan_number_words("Rupees Sixty-Three Crore Sixty- Eight Lakh Thirty-Four Thousand Two Hundred Only")
    assert phrase and words_to_number(phrase) == 636834200


# ---- regressions from the audit of auto-accepted items (real cell texts) ---------------------------


@pytest.mark.parametrize(
    "text,value,kind,words_agree",
    [
        # Accord: a stray space inside the Indian grouping used to read as "97"
        ("₹ 97, 00,000/- (Rupees Ninety Seven Lakh Only)", Decimal("9700000"), "exact", True),
        # Cyient: "145+" is a lower bound, not 145
        ("USD 145+ Million", Decimal("145000000"), "over", None),
        # words that scale everything before them ("Thirteen Crore Ninety-Five Lakh …")
        ("Rs. 1,395.99 lakhs (Rupees Thirteen Crore Ninety-Five Lakh Ninety-Nine Thousand Only)",
         Decimal("139599000"), "exact", True),
        # "(INR 45 Crores Approx)": "Crores" alone is not an amount in words
        ("(INR 45 Crores Approx)", Decimal("450000000"), "approx", None),
        # approximately *after* the number
        ("INR 8.6 Crore (approximately)", Decimal("86000000"), "approx", None),
        ("INR 3,16,19,715/- (Rupees Three Crore Sixteen Lakh Nineteen Thousand Seven Hundred Fifteen Only)",
         Decimal("31619715"), "exact", True),
        # "+ GST" is not a lower bound
        ("USD 145 million + GST", Decimal("145000000"), "exact", None),
    ],
)
def test_audit_amounts(text, value, kind, words_agree):
    a = one(text)
    assert a.value == value
    assert a.kind == kind
    assert a.words_agree is words_agree


def test_unit_taken_from_amount_in_words():
    a = one("Rs. 12.16 (Rupees Twelve Crore Sixteen Lakh only)")
    assert a.value == Decimal("121600000")
    assert any(f.startswith("unit_from_words") for f in a.flags)


def test_incomplete_words_are_not_compared():
    # a cut cell ("… Ninety-Five Lakh Ninety") must not make the digits disagree
    a = one("Rs. 1,395.99 lakhs (Rupees Thirteen Crore Ninety-Five Lakh Ninety")
    assert a.value == Decimal("139599000")
    assert a.words_agree is not False


@pytest.mark.parametrize(
    "words,value",
    [
        ("One Point Five Crore", Decimal("15000000")),
        ("Thirteen Crore Ninety-Five Lakh Ninety-Nine Thousand", Decimal("139599000")),
        ("One Hundred Ninety Five Crore", Decimal("1950000000")),
        ("Two Hundred Thousand", Decimal("200000")),
    ],
)
def test_words_scale_multiplies_what_precedes(words, value):
    assert Decimal(str(words_to_number(words))) == value


# -- audit m1.3 ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("text", "kind"), [
    ("The estimated contract value is Rs. 2.73 crores.", "approx"),  # Aptech
    ("Estimated LOA value is Rs. 1,44,69,66,618.21/- excluding all applicable taxes.", "approx"),  # Krystal
    ("broad consideration: Approximate INR ₹2.31 Crore revenue spanning over duration of 3-year.", "approx"),
    ("Approximate INR ₹33.04 lakh.", "approx"),
    # Oneindig: a stray bracket between the currency and the digits
    ("for a PPA period of 70 months (approx. INR [323.40 Lakhs)", "approx"),
    # approx. after an aside, after the amount in words, after a few words before a bracket
    ("Broad Consideration: Rs. 252.00 Crores (excluding GST) - Approx.", "approx"),  # Ahluwalia
    ("The order size is Rs. 7.41 Crores (Rupees Seven Crore Forty-One Lakh (approx.))", "approx"),  # NACDAC
    ("Broad consideration or size of the Order/Contract: Rs. 1.21 Crores New Order (approx.)", "approx"),  # Raksan
    # approximately about something else is not about the value
    ("Rs. 5.00 Crores for supply of approximately 100 units", "exact"),
    ("Rs. 81,30,332/- (Rupees Eighty One Lakhs ~ Thirty Thousand Three, Hundred Thirty Two Only)", "exact"),
    ("Value of order: Rs 45 crore", "exact"),
])
def test_estimated_and_approximate_values(text, kind):
    assert [m.kind for m in find_amounts(text)] == [kind]


@pytest.mark.parametrize("text", [
    # Kiaasa: the stated dollar figure is exact; only its rupee conversion is rounded
    "Broad consideration or size of the order(s)/contract(s): US $ 49,51,158.554 (INR 45 Crores Approx)",
    "Contract value USD 12.5 million (approx. INR 104 Crores)",
])
def test_rounded_conversion_in_brackets_keeps_the_stated_figure_exact(text):
    assert [(m.currency, m.kind) for m in find_amounts(text)] == [("USD", "exact"), ("INR", "approx")]


@pytest.mark.parametrize(("text", "periodic"), [
    ("Expected Annual Revenue: ~INR 155 crore", "per_annum"),  # Juniper Green / NTPC PPA
    ("Total Annual Fixed Charge for 330 MW Capacity - ~₹384 crores.", "per_annum"),  # Tata Power / SJVN
    ("Rs 12 lakh per month", "per_month"),
    ("Annual Maintenance Contract value of Rs 5.2 crore", None),  # a total, not a yearly figure
    ("Annual Rate Contract for Rs 13.93 crore", None),
])
def test_periodic_values(text, periodic):
    ams = find_amounts(text)
    assert ams and ams[-1].periodic == periodic


def test_a_count_in_lakhs_is_not_rupees():
    # EMROCK: "462 lakh units generation @2.76 per unit" was read as Rs 4.62 crore
    found = [(a.text, a.value) for a in find_amounts("approximate minimum 462 lakh units generation @2.76 per unit "
                                                     "will generate approx. Rs. 1275.12 lakh per annum")]
    assert found[-1][1] == Decimal("127512000.00") and all(v != Decimal("46200000") for _, v in found)
    assert not find_amounts("supply of 15 lakh smart meters") and not find_amounts("2 crore households")
    assert find_amounts("order value 45 crore")[0].value == Decimal("450000000")


@pytest.mark.parametrize(
    "text,value,currency,kind",
    [
        # the currency written after the figure, with no unit (held filings of the history walk)
        ("1,44,000 $.", Decimal("144000"), "USD", "exact"),  # Shelter Pharma: a dollar sign written after is meant
        ("Approx. 2,21,000 USD", Decimal("221000"), "USD", "approx"),  # Kranti Industries
        ("total order worth 5,00,000 Dollars", Decimal("500000"), "USD", "exact"),
        ("36,57,29,635/- Rupees", Decimal("365729635"), "INR", "exact"),
        # a unit glued to its currency
        ("Approx 850 MINR", Decimal("850000000"), "INR", "approx"),  # KSB: ₹850 million
        ("12.5 MUSD", Decimal("12500000.0"), "USD", "exact"),
        # a space typed before the last group of digits (Innovision)
        ("36,57,29, 635/- (Rupees Thirty Six Crores Fifty Seven Lacs Twenty Nine Thousand and Six Hundred Thirty Five "
         "only)", Decimal("365729635"), "INR", "exact"),
        # an Indian-grouped figure that its words confirm is rupees, with no currency and no "/-"
        ("30,36,79,635 (Thirty Crore Thirty Six Lakh Seventy Nine Thousand Six Hundred Thirty Five)",
         Decimal("303679635"), "INR", "exact"),
    ],
)
def test_figures_the_held_filings_wrote_differently(text, value, currency, kind):
    a = one(text)
    assert (a.value, a.currency, a.kind) == (value, currency, kind)


@pytest.mark.parametrize(
    "text",
    [
        "in 2025 USD 5 million",  # the currency of the next figure
        "a tariff of 3.51 INR/kWh",  # a rate
        "500 USD per tonne",  # a price
        "1,234 SLR securities",  # not a currency after a number
        "FY 2025 INR crore",  # a year
        "5 USD",  # too small to be an order
        "1,20,000 (One Lakh Twenty Thousand units)",  # words that do not confirm a sum of money
    ],
)
def test_a_figure_before_a_currency_word_is_not_always_money(text):
    got = [(a.currency, a.value) for a in find_amounts(text)]
    assert got in ([], [("USD", Decimal(5000000))]), got


def test_a_figure_under_a_labelled_unit_or_currency():
    """Bare figures in a cell whose label names the unit or the currency ("Amount (In ₹ crore)", "(in INR)")."""
    from govorders.pipeline.extract.amounts import find_unit_header

    assert find_unit_header("Order Value (Including GST) (Rs.)") == (None, "INR")
    assert find_unit_header("Amount (In ₹ crore)") == ("crore", "INR")
    assert find_unit_header("Broad consideration or size of order(s)/contract(s) (in INR);") == (None, "INR")
    a = one("7.99", default_unit="crore", default_currency="INR")
    assert (a.value, a.currency) == (Decimal("79900000.00"), "INR")
    a = one("14,94,94,227", default_currency="INR")
    assert (a.value, a.currency, a.currency_assumed) == (Decimal("149494227"), "INR", False)
    assert find_amounts("100 units", default_currency="INR") == []  # a count of things
    assert find_amounts("750", default_currency="INR") == []  # a bare figure under ₹1,000 is no order value


def test_a_broken_digit_grouping_is_not_read_as_a_smaller_figure():
    """Newgen's headline "USD 2345,208" is not USD 2,345: read nothing rather than a figure a thousand times too
    small (which then holds the order for a mismatch with its annexure's USD 2,345,208)."""
    assert find_amounts("Enclosed material Order disclosure of USD 2345,208.") == []
    assert one("USD 2,345,208").value == Decimal("2345208")
