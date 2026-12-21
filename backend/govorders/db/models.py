"""Database schema.

Money: INR values are stored as whole rupees in BIGINT columns (``*_inr_*``); the stated
amount is kept verbatim as a decimal string with its currency.  Ranges and bands use
``value_inr_min``/``value_inr_max`` (``max`` NULL = open-ended); ``value_inr_sort`` is the
point value, the midpoint of a closed range, or the lower bound of an open one.

Times: aware datetimes, stored as naive UTC (:class:`UTCDateTime`); ``ist_date`` is the
dissemination date in India Standard Time, which is what users filter on.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from govorders.db.base import Base, ClippedString, UTCDateTime

# None is stored as SQL NULL, never as JSON null, on every database: SQL filters such as IS NULL then
# mean the same on SQLite and Postgres (and a copy between them keeps the distinction)
JsonValue = JSON(none_as_null=True)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=func.now(), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


# ---------------------------------------------------------------------------------------------
# Companies (the listed entities that disclose orders)
# ---------------------------------------------------------------------------------------------
class Company(TimestampMixin, Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(ClippedString(300))
    bse_scrip: Mapped[int | None] = mapped_column(Integer, unique=True, index=True)
    bse_symbol: Mapped[str | None] = mapped_column(String(40))
    nse_symbol: Mapped[str | None] = mapped_column(String(40), unique=True, index=True)
    isin: Mapped[str | None] = mapped_column(String(12), index=True)
    is_sme: Mapped[bool] = mapped_column(Boolean, default=False)
    industry: Mapped[str | None] = mapped_column(String(200))
    bse_group: Mapped[str | None] = mapped_column(String(8))
    mcap_cr: Mapped[float | None] = mapped_column(Float)  # latest market cap (₹ crore), scrip master
    mcap_as_of: Mapped[date | None] = mapped_column(Date)
    name_norm: Mapped[str | None] = mapped_column(String(300), index=True)
    source: Mapped[str] = mapped_column(String(40), default="master")  # master | announcement | xbrl
    # active | suspended | delisted (BSE's scrip master; listed on NSE counts as active); None: not in a master
    listing_status: Mapped[str | None] = mapped_column(String(16))
    fy_end_month: Mapped[int | None] = mapped_column(Integer)  # the month its financial year ends (3: March)

    isins: Mapped[list[CompanyIsin]] = relationship(back_populates="company", cascade="all, delete-orphan")


class CompanyIsin(Base):
    __tablename__ = "company_isins"
    __table_args__ = (UniqueConstraint("company_id", "isin"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    isin: Mapped[str] = mapped_column(String(12), index=True)
    first_seen: Mapped[date | None] = mapped_column(Date)
    last_seen: Mapped[date | None] = mapped_column(Date)

    company: Mapped[Company] = relationship(back_populates="isins")


# ---------------------------------------------------------------------------------------------
# Announcements and documents
# ---------------------------------------------------------------------------------------------
class Document(TimestampMixin, Base):
    """A distinct attachment (content-addressed).  The same file filed on BSE and NSE is one row."""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    ext: Mapped[str] = mapped_column(String(8))
    size: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(300))  # relative to the corpus root
    n_pages: Mapped[int | None] = mapped_column(Integer)
    quality: Mapped[float | None] = mapped_column(Float)
    ocr_pages: Mapped[list | None] = mapped_column(JsonValue)
    text_hash: Mapped[str | None] = mapped_column(String(64), index=True)  # normalised body text
    body_text: Mapped[str | None] = mapped_column(Text)  # normalised body (addressee/letterhead removed)
    warnings: Mapped[list | None] = mapped_column(JsonValue)
    error: Mapped[str | None] = mapped_column(Text)
    version: Mapped[str | None] = mapped_column(String(40))


class Announcement(TimestampMixin, Base):
    __tablename__ = "announcements"
    __table_args__ = (
        UniqueConstraint("exchange", "exch_id"),
        Index("ix_ann_company_time", "company_id", "disseminated_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    exchange: Mapped[str] = mapped_column(String(4))  # BSE | NSE
    source: Mapped[str] = mapped_column(String(16))  # bse_api | bse_rss | nse_rss | nse_pr | nse_api
    exch_id: Mapped[str] = mapped_column(String(160))
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), index=True)
    company_name: Mapped[str] = mapped_column(ClippedString(300))  # as filed
    scrip: Mapped[str | None] = mapped_column(String(40))  # BSE scrip code / NSE symbol as filed
    subject: Mapped[str] = mapped_column(Text, default="")
    headline: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str | None] = mapped_column(ClippedString(300))
    subcategory: Mapped[str | None] = mapped_column(ClippedString(300))  # BSE names run to 191 characters
    disseminated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ist_date: Mapped[date] = mapped_column(Date, index=True)
    attachment_url: Mapped[str | None] = mapped_column(String(500))
    attachment_kind: Mapped[str | None] = mapped_column(String(8))  # pdf | xbrl | other
    is_xbrl: Mapped[bool] = mapped_column(Boolean, default=False)
    tier: Mapped[str] = mapped_column(String(12), index=True)  # triage tier
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), index=True)
    raw: Mapped[dict | None] = mapped_column(JsonValue)

    # pipeline result for the filing as a whole
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)  # new|processed|skipped|error
    decision: Mapped[str | None] = mapped_column(String(16), index=True)  # order | not_order | review
    decision_kind: Mapped[str | None] = mapped_column(String(60))
    stage: Mapped[str | None] = mapped_column(String(24))
    direction: Mapped[str | None] = mapped_column(String(16))
    decision_reasons: Mapped[list | None] = mapped_column(JsonValue)
    pipeline_version: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[str | None] = mapped_column(Text)

    company: Mapped[Company | None] = relationship()
    document: Mapped[Document | None] = relationship()
    items: Mapped[list[OrderItem]] = relationship(back_populates="announcement", cascade="all, delete-orphan",
                                                  order_by="OrderItem.item_index")


# ---------------------------------------------------------------------------------------------
# Awarders (who gave the order) and their ownership
# ---------------------------------------------------------------------------------------------
class Awarder(TimestampMixin, Base):
    __tablename__ = "awarders"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120), unique=True)  # registry slug
    name: Mapped[str] = mapped_column(String(300))
    short_name: Mapped[str | None] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(40))  # central_govt | ministry | department | statutory | cpse | ...
    domicile: Mapped[str] = mapped_column(String(16), default="DOMESTIC")  # DOMESTIC | INTERNATIONAL
    ownership: Mapped[str] = mapped_column(String(16))  # GOVERNMENT | GOVT_LINKED | PRIVATE | UNKNOWN (as of today)
    subclass: Mapped[str | None] = mapped_column(String(40))
    state: Mapped[str | None] = mapped_column(String(60))
    country: Mapped[str | None] = mapped_column(String(60))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("awarders.id"))
    cin: Mapped[str | None] = mapped_column(String(25))
    sector: Mapped[str | None] = mapped_column(String(60))
    notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="registry")  # registry | review
    verified: Mapped[bool] = mapped_column(Boolean, default=False)

    parent: Mapped[Awarder | None] = relationship(remote_side=[id])
    aliases: Mapped[list[AwarderAlias]] = relationship(back_populates="awarder", cascade="all, delete-orphan")
    shareholdings: Mapped[list[AwarderShareholding]] = relationship(
        back_populates="awarder", cascade="all, delete-orphan", foreign_keys="AwarderShareholding.awarder_id"
    )


class AwarderAlias(Base):
    __tablename__ = "awarder_aliases"
    __table_args__ = (UniqueConstraint("awarder_id", "alias_norm"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    awarder_id: Mapped[int] = mapped_column(ForeignKey("awarders.id", ondelete="CASCADE"), index=True)
    alias: Mapped[str] = mapped_column(String(300))
    alias_norm: Mapped[str] = mapped_column(String(300), index=True)
    is_acronym: Mapped[bool] = mapped_column(Boolean, default=False)

    awarder: Mapped[Awarder] = relationship(back_populates="aliases")


class AwarderShareholding(Base):
    """An effective-dated shareholding in an awarder (who holds what share, from when to when)."""

    __tablename__ = "awarder_shareholdings"

    id: Mapped[int] = mapped_column(primary_key=True)
    awarder_id: Mapped[int] = mapped_column(ForeignKey("awarders.id", ondelete="CASCADE"), index=True)
    holder_name: Mapped[str] = mapped_column(String(300))
    holder_awarder_id: Mapped[int | None] = mapped_column(ForeignKey("awarders.id"))
    # central_govt | state_govt | govt_entity | fi_portfolio | foreign_sovereign | private
    holder_kind: Mapped[str] = mapped_column(String(24))
    pct: Mapped[float] = mapped_column(Float)
    effective_from: Mapped[date | None] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str | None] = mapped_column(Text)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)

    awarder: Mapped[Awarder] = relationship(back_populates="shareholdings", foreign_keys=[awarder_id])


# ---------------------------------------------------------------------------------------------
# Extracted order items (one per order in a filing) and deduplicated order events
# ---------------------------------------------------------------------------------------------
class ValueColumns:
    # exact|approx|range|band|upto|over|computed|undisclosed
    value_basis: Mapped[str | None] = mapped_column(String(16))
    currency: Mapped[str | None] = mapped_column(String(3))
    amount: Mapped[str | None] = mapped_column(String(40))  # as stated, in currency units (low end of ranges)
    amount_high: Mapped[str | None] = mapped_column(String(40))
    amount_inr_stated: Mapped[str | None] = mapped_column(String(40))
    gst: Mapped[str | None] = mapped_column(String(8))  # incl | excl | plus | None
    band: Mapped[str | None] = mapped_column(String(40))
    undisclosed_reason: Mapped[str | None] = mapped_column(Text)
    value_inr_min: Mapped[int | None] = mapped_column(BigInteger)
    value_inr_max: Mapped[int | None] = mapped_column(BigInteger)
    value_inr_sort: Mapped[int | None] = mapped_column(BigInteger, index=True)
    fx_rate: Mapped[float | None] = mapped_column(Float)
    value_level: Mapped[int | None] = mapped_column(Integer)
    value_source: Mapped[str | None] = mapped_column(String(16))


class ClassColumns:
    awarder_name: Mapped[str | None] = mapped_column(ClippedString(300))
    awarder_unit: Mapped[str | None] = mapped_column(ClippedString(300))
    awarder_undisclosed: Mapped[bool] = mapped_column(Boolean, default=False)
    awarder_descriptor: Mapped[str | None] = mapped_column(ClippedString(300))
    awarder_level: Mapped[int | None] = mapped_column(Integer)
    domicile: Mapped[str | None] = mapped_column(String(16))  # DOMESTIC | INTERNATIONAL | UNKNOWN
    ownership: Mapped[str | None] = mapped_column(String(16))  # GOVERNMENT | GOVT_LINKED | PRIVATE | UNKNOWN
    subclass: Mapped[str | None] = mapped_column(String(40))
    govt_pct: Mapped[float | None] = mapped_column(Float)  # govt holding (excl. financial investors) at order date
    govt_pct_fi: Mapped[float | None] = mapped_column(Float)  # incl. LIC / bank / insurer portfolio stakes
    class_source: Mapped[str | None] = mapped_column(String(40))  # registry | cin | rule:<name> | hint | xbrl
    class_confidence: Mapped[str | None] = mapped_column(String(8))  # high | medium | low
    state: Mapped[str | None] = mapped_column(String(60))
    country: Mapped[str | None] = mapped_column(String(60))
    end_client: Mapped[str | None] = mapped_column(ClippedString(300))
    end_client_ownership: Mapped[str | None] = mapped_column(String(16))
    stage: Mapped[str | None] = mapped_column(String(24))
    counts_as_inflow: Mapped[bool] = mapped_column(Boolean, default=True)
    nature: Mapped[str | None] = mapped_column(Text)
    period_months: Mapped[float | None] = mapped_column(Float)
    period_text: Mapped[str | None] = mapped_column(Text)
    domestic_intl: Mapped[str | None] = mapped_column(String(16))  # as stated in the filing
    related_party: Mapped[bool | None] = mapped_column(Boolean)
    promoter_interest: Mapped[bool | None] = mapped_column(Boolean)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    review_reasons: Mapped[list | None] = mapped_column(JsonValue)


class OrderItem(ValueColumns, ClassColumns, Base):
    __tablename__ = "order_items"
    __table_args__ = (UniqueConstraint("announcement_id", "item_index"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    announcement_id: Mapped[int] = mapped_column(ForeignKey("announcements.id", ondelete="CASCADE"), index=True)
    item_index: Mapped[int] = mapped_column(Integer, default=0)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), index=True)
    awarder_id: Mapped[int | None] = mapped_column(ForeignKey("awarders.id"), index=True)
    awarder_raw: Mapped[str | None] = mapped_column(Text)
    awarder_match: Mapped[dict | None] = mapped_column(JsonValue)  # {method, score, alias}
    awarder_hints: Mapped[dict | None] = mapped_column(JsonValue)
    recipient: Mapped[str | None] = mapped_column(ClippedString(300))
    share_pct: Mapped[float | None] = mapped_column(Float)
    terms: Mapped[str | None] = mapped_column(Text)
    order_date: Mapped[date | None] = mapped_column(Date)
    refs: Mapped[list | None] = mapped_column(JsonValue)
    counterparty_cin: Mapped[str | None] = mapped_column(String(25))
    stated_country: Mapped[str | None] = mapped_column(ClippedString(60))  # as the filing states it
    xbrl_amount: Mapped[str | None] = mapped_column(String(40))
    evidence: Mapped[dict | None] = mapped_column(JsonValue)
    levels: Mapped[dict | None] = mapped_column(JsonValue)
    direction: Mapped[str | None] = mapped_column(String(16))
    is_xbrl: Mapped[bool] = mapped_column(Boolean, default=False)
    event_id: Mapped[int | None] = mapped_column(ForeignKey("order_events.id", ondelete="SET NULL"), index=True)
    version: Mapped[str | None] = mapped_column(String(40))

    announcement: Mapped[Announcement] = relationship(back_populates="items")
    awarder: Mapped[Awarder | None] = relationship()


class OrderEvent(ValueColumns, ClassColumns, TimestampMixin, Base):
    """One real-world order, merged from all its filings (BSE/NSE PDFs, XBRL copies, revisions)."""

    __tablename__ = "order_events"
    __table_args__ = (
        Index("ix_event_date_value", "ist_date", "value_inr_sort"),
        Index("ix_event_company_date", "company_id", "ist_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)  # stable id: hash of the earliest member
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), index=True)
    company_name: Mapped[str] = mapped_column(ClippedString(300))
    awarder_id: Mapped[int | None] = mapped_column(ForeignKey("awarders.id"), index=True)
    # order_items.event_id points back here: this key is added after both tables exist (use_alter)
    primary_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("order_items.id", ondelete="SET NULL", use_alter=True, name="fk_order_events_primary_item"))
    first_disseminated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    ist_date: Mapped[date] = mapped_column(Date, index=True)
    fy: Mapped[str] = mapped_column(String(8), index=True)  # "FY27" = Apr 2026 – Mar 2027
    fy_q: Mapped[str] = mapped_column(String(10))  # "FY27-Q3"
    headline: Mapped[str | None] = mapped_column(Text)
    on_bse: Mapped[bool] = mapped_column(Boolean, default=False)
    on_nse: Mapped[bool] = mapped_column(Boolean, default=False)
    has_xbrl: Mapped[bool] = mapped_column(Boolean, default=False)
    bse_announcement_id: Mapped[int | None] = mapped_column(ForeignKey("announcements.id", ondelete="SET NULL"))
    nse_announcement_id: Mapped[int | None] = mapped_column(ForeignKey("announcements.id", ondelete="SET NULL"))
    first_exchange: Mapped[str | None] = mapped_column(String(4))
    exchange_lag_s: Mapped[int | None] = mapped_column(Integer)  # first NSE minus first BSE filing (s)
    n_members: Mapped[int] = mapped_column(Integer, default=1)
    dedup_rule: Mapped[str | None] = mapped_column(String(60))
    materiality_pct: Mapped[float | None] = mapped_column(Float)  # value / market cap
    # value / the revenue of the last financial year whose results were due before the order (annual_results)
    revenue_pct: Mapped[float | None] = mapped_column(Float)
    revenue_inr: Mapped[int | None] = mapped_column(BigInteger)
    revenue_fy_end: Mapped[date | None] = mapped_column(Date)
    revenue_basis: Mapped[str | None] = mapped_column(String(16))  # consolidated | standalone
    # the order against the company's revenue of the twelve months to its last quarter with results out by the order
    ttm_revenue_pct: Mapped[float | None] = mapped_column(Float)
    ttm_revenue_inr: Mapped[int | None] = mapped_column(BigInteger)
    ttm_end: Mapped[date | None] = mapped_column(Date)  # the last of the four quarters
    ttm_basis: Mapped[str | None] = mapped_column(String(16))
    # the order in its company's order book (govorders.orderbook): its branch, its unexecuted share on the newest
    # order day and what its execution period rests on (stated | median | assumed)
    ob_branch: Mapped[str | None] = mapped_column(String(12))  # government | company
    ob_remaining_pct: Mapped[float | None] = mapped_column(Float)
    ob_period_basis: Mapped[str | None] = mapped_column(String(10))
    # the order against the company's own record (enrich), and facts worth checking (caution codes)
    x_median: Mapped[float | None] = mapped_column(Float)  # value / the company's median order of the 3 years before
    prior_orders: Mapped[int | None] = mapped_column(Integer)  # the company's earlier orders in the data
    prior_bigger: Mapped[date | None] = mapped_column(Date)  # its last earlier order at least as large
    nth_from_buyer: Mapped[int | None] = mapped_column(Integer)
    caution: Mapped[list | None] = mapped_column(JsonValue)
    sector: Mapped[str | None] = mapped_column(String(60))
    # held only because its value or awarder was read from the filing's prose (govorders.review.queue.text_only)
    text_only: Mapped[bool | None] = mapped_column(Boolean)
    # one order disclosed in several filings (govorders.pipeline.lifecycle): the thread's first filing's key, this
    # filing's part in it (counted | precursor | follow_up | first | cancelled | cancellation), and the first day
    thread_key: Mapped[str | None] = mapped_column(String(64), index=True)
    thread_role: Mapped[str | None] = mapped_column(String(16))
    first_disclosure: Mapped[date | None] = mapped_column(Date)
    # where the shown fields came from, NSE history listings, possible-duplicate flags
    provenance: Mapped[dict | None] = mapped_column(JsonValue)

    members: Mapped[list[OrderEventMember]] = relationship(back_populates="event", cascade="all, delete-orphan")
    company: Mapped[Company | None] = relationship()
    awarder: Mapped[Awarder | None] = relationship()


class OrderEventMember(Base):
    __tablename__ = "order_event_members"
    __table_args__ = (UniqueConstraint("event_id", "item_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("order_events.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("order_items.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # primary | twin | xbrl | revision | listing
    rule: Mapped[str | None] = mapped_column(String(60))  # dedup rule that attached it
    features: Mapped[dict | None] = mapped_column(JsonValue)  # the evidence for the merge ("why merged")

    event: Mapped[OrderEvent] = relationship(back_populates="members")
    item: Mapped[OrderItem] = relationship()


class EventRedirect(Base):
    """Old event keys that were merged into another event (keeps links stable)."""

    __tablename__ = "event_redirects"

    old_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    new_key: Mapped[str] = mapped_column(String(64), index=True)
    at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class LinkConstraint(Base):
    """A reviewer's must-link / cannot-link decision between two order items.

    Items are named by filing and position (``announcement_id``, ``item_index``), not by row id:
    reprocessing rebuilds the item rows, and the decision must outlive them.
    """

    __tablename__ = "link_constraints"
    __table_args__ = (UniqueConstraint("ann_a", "idx_a", "ann_b", "idx_b"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    ann_a: Mapped[int] = mapped_column(ForeignKey("announcements.id", ondelete="CASCADE"), index=True)
    idx_a: Mapped[int] = mapped_column(Integer, default=0)
    ann_b: Mapped[int] = mapped_column(ForeignKey("announcements.id", ondelete="CASCADE"), index=True)
    idx_b: Mapped[int] = mapped_column(Integer, default=0)
    kind: Mapped[str] = mapped_column(String(12))  # must | cannot
    note: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(String(60))
    at: Mapped[datetime | None] = mapped_column(UTCDateTime)


# ---------------------------------------------------------------------------------------------
# Review and audit
# ---------------------------------------------------------------------------------------------
class FieldOverride(Base):
    """A reviewer's correction of one field of one item; survives reprocessing."""

    __tablename__ = "field_overrides"
    __table_args__ = (UniqueConstraint("announcement_id", "item_index", "field"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    announcement_id: Mapped[int] = mapped_column(ForeignKey("announcements.id", ondelete="CASCADE"), index=True)
    item_index: Mapped[int] = mapped_column(Integer, default=0)
    field: Mapped[str] = mapped_column(String(40))  # override group: value | awarder | stage | … (see review/)
    value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JsonValue)
    note: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(String(60))
    at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime)
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(60))
    target: Mapped[str] = mapped_column(String(120))
    detail: Mapped[dict | None] = mapped_column(JsonValue)


