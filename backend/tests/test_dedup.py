"""Dedup rule ladder and constrained clustering, on synthetic items shaped like real filings."""

import random
from datetime import UTC, datetime, timedelta

from govorders.pipeline.dedup.engine import choose_primary, cluster, role_of
from govorders.pipeline.dedup.features import ItemView, compare, significant_digits, value_relation

T0 = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
_ids = iter(range(1, 10_000))


def item(*, ann=None, exchange="BSE", minutes=0, doc=None, text=None, amount="2335600000", basis="exact",
         awarder_key="msedcl", awarder_name="Maharashtra State Electricity Distribution Company Limited",
         stage="CONTRACT", xbrl=False, subject="Award of Order", headline="", idx=0, refs=(), gst=None,
         currency="INR", company=7, undisclosed=False, descriptor=None, **kw) -> ItemView:
    iid = next(_ids)
    return ItemView(
        item_id=iid, ann_id=ann if ann is not None else 100_000 + iid, item_index=idx, exchange=exchange,
        exch_id=f"{exchange}-{iid}", is_xbrl=xbrl, company_id=company, at=T0 + timedelta(minutes=minutes),
        subject=subject, headline=headline, document_id=doc, text_hash=text, stage=stage,
        value_basis=basis, currency=currency, amount=amount, gst=gst,
        value_inr_min=int(float(amount)) if amount and currency == "INR" else None,
        value_level=3, awarder_key=awarder_key, awarder_name=awarder_name, awarder_undisclosed=undisclosed,
        awarder_descriptor=descriptor, awarder_level=3, refs=[list(r) for r in refs], **kw)


def groups(res, *items_):
    """Clusters as sets of positions in ``items_``."""
    pos = {v.item_id: i for i, v in enumerate(items_)}
    return sorted(sorted(pos[i] for i in c) for c in res.clusters)


def test_same_document_on_both_exchanges_and_refiled_under_two_categories():
    # Oswal Pumps: one PDF filed under "Award of Order" and "Press Release" on BSE, and on NSE
    a = item(doc=2359, minutes=0)
    b = item(doc=2359, minutes=7, subject="Press Release / Media Release")
    c = item(doc=2359, minutes=12, exchange="NSE")
    res = cluster([a, b, c])
    assert groups(res, a, b, c) == [[0, 1, 2]]
    assert {e.rule for e in res.attach.values()} == {"same_document"}


def test_same_document_ignores_stage_from_the_subject():
    # Atishay: the same letter under "Bagging/receiving of order" and "Amendment or termination"
    a = item(doc=1188, stage="WORK_ORDER")
    b = item(doc=1188, stage="TERMINATION", minutes=1)
    assert len(cluster([a, b]).clusters) == 1


def test_different_values_stay_separate():
    a = item(doc=1, amount="2335600000")
    b = item(doc=2, amount="1200000000", minutes=30)
    assert len(cluster([a, b]).clusters) == 2


def test_identical_keys_never_chain_two_orders_through_their_twins():
    # two genuine orders with the same value from the same awarder, each filed on BSE and NSE
    b1 = item(doc=11, minutes=0)
    n1 = item(doc=11, minutes=5, exchange="NSE")
    b2 = item(doc=12, minutes=120)
    n2 = item(doc=12, minutes=125, exchange="NSE")
    res = cluster([b1, n1, b2, n2])
    assert groups(res, b1, n1, b2, n2) == [[0, 1], [2, 3]]
    assert any({f.a, f.b} == {b1.item_id, b2.item_id} for f in res.flags)  # flagged for review


def test_xbrl_copy_attaches_to_one_pdf_only():
    # NSE XBRL copy; two same-valued PDF orders on NSE (different letters): the XBRL joins only one
    x = item(xbrl=True, exchange="NSE", minutes=60)
    p1 = item(doc=21, exchange="NSE", minutes=0)
    p2 = item(doc=22, exchange="NSE", minutes=30)
    res = cluster([x, p1, p2])
    assert len(res.clusters) == 2
    assert any(len(c) == 2 for c in res.clusters)


