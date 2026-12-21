// What each tab shows, for which period, and every figure the dashboard works out itself. One source for the
// "About this tab" panels and the Guide tab (docs/GUIDE.md says the same for readers of the repository).
import type { Page } from "./router";

export interface TabGuide {
  page: Page;
  title: string;
  /** one line: what the tab is for */
  what: string;
  /** what you can do on it */
  features: string[];
  /** the dates it covers and how far back it goes */
  period: string[];
  /** figures this tab works out (see CALCULATIONS for the full list) */
  figures?: string[];
}

export const TAB_GUIDES: TabGuide[] = [
  {
    page: "orderbook",
    title: "Order book",
    what: "Each listed company's order book against what it earns and what the market pays for it, on a trailing basis, and the answer to “Does the order book change the fate of the company?”",
    features: [
      "Two branches at the top, as on every page: Government orders + schemes, and Company orders. A branch lists the companies with orders in it and shows their new orders of that branch; the order book, the ratios and the verdict are the whole company's.",
      "The verdict for each company: Yes (analyse further: do the fundamental and technical work) when the order book is at least 1× the last twelve months' revenue and the forward P/E is at most half the trailing P/E; No (revisit later) otherwise; Not enough data when an input is missing. Move the two thresholds to test other rules: the table and the counts follow.",
      "The table: market cap, the last twelve months' revenue, the order book (stated by the company, or estimated from its disclosed orders) and its new orders, the order book ÷ revenue, P/E, forward P/E, market cap ÷ PBT, EV ÷ EBITDA, P/B and forward P/B. Click a heading to sort, filter by verdict, find a company by name or code.",
      "Click a company for Analysis ① and ②: its existing and new orders by branch, its trailing multiples with every input dated, a forward calculator (move the margin and the years the book runs), the verdict with its two tests, and its orders split into new and earlier ones, each with what is left of it and its size against market cap and revenue.",
    ],
    period: [
      "As of the newest order day. Market caps are the latest close; the last twelve months are the four quarters to the latest results filed, read every week (the companies of new orders first); the balance sheet is the latest half-year's (September or March).",
      "New orders: those after the stated order book's date, or, when the book is estimated, the fresh window's (the 90 days to the newest order). Existing: the stated book, or what is left of the earlier orders.",
      "Financials began to be read on 21 December 2026, a few hundred companies a day: until every company is read, many show the last full year (marked FY) or no results yet. SME companies file half-yearly and show the last full year.",
    ],
    figures: ["Order book (stated or estimated)", "The last twelve months (TTM)", "Multiples", "Forward and the verdict"],
  },
  {
    page: "dashboard",
    title: "New orders",
    what: "New order wins: every order disclosed in the fresh window, counted once even when it was filed on both exchanges and again as an XBRL form.",
    features: [
      "Two branches at the top: Government orders + schemes (Indian governments, PSUs and companies at least 24% government-held, plus any order the filing ties to a government scheme or policy, whoever the buyer) and Company orders (everything else: Indian private buyers and all foreign buyers, foreign governments too). “Both” shows all.",
      "Section tabs inside the branch: Government (governments, PSUs, statutory bodies, and companies at least 24% government-owned), Other private, International, and Mixed / unclassified.",
      "Headline tiles: the disclosed value, the banded value (orders stated as a range or band) and the count of orders with no value, never added together.",
      "Charts: orders over time, by section, the largest companies and awarders, sectors, schemes and states; click a bar to filter everything to it.",
      "Filter bar: dates, order size (bands or a slider), stage, exchange, status, sector, scheme, materiality, and the government-holding threshold.",
      "The orders table: click an order for its filings on BSE and NSE, the evidence for every field, why copies were merged, and the share-price reaction. Download it as CSV or Excel.",
    ],
    period: [
      "The fresh window: the 90 days of filings up to the newest order. It rolls forward with every update, and orders older than the window move to Historical orders by themselves.",
      "Date buttons narrow it further (last 7 or 30 days, or your own dates inside the window).",
      "Live tracking (every BSE filing, NSE's daily files and live feed) began on 8 November 2026; days before that come from BSE's archive (see Historical orders), so until early February 2027 the start of the window has BSE filings only.",
      "NSE's live feed holds only the current day and is where NSE links its documents, so it is saved twice a day (18:47 and 23:17 IST) from 19 December 2026 and read by the weekly update: orders of companies listed only on NSE are read from their documents too. Before that, most of them were seen in NSE's daily list only, without a document.",
    ],
    figures: ["Disclosed value and bands", "Section and government holding", "Size bands", "Materiality (filter)", "Against revenue", "Worth checking"],
  },
  {
    page: "history",
    title: "Earlier orders",
    what: "Orders disclosed before the fresh window, back to the oldest day read from BSE's archive, with every scheme's orders since it began.",
    features: [
      "Schemes since inception: for each government scheme or mission (Kavach, Jal Jeevan Mission, India Semiconductor Mission…), its orders, the value disclosed, the companies, the first order the data has and the most recent one, fresh or historical. Click a scheme to see its orders.",
      "The same charts, filters and orders table as Fresh orders, over the historical period. It opens on the 12 months before the fresh window; “All years” shows every year read so far (it loads more data), and a financial year or your own dates narrow it.",
      "Status: verified orders, plus orders read from the filing's sentences (marked “read from text”). Before 2023 most filings describe an order in a sentence rather than the standard form, so their value or buyer cannot be confirmed from a labelled field; they are shown, marked, and never counted as verified. Choose “Verified” to see only checked orders.",
    ],
    period: [
      "From the day before the fresh window back to the oldest day read so far. A scheduled run reads about four hours of BSE's archive each day, newest days first, until it reaches 1 April 2015 (the start of FY 2015-16, when SEBI's listing rules made order disclosures a defined category; most current schemes began around then).",
      "For schemes that began earlier (PMGSY 2000, the Ethanol Blended Petrol programme 2003, the Dedicated Freight Corridor 2006, BharatNet 2011…), the table starts at the earliest order the data has.",
      "History is read from BSE only: NSE keeps the text of past announcements but not their documents, so an order filed only on NSE is not in it. Filings whose subject or headline names an order are read; general updates are not (in the live data about 2% of orders came from those).",
      "How far to trust it: a hand check of the first three weeks read found 9 errors in 129 verified orders, all since fixed; older filings have formats the rules have not been checked against, so expect a few percent of verified historical orders to need correcting. Open an order for its evidence and filings.",
    ],
    figures: ["Verified, read from text, held", "One order, several filings", "Disclosed value and bands", "Scheme tags"],
  },
  {
    page: "companies",
    title: "Companies",
    what: "Each listed company's order wins: how many, how much disclosed, its largest order against its market cap, and how its stock reacted.",
    features: [
      "Sort by disclosed value, number of orders or the latest order; the section switch and the filters apply.",
      "Largest order vs market cap: the company's biggest order as a share of its market cap at the last close before that order's news; below it, that market cap and the day it is as on.",
      "Mean reaction: the average abnormal return from the news day to five sessions after (T0..T+5), over orders with a complete window; the count is in brackets.",
      "Click a company for its price chart with each order marked, its latest market cap (with its date and source) and its orders.",
    ],
    period: [
      "Choose the period at the top: Fresh (the 90-day window, the default), Historical, or All time.",
      "The price chart shows daily closes from 45 days before the fresh window to the newest day.",
    ],
    figures: ["Materiality", "Abnormal return and mean reaction", "Market cap and its date"],
  },
  {
    page: "awarders",
    title: "Awarders",
    what: "Who gives the orders: ministries, railways, state utilities, PSUs, private and international buyers, grouped by the awarder registry.",
    features: [
      "Registered awarders with their parent (a railway zone under the Ministry of Railways), their kind, and the government's holding with its source; names the registry does not know are listed separately.",
      "Click an awarder for its orders and the companies that won them.",
    ],
    period: ["Choose the period at the top: Fresh (default), Historical, or All time."],
    figures: ["Section and government holding"],
  },
  {
    page: "reaction",
    title: "Materiality and price reaction",
    what: "How big each order is against the company's market cap, and how the stock moved beyond the market when the news came out.",
    features: [
      "Scatter of every order with a reaction: materiality against the abnormal return; click a dot to open the order.",
      "Event study: the average abnormal return day by day from five sessions before the news to five after, by order size.",
      "By materiality: orders under 1%, 1–5%, 5–20% and 20% or more of market cap, with their average reactions; click a row to filter every page to it.",
    ],
    period: ["Choose the period at the top: Fresh (default), Historical, or All time.", "Price data: NSE's daily files (Nifty 500 as the market, Nifty SME Emerge for SME stocks)."],
    figures: ["Materiality", "Reaction day (T0)", "Abnormal return and mean reaction", "Volume ratio"],
  },
  {
    page: "review",
    title: "Review queue",
    what: "Everything the parser would not publish on its own: orders whose value or buyer could not be confirmed, possible duplicates, and filings that may or may not be orders.",
    features: [
      "Each item shows why it is held (for example: value read from prose only, several amounts, awarder name looks wrong) with the filing's evidence.",
      "In the local app a reviewer can fix a field, accept, merge or split duplicates; decisions survive reprocessing. The published copy is read-only.",
    ],
    period: ["All dates the data holds, fresh and historical."],
  },
  {
    page: "health",
    title: "Data health",
    what: "Is the pipeline working: what was fetched from BSE and NSE each day, what was read, and how much is held.",
    features: ["Daily counts of filings captured, documents read, orders found and held, market-data days loaded, and the last time each source answered."],
    period: ["The last 14, 45, 120 or 400 days, as chosen."],
  },
  {
    page: "guide",
    title: "Guide",
    what: "This page: what every tab covers and how every figure is worked out.",
    features: [],
    period: [],
  },
];