# ---------------------------------------------------------------------------------------------
# Operations
# ---------------------------------------------------------------------------------------------
class IngestState(Base):
    """Cursors and run bookkeeping for each source (e.g. the last BSE day fully ingested)."""

    __tablename__ = "ingest_state"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | None] = mapped_column(JsonValue)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class FxRate(Base):
    __tablename__ = "fx_rates"
    __table_args__ = (UniqueConstraint("day", "currency"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3))
    inr_per_unit: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(40))


# ---------------------------------------------------------------------------------------------
# Market data (prices, index levels, market caps, corporate actions) and event enrichment
# ---------------------------------------------------------------------------------------------
class PriceDaily(Base):
    """One company's end-of-day price on one exchange (from the exchange's daily files).

    ``prev_close`` is the exchange's own previous close, which it adjusts on ex-dates for
    splits and bonuses, so ``close / prev_close - 1`` is a clean daily return.
    """

    __tablename__ = "prices_daily"
    __table_args__ = (UniqueConstraint("company_id", "exchange", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    exchange: Mapped[str] = mapped_column(String(4))  # NSE | BSE
    day: Mapped[date] = mapped_column(Date, index=True)
    series: Mapped[str | None] = mapped_column(String(4))  # NSE series (EQ, BE, SM…) or BSE group
    close: Mapped[float] = mapped_column(Float)
    prev_close: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    turnover: Mapped[float | None] = mapped_column(Float)  # ₹
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    band: Mapped[str | None] = mapped_column(String(1))  # U: hit its upper price band (circuit) that day; L: lower


class IndexDaily(Base):
    __tablename__ = "index_daily"
    __table_args__ = (UniqueConstraint("name", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    day: Mapped[date] = mapped_column(Date, index=True)
    close: Mapped[float] = mapped_column(Float)
    prev_close: Mapped[float | None] = mapped_column(Float)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)


class MarketCap(Base):
    """Market capitalisation at one day's close (NSE's daily file, or derived for BSE-only
    companies from the BSE close and the share count implied by the scrip master)."""

    __tablename__ = "market_caps"
    __table_args__ = (UniqueConstraint("company_id", "day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    mcap_inr: Mapped[int] = mapped_column(BigInteger)
    shares: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(24))  # nse_mcap | bse_derived


class AnnualResult(Base):
    """A company's results for one financial year, as BSE keeps them as data (govorders.fundamentals): the group's
    (consolidated) when it files them, else the company's own (standalone).  ``status`` "ok" rows passed the
    checks; "missing" (nothing filed of either kind) and "unchecked" (figures that do not add up) are kept so the
    year is not asked for again at once, and never used."""

    __tablename__ = "annual_results"
    __table_args__ = (UniqueConstraint("company_id", "fy_end"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    fy_end: Mapped[date] = mapped_column(Date, index=True)
    fy_begin: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(12))  # ok | missing | unchecked
    basis: Mapped[str | None] = mapped_column(String(16))  # consolidated | standalone
    audited: Mapped[bool | None] = mapped_column(Boolean)
    revenue_inr: Mapped[int | None] = mapped_column(BigInteger)  # revenue from operations
    other_income_inr: Mapped[int | None] = mapped_column(BigInteger)
    total_income_inr: Mapped[int | None] = mapped_column(BigInteger)
    net_profit_inr: Mapped[int | None] = mapped_column(BigInteger)
    period_code: Mapped[str | None] = mapped_column(String(12))  # BSE's code for the year, e.g. "129.50"
    note: Mapped[str | None] = mapped_column(String(300))
    fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class QuarterlyResult(Base):
    """One quarter's results as BSE keeps them as data (₹, govorders.financials): four of them anchor a TTM read from
    a results PDF, and each order's TTM revenue on its day sums the four whose results were out by then
    (``filed_on``, from BSE's results listing; else the day the rules gave the company to file them)."""

    __tablename__ = "quarterly_results"
    __table_args__ = (UniqueConstraint("company_id", "basis", "period_end"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    basis: Mapped[str] = mapped_column(String(16))  # consolidated | standalone
    period_end: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(12))  # ok | missing
    revenue_inr: Mapped[int | None] = mapped_column(BigInteger)
    other_income_inr: Mapped[int | None] = mapped_column(BigInteger)
    pbt_inr: Mapped[int | None] = mapped_column(BigInteger)
    pbt_before_exceptional_inr: Mapped[int | None] = mapped_column(BigInteger)
    net_profit_inr: Mapped[int | None] = mapped_column(BigInteger)
    finance_costs_inr: Mapped[int | None] = mapped_column(BigInteger)
    depreciation_inr: Mapped[int | None] = mapped_column(BigInteger)
    filed_on: Mapped[date | None] = mapped_column(Date)
    fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class CompanyFinancials(Base):
    """A company's financials as of one quarter's results (govorders.financials): the trailing twelve months' (TTM)
    profit and loss, and the balance sheet when that quarter's filing has one (September and March).

    ``ttm_source``: "pdf" (the results PDF's columns, anchored on BSE's four quarters and each line checked, see
    govorders.resultspdf) or "bse" (BSE's four quarters summed, when the PDF does not read). A line that failed its
    check is left empty, with the reason in ``problems``. ``status``: read (TTM and balance sheet from the PDF) |
    partial (some of it) | bse (BSE's quarters only) | missing (nothing to read yet)."""

    __tablename__ = "company_financials"
    __table_args__ = (UniqueConstraint("company_id", "period_end"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    period_end: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(12))
    filed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # when the results reached BSE
    attachment: Mapped[str | None] = mapped_column(String(200))  # the results PDF's name on BSE
    unit: Mapped[str | None] = mapped_column(String(10))  # the statements' unit: crore | lakh | million | thousand
    pages: Mapped[str | None] = mapped_column(String(40))  # the PDF's pages read, e.g. "11, 12"
    # the trailing twelve months, ₹
    ttm_basis: Mapped[str | None] = mapped_column(String(16))  # consolidated | standalone
    ttm_source: Mapped[str | None] = mapped_column(String(8))  # pdf | bse
    revenue_inr: Mapped[int | None] = mapped_column(BigInteger)
    other_income_inr: Mapped[int | None] = mapped_column(BigInteger)
    pbt_inr: Mapped[int | None] = mapped_column(BigInteger)
    pbt_before_exceptional_inr: Mapped[int | None] = mapped_column(BigInteger)
    pat_inr: Mapped[int | None] = mapped_column(BigInteger)  # profit for the period (with the minority's share)
    pat_owners_inr: Mapped[int | None] = mapped_column(BigInteger)  # the company's owners' share
    finance_costs_inr: Mapped[int | None] = mapped_column(BigInteger)
    depreciation_inr: Mapped[int | None] = mapped_column(BigInteger)
    ttm_checked: Mapped[list | None] = mapped_column(JsonValue)  # the lines that passed a check
    # the balance sheet as on period_end, ₹
    bs_basis: Mapped[str | None] = mapped_column(String(16))
    book_value_inr: Mapped[int | None] = mapped_column(BigInteger)  # equity of the company's owners
    borrowings_inr: Mapped[int | None] = mapped_column(BigInteger)  # non-current + current
    cash_inr: Mapped[int | None] = mapped_column(BigInteger)  # cash and cash equivalents + other bank balances
    total_assets_inr: Mapped[int | None] = mapped_column(BigInteger)
    bs_notes: Mapped[list | None] = mapped_column(JsonValue)  # what was assumed ("no borrowings line")
    problems: Mapped[list | None] = mapped_column(JsonValue)  # why a part was not used
    reader: Mapped[str | None] = mapped_column(String(8))  # the reader's version (govorders.financials.READER)
    fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OrderBookStatement(Base):
    """A company's order book as it stated it (govorders.orderbook.find_stated): from a filing's text ("filing",
    rebuilt by every enrich) or its results filing ("results", kept by govorders.financials)."""

    __tablename__ = "order_book_statements"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    as_on: Mapped[date] = mapped_column(Date, index=True)
    value_inr: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(8))  # exact | approx | over
    source: Mapped[str] = mapped_column(String(8))  # filing | results
    filed_on: Mapped[date | None] = mapped_column(Date)
    document_id: Mapped[int | None] = mapped_column(Integer)
    attachment: Mapped[str | None] = mapped_column(String(200))
    text: Mapped[str | None] = mapped_column(String(400))


class CompanyMetrics(Base):
    """Each company's order book and valuation on a trailing basis (govorders.orderbook), rebuilt by every enrich:
    the whiteboard's Analysis ① (existing and new orders by branch, against market cap and revenue) and ② (P/E,
    market cap ÷ PBT, EV ÷ EBITDA, P/B, trailing and forward, and the verdict at the default thresholds)."""

    __tablename__ = "company_metrics"

    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True)
    as_of: Mapped[date] = mapped_column(Date)  # the newest order day
    mcap_inr: Mapped[int | None] = mapped_column(BigInteger)
    mcap_day: Mapped[date | None] = mapped_column(Date)
    # the trailing twelve months (fin_source: pdf | bse | fy, the last full year when no quarters are in)
    fin_source: Mapped[str | None] = mapped_column(String(8))
    fin_basis: Mapped[str | None] = mapped_column(String(16))
    fin_end: Mapped[date | None] = mapped_column(Date)
    revenue_inr: Mapped[int | None] = mapped_column(BigInteger)
    pbt_inr: Mapped[int | None] = mapped_column(BigInteger)
    pat_inr: Mapped[int | None] = mapped_column(BigInteger)  # the owners' share when known
    pat_owners: Mapped[bool | None] = mapped_column(Boolean)  # False: the group's whole profit (minority's share in)
    ebitda_inr: Mapped[int | None] = mapped_column(BigInteger)
    bs_date: Mapped[date | None] = mapped_column(Date)
    book_value_inr: Mapped[int | None] = mapped_column(BigInteger)
    borrowings_inr: Mapped[int | None] = mapped_column(BigInteger)
    cash_inr: Mapped[int | None] = mapped_column(BigInteger)
    py_revenue_inr: Mapped[int | None] = mapped_column(BigInteger)  # the last full year's revenue
    py_fy_end: Mapped[date | None] = mapped_column(Date)
    # the order book
    ob_kind: Mapped[str | None] = mapped_column(String(10))  # stated | estimated
    ob_existing_inr: Mapped[int | None] = mapped_column(BigInteger)
    ob_existing_date: Mapped[date | None] = mapped_column(Date)
    ob_new_inr: Mapped[int | None] = mapped_column(BigInteger)
    ob_new_since: Mapped[date | None] = mapped_column(Date)
    ob_new_count: Mapped[int | None] = mapped_column(Integer)
    ob_total_inr: Mapped[int | None] = mapped_column(BigInteger)
    ob_gov_existing_inr: Mapped[int | None] = mapped_column(BigInteger)
    ob_gov_new_inr: Mapped[int | None] = mapped_column(BigInteger)
    ob_co_existing_inr: Mapped[int | None] = mapped_column(BigInteger)
    ob_co_new_inr: Mapped[int | None] = mapped_column(BigInteger)
    ob_years: Mapped[float | None] = mapped_column(Float)  # remaining execution years, weighted by value
    ob_assumed_pct: Mapped[float | None] = mapped_column(Float)
    n_gov_orders: Mapped[int | None] = mapped_column(Integer)  # verified inflow orders of each branch
    n_co_orders: Mapped[int | None] = mapped_column(Integer)
    stated_inr: Mapped[int | None] = mapped_column(BigInteger)  # the latest stated order book (used or not)
    stated_as_on: Mapped[date | None] = mapped_column(Date)
    stated_source: Mapped[str | None] = mapped_column(String(8))
    stated_text: Mapped[str | None] = mapped_column(String(400))
    # multiples at the latest market cap; None where they cannot be had (a loss: pat_inr <= 0)
    pe: Mapped[float | None] = mapped_column(Float)
    mcap_pbt: Mapped[float | None] = mapped_column(Float)
    ev_inr: Mapped[int | None] = mapped_column(BigInteger)
    ev_ebitda: Mapped[float | None] = mapped_column(Float)
    pb: Mapped[float | None] = mapped_column(Float)
    margin: Mapped[float | None] = mapped_column(Float)
    ob_x_revenue: Mapped[float | None] = mapped_column(Float)
    ob_x_mcap: Mapped[float | None] = mapped_column(Float)
    fwd_revenue_inr: Mapped[int | None] = mapped_column(BigInteger)
    fwd_pat_inr: Mapped[int | None] = mapped_column(BigInteger)
    fwd_pe: Mapped[float | None] = mapped_column(Float)
    fwd_pb: Mapped[float | None] = mapped_column(Float)
    verdict: Mapped[str | None] = mapped_column(String(12))  # yes | no | insufficient
    verdict_missing: Mapped[list | None] = mapped_column(JsonValue)


class CorporateAction(Base):
    __tablename__ = "corporate_actions"
    __table_args__ = (UniqueConstraint("company_id", "exchange", "ex_date", "purpose"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    exchange: Mapped[str] = mapped_column(String(4))
    ex_date: Mapped[date] = mapped_column(Date, index=True)
    purpose: Mapped[str] = mapped_column(String(200))
    record_date: Mapped[date | None] = mapped_column(Date)


class EventMarket(Base):
    """Market context of one order event: the market cap before the news and the share price
    reaction (rebuilt with the events)."""

    __tablename__ = "event_market"

    event_id: Mapped[int] = mapped_column(ForeignKey("order_events.id", ondelete="CASCADE"), primary_key=True)
    exchange: Mapped[str | None] = mapped_column(String(4))  # whose prices were used
    ref_day: Mapped[date | None] = mapped_column(Date)  # last close before the news could be priced
    mcap_inr: Mapped[int | None] = mapped_column(BigInteger)
    mcap_source: Mapped[str | None] = mapped_column(String(24))  # nse_mcap | bse_derived | scrip_master
    mcap_day: Mapped[date | None] = mapped_column(Date)  # the day that market cap is as of
    t0: Mapped[date | None] = mapped_column(Date)  # first trading session after the news
    ret_t0: Mapped[float | None] = mapped_column(Float)
    ar_t0: Mapped[float | None] = mapped_column(Float)  # abnormal return vs the benchmark (fraction)
    ar_t1: Mapped[float | None] = mapped_column(Float)
    car_0_5: Mapped[float | None] = mapped_column(Float)  # cumulative abnormal return T0..T+5
    vol_ratio: Mapped[float | None] = mapped_column(Float)  # T0 volume / 20-session average
    benchmark: Mapped[str | None] = mapped_column(String(60))
    complete: Mapped[bool] = mapped_column(Boolean, default=False)  # all of T0..T+5 observed
    flags: Mapped[list | None] = mapped_column(JsonValue)
    news_timing: Mapped[str | None] = mapped_column(String(16))  # pre_open | market_hours | after_close | closed_day
    gap_t0: Mapped[float | None] = mapped_column(Float)  # T0 open / previous close - 1
    gap_ar_t0: Mapped[float | None] = mapped_column(Float)  # less the benchmark's
    circuit_t0: Mapped[str | None] = mapped_column(String(8))  # upper | lower price band hit on T0
    turnover_cr: Mapped[float | None] = mapped_column(Float)  # median ₹ Cr traded a session, 20 before T0
    runup_10: Mapped[float | None] = mapped_column(Float)  # abnormal returns T-10..T-1, added up
    path: Mapped[list | None] = mapped_column(JsonValue)  # [[offset, day, return, benchmark, abnormal], ...]


class EventTag(Base):
    """A sector or scheme tag of one order event (rebuilt with the events)."""

    __tablename__ = "event_tags"
    __table_args__ = (UniqueConstraint("event_id", "kind", "value"), Index("ix_event_tag", "kind", "value"))

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("order_events.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(12))  # sector | scheme
    value: Mapped[str] = mapped_column(String(60))
    score: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[list | None] = mapped_column(JsonValue)  # the matched phrases
