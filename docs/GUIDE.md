# The dashboard, tab by tab

This guide covers the dashboard at **https://mitaeke.github.io/government-orders/**. The local app is the
same, plus a review queue you can act on. For each tab it says three things:

- what the tab shows;
- which days it covers, and how far back it goes;
- every figure the dashboard works out itself.

The dashboard's own **Guide** tab says the same, and each tab has an **About this tab** panel under its title.

Everything else is as the companies filed it: values, dates, buyers and terms come from the filings. Open
any order to see the evidence for each field and links to the filings on BSE and NSE.

## When the data updates

| What | When | What it adds |
|---|---|---|
| Weekly update | Every Saturday at 08:50 IST. A Sunday run steps in if Saturday's did not happen. | Every BSE filing of the week, NSE's daily files, its live feed and the copies of that feed saved at 18:47 and 23:17 IST each day, then prices. |
| History walk | Every day at 16:10 IST, until it is complete (a 04:10 IST run makes up a day GitHub skipped). | About four hours' worth of BSE's archive per run, newest days first, back to 1 April 2015. |
| Financials | In the weekly update (20 minutes, the companies of new orders first) and in each history run, until every company with orders is read; then each company once its next quarter's results are due. | Each company's last twelve months and balance sheet from its latest results filing, and the order book it states there. |

The header shows the time of the last update and whether BSE and NSE answered.

## Fresh and historical: the two order tabs

- **Fresh orders** are those disclosed in the **90 days up to the newest order**. For example, if the newest
  order is from 15 December 2026, the window is 17 September to 15 December 2026.
- **Historical orders** are everything older than that window.
- The window is measured from the newest order's day, not from today. Each update moves it forward, so
  orders roll from Fresh into Historical on their own.
- No order appears on both tabs.

## The tabs

### Order book

The site opens here. Each listed company's order book is set against what the company earns and what the
market pays for it, on a trailing basis. It answers one question: **does the order book change the fate of
the company?**

- **Branches**, at the top as on every page:
  - **Government orders + schemes:** Indian governments, PSUs and companies at least 24% government-held, plus
    any order the filing ties to a government scheme or policy, whoever the buyer.
  - **Company orders:** everything else, including foreign buyers.
  - A branch lists the companies with orders in it and shows their new orders of that branch. The order book,
    the ratios and the verdict are always the whole company's.
- **The verdict** for each company:
  - **Yes: analyse further** (do the fundamental and technical work) when the order book is at least 1× the
    last twelve months' revenue **and** the forward P/E is at most half the trailing P/E.
  - **No: revisit later** otherwise.
  - **Not enough data** when an input is missing. It is never a guess.
  - Both thresholds can be moved; the table and the counts follow.
- **The table**, with each column sortable:
  - market cap, and revenue of the last twelve months;
  - the order book, stated by the company or estimated from its disclosed orders, and its new orders;
  - order book ÷ revenue, P/E, forward P/E, market cap ÷ PBT, EV ÷ EBITDA, P/B and forward P/B.
- **A company** opens the whiteboard's two analyses:
  - ① Its existing and new orders, by branch, against its revenue and market cap.
  - ② Its trailing multiples, each input dated, and a forward calculator: move the PAT margin and the years
    the order book runs.
  - The verdict with its two tests.
  - Its orders, split into new and earlier ones, each with what is left of it and its size against market
    cap, the last twelve months' revenue and the last full year's.
- **Period:** as of the newest order day.
  - Market caps are the latest close.
  - The last twelve months are the four quarters to the latest results filed.
  - The balance sheet is the latest half-year's (September or March).
  - Financials began to be read on 21 December 2026, a few hundred companies a day. Until every company is
    read, many show the last full year (marked **FY**) or nothing yet.
  - SME companies file half-yearly and show the last full year.

### Fresh orders

New order wins. Each order is counted once, even when it was filed on both exchanges and again as an XBRL form.