def test_xbrl_copy_and_unit_slip():
    p = item(doc=31, amount="388400000")
    x = item(xbrl=True, minutes=600, amount="388479175", exchange="NSE")  # GK Energy: 38.84 Cr vs 388479175
    res = cluster([p, x])
    assert len(res.clusters) == 1 and res.attach[x.item_id].rule == "xbrl_copy"
    assert role_of(x, choose_primary([p, x]), res.attach[x.item_id]) == "xbrl"
    slip = item(xbrl=True, minutes=600, amount="3884", exchange="NSE")  # rupees typed as lakh
    assert len(cluster([p, slip]).clusters) == 2
    rel, detail = value_relation(p, slip)
    assert rel == "conflict" and "unit_slip" in detail


def test_revision_overrides_and_may_change_the_value():
    orig = item(doc=41, amount="120000000", awarder_key=None, awarder_name="Sacham Highway Real Estates Private Limited")
    rev = item(doc=42, amount="125000000", minutes=76, awarder_key=None,
               awarder_name="Sacham Highway Real Estates Private Limited",
               headline="Revised filing of work order received for construction and development")
    res = cluster([orig, rev])
    assert len(res.clusters) == 1
    prim = choose_primary([orig, rev])
    assert prim.item_id == rev.item_id
    assert role_of(orig, prim, res.attach.get(orig.item_id)) == "superseded"


def test_press_release_companion_needs_a_specific_value():
    # Vectras: the order filing and next morning's press release (₹13.93 Cr, GAIL)
    order = item(doc=51, amount="139300000", awarder_key="gail", stage="RATE_CONTRACT", basis="approx")
    pr = item(doc=52, amount="139300000", awarder_key="gail", stage="RATE_CONTRACT", basis="approx", minutes=900,
              subject="Press Release / Media Release")
    res = cluster([order, pr])
    assert len(res.clusters) == 1 and res.attach[pr.item_id].rule == "press_release_companion"
    # a round ₹12 Cr is too common a figure to identify an order: review instead
    o2 = item(doc=53, amount="120000000", awarder_key="gail")
    p2 = item(doc=54, amount="120000000", awarder_key="gail", minutes=60, subject="Press Release")
    res = cluster([o2, p2])
    assert len(res.clusters) == 2 and res.flags


def test_press_release_without_awarder_pairs_on_a_highly_specific_value():
    # Kiaasa: the order letter names the Dubai buyer; the press release three hours later says only
    # "an international buyer" but repeats US $ 49,51,158.554
    order = item(doc=55, amount="4951158.554", currency="USD", awarder_key=None, awarder_name="Gawgee Brothers Wholesalers Co. LLC",
                 stage="PO")
    pr = item(doc=56, amount="4951158.554", currency="USD", awarder_key=None, awarder_name=None, stage="CONTRACT",
              undisclosed=True, descriptor="international buyer",
              minutes=180, subject="Press Release / Media Release")
    res = cluster([order, pr])
    assert len(res.clusters) == 1 and res.attach[pr.item_id].rule == "press_release_companion"
    # five significant digits and nothing else agreeing: flagged, not merged
    o3 = item(doc=57, amount="123450000", awarder_key=None, awarder_name="A Ltd", stage="PO")
    p3 = item(doc=58, amount="123450000", awarder_key=None, awarder_name=None, minutes=60, subject="Press Release")
    res = cluster([o3, p3])
    assert len(res.clusters) == 2 and any("companion" in fl.rule for fl in res.flags)