export interface Calculation {
  name: string;
  how: string;
}

/** Every figure the dashboard works out itself (nothing else is computed: values, dates and names are as filed). */
export const CALCULATIONS: Calculation[] = [
  {
    name: "Order book (stated or estimated)",
    how: "Stated: the company's own figure (“the order book stands at ₹5,574 crore as on 30 September 2026”), read from its filings and its results filings only where “order book” leads straight to its amount; never a segment's, a subsidiary's or one buyer's book, one order's value or another currency, and used when dated within six months of the newest order day. Estimated otherwise: for each verified order counted as inflow, value × (1 − months since the order ÷ its execution period), at least 0; the period is the order's own, else the company's median, else 24 months (marked assumed). An estimate counts disclosed orders only (banded and undisclosed values are left out), so it is the least the book holds. New orders: after the stated book's date, or in the fresh window; Existing: the stated book, or the estimate of the earlier orders. Government branch: a government buyer (24% rule) or a government scheme; Company: the rest.",
  },
  {
    name: "The last twelve months (TTM)",
    how: "From the company's latest results PDF: year to date + last full year − last year's year to date (at the year's end, the year), consolidated when it files them. The columns are the one combination whose revenue gives BSE's four latest quarters to the rounding, and every other line is kept only when it agrees with BSE's own figure or the statement's own sums. When the PDF does not read (a scan without text), BSE's four quarters summed; for SME companies (half-yearly) and companies not read yet, the last full year, marked FY. PAT is the owners' share when the group has minority partners (else marked “group”). Book value, borrowings and cash come from the latest balance sheet, used only when total assets equal total equity and liabilities and capital + other equity is the owners' equity.",
  },
  {
    name: "Multiples",
    how: "P/E = market cap ÷ TTM PAT (the same as price ÷ EPS: the whiteboard's “does the price become EPS” and “does the market cap become PAT”). Market cap ÷ TTM PBT. EV ÷ EBITDA, where EV = market cap + borrowings − cash and EBITDA = profit before exceptional items and tax + finance costs + depreciation. P/B = market cap ÷ book value. A loss leaves the ratio empty (“loss”).",
  },
  {
    name: "Forward and the verdict",
    how: "The order book's revenue a year = order book ÷ the years it runs (the orders' weighted remaining years, at least one; two for a stated book, whose run the orders do not tell). Forward PAT = that × the TTM PAT margin; forward P/E = market cap ÷ forward PAT; forward P/B = market cap ÷ (book value + forward PAT). The verdict “Does the order book change the fate of the company?”: Yes when the order book is at least 1× TTM revenue and the forward P/E is at most 50% of the trailing P/E; No otherwise; Not enough data when an input is missing. The thresholds, the margin and the years can be changed on the page; the stored figures use the defaults.",
  },
  {
    name: "Fresh and historical",
    how: "The fresh window is the 90 days up to the newest order's day (now and then the newest day with an order, not today). Orders before its first day are historical. Each update moves the window, so orders roll from Fresh into Historical by themselves.",
  },
  {
    name: "One order, counted once",
    how: "An order filed on BSE and NSE, and again as an XBRL form, is merged into one by its filings' identity, text and matching value, awarder and references; the order detail says which rule merged them. Possible duplicates that are not certain are held for review rather than merged.",
  },
  {
    name: "Disclosed value and bands",
    how: "Values are as the company states them, converted to ₹ crore. The disclosed total adds exact, approximate and computed values only. Orders stated as a range or band (L&T's “Significant ₹1,000–2,500 Cr”) are shown as a separate low–high range, and orders without a value are counted, never added in.",
  },
  {
    name: "Foreign currency",
    how: "Converted to rupees at the European Central Bank's rate for the filing day (USD-pegged Gulf currencies at their peg), or the company's own rupee figure when it states one.",
  },
  {
    name: "Size bands",
    how: "The size chips (under ₹10 Cr … over ₹5,000 Cr) match an order whose value, or any part of its range, falls in the band (overlap); “midpoint” uses a range's middle instead.",
  },
  {
    name: "Section and government holding",
    how: "The awarder is matched to a registry of about 840 government bodies, PSUs and known buyers (with their aliases and parents, DRDO's laboratories and ISRO's centres), or classed by rules (ministries, departments, officer titles, CIN codes, foreign suffixes). Where the registry does not decide, the filing's own words do: “a Government of Kerala undertaking”, “a laboratory of the DRDO”, “(Domestic-Private)”. A name that only looks private (a state's name on a development, water, metro or utility corporation) stays under Mixed rather than being called private. A company counts as Government when governments and PSUs together hold at least 24% (set in the filter bar; 51% or more is always government); holdings of LIC, banks, insurers and mutual funds are left out unless you include them. The holding is the one in force on the order's date. Names classed by rule rather than the registry carry an “inferred” mark.",
  },
  {
    name: "One order, several filings",
    how: "An order is often disclosed again: the L1, then the Letter of Award, then the contract; or the same award “in continuation to our intimation dated …”, or a “revised announcement”. Such filings are linked when the later moves the order forward with the same buyer and a value within 2% (inside 180 days), refers back to the earlier one's date with the same value, or calls itself revised. The value counts as inflow once, on the earliest award that is not held; the others are marked “follow-up”, and the order shows when it was first disclosed. Equal values alone never link: repeat orders of the same size stay separate. A cancellation that names the order's buyer and value, or its date, marks it “cancelled” and takes it out of inflow.",
  },
  {
    name: "Verified, read from text, held",
    how: "An order is verified when its value and its awarder come from a labelled field (the disclosure form, the XBRL form or the exchange's headline) and nothing contradicts them. “Read from text” means the filing was filed as an order and states a value, but the value or the buyer comes only from its sentences; such orders are shown marked, and only where you ask for them. Anything else in doubt is held for review.",
  },
  {
    name: "Materiality",
    how: "Order value ÷ the company's market cap at the last close before the market could react (T0) × 100. The market cap comes from NSE's market-cap file of that day; else the close × the share count; else the BSE scrip master's figure scaled by the price change; and only as a last resort the scrip master's figure itself. Each is shown with the day it is as on. A share count or figure dated more than 60 days from the news is not used, so an old order gets no materiality rather than one against today's market cap (NSE's daily files carry market caps only from 2024).",
  },
  {
    name: "Worth checking",
    how: "Facts about an order that call for a closer look, stated as facts and never as accusations: the order is at least twice the company's revenue in the year it is measured against; the filing does not name the buyer, say what kind of buyer it is, or where it is; the stock beat the market by 20% or more in the ten sessions before the news; five or more orders in 30 days that together come to at least a year's revenue; an SME company's first order from abroad in the data. Beside them, the order against the company's own record: × its median order of the three years before (with at least three), the largest since when, and its number among the buyer's orders to the company.",
  },
  {
    name: "Against revenue",
    how: "Order value ÷ the company's revenue from operations in its last financial year whose results were due before the order × 100. A year's results are due 60 days after it ends (SEBI's deadline; 31 July 2020 for 2019-20), so an order of 15 May 2026 is measured against 2024-25 and one of 15 June 2026 against 2025-26, never a later year. The group's revenue (consolidated) when the company files consolidated results, else its own (standalone); the order shows which, and the year. The figures are BSE's own results data, from the XBRL the company filed, used only if they add up (revenue + other income = total income, a twelve-month year). Banks, financial companies and companies listed only on NSE have none. A large share of a year's revenue is not that much revenue next year: orders are executed over months or years.",
  },
  {
    name: "Reaction day (T0)",
    how: "The session in which the market could first react: the day of the filing if it came out before the 15:30 IST close on a trading day, otherwise the next trading day.",
  },
  {
    name: "Abnormal return and mean reaction",
    how: "A day's return is close ÷ previous close − 1 (the exchange's own previous close, adjusted on ex-dates). Abnormal return = the stock's return − the benchmark's (Nifty 500, or Nifty SME Emerge for SME stocks). Shown for T0, T+1 and added up over T0..T+5 (CAR); “pending” until five sessions have passed. Mean reaction is the average CAR over orders with a complete window. Windows with a corporate action or a one-day move above 35% are kept but flagged.",
  },
  {
    name: "Volume ratio",
    how: "The volume traded on T0 ÷ the average volume of the 20 sessions before it.",
  },
  {
    name: "Stage and order inflow",
    how: "Letters of award or intent, work and purchase orders, contracts and repeat orders are inflow. L1 (lowest bidder), MoUs, empanelments, rate contracts, order-book updates and terminations are shown but not counted as inflow unless you choose “All stages”.",
  },
  {
    name: "Sector and scheme tags",
    how: "Sectors are scored by keyword rules on the order's nature, headline, awarder and letter text, with the awarder's own sector as a prior. A scheme is tagged only when the filing names it (for example “Jal Jeevan Mission”, “Kavach”, “India Semiconductor Mission”); its launch year is from the scheme's own records.",
  },
];

export function guideFor(page: Page): TabGuide | undefined {
  return TAB_GUIDES.find((g) => g.page === page);
}
