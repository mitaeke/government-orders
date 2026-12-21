# Evaluation

This page explains how accurate the published orders are, how that is measured, and what is not
measured yet.

The numbers come from pipeline **m1.11**, run on 11 Dec 2026 over the development corpus:

- every BSE announcement from 8 Nov to 11 Dec 2026;
- NSE's daily announcement files for the trading days from 9 Nov to 10 Dec;
- NSE's live feed on 8 and 11 Dec.

The days from 9 to 11 Dec came from a live run of the worker, and checking it by hand led to m1.10
and m1.11 ([The live run](#the-live-run-9-to-11-dec-at-m19)). Commands to reproduce the numbers are
at the end.

## Summary

- **Every labelled order is published as labelled.** The 286 audit labels cover every order the
  pipeline accepts, from 8 Nov to 11 Dec, and all 286 are confirmed: no silent errors. With no
  errors in 286, the 95% upper bound on the silent-error rate is 1.3%.
- **That figure flatters the pipeline.** The labels and the fixes were made from the same filings.
  On filings the rules were not fixed against, errors do appear:
  - At m1.6, 2 of 11 orders from days that reached the corpus late had a wrong awarder (95%
    interval 5–48%). Their values and stages were right. Both errors are fixed.
  - In the live run of 9 to 11 Dec, at m1.9, 2 of the 33 newly accepted orders had a wrong
    awarder (95% interval 2–20%). 2 more appeared in the wrong section because their awarder was
    missing from the registry, and one order was counted twice. Values and stages were right in
    all 33. m1.10 fixes all five.
  - 9 orders from 12 Nov that m1.10 read for the first time were all right.
- **History: errors on filings the rules had never seen.** The first three weeks the history walk read
  (18 Oct to 7 Nov 2026, BSE's order filings) were checked by hand against their filings: 9 of the 129
  orders the pipeline verified were wrong (7%, 95% interval 4–13%). 3 had a wrong value (a stray space in
  "USD3 .68 Million"; a real-estate project's GDV taken as the order's value; a rig's day rate taken as the
  contract value), 1 was an order the company placed (an issued Letter of Intent), and 5 named or classed the
  buyer wrongly. Pipeline m1.12 fixes all nine, each with a test. Expect a similar rate on older filings
  until they are checked the same way; the Historical orders tab says so.
- **Two years of history, checked at random: 15 of 146 were wrong (10%)**, most of them a government
  company called private on its name. m1.13 fixes every class found, the filing's own statement of who owns
  the buyer now decides, and the 145 orders are kept as labels: 0 silent errors after the fixes
  ([Two years of history](#two-years-of-history-22-dec-2024-to-7-nov-2026-at-m112)).
- **Deduplication merged nothing wrongly.**
  - All 61 merges are right (95% interval 94–100%). 4 of them come from a rule added after the live
    run: it ended two double counts, where a filing's total was also counted as the XBRL copies that
    list its orders one by one.
  - A sample of 40 of the 160 matches to NSE's daily file is all plausible.
  - A probe for missed merges found no order counted twice in the default view. Pairs that look
    like one order filed twice have at least one side held for review.
- **Most order items wait for a reviewer.** Of 714 order items, 286 (40%) were accepted and 428 are
  held, mostly because the value or the awarder could not be confirmed.
- **Recall is not measured:** nothing yet counts the orders the pipeline never found.

## The audit labels

The labels live in [`backend/eval/labels/audit_m1.yaml`](../backend/eval/labels/audit_m1.yaml).

**How they were made.**

1. Every item the pipeline auto-accepted at m1.3 was checked by hand against its filing: the
   annexure cells, the narrative and, for NSE, the XBRL.
2. That audit found silent errors in 13 items.
3. The errors were fixed in m1.4. Each fix covered a class of defect and came with a regression
   test built from the real cell text. The labels record the right answers.
4. Each later pipeline version was diffed item by item against the previous state, and every
   changed item was checked again.

**Added in December.** On 10 Dec, 13 more items were labelled: every accepted item that had no label
yet. Each was checked against its filing.

- 11 were filed from 8 to 11 Nov. Those days reached the corpus late, through the backfill command,
  after the labels above were made.
- The other 2 were first accepted by a later version.
- 4 of the 13 are marked *corrected*: m1.6 or m1.7 published them wrongly (see
  [Out of sample](#out-of-sample)).

**Added on 11 Dec.** 42 more, again every accepted item without a label:

- the 33 that m1.9 first accepted in the live run, 5 of them *corrected*
  ([The live run](#the-live-run-9-to-11-dec-at-m19));
- 9 from 12 Nov that m1.10 read for the first time, all right.

One older label was itself wrong. Pasupati Acrylon's order comes from three oil marketing companies,
but the pipeline published BPCL alone, and the label recorded that. The rule added in m1.10 for lists
of companies exposed it, and the label is now corrected.

**What they contain.** 286 items, 258 filed on BSE and 28 on NSE.

| | |
|---|---|
| Values | 209 exact, 64 approximate, 3 "over", 2 bands, 1 range, 7 stated as undisclosed |
| Foreign currency | 15 |
| Awarders not named in the filing | 71 (described instead, for example "a Maharatna PSU") |
| Ownership | 150 government, 1 government-linked, 74 private, 61 unknown |
| Domicile | 261 domestic, 21 international, 4 unknown |
| Verdicts | 263 confirmed as first published, 23 corrected (13 at m1.4, 4 on 10 Dec, 6 on 11 Dec) |

**What is compared.**

- the stage, and whether it counts as order inflow;
- the awarder's name or, when the filing does not name it, its descriptor (for example, "a
  Maharatna PSU");
- domicile, ownership and subclass;
- the value: basis, currency, amount, upper amount and rupee range.

Rupee values converted from a foreign currency may differ by up to ±0.5%, because the exchange
rate is the only moving part. Every other field must match exactly.

The labels do not record the *recipient*: the subsidiary, joint venture or unit that a filing names as
receiving the order. [Fields outside the labels](#fields-outside-the-labels) says how it is checked.

**Corrections.** The labels also list 8 filings that an earlier version published wrongly:

- 3 were not orders at all;
- 3 do not disclose a value, but the pipeline had taken some other number from the filing;
- 2 were periodic roll-ups.

If any of them is published the same wrong way again, that is a regression.

## How each labelled order is scored

`govorders eval` puts each labelled item into one of four outcomes:

| Outcome | Meaning |
|---|---|
| confirmed | Published, and it matches its label. |
| **silent error** | Published, but it differs from its label. The design forbids this outcome. |
| held | Sent to the review queue instead of being published. This is safe, but the order stays hidden until a reviewer accepts it. |
| missing | No longer found as an order. |

The command exits with a non-zero status on any silent error or regression, so it can gate CI.

The **silent-error rate** is the number of silent errors divided by the number of labelled items
that were published. Its 95% confidence interval is a Wilson score interval. With zero errors, the
upper bound is z² / (n + z²), so it depends only on how many items were checked:

| Published labelled items | Upper bound with 0 errors |
|---|---|
| 100 | 3.7% |
| 244 (the labels on 10 Dec) | 1.6% |
| 253 | 1.5% (the plan's target) |
| 286 (the labels now) | 1.3% |
| 765 | 0.5% |

## Results

### In sample

| Outcome | Items |
|---|---|
| confirmed | 286 |
| silent error | 0 |
| held | 0 |
| missing | 0 |

None of the 8 corrected filings is published wrongly again (0 regressions). The silent-error rate is
0.0%, with a 95% interval of 0.0–1.3% (n = 286). The plan aimed for an upper bound of 1.5%, which
needs 253 error-free items, so that target is met, in sample.

This is not an independent test. The labels were made from the accepted items, and the defects the
audit found were fixed before the labels were frozen. The result shows that nothing has regressed
since. It does not show how often a new filing is read wrongly; the next two checks do.

### Out of sample

**Late days (8 to 11 Nov), at m1.6.** Filings from 9 and 11 Nov reached the corpus after the labels
were made, when the backfill command fetched them. m1.6 accepted 11 orders from those days, and each
was checked against its filing:

- 2 had a wrong awarder:
  - Ameenji Rubber's order named the buying office ("Office of the Principal Chief Materials
    Manager") instead of Central Railway.
  - Time Technoplast's order published the description "Public-Sector Oil Marketing Company" as if
    it were a name, of unknown class.
- A third named the right railway with its office in front ("Office of the PCMM, East Coast
  Railway").
- A fourth, L&T's Noida Metro order, was left unclassified: "Noida Metro" was not yet an alias in
  the registry, so the order appeared under Mixed / Unclassified instead of Government.
- Values and stages were right in all 11.

2 wrong awarders in 11 orders is 18%, with a 95% interval of 5–48%. All four problems were fixed, in
m1.7 and m1.8, and the 11 orders are now labelled.

#### The live run (9 to 11 Dec), at m1.9

On 11 Dec the worker ran against the development database as it would in production:

1. `govorders backfill --from 2026-11-12 --to 2026-12-08`: every BSE day was already complete, so it
   fetched nothing (8 Dec: 679 of 679 filings known).
2. `govorders worker --once nightly`:
   - refreshed the security masters (9 companies added, 9,016 updated);
   - fetched 9 and 10 Dec: 1,145 BSE filings, NSE's two daily files, 260 documents, 3,361 new
     filings in all;
   - read 498 of them in 9.8 minutes, with no errors, and found 54 order items.
3. `govorders worker --once poll`, early afternoon on 11 Dec:
   - NSE's live feed held 632 filings (44 documents downloaded);
   - BSE had 196 filings so far that day (36 documents);
   - of 823 new filings, 80 were read, with 28 order items.

m1.9 accepted 33 order items from these three days. Each was checked by hand against its filing: the
annexure cells, the letter text and, on NSE, the XBRL. Values and stages were right in all 33. Five
things were wrong.

**Two wrong awarders.** That is 2 of 33, or 6%, with a 95% interval of 2–20%.

- Srinibas Pradhan Constructions' press release names "A P Construction, Engineers & Contractors".
  The initials "A P" were taken for the article "a", so the firm was published as an undisclosed
  description, of unknown class.
- Marine Electricals' XBRL names three customers with one amount: two private companies and Cochin
  Shipyard. Only Cochin Shipyard is in the registry, so the whole ₹25.94 Cr was published as its
  order, under Government.

**Two orders in the wrong section.** The awarder was named correctly, but it was not in the registry.
Its class was inferred from the legal form, which the order detail marks as inferred.

- Coal India's order from Rajasthan Solar Park Development Company appeared under Other private.
  The company is owned by the Rajasthan government.
- NPST's order from Sahakar Sarathi Private Limited (filed on BSE, with an XBRL copy on NSE) also
  appeared under Other private. NABARD and NCDC hold two-thirds of the company.

**One order counted twice.** Vinyas's letter gives "Domestic Customer ₹28.16 Cr". Its XBRL filings
list the same orders one by one: Alpha-Elsec ₹22.09 Cr and L&T ₹6.07 Cr. No rule matched a total to
its parts, so the ₹28.16 Cr was counted twice.

**m1.10 fixes all five,** each with a regression test built from the real text:

- "A" followed by a single capital letter is read as an initial, not an article.
- A field that lists two or more complete company names is a basket. Each name is classified on
  its own, and the order counts as government only if every awarder is; a mix goes to Mixed /
  Unclassified. One company with a unit, an address or a parent ("…, a subsidiary of …") is still
  one awarder, and so is a joint venture.
- The registry gains Rajasthan Solar Park Development Company, Sahakar Sarathi with its holdings,
  NCDC, and Dorjilung Hydro Power. Dorjilung is Bhutanese, held 60% by Druk Green Power; Patel
  Engineering's held order is from it.
- A new deduplication rule, `xbrl_parts`, joins a filing's total to the XBRL copies that itemise it.
  2 to 4 unmatched XBRL amounts must add up to the total, to the precision the total is stated in,
  and no other set of them may. The event keeps the filing's total, so it is counted once.

**After the fixes.** The whole database was read again with m1.10, and then m1.11 (below). All 33
items are now published as checked. They were added to the labels, 5 of them marked *corrected*.

**Two more findings from that reprocess.**

- **A second double count, from before the live run.** The new `xbrl_parts` rule also joined Danish
  Power's 8 Dec filing ("Leading EPC Companies", ₹41.94 Cr) to its two XBRL filings (₹29.10 Cr and
  ₹12.84 Cr). Those three orders had been counted twice, since 8 Dec.
- **Nine more orders checked: 9 of 9 right.** The reprocess read 16 filings from 12 Nov for the first
  time; their attachments had not been linked to them before. It accepted 9. Each was checked against
  its filing, and all 9 are right: values, buyers, classes and stages, including two L1 bids kept
  out of inflow and a US$6.83 million order from a ministry of Dominica. One is incomplete rather
  than wrong: GRE Renew's filing says "Domestic" in a table whose label is split over two rows, so the
  domicile stays unknown. Its masked buyer puts it under Mixed / Unclassified either way. The 9 are
  in the labels too.

**Other things the check turned up,** none of them wrong:

- Aurionpro and Monarch Surveyors each filed a second BSE document for the same order. The second
  copy is held for review, so the default view counts each order once; a reviewer who accepts it
  links the two.
- OBSC Perfection's customer is "US-based", but the filing says the order is domestic. With the two
  in conflict, the order is shown under Mixed / Unclassified.
- Hazoor Multi Projects and Highway Infrastructure won toll-collection contracts. Their value is the
  contract amount the filing states.
- Coal India's annexure gives the estimated cost of the solar and storage project it was awarded,
  ₹8,000 Cr, as the order's size. It is published as stated.

#### The history walk (18 Oct to 7 Nov 2026), at m1.11

The history walk (docs/GUIDE.md) reads BSE's archive backwards from 7 Nov 2026. Its first three weeks
(255 order filings, results season) were read with the rules of m1.11, and every order it verified was
checked by hand against the filing's own text. 9 of 129 were wrong:

| Company | What was wrong | Fix in m1.12 |
|---|---|---|
| Time Technoplast | "₹35 Crores (USD3 .68 Million)", the rupee sign printed as "q": read as USD 3 and ₹6.8 Cr | a decimal point set apart from its digits is joined to them |
| Arisinfra Solutions | "an estimated GDV of ₹250 crores" (the client's project) taken as the order's value; "RM" (ringgit) read inside "term of 18" | GDV is never an order value; a currency is a word of its own |
| Jindal Drilling | "Effective Day Rate of Rs. 51,99,293 equivalent to USD 54,633 for 3 years" taken as the contract's value | a day rate is held as a periodic value, in either currency |
| PVP Ventures | "Issuance of Letter of Intent to Elekta Solutions AB … for the proposed procurement of" ten machines: an order the company placed | an issued letter of intent is outbound |
| ARSS Infrastructure | "Office of the Superintending Engineer Kataka (R&B) Division No.1, Kataka": the buyer became the town | an office is not swapped for a one-word place |
| Magellanic Cloud | "L1 bidder in Bank of Maharashtra's e-surveillance tender": the buyer became "Maharashtra's E-Surveillance Tender" | a buyer named "… tender" is held |
| Knowledge Marine | "New Mangalore Port Authority" read as an undisclosed buyer ("new" as in "a new client") | a name-beginning adjective before a proper name starts a name |
| Accord Transformer (2) | "Private Sector Engineering Company" read as a buyer's name, so Mixed instead of Other private | sector words count as description words |

Two orders read from text had junk buyer names ("Welspun USA facility during FY29", "PGCIL ~Largest-ever
single order"); such names are now held. Re-read with m1.12, the same days have 125 verified orders, all
right on the check. The audit of a sample week from each of 2017, 2019, 2021–2025 found four more classes,
also fixed in m1.12 with tests: a route ("from Wakad bypass to Sangvi Bridge") read as the buyer, a sentence
in the buyer's field, several buyers run together in one cell, and "ONGC Ltd" (an acronym with a legal
suffix) missed by the registry and classed private.

#### Two years of history (22 Dec 2024 to 7 Nov 2026), at m1.12

148 verified historical orders were drawn at random, spread over half-years and over where the value came
from (annexure, letter, words, headline, undisclosed), and each was checked by hand against its filing. Two are
related-party filings, rightly not published. Of the other 146, **15 were silently wrong (10%, 95% interval
6–16%)**, and 7 more were shown under Mixed though their class was knowable. The labels are in
[`backend/eval/labels/audit_history.yaml`](../backend/eval/labels/audit_history.yaml).

| What was wrong | Orders | Fix in m1.13 / d1.3 |
|---|---|---|
| A state or central company called private because its name ends in "Limited" (Webel Technology, Pawan Hans, Kerala Minerals and Metals, Bengaluru's rail SPV) | 5 | 75 more bodies in the registry (DRDO's laboratories, ISRO's centres, state companies); **the filing's own words decide**: "a Government of Kerala undertaking", "(A Govt. of West Bengal Undertaking)", "a laboratory of the DRDO", "(Domestic-Private)"; a state's name on a development, water, metro or utility corporation is no longer called private on its suffix |
| Private called government: "Munish Sharma Govt Cont[ractor]"; wagon makers described as "Railway wagons manufacturing Industry" | 2 | a government contractor is private; makers for the railways are not the railways |
| TCS's Belgian subsidiary called Indian | 1 | a registry name inside a foreign company's name, with the filing's "International", is a foreign subsidiary |
| The company: "(unknown)" — BSE lists some filings twice, the second copy under the company's code minus 400000 with no name | 1 (25 companies, 84 orders, ₹2,748 Cr counted twice) | the copy is left out at ingestion; copies stored before are folded into the real company |
| The stage: firm orders worth ₹1,381 Cr staged as a rate contract (a framework agreement was signed with them); a Letter of Award staged L1 ("in continuation to our intimation … L-1 status") | 2 | a framework agreement next to firm orders with a value is not their stage; a clause that refers back to an earlier filing does not give this one's stage |
| The value: a loan-agreement row's "NA" taken as the order's value (Seamec, USD 16.72 million); "462 lakh units" of electricity read as ₹4.62 Cr (EMROCK) | 2 | the rows of SEBI's annexure for agreements are not order fields; a count in lakhs or crores of units, meters or tonnes is not money |
| The buyer: Gail Gas's orders credited to Adani Total Gas from a headline that also mentions Adani's LOI; one total for a GAIL order and an IOCL order credited to GAIL | 2 | the buyer named in the letter with the order's own value wins; one total for two buyers is a basket of both |

Also fixed: "Highest Bidder (H-1) Status" is a bid result, not a work order; a filing with an order the
company placed and one it received keeps each table's direction; names broken by the layout ("Governme nt",
"MinistryOfExternalAffairs"), an officer's designation shown as the buyer ("Executive Engineer, Public Works
Division, Nashik" is that division), "Navi Mumbai, Municipal Corporation" and descriptions in the buyer's place
("In the state of Telangana household").

Read again with m1.13 (the audited filings re-read in a copy of the cloud database, then resolved and
deduplicated as the cloud does), the 145 labelled orders give **0 silent errors** (95% upper bound 2.6%); one,
Desco's, is held for review. The 286 labels of the development corpus stay at 0 silent errors. Because the cloud
keeps documents for two days, each history run now downloads and reads again the filings of the days already
done, newest first, when the reading rules change (docs/GITHUB.md), so the fixes reach the whole history.

#### Held historical orders read again (m1.14)

In the cloud database on 18 Dec 2026, 3,836 historical orders were held for review. The commonest reasons: the
value's evidence too weak to publish (`value:level_E2`, 1,624), no value found (`value:missing`, 1,051), no buyer
named (`awarder:missing`, 1,001) and a consideration cell without an amount (`value:no_amount_in_consideration`,
889). 60 filings of the last group were downloaded and read by hand:

- **46 are held rightly.** The value is not given ("Not Applicable", "Confidential", "There is no change in the
  value as intimated in previous announcement"), is given only as a band (Cochin Shipyard's "Major order", ₹100
  to 250 Cr), grows with usage (Zaggle's card programmes), or no buyer is named.
- **13 now read right, and are verified**, each checked against its PDF:
  - the label names the currency and the cell holds a bare figure ("Order Value (Including GST) (Rs.):
    8,07,120.00", "… (in INR): 56,65,62,304"): Gabion (3), RailTel (3), Choice International;
  - the currency after the figure ("1,44,000 $." for Shelter Pharma's two orders from Sudan, "Approx. 2,21,000
    USD" for Kranti Industries); a dollar sign written after a figure is not a mis-printed rupee sign;
  - a unit glued to the currency ("Approx 850 MINR": KSB's ₹85 Cr from ONGC);
  - a space typed before the last group of digits ("36,57,29, 635/-": Innovision's ₹36.57 Cr from NHAI, which
    its words confirm);
  - a column of ":" between the labels and the values (Newgen's USD 5.64 million order from Ghana).
- **1 is now read as not an order**: Sandhar Technologies' power purchase agreement, in which it buys solar
  power from Clean Max (the annexure for agreements, not for orders).

A figure before a currency word is not always money, and the new rules leave alone: the currency of the next
figure ("in 2025 USD 5 million"), rates and prices ("3.51 INR/kWh", "500 USD per tonne"), years, figures under
₹1,000 and abbreviations that are seldom money after a figure ("SLR", "RM"). Read again with m1.14, the 145
history labels give 144 confirmed and **0 silent errors**, and the 286 development labels 286 confirmed and **0
silent errors**. Seven orders (GPT Infraprojects', Newgen's) moved from the second item of their filing to the
first, because the ":" column had made an empty first item, and were relabelled. The development labels caught
two slips of the new rules before they shipped, both fixed with a test: the repair of a letter split from its
word ("R eliance") had joined "A banking institution in India", a buyer described but not named, into a name
("Abanking institution"); and "USD 2345,208" in a headline had been read as USD 2,345 (a figure followed by
",208" is now not read at all).

### Fields outside the labels

The labels do not cover every field. The backstop is a diff of every field of every item between
two pipeline versions: it shows each change, and each change is checked by hand.

The diff from m1.7 to m1.8 showed that the recipient was wrong in 2 accepted items:

- JSW Infrastructure's recipient came from the letter's copy-to line ("India International
  Exchange (IFSC) Limited, Unit No. 101").
- Capacite had typed the awarder, CIDCO, into the row meant for the entity receiving the order.

Seven held items had wrong or redundant recipients too. m1.9 fixes them:

- a name stops at a legal form ("Limited", "LLP" …);
- "a subsidiary of X" counts only when X is the company itself;
- a recipient that repeats the awarder or the company is dropped.

The diff from m1.8 to m1.9 changed exactly those 9 recipients, plus the text of 2 held items whose
garbled awarder is now cut at the column length. The dashboard did not show the recipient until
m1.9; it now appears in the order detail as "Received by".

The diff from m1.9 to m1.10 changed what the live-run fixes meant to change, and one thing more: the
execution period of 7 items moved by a day. "To be completed by September, 2027" had ended on the
10th when the filing was read on 10 Dec, and on the 11th when it was read on 11 Dec, because the
date parser filled the missing day from the calendar. m1.11 makes such a deadline the last day of
its month, whatever day the filing is read. The diff from m1.10 to m1.11 changed only those 7
periods, one buyer's wording, and one review reason of an item that was held anyway.

## The whole corpus

**Filings.**

| Source | Filings | Days |
|---|---|---|
| BSE announcements, all categories | 22,536 | 34 calendar days, 8 Nov to 11 Dec |
| NSE daily announcement files | 31,152 | 22 trading days, 9 Nov to 10 Dec |
| NSE live feed | 1,847 | 8 and 11 Dec |

**Triage.** Each filing is sorted by its subject, before any document is fetched:

| Tier | Filings | What it holds |
|---|---|---|
| order | 933 | the exchanges' order subjects ("Bagging/Receiving of orders/contracts" and its XBRL copy) |
| hint | 221 | other subjects or headlines that mention an order |
| generic | 5,524 | uninformative subjects ("General Updates", "Press Release" …), where misfiled orders hide |
| skip | 48,857 | specific non-order topics: results, board meetings, trading windows … |

The 6,678 filings in the first three tiers are read:

- 3,596 had a document: 3,449 distinct files with 17,585 pages. Only 11 needed OCR on a page.
- 3,082 had none. All of them are lines from NSE's daily files, which never carry a document; they
  can only join an event as a listing.

**Decisions** on the 3,596 filings with a document:

| Decision | Filings |
|---|---|
| order | 524 |
| held for review | 135 |
| not an order | 2,937 |

The largest groups of non-orders are results (435), regulatory actions (197), other disclosures
(163), court orders (142) and completion certificates (95). Another 1,698 carried no sign of an
order at all.

**Order items.** These filings hold 714 order items, because one filing can announce several orders.

- 286 (40%) were accepted.
- 428 (60%) are held. An item can be held for several reasons:

| Reason | Items |
|---|---|
| no value found | 193 |
| no awarder found | 172 |
| value read only from the narrative, not corroborated (E2) | 162 |
| awarder read only from the narrative (E2) | 112 |
| order words, but no sign that the company received the order | 86 |
| an annexure "consideration" row without an amount | 79 |
| an annexure without order rows | 67 |

How the accepted items are backed:

| Value evidence | Awarder evidence | Items |
|---|---|---|
| E3: a labelled annexure field | E3 | 134 |
| E4: corroborated by an independent source | E3 | 75 |
| E4 | E4 | 46 |
| E3 | E4 | 31 |

By awarder: 147 domestic government, 1 government-linked, 69 domestic private, 44 domestic
unclassified, 21 international (3 government, 5 private, 13 unclassified) and 4 of unknown domicile.

**Events.** Deduplication turns the 714 items into 653 events:

- 602 come from one filing, 43 from two, 6 from three and 2 from four.
- 201 are on both exchanges; 111 of them have an XBRL copy.
- 435 are on BSE only.
- 17 are on NSE only, all from the two days with NSE's live feed (8 Dec: 8, 11 Dec: 9). All but 2 come
  from companies listed only on NSE. The other 2 (L&T and S. P. Apparels, both held for review) have
  no matching BSE filing.
- 249 events are accepted. The dashboard's default view shows 245 of them, because it leaves out
  orders between related parties.

**Exchange lag.** Only NSE's live feed gives a time, so the lag between the exchanges is known only
for 8 and 11 Dec. On those days 22 events were on both exchanges:

- NSE published first in 16 of them, and the median gap was 45 seconds;
- 13 were within a minute of each other, and 20 within an hour;
- the outlier is an XBRL copy filed 5.9 days after the PDF.

## Deduplication

The deduplication engine attaches a filing to another filing's event only by one of its rules, and
it records the rule and the features it used ("why merged" in the order detail). Every attachment it
made was checked by hand, and so was a sample of its matches in NSE's daily file.

**Merges: 61 of 61 right.** The engine attached 61 filings to another filing's event:

| Rule | Attachments | What it joins |
|---|---|---|
| same document | 36 | the same PDF filed twice: on both exchanges, or under two BSE subjects |
| XBRL copy | 10 | the XBRL filing of an order, up to 7 days after the PDF |
| press-release companion | 7 | a press release that repeats the order's value and awarder |
| XBRL parts | 4 | XBRL filings that list one by one the orders a filing gives as one total |
| same text | 2 | the same letter body in two different files |
| revision | 2 | a corrected or revised filing, which replaces the earlier one field by field |

41 of them were checked when the corpus ended on 8 Dec; the other 20 came with the live run and the
m1.10 rules, and were checked the same way. Each of the 61 is the same order as its event, or, for
the held filings that are not orders (a share swap, a power purchase agreement, an order-book
update), the same filing. With 61 of 61 right, the 95% interval for merge precision is 94.1–100%.

**The XBRL-parts rule.** Before m1.10, nothing matched a filing's total to its parts, so both were
counted. The rule joins a filing to 2–4 XBRL copies not matched to anything else, when their amounts
add up to the filing's amount to the precision it is stated in (at least 3 significant digits),
within 7 days, and when no other set of them adds up. It fired twice, both right:

- Vinyas, 11 Dec: "Domestic Customer ₹28.16 Cr" = Alpha-Elsec ₹22.09 Cr + L&T ₹6.07 Cr.
- Danish Power, 8 Dec: "Leading EPC Companies ₹41.94 Cr" = ₹29.10 Cr + ₹12.84 Cr.

The checks that needed the documents:

- ADMACH's press release came 26.5 hours after its purchase order. Its text names the same ₹1.74 Cr
  order for NDT equipment.
- ITI's XBRL copy reached NSE 5.9 days after the BSE filing, inside the 7-day window. The value and
  the awarder agree.
- EXPO's "Revised" filing changed only the subject line (₹4.01 Cr became ₹1.04 Cr) and carries the same
  PDF, so it joined as a twin. The order is held, because the PDF states no value.

**Missed merges: not measured, but probed.** Measuring them needs labelled pairs, and there are none
yet. A probe looked for likely misses: two events of one company within 72 hours, with values
within 1% or the same awarder and stage. On the final data it found 33 pairs; the probe is wide on
purpose, so it also catches different orders from one buyer.

- **16 pairs have both sides published, and all 16 are different orders.** Their values or buyers
  differ, or they are separate items of one filing: three SECI letters of award in one Oneindig
  filing, Kwick Forensic's three police orders, two Siyaram orders from one buyer on consecutive
  days, and Ecoboard's two orders of ₹9.90 Cr from two different companies. Kratikal's pair is two
  orders in one filing: USD 68,981 from a foreign utility, and ₹64 lakh from a bank.
- **In the other 17, at least one side is held for review.** They include the pairs that look like
  one order filed twice and not merged: an announcement and its press release, or a re-filing.
  Examples are Jyoti Structures' ₹272 Cr LOI (the awarder was misread in one copy), Man Industries,
  Aurionpro, Jupiter Wagons, and ADMACH's purchase order of 12 Nov with its press release of 14 Nov.

So no order is counted twice in the default view. A reviewer who accepts a held side links the two.

**NSE's daily file.** Before the live feed started on 8 Dec, NSE's only record of a filing is a line in
its daily announcements file. The line gives the subject and a description, but no document and no
time. Such a line is matched to an event by company and day, and by what the description says.

The audit found two defects in this matching, both fixed before the numbers below:

- NSE files the XBRL copy of an order as "Bagging/Receiving of orders/contracts (Sub-para 4-Para B)".
  Only "-XBRL" subjects were read as XBRL, so 285 such lines were taken for PDF filings.
- A results press release that mentioned the order book was matched to a joint-venture filing on
  company and day alone.

The rules now:

- give each line to one filing at most;
- let the events read from one filing share its copy;
- use a press-release title or a "General Updates" note only when it agrees with the order on value,
  awarder or wording;
- share bare "Bagging/Receiving" lines among a day's filings only when there are enough of them for
  every filing.

Every match that changed under the new rules was checked:

- 8 were dropped. 4 had been wrong, and 4 rested on nothing but company and day.
- 9 were added, and all 9 are right.

A fresh random sample of 40 of the 160 matches is all plausible (95% interval 91.2–100%). A match on a
bare order line still rests on company and day only, and the order detail says so.

### One order in several filings (order threads, d1.3)

Merging copies of one filing does not catch an order disclosed in several filings: the L1, the Letter of
Award, the contract, an award disclosed again "in continuation to our intimation dated …". In the cloud
database (Dec 2024 to Dec 2026), 334 pairs of verified orders of one company had the same value within 180
days; 76 of them had the same buyer and were both counted as inflow, ₹11,357 Cr in all. Many are real repeat
orders (a lab-grown diamond exporter's ₹14 Cr orders in January, April and June; recurring export orders),
so equal values alone never link (govorders/pipeline/lifecycle.py). With the rules of the guide (a stage
moving forward with the same buyer and value, a back-reference to the earlier filing's date, a "revised
announcement"), 89 threads link 95 filings: 77 by stage, 14 by back-reference, 4 as revised. 19 verified
filings (₹4,594 Cr) are no longer counted a second time, and 5 orders are marked cancelled by a later
filing (RailTel's cancelled work orders, a termination letter from the Sports Development Authority of
Tamil Nadu, Reliance cancelling a Vascon work order). The first 40 threads (by company) and all 5 cancellations were read: the
links are right; two same-day award filings that deduplication had kept apart are now counted once.

## Annual results (an order against revenue)

The size of an order against the company's revenue uses BSE's own results data (govorders/fundamentals.py), the
figures BSE's results pages show, which come from the XBRL each company files: consolidated and standalone, in ₹
million, one call per company and year. Checked on 19 Dec 2026, on a copy of the cloud database:

- **Ten minutes of fetching read 180 company-years of 88 companies**: 155 used (86%), 24 with nothing filed and 1
  that did not add up. The years with nothing filed are almost all companies listed in 2024–26 (BSE codes 544xxx
  and 545xxx): a year before the listing is in the prospectus, not filed with BSE, so those orders get no figure
  rather than a later year's. The one that did not add up is a finance company (no revenue from operations).
- **The figures agree with BSE's stock pages to the rupee.** BSE's stock page shows each company's latest
  standalone revenue in ₹ crore. All 33 companies stored with standalone figures agree with it, and for 15
  companies stored with consolidated figures the standalone figure fetched alongside agrees too (for example BEL
  ₹27,479.63 Cr standalone and ₹27,610.11 Cr consolidated for 2025-26). The consolidated figures' unit is read
  from their own header ("Amount (Rs. million)"); a header in another unit is converted, an unknown one gives no
  figure.
- **BSE's EPS rows are not used**: two calls for one company-year (Refex Industries, 2025-26) gave different
  EPS rows, while revenue, income and profit were the same both times.
- Data seen back to 2014-15 (standalone) and 2015-16 (consolidated), e.g. L&T's 2014-15 standalone revenue of
  ₹57,017 Cr.

## Financials and the order book

### Results PDFs (govorders/resultspdf.py)

Twelve results filings of six companies, the latest two each, were read on 21 Dec 2026:

| | |
|---|---|
| Companies | L&T, KEC International, G R Infraprojects, Loyal Equipments, Capacit'e Infraprojects, Shelter Pharma |
| Formats | ₹ crore and ₹ lakh; consolidated and standalone; first-quarter and half-year statements; text layers from scans |

**The last twelve months.**
- 6 of the 12 filings gave their TTM from the PDF: L&T Q2, KEC Q1 and Q2, G R Infra Q1 and Q2, Loyal Q1.
  - In each, the columns are the only combination giving BSE's four quarters' revenue to the rounding. A wrong
    combination within 0.03% (KEC: quarter + year − last year's quarter, ₹0.66 Cr off in ₹22,882 Cr) is not
    taken.
  - Every line BSE also has agreed with it: PBT, PAT, PBT before exceptional items, and finance costs and
    depreciation where BSE gives them.
  - Example: L&T's TTM revenue is ₹3,00,903.59 Cr against BSE's ₹3,00,903.54 Cr. Its owners' PAT is
    ₹17,865.66 Cr; owners plus minority equals the group's ₹20,894.88 Cr, which is BSE's net profit.
- The other 6 were correctly not read; nothing wrong was kept:
  - L&T's Q1 statements are images without text;
  - Loyal's Q2 half-year column is garbled ("3IJ77.74");
  - Capacit'e's scan has garbled figures ("6289340" among two-decimal figures);
  - Shelter is an SME with no text layer.
  - Where BSE has the four quarters (Loyal Q2, Capacit'e), the TTM is BSE's sum, labelled so.

**Balance sheets.** 5 of 7 found pass their identities, which are checked to the rounding:
- the 5: L&T consolidated; KEC consolidated and standalone; G R Infra standalone and consolidated;
- G R Infra's pass only after joining the figures its scan broke apart ("1 ,69,115.92");
- Capacit'e's two are refused: their totals do not add up (garbled figures);
- L&T's numbers: book value ₹1,13,028.85 Cr, borrowings ₹1,36,227.05 Cr, cash ₹22,433.78 Cr, total assets
  ₹4,84,727.31 Cr.

**Speed.** Pages are filtered with pdfium's fast text, then only statement pages are laid out. The slowest
filing (KEC's 9 MB scan) takes 10 s instead of 50 s.

**Out of sample: 94 companies**, the next ones in line (newest orders first), read on 21 Dec 2026 with the reader
as committed:

| | Companies |
|---|---|
| TTM from the results PDF, each line checked against BSE | 27 |
| TTM from BSE's four quarters (the PDF did not read) | 52 |
| Nothing yet: no four quarters on BSE (mostly half-yearly filers) | 15 |
| Balance sheet read and passing its identities | 16 |

- **Why PDFs do not read.**
  - 32 are scans whose text layer is missing or garbled: Bharat Electronics' letter-spaced "R e v e nu e",
    BHEL's "Partitul:111·s", figures broken over two lines. These need OCR of their own, the next step.
  - 14 have a garbled figure in a column the TTM needs: Welspun Corp's half-year revenue reads "7,92510".
  - 6 have no PDF on BSE.
- **The reader was fixed for what the first 33 showed.** Those fixes raised balance sheets from 1 in 33 to 16 in
  94:
  - balance sheets over two pages;
  - a stamp over "Total assets";
  - a column of serial numbers;
  - pages that state no unit (the results statement's is taken only if the totals fit);
  - "&" for "and";
  - a statement that does not say its basis, settled by which of BSE's figures its columns give.
- **Lines left out.** In 11 of the 27, PBT disagrees with BSE's figure. BSE's PBT for a group sometimes
  includes the share of associates; the line is left out and the rest stands.
- **Hand checks.** L&T's, KEC's, G R Infra's, DEE's and Pace Digitek's balance sheets were checked line by line
  against their statements. The others rest on their identities: total assets = total equity and liabilities,
  and capital + other equity = the owners' equity, to the rounding.

### Stated order books (govorders/orderbook.py)

- The stored filing texts of 583 filings mention an order book. With the final rules, 195 statements of 56
  companies are read.
- The first pass read 221, and checking them by hand found these wrong kinds, all now refused:
  - one customer's orders ("received a total order book of ₹493 Cr from GETCO");
  - a segment's book ("for this segment", "dci order book");
  - a subsidiary's book ("a Bluspring subsidiary STEAG India's order book");
  - new contracts ("strengthened its order book with ₹100 Cr");
  - a standalone figure beside the group's (SEPC).
- Of the 195, one known misreading remains: a subsidiary named only by its initials (Lloyds Engineering: "TI's
  confirmed order book"). Two companies state a sales "order book" (Niyogin's devices); it is their figure, but
  not an EPC book.
- Results releases add the large companies' books, which their order filings give only as bands. L&T's group
  order book: ₹7,78,954 Cr on 30 June 2026 and ₹8,53,514 Cr on 30 September 2026.
- A stated book is used only when dated within six months of the newest order day and between 0.05× and 25×
  the company's revenue.

**Not measured yet.**
- The hand audit of 30 companies' financials against their PDFs waits for the cloud runs to read them; it
  will be added here and as labels.
- How close an estimated book (disclosed orders only) comes to the company's own figure is not measured; the
  estimate is a floor.

## Other checks

- **PostgreSQL.** A copy of the database (at m1.7) was loaded into PostgreSQL 16. The API answered 270
  requests from it and from SQLite. All 270 answers matched, except one average that differed in
  the fifth decimal place.
- **Tests.** The test suite (418 tests) includes a regression test built from the real text of
  every defect above. At the time of the PostgreSQL check it passed on both databases.
- **The deployment, end to end.** The Docker Compose setup was run on a clean database on 11 Dec: a
  first start that fetched the company masters and two days of history (3,361 filings, 0 failures),
  a scheduled poll of both exchanges, and a restart. It also showed that BSE's API refuses Debian
  12's older TLS library, so the image is now based on Debian 13. Details are in
  [DEPLOY.md](DEPLOY.md#what-was-tested).

## What is not measured yet

These are the honest limits of the numbers above.

- **Recall is not measured.** The labels started from what the pipeline *accepted*. So they
  measure whether published orders are right, not whether every order was found. Two kinds of
  order are not counted:
  - orders filed under a subject the triage never looks at, with no order words in it;
  - orders that stay in the review queue.

  Measuring recall needs a random sample of *all* filings, each labelled "order" or "not an
  order" by hand. That is the next labelling task.
- **No labelled duplicate pairs yet.** The plan called for at least 300. Every merge was checked,
  and the probe above looked for missed ones, but neither is a labelled sample. So there is no
  measured recall for deduplication.
- **NSE is thin in the labels.**
  - NSE's documents (PDF and XBRL) are available only from the day the live feed started (8 Dec
    in this corpus).
  - NSE's daily files carry text without documents.
  - So most NSE copies join an event as a *listing*: matched on company, day and subject, with
    no value or awarder to compare.
- **Companies listed only on NSE are covered only from the live feed's first day.** Events are made
  from documents, and NSE's daily files carry none. So before 8 Dec, orders from companies not
  listed on BSE are missing from this corpus. A running worker reads NSE's live feed every few
  minutes, and on GitHub the feed is saved twice a day from 19 Dec 2026 (docs/GITHUB.md), so this gap
  closes going forward, but older history needs NSE's announcement API, which refuses this network.
- **Five weeks of filings.** All the labels come from November and December 2026. Formats from
  before the XBRL rule (July 2025), and older annexure layouts, are not covered.
- **Few scanned filings.** OCR ran on 11 documents in the corpus, so OCR accuracy has hardly been
  tested. The Docker image's OCR install step could not be run in the test network either.
  When OCR fails on a page that needs it (an interrupted or overloaded machine), the filing is not
  read from the remaining pages as if they were all of it:
  - A filing read before keeps its earlier reading, and a later run over its day reads it again.
  - A first reading is held for review (`filing:ocr_failed`), and a filing it would call "not an
    order" goes to the review queue. A later run over its day reads it again.

  This was added after a killed OCR process in a test re-read cost two hand-checked orders their
  value and buyer.
- **Classes are checked only where the label states them.** Shareholdings in the awarder
  registry are hand-entered with their sources. Entries not yet verified are shown as
  unverified in the dashboard, but nothing checks them automatically.
- **Some fields are outside the labels**, such as the recipient, the execution period and the
  sector and scheme tags. Only the version-to-version diff checks them.

## Reproducing

On the development database:

```bash
cd backend
uv run govorders extract --reprocess    # re-read every filing with the current pipeline
uv run govorders resolve
uv run govorders dedup                  # also refreshes tags, materiality and price reaction
uv run govorders eval --show-held
```

A fresh database needs the corpus first:

```bash
uv run govorders db upgrade
uv run govorders masters fetch
uv run govorders registry load
uv run govorders backfill --from 2026-11-08 --to 2026-12-11
```

The backfill downloads the filings, then extracts, resolves and deduplicates them. The README
lists its disk use and run time.