- **Sections:** the tabs across the top.
  - **Government:** central and state governments, PSUs, statutory bodies, and companies at least 24%
    government-owned.
  - **Other private.**
  - **International.**
  - **Mixed / unclassified.**
- **Tiles:** the disclosed value, the banded value (orders stated as a range or band), and the number of
  orders with no value. The three are never added together.
- **Charts:**
  - orders over time, by section;
  - the largest companies and awarders;
  - sectors, schemes and states.

  Click a bar to filter everything to it.
- **Filter bar:**
  - the dates inside the window (last 7 days, last 30 days, all 90 days, or your own);
  - order size (bands or a slider), stage, exchange and status;
  - sector, scheme and materiality;
  - the government-holding threshold, and whether to count LIC and bank stakes.
- **Orders table:** opens an order's filings, evidence and share-price reaction. It downloads as CSV or Excel.

**Period:** the fresh window.

- Live tracking began on **8 November 2026**: every BSE filing, NSE's live feed and NSE's daily files.
- The days before that come from BSE's archive, so until early February 2027 the start of the window
  has BSE filings only.

### Historical orders

Everything disclosed before the fresh window, back to the oldest day read from BSE's archive.

**Schemes since inception.** Each government scheme or mission in the scheme list has a row:

- its orders and the value disclosed;
- the companies that won them;
- the first order the data has;
- **the most recent order**, fresh or historical.

Kavach, Jal Jeevan Mission, Bharatmala, RDSS, PM-KUSUM, PM Surya Ghar, the India Semiconductor Mission and
PLI are among the 27 schemes. The table covers fresh and historical orders together, so a scheme with no
new order still shows its latest one. Click a scheme to list its orders. Click its latest order to open it.

Below that come the same charts, filters and orders table as on Fresh orders, over the historical period. The
tab opens on **the 12 months before the fresh window**. **All years** shows every year read so far, which loads
more data. A financial year or your own dates narrow it.

**Status:** this tab shows **verified orders and orders "read from text"** by default.

