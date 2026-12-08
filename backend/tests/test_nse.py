from govorders.sources.nse import canonical_link, parse_an_txt

AN = """COMPANY NAME    SYMBOL    : ANNOUNCEMENTS
Tata Power Company Limited TATAPOWER : Analysts/Institutional Investor Meet/Con. Call Updates TATAPOWER : Tata Power Company Limited has informed the Exchange about Schedule of meet
DSP  Mutual Fund - DSP Nifty 50 ETF NIFTYADD : Declaration of NAV NIFTYADD   : DSP Asset Managers Private Limited has informed the Exchange
BLACKBUCK LIMITED BLACKBUCK : Alteration Of Capital and Fund Raising-XBRL BLACKBUCK LIMITED has informed the Exchange regarding Allotment
Manappuram Finance Limited MANAPPURAM : Resignation of Independent director Manappuram Finance Limited has informed the Exchange about Resignation
Larsen & Toubro Limited LT : Bagging/Receiving of orders/contracts (Sub-para 4-Para B) LARSEN & TOUBRO LIMITED has informed the Exchange about Bagging/Receiving of
orders/contracts (Sub-para 4-Para B)
"""


def test_parse_an_txt_variants():
    rows = parse_an_txt(AN)
    assert [r.symbol for r in rows] == ["TATAPOWER", "NIFTYADD", "BLACKBUCK", "MANAPPURAM", "LT"]
    assert rows[0].subject == "Analysts/Institutional Investor Meet/Con. Call Updates"
    assert rows[1].company == "DSP Mutual Fund - DSP Nifty 50 ETF"
    assert rows[2].subject == "Alteration Of Capital and Fund Raising-XBRL"
    assert rows[3].subject == "Resignation of Independent director"
    assert rows[4].subject == "Bagging/Receiving of orders/contracts (Sub-para 4-Para B)"
    assert rows[4].description.endswith("orders/contracts (Sub-para 4-Para B)")  # continuation line


def test_canonical_link_rewrites_in_host():
    assert canonical_link("https://nsearchives.nseindia.in/corporate/x.pdf").startswith("https://nsearchives.nseindia.com/")