def test_xbrl_without_amount_is_flagged_against_a_banded_pdf():
    # L&T: the PDF says "Significant" (₹1,000–2,500 Cr) for undisclosed clients; the XBRL filed
    # hours later has amount 0 and "Not disclosed": linked for review, never merged on nothing
    pdf = item(doc=95, amount="10000000000", basis="band", awarder_key=None, awarder_name=None, undisclosed=True,
               descriptor="reputed clients", exchange="NSE")
    xb = item(doc=None, amount=None, basis="undisclosed", awarder_key=None, awarder_name=None, undisclosed=True,
              descriptor="Not disclosed", exchange="NSE", xbrl=True, minutes=400)
    res = cluster([pdf, xb])
    assert len(res.clusters) == 2
    assert any(fl.rule == "possible_duplicate:xbrl" for fl in res.flags)


def test_l1_and_the_loa_that_follows_are_different_events():
    l1 = item(doc=61, stage="L1", amount="5786000000", awarder_key="nbcc")
    loa = item(doc=62, stage="LOA", amount="5786000000", awarder_key="nbcc", minutes=60 * 50, exchange="NSE")
    assert len(cluster([l1, loa]).clusters) == 2


def test_items_of_one_filing_are_never_merged_and_align_by_index():
    # one PDF with two orders, filed on BSE and NSE (Markolines: three LoAs in one letter)
    b0 = item(ann=1, doc=71, idx=0, amount=None, basis="undisclosed", awarder_key="rkec")
    b1 = item(ann=1, doc=71, idx=1, amount=None, basis="undisclosed", awarder_key="rkec")
    n0 = item(ann=2, doc=71, idx=0, amount=None, basis="undisclosed", awarder_key="rkec", exchange="NSE", minutes=3)
    n1 = item(ann=2, doc=71, idx=1, amount=None, basis="undisclosed", awarder_key="rkec", exchange="NSE", minutes=3)
    res = cluster([b0, b1, n0, n1])
    assert groups(res, b0, b1, n0, n1) == [[0, 2], [1, 3]]


def test_awarder_and_reference_conflicts():
    a = item(doc=81, awarder_key="msetcl")
    b = item(doc=82, awarder_key="msedcl", exchange="NSE", minutes=5)
    assert len(cluster([a, b]).clusters) == 2
    c = item(doc=83, refs=[("PO", "4500012345")])
    d = item(doc=84, refs=[("PO", "4500099999")], exchange="NSE", minutes=5)
    assert compare(c, d).refs == "conflict" and len(cluster([c, d]).clusters) == 2


def test_cross_exchange_keys_without_identical_text():
    a = item(doc=91, refs=[("LOA", "NHAI/PIU/2026/123")], awarder_key="nhai")
    b = item(doc=92, refs=[("LOA", "NHAI/PIU/2026/123")], awarder_key="nhai", exchange="NSE", minutes=40)
    res = cluster([a, b])
    assert len(res.clusters) == 1 and res.attach[b.item_id].rule == "cross_exchange_keys"


def test_reviewer_links_are_absolute():
    a = item(doc=101)
    b = item(doc=101, minutes=2)
    assert len(cluster([a, b], cannot_link={frozenset((a.item_id, b.item_id))}).clusters) == 2
    c = item(doc=102, amount="100000000")
    d = item(doc=103, amount="900000000", minutes=60 * 24 * 20)  # outside every window, values differ
    assert len(cluster([c, d], must_link={frozenset((c.item_id, d.item_id))}).clusters) == 1


def test_result_does_not_depend_on_arrival_order():
    vs = [item(doc=111), item(doc=111, exchange="NSE", minutes=4), item(doc=112, minutes=50, amount="5000000"),
          item(xbrl=True, exchange="NSE", minutes=300), item(doc=113, minutes=90, amount="70000000")]
    want = cluster(list(vs)).clusters
    for seed in range(5):
        shuffled = list(vs)
        random.Random(seed).shuffle(shuffled)
        assert cluster(shuffled).clusters == want