- Before 2023 most filings describe an order in a sentence ("…has received an order worth Rs 275 crore
  from South Central Railway") instead of the standard disclosure form.
- The parser can read such a sentence, but it cannot confirm the value or the buyer from a labelled field.
- Such orders are shown, marked **read from text**, and never counted as verified.
- Choose **Verified** in Status to see only checked orders.

**Period and how far back:**

- From the day before the fresh window back to the oldest day read so far.
- The history walk reads about four hours of BSE's archive each day, newest first, until it reaches
  **1 April 2015**. That is the start of FY 2015-16. SEBI's listing rules made order disclosures a defined
  category that December, and most of today's flagship schemes began around then.
- A full walk takes about 8–10 daily runs. Recent years have far more filings a day than older ones: a results-season week of 2026 takes about 7 minutes to read, a week of 2017 about 2.
- Schemes that began earlier (PMGSY 2000, the Ethanol Blended Petrol programme 2003, the Dedicated Freight
  Corridor 2006, BharatNet 2011…) start at the earliest order the data has.

**What history does not include:**

- **Orders filed only on NSE.** NSE keeps the text of past announcements, not their documents.
- **General updates.** History reads filings whose subject or headline names an order, not every general
  update. In the live data about 2% of orders came from general updates; reading them all would make the
  walk about ten times longer.

How much history yields, from a sample week of each year (verified / read from text / held):

| Year (sample week) | Verified | Read from text | Held |
|---|---|---|---|
| 2017 (12–20 Jun) | 0 | 1 | 8 |
| 2019 (9–13 Sep) | 1 | 4 | 13 |
| 2021 (15–19 Mar) | 2 | 1 | 20 |
| 2022 (22–26 Aug) | 2 | 3 | 11 |
| 2023 (11–15 Sep) | 11 | 3 | 20 |
| 2024 (14–18 Oct) | 17 | 4 | 36 |
| 2025 (16–20 Jun) | 22 | 1 | 22 |

From mid-2023 about a third to a half of a week's orders verify, because SEBI's standard disclosure form came
into use in July 2023. Before that, few verify (none to two a week in the sample): most are read from text or
held.

**How far to trust verified history:** a hand check of the first three weeks read (October–November 2026) found
9 errors in 129 verified orders (wrong value 3, an order the company placed 1, wrong buyer or section 5). All
nine are fixed, each with a test, but older filings have formats the rules have not been checked against.
Expect a few percent of verified historical orders to need correcting. Each order's evidence and filing links
are one click away (docs/EVALUATION.md has the details).

### Companies

Each listed company's order wins:

- **Orders:** how many.
- **Disclosed ₹ Cr:** exact and approximate values only.
- **Largest order vs market cap:** the company's biggest order as a share of its market cap. Below it are
  that market cap and the day it is as on (see Materiality below).
- **Mean reaction:** the average abnormal return from the news day to five sessions after (T0..T+5), over
  orders with a complete window. The count is in brackets.
- **Last order:** the date of the latest order.

Click a company for its price chart with each order marked. The panel also shows its latest market cap, with
the date and source, and its orders.

**Period:** choose **Fresh** (the default), **Historical** or **All time** at the top. The price chart shows
daily closes from 45 days before the fresh window to the newest day.

### Awarders

Who gives the orders: ministries, railway zones, state utilities, PSUs, and private and international buyers.

- Registered awarders show their parent (for example, a railway zone under the Ministry of Railways), their
  kind, and the government's holding with its source.
- Names the registry does not know are listed separately.
- Click an awarder for its orders and the companies that won them.

**Period:** Fresh (default), Historical or All time.

### Materiality & reaction

How big each order is against the company's market cap, and how the stock moved beyond the market on the news.

- **Scatter:** materiality against abnormal return, one dot per order.
- **Event study:** the average abnormal return day by day, from five sessions before the news to five after,
  by order size.
- **By materiality:** orders under 1%, 1–5%, 5–20% and 20% or more of market cap, with their average
  reactions. Click a row to filter every page to it.

**Period:** Fresh (default), Historical or All time.

**Data:** NSE's daily files. Nifty 500 is the market, and Nifty SME Emerge for SME stocks.

### Review queue

Everything the parser would not publish on its own:

- orders whose value or buyer could not be confirmed;
- possible duplicates;
- filings that may or may not be orders.

Each item says why it is held and shows the evidence. In the local app a reviewer can fix a field, accept, or
merge and split duplicates; the decisions survive reprocessing. The published copy is read-only.

**Period:** every date the data holds.

### Data health

What was fetched from BSE and NSE each day, what was read, how much is held, which days have market data, and
when each source last answered.

**Period:** the last 14, 45, 120 or 400 days, as chosen.

## Figures the dashboard works out

| Figure | How |
|---|---|
| **Order book: stated** | The company's own figure ("the order book stands at ₹5,574 crore as on 30 September 2026"), read from its filings and its results filings. It is taken only where "order book" leads straight to its amount. It is never a segment's, a subsidiary's or one buyer's book, one order's value, or an amount in another currency. Where a filing gives the group's figure, the company's own beside it is set aside. It is used when it is dated within six months of the newest order day and lies between 0.05× and 25× the company's revenue. |
| **Order book: estimated** | Used when no stated figure is. For each verified order counted as inflow: value × (1 − months since the order ÷ its execution period), at least 0. The period is the order's own, else the company's median, else 24 months (marked *assumed*). Banded and undisclosed values are left out, so the estimate is the least the book holds. |
| **New and existing orders** | With a stated book: existing is the stated figure; new is the orders after its date. Without one: new is the fresh window's orders (whole); existing is the estimate of the earlier ones. Order book = existing + new. |
| **The last twelve months (TTM)** | From the latest results PDF: year to date + last full year − last year's year to date (at the year's end, the year), consolidated when the company files group results. The columns must give BSE's own four quarters' revenue to the rounding. Each other line is kept only when it agrees with BSE's figure for it (PBT, PAT, finance costs, depreciation, within 0.5%) or with the statement's own sums. When the PDF has no readable text, BSE's four quarters are summed. SME companies and companies not read yet use the last full year, marked FY. PAT is the owners' share when the group has minority partners; otherwise it is marked "group". |
| **Balance sheet** | Book value (share capital + other equity), borrowings (non-current + current) and cash (cash and cash equivalents + other bank balances), from the latest statement of assets and liabilities. It is used only when total assets equal total equity and liabilities and capital + other equity is the owners' equity, to the rounding, in a unit BSE's figures confirm. |
| **Multiples** | P/E = market cap ÷ TTM PAT, which is also price ÷ EPS: the whiteboard's "does the price become EPS" and "does the market cap become PAT". Also market cap ÷ TTM PBT; EV ÷ EBITDA, where EV = market cap + borrowings − cash and EBITDA = profit before exceptional items and tax + finance costs + depreciation; and P/B = market cap ÷ book value. A loss leaves the ratio empty ("loss"). |
| **Forward and the verdict** | The order book's revenue a year = order book ÷ the years it runs (the orders' weighted remaining years, at least one; two for a stated book). Forward PAT = that × TTM PAT margin. Forward P/E = market cap ÷ forward PAT; forward P/B = market cap ÷ (book value + forward PAT). The verdict is **Yes** when the order book is at least 1× TTM revenue and the forward P/E is at most 50% of the trailing P/E, **No** otherwise, and **Not enough data** when an input is missing. The page can change the thresholds, the margin and the years; the stored figures use the defaults. |
| **Against TTM revenue** | Order value ÷ the revenue of the last four quarters whose results were out by the order's day × 100. A quarter counts from the day its results were filed (BSE's results listing), else from its deadline (45 days after the quarter, 60 after the year's last). |
| **Fresh / historical** | The fresh window is the 90 days up to the newest order's day. Orders before its first day are historical. Each update moves the window. |
| **One order, counted once** | Copies on BSE, NSE and their XBRL forms are merged by the filing's identity, its text, and a matching value, awarder and references. The order detail says which rule merged them. Uncertain pairs go to review instead of being merged. |
| **One order, several filings** | An order is often disclosed again: the L1, then the Letter of Award, then the contract; or the same award "in continuation to our intimation dated …", or a "revised announcement". Such filings are linked when the later moves the order forward with the same buyer and a value within 2% (inside 180 days), refers back to the earlier one's date with the same value, or calls itself revised (same buyer and value, within 30 days). The value counts as inflow once, on the earliest award that is not held; the others are marked **follow-up**, and the order detail says when the order was first disclosed. Equal values alone never link: repeat orders of the same size from the same buyer stay separate. A cancellation that names the order's buyer and value, or its date, marks the order **cancelled** and takes it out of inflow. |
| **Disclosed value** | The sum of exact, approximate and computed values in ₹ crore. **Bands and ranges** (L&T's "Significant ₹1,000–2,500 Cr") are shown as a separate low–high range. **Undisclosed** values are counted, never added. |
| **Foreign currency** | Converted at the European Central Bank's rate for the filing day. USD-pegged Gulf currencies use their peg. When the company states its own rupee figure, that is used instead. |
| **Size bands** | A band chip matches an order whose value, or any part of its range, falls in the band. "Midpoint" uses a range's middle instead. |
| **Section and government holding** | The awarder is matched to a registry of about 840 government bodies, PSUs and known buyers (with DRDO's laboratories and ISRO's centres), or classed by rules (ministries, officer titles, CIN codes, foreign suffixes). Where the registry does not decide, the filing's own words do: "a Government of Kerala undertaking", "(A Govt. of West Bengal Undertaking)", "a laboratory of the DRDO", "(Domestic-Private)". A name that only looks private is not called private: a state's name on a development, water, metro or utility corporation stays under Mixed unless the registry or the filing says more. A company is Government when governments and PSUs together hold at least 24%, which can be changed in the filter bar; 51% or more is always government. LIC, bank, insurer and mutual-fund stakes are left out unless you include them. The holding used is the one in force on the order's date. Names classed by rule carry an "inferred" mark. |
| **Verified / read from text / held** | **Verified:** the value and the awarder come from a labelled field (the disclosure form, the XBRL form or the exchange headline) and nothing contradicts them. **Read from text:** filed as an order, at an order-win stage, with a value, but the value or buyer comes only from the filing's sentences; shown marked. **Held:** anything else in doubt, such as conflicting amounts, a possible duplicate, a name that looks wrong, or no value. |
| **Materiality** | Order value ÷ the company's market cap at the **last close before the reaction day (T0)** × 100. See the market-cap sources below. |
| **Against revenue** | Order value ÷ the company's revenue from operations in its **last financial year whose results were due before the order** × 100: a year's results are due 60 days after it ends (SEBI's deadline; 31 July 2020 for 2019-20), so an order of 15 May 2026 is measured against 2024-25, one of 15 June 2026 against 2025-26. Never a later year. The group's revenue (consolidated) when the company files consolidated results, else its own (standalone); the order detail says which, and the year. The figures are BSE's own results data, from the XBRL the company filed, and are used only if they add up (revenue + other income = total income, within 0.5%; a twelve-month year). Banks and financial companies report income differently and get none, as do companies listed only on NSE. A large share of revenue does not mean that much revenue next year: orders are executed over months or years (the execution period, when the filing gives it, is next to it). |
| **Reaction day (T0)** | The day of the filing if it came out before the 15:30 IST close on a trading day; otherwise the next trading day. |
| **Abnormal return (AR)** | The stock's return (close ÷ previous close − 1, adjusted on ex-dates) minus the benchmark's: Nifty 500, or Nifty SME Emerge for SME stocks. Shown for T0 and T+1. |
| **CAR T0..T+5** | The abnormal returns of T0 to T+5 added up; "pending" until five sessions have passed. Windows with a corporate action or a one-day move above 35% are kept but flagged. |
| **Mean reaction** (Companies) | The average CAR over the company's orders with a complete window. |
| **Largest order vs market cap** (Companies) | The highest materiality among the company's orders, with that order's market cap and the day that market cap is as on. |
| **Volume ratio** | Volume on T0 ÷ the average volume of the 20 sessions before it. |
| **Stage and inflow** | Inflow: letters of award or intent, work and purchase orders, contracts, repeat orders, each order once (see One order, several filings). Shown but not counted as inflow: L1 and H1 bid results, MoUs, empanelments, rate contracts, order-book updates, terminations, and orders cancelled since. |
| **Sector and scheme tags** | Sectors are scored by keyword rules on the order's text, with the awarder's own sector as a prior. A scheme is tagged only when the filing names it. Launch years are from the schemes' own records. |

### Which market cap materiality uses

The first source that has a figure is used, and the date it is as on is always shown:

1. NSE's market-cap file for the last close before T0, or the latest one within the week before it.
2. NSE's close × the company's share count.
3. The BSE scrip master's market cap, scaled by the price change since the master's date.
4. The BSE scrip master's figure itself, as on the day the master was fetched.

If none of these is within 60 days of the news, the order gets **no materiality**. That is better than
comparing it with a market cap from years later, because share counts change with issues, splits and bonuses.

NSE's daily files carry market caps only from 2024, so most pre-2024 historical orders have a price reaction
but no materiality.

## Where things are

| | |
|---|---|
| The dashboard | https://mitaeke.github.io/government-orders/ |
| One-file copy, fresh orders only | The **Dashboard (latest)** release of the repository |
| How the scheduled runs work | [docs/GITHUB.md](GITHUB.md) |
| Running it yourself | [README.md](../README.md) |
