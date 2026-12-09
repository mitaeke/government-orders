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