def test_value_relations():
    base = item(amount="1000000000", gst="excl")
    assert value_relation(base, item(amount="1005000000"))[0] == "agree"  # within 1 %
    assert value_relation(base, item(amount="1180000000", gst="incl"))[0] == "agree_gst"
    assert value_relation(base, item(amount="1040000000", basis="approx"))[0] == "agree"  # approx: 5 %
    assert value_relation(base, item(amount="1500000000"))[0] == "conflict"
    band = item(amount="100000000000", basis="band", amount_high="150000000000")
    assert value_relation(band, item(amount="120000000000"))[0] == "compatible"  # never a positive key
    assert value_relation(base, item(amount=None, basis="undisclosed"))[0] == "na"
    assert significant_digits("14410400000") == 6 and significant_digits("120000000") == 2


def test_a_total_and_the_xbrl_copies_that_itemise_it_are_one_event():
    # Vinyas, 11 Dec: the PDF gives "Domestic Customer Rs 28.16 Cr" and "International Customer Rs 22.60 Cr";
    # its three XBRL filings name Alpha-Elsec (22.09 Cr), Elbit (22.60 Cr) and L&T (6.07 Cr)
    kw = dict(exchange="NSE", awarder_key=None)
    dom = item(ann=9001, idx=0, amount="281600000.00", awarder_name=None, undisclosed=True,
               descriptor="Domestic Customer", **kw)
    intl = item(ann=9001, idx=1, amount="226000000.00", awarder_name=None, undisclosed=True,
                descriptor="International Customer", **kw)
    alpha = item(minutes=1, xbrl=True, amount="220899640", awarder_name="Alpha-Elsec Defense & Aerospace Systems", **kw)
    elbit = item(minutes=1, xbrl=True, amount="226003017", awarder_name="Elbit Systems Electro Optics", **kw)
    lt = item(minutes=2, xbrl=True, amount="60706390", awarder_name="Larsen and Turbo Limited", **kw)
    res = cluster([dom, intl, alpha, elbit, lt])
    assert groups(res, dom, intl, alpha, elbit, lt) == [[0, 2, 4], [1, 3]]
    assert res.attach[alpha.item_id].rule == res.attach[lt.item_id].rule == "xbrl_parts"
    assert res.attach[lt.item_id].extra["parts_sum"] == 281606030
    assert role_of(alpha, dom, res.attach[alpha.item_id]) == "xbrl_part"
    assert choose_primary([dom, alpha, lt]) is dom  # the event keeps the filing's total


def test_xbrl_parts_need_a_precise_total_and_a_single_way_to_make_it():
    kw = dict(exchange="NSE", awarder_key=None, awarder_name=None, undisclosed=True, descriptor="Domestic Customer")
    # "Rs 30 Crore" (one significant digit) could be any two amounts near it
    rough = item(amount="300000000", **kw)
    a = item(minutes=1, xbrl=True, amount="180000000", exchange="NSE", awarder_name="A Limited")
    b = item(minutes=1, xbrl=True, amount="120500000", exchange="NSE", awarder_name="B Limited")
    assert len(cluster([rough, a, b]).clusters) == 3
    # a month's roll-up is not the total of the orders filed one by one
    rollup = item(amount="281600000.00", stage="AGGREGATE_UPDATE", **kw)
    c = item(minutes=1, xbrl=True, amount="220899640", exchange="NSE", awarder_name="C Limited")
    d = item(minutes=1, xbrl=True, amount="60706390", exchange="NSE", awarder_name="D Limited")
    assert len(cluster([rollup, c, d]).clusters) == 3
    # two different pairs add up to the total: leave all of them apart
    total = item(amount="281600000.00", **kw)
    parts = [item(minutes=1, xbrl=True, amount=v, exchange="NSE", awarder_name=f"P{v} Limited")
             for v in ("220899640", "60706390", "200000000", "81600000")]
    assert len(cluster([total, *parts]).clusters) == 5
