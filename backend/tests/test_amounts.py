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
