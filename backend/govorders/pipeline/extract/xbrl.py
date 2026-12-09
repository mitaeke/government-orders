"""Parser for SEBI Reg 30 Para B (orders/contracts) XBRL instances (in-capmkt taxonomy).

XBRL is a corroborating source: it is typed by hand into the exchange form, so its facts
never override the PDF — mismatches go to review.  One instance may carry several orders;
facts are grouped per order by their context's dimension members.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from defusedxml import ElementTree as DET

XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://xbrl.org/2006/xbrldi}"

FIELD_MAP = {
    "NameOfTheEntityAwardingTheOrdersOrContracts": "awarder",
    "WhetherOrdersOrContractsIsAwardedByDomesticOrInternationalEntity": "domestic_intl",
    "WhetherTheCounterpartyIsIndianListedEntity": "counterparty_listed",
    "LEIOrCINOrRegistrationNumberOfTheCounterparty": "cin",
    "WhetherTheCounterpartyBelongsToGroupCompaniesOfAnyIndianListedEntity": "counterparty_in_listed_group",
    "NameOfTheListedEntityOfCounterpartyGroup": "counterparty_group_name",
    "NatureOfRelationshipOfCounterpartyToListedEntity": "counterparty_group_relation",
    "ISINOfTheListedEntityOfCounterpartyGroup": "counterparty_group_isin",
    "NSESymbolOfTheListedEntityOfCounterpartyGroup": "counterparty_group_symbol",
    "ScripCodeOfTheListedEntityOfCounterpartyGroup": "counterparty_group_scrip",
    "NameOfTheCountryInWhichCounterpartyIsExists": "country",
    "DateOfBaggingOrReceivingOfOrdersOrContracts": "order_date",
    "AmountOfTheOrdersOrContracts": "amount",
    "SignificantTermsAndConditionsOfOrdersOrContractsIsAwarded": "terms",
    "NatureOfOrdersOrContracts": "nature",
    "TimePeriodByWhichTheOrdersOrContractsIsToBeExecuted": "period",
    "BroadConsiderationForTheOrdersOrContracts": "consideration",
    "WhetherThePromoterOrPromoterGroupOrGroupCompaniesHaveAnyInterestInThat": "promoter_interest",
    "WhetherThePromoterOrPromoterGroupOrGroupCompaniesHaveAnyInterestInThatEntity": "promoter_interest",
    "WhetherTheOrderOrContractWouldFallWithinRelatedPartyTransactions": "related_party",
    "WhetherTheOrdersOrContractsIsOrdinaryCourseOfBusiness": "ordinary_course",
    "SubTypeOfEventAsPerRegulation30ParaBOfPartAOfScheduleIII": "subtype",
}
HEADER_MAP = {
    "NSESymbol": "nse_symbol", "NameOfTheCompany": "company_name", "ScripCode": "bse_scrip", "ISIN": "isin",
    "MSEISymbol": "msei_symbol", "TypeOfEventAsPerRegulation30ParaBOfPartAOfScheduleIII": "event_type",
    "TypeOfAnnouncementAsPerRegulation30ParaBOfPartAOfScheduleIII": "announcement_type",
    "DateOfOccurrenceOfEventOrInformation": "event_date", "TimeOfOccurrenceOfEventOrInformation": "event_time",
    "DateOfReport": "report_date",
    "WhetherEventOrInformationDisclosedIsAnOutcomeOfTheBoardMeeting": "board_outcome",
}
BOOL_FIELDS = {"counterparty_listed", "counterparty_in_listed_group", "promoter_interest", "related_party",
               "ordinary_course", "board_outcome"}


@dataclass
class XbrlFiling:
    header: dict = field(default_factory=dict)
    orders: list[dict] = field(default_factory=list)
    subtypes: list[str] = field(default_factory=list)
    is_orders_event: bool = False
    raw_fact_count: int = 0


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_order_xbrl(content: bytes) -> XbrlFiling:
    root = DET.fromstring(content)
    contexts: dict[str, tuple] = {}
    for ctx in root.iter(f"{XBRLI}context"):
        cid = ctx.get("id")
        members = []
        for em in ctx.iter(f"{XBRLDI}explicitMember"):
            members.append(("e", em.get("dimension", ""), (em.text or "").strip()))
        for tm in ctx.iter(f"{XBRLDI}typedMember"):
            val = "".join((c.text or "").strip() for c in tm)
            members.append(("t", tm.get("dimension", ""), val))
        contexts[cid] = tuple(members)
    out = XbrlFiling()
    groups: dict[tuple, dict] = defaultdict(dict)
    for el in root:
        tag = _local(el.tag)
        if tag in ("context", "unit", "schemaRef") or el.get("contextRef") is None:
            continue
        out.raw_fact_count += 1
        text = (el.text or "").strip()
        ctx_id = el.get("contextRef")
        if tag in HEADER_MAP:
            out.header[HEADER_MAP[tag]] = text
            continue
        fname = FIELD_MAP.get(tag)
        if fname is None:
            continue
        members = contexts.get(ctx_id, ())
        # order key: dimensions except the counterparty-group typed axis
        key = tuple(m for m in members if "CounterpartyGroupCompany" not in m[1] and "SubTypeOfEvent" not in m[1])
        if fname == "subtype":
            out.subtypes.append(text)
            continue
        val: object = text
        if fname in BOOL_FIELDS:
            val = {"true": True, "false": False}.get(text.lower())
        elif fname == "amount":
            try:
                val = int(float(text))
            except ValueError:
                val = None
        rec = groups[key]
        if fname.startswith("counterparty_group_") and fname in rec:
            rec[fname] = f"{rec[fname]}; {val}"
        else:
            rec[fname] = val
    orders = [g for k, g in groups.items() if g.get("awarder") or g.get("amount") is not None or g.get("nature")]
    # merge counterparty-group-only groups into their order (same order axis member)
    out.orders = orders
    et = (out.header.get("event_type") or "") + " " + " ".join(out.subtypes)
    out.is_orders_event = bool(re.search(r"order|contract", et, re.I))
    return out


_PLACEHOLDER_RE = re.compile(r"^(?:n\.?\s*a\.?|nil|none|null|-+|0|not\s+(?:applicable|available|disclosed)|confidential)$", re.I)
_CIN_FULL_RE = re.compile(r"[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}")


def counterparty_facts(order: dict) -> dict | None:
    """The XBRL counterparty facts that help classify an awarder named only by description: whether it is
    listed, the listed group it belongs to ("Holding Company: The TATA Power Company Limited") and a
    registration number that is not a CIN."""
    out: dict = {}
    for k in ("counterparty_listed", "counterparty_in_listed_group", "counterparty_group_name",
              "counterparty_group_relation", "counterparty_group_isin", "counterparty_group_symbol",
              "counterparty_group_scrip"):
        v = order.get(k)
        if v not in (None, "") and not (isinstance(v, str) and _PLACEHOLDER_RE.match(v.strip())):
            out[k.removeprefix("counterparty_")] = v
    raw = re.sub(r"\s+", " ", str(order.get("cin") or "")).strip()
    reg = raw.replace(" ", "")
    if reg and not _PLACEHOLDER_RE.match(raw) and not _CIN_FULL_RE.fullmatch(reg.upper()):
        out["registration"] = reg[:40]
    return out or None

