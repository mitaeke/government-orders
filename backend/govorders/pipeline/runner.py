"""Pipeline stage *extract*: announcement → document text → decision → order items.

Idempotent and versioned: an announcement is (re)processed when its ``pipeline_version`` differs
from :data:`PIPELINE_VERSION` (or on ``reprocess=True``); its items are replaced, and reviewer
field overrides are re-applied on top.  Each distinct document is read once per run even when
both exchanges carry it.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from govorders.db.models import Announcement, Document, OrderItem
from govorders.enrich.fx import FxConverter
from govorders.ingest.companies import CompanyResolver
from govorders.pipeline import twins
from govorders.pipeline.classify.document import classify_document
from govorders.pipeline.extract import entities as ent
from govorders.pipeline.extract.assemble import (
    E2,
    E3,
    UNDISCLOSED_VALUE_RE,
    ExtractionContext,
    ItemDraft,
    ValueInfo,
    apply_acceptance,
    assemble_items,
    plausible_order_date,
)
from govorders.pipeline.extract.fields import counts_as_inflow, detect_stage_scoped, parse_period
from govorders.pipeline.extract.labels import match_label
from govorders.pipeline.extract.profiles import profile_for
from govorders.pipeline.extract.xbrl import XbrlFiling, counterparty_facts, parse_order_xbrl
from govorders.pipeline.pdftext.model import DocText
from govorders.pipeline.pdftext.reader import read_pdf

log = logging.getLogger(__name__)

# m1.13: the history audit's fixes (back-references, H-1, framework vs orders, loan rows, quantities,
# one direction per table, the awarder named with the value, aggregate baskets)
# m1.14: held filings' values read (the label's unit or currency, bare figures, figures their words confirm, a
# currency after the figure, "MINR", a space before the last digit group, a ":" column), split names repaired
PIPELINE_VERSION = "m1.14"
DOC_CACHE_SIZE = 128  # documents kept in memory during a run (BSE/NSE copies of one file sort together)
CRORE = Decimal(10) ** 7
PROCESS_TIERS = ("order", "hint", "generic")


@dataclass
class DocOutput:
    doc: DocText | None = None
    xbrl: XbrlFiling | None = None
    error: str | None = None
    seconds: float = 0.0


@dataclass
class RunStats:
    announcements: int = 0
    documents: int = 0
    items: int = 0
    decisions: Counter = field(default_factory=Counter)
    errors: int = 0
    missing: int = 0  # read before, document file no longer on this machine: kept as it was
    ocr_kept: int = 0  # read before, OCR failed this time: the earlier reading kept
    ocr_partial: int = 0  # first reading with a page OCR could not read: held for review, read again later
    seconds: float = 0.0

    def __str__(self) -> str:
        return (f"announcements={self.announcements} documents={self.documents} items={self.items} "
                f"decisions={dict(self.decisions)} errors={self.errors}"
                + (f" kept_missing_file={self.missing}" if self.missing else "")
                + (f" kept_ocr_failed={self.ocr_kept}" if self.ocr_kept else "")
                + (f" ocr_partial={self.ocr_partial}" if self.ocr_partial else "") + f" time={self.seconds:.0f}s")


def jsonable(obj):
    """Make dataclass/tuple/date/Decimal structures JSON-serialisable."""
    return json.loads(json.dumps(obj, default=lambda o: o.isoformat() if hasattr(o, "isoformat") else str(o)))


def inr_bounds(v: ValueInfo | None, *, rate: Decimal | None) -> tuple[int | None, int | None, int | None]:
    """(min, max, sort) in whole rupees.  ``max`` None = open-ended; all None = no INR value."""
    if v is None or v.basis == "undisclosed" or v.amount is None:
        return None, None, None
    try:
        lo = Decimal(v.amount)
        hi = Decimal(v.amount_high) if v.amount_high else None
    except InvalidOperation:
        return None, None, None
    if v.currency != "INR":
        if v.amount_inr_stated:  # the company's own INR figure (point value)
            try:
                x = int(Decimal(v.amount_inr_stated))
            except InvalidOperation:
                return None, None, None
            return x, x, x
        if rate is None:
            return None, None, None
        lo, hi = lo * rate, (hi * rate if hi is not None else None)
    if v.basis in ("range", "band"):
        mn, mx = int(lo), (int(hi) if hi is not None else None)
        return mn, mx, (mn + mx) // 2 if mx is not None else mn
    if v.basis == "over":
        return int(lo), None, int(lo)
    if v.basis == "upto":
        return 0, int(lo), int(lo)
    return int(lo), int(lo), int(lo)


MIN_PLAUSIBLE_INR = 100_000  # ₹1 lakh: no listed company discloses an order this small
MAX_MCAP_MULTIPLE = 3


def sanity_reasons(value_inr: int | None, *, mcap_cr: float | None) -> list[str]:
    """Review reasons for values that are possible but improbable enough to need a human look."""
    out: list[str] = []
    if value_inr is None:
        return out
    if value_inr < MIN_PLAUSIBLE_INR:
        out.append("value:implausibly_small")
    if mcap_cr and mcap_cr > 0 and value_inr > MAX_MCAP_MULTIPLE * Decimal(str(mcap_cr)) * CRORE:
        out.append(f"value:exceeds_{MAX_MCAP_MULTIPLE}x_mcap")
    return out


class ExtractStage:
    def __init__(self, session: Session, corpus_root: Path, *, fx: FxConverter, companies: CompanyResolver | None = None,
                 ocr: bool = True, tesseract_cmd: str | None = None) -> None:
        self.session = session
        self.corpus_root = Path(corpus_root)
        self.fx = fx
        self.companies = companies or CompanyResolver(session)
        self.ocr = ocr
        self.tesseract_cmd = tesseract_cmd
        self._docs: OrderedDict[int, DocOutput] = OrderedDict()  # recently read documents (twins are adjacent)

    # -- selection ------------------------------------------------------------------------------
    def pending(self, *, tiers=PROCESS_TIERS, reprocess: bool = False, limit: int | None = None,
                ids: list[int] | None = None, days: tuple[date, date] | None = None) -> list[Announcement]:
        q = select(Announcement).where(Announcement.tier.in_(tiers))
        if days:
            q = q.where(Announcement.ist_date.between(*days))
        if ids:
            q = q.where(Announcement.id.in_(ids))
        elif not reprocess:
            q = q.where(or_(Announcement.pipeline_version.is_(None), Announcement.pipeline_version != PIPELINE_VERSION))
        q = q.order_by(Announcement.ist_date.desc(), Announcement.id)
        if limit:
            q = q.limit(limit)
        return list(self.session.scalars(q))

    def run(self, **kw) -> RunStats:
        t0 = time.monotonic()
        st = RunStats()
        anns = self.pending(**kw)
        # tier order first: misfiled-category ("generic") filings are the long tail
        rank = {"order": 0, "hint": 1, "generic": 2}
        anns.sort(key=lambda a: (rank.get(a.tier, 3), a.document_id or 0))
        for i, a in enumerate(anns, 1):
            aid = a.id
            try:
                self.process(a, st)
                self.session.commit()  # per filing: a failure below rolls back only that filing
            except Exception as exc:  # one bad filing must not stop the run
                log.exception("announcement %s failed", aid)
                self.session.rollback()
                failed = self.session.get(Announcement, aid)
                if failed is not None:
                    failed.status, failed.error = "error", f"{type(exc).__name__}: {exc}"[:2000]
                    failed.pipeline_version = PIPELINE_VERSION
                    self.session.commit()
                st.errors += 1
            st.announcements += 1
            if i % 50 == 0:
                log.info("extract: %d/%d %s", i, len(anns), st)
        self.session.commit()
        st.seconds = time.monotonic() - t0
        return st

    # -- one announcement -------------------------------------------------------------------------
    def process(self, a: Announcement, st: RunStats) -> None:
        doc = a.document if a.document_id is not None else None
        if doc is not None and a.status == "processed" and not (self.corpus_root / doc.path).exists():
            # A machine that keeps only recent documents (the GitHub runs keep two days) cannot read this
            # filing again: keep what the earlier read found instead of replacing it with nothing.
            a.error = f"not re-read: the document file is not on this machine ({doc.path})"
            st.missing += 1
            return
        out = self._document(a.document, st, tier=a.tier) if doc is not None else None
        failed = out.doc.ocr_failed if out is not None and out.doc is not None and not out.error else []
        pages = ", ".join(str(n) for n in failed)
        if failed and a.status == "processed":
            # OCR could not run on a page that needs it (a busy or interrupted machine): the reading is
            # incomplete, so it must not replace the earlier one. The version stays as it was, so a later
            # run over this day reads the filing again.
            a.error = f"not re-read: OCR failed on page {pages}; the earlier reading is kept"
            st.ocr_kept += 1
            return
        a.items.clear()
        self.session.flush()  # delete the old items before new ones with the same item_index are inserted
        a.error = None
        if out is None:
            a.status, a.decision, a.decision_kind = "no_document", None, None
            a.pipeline_version = PIPELINE_VERSION
            return
        if out.error:
            a.status, a.error = "error", out.error
            a.pipeline_version = PIPELINE_VERSION
            st.errors += 1
            return
        drafts: list[ItemDraft] = []
        if out.xbrl is not None:
            drafts = self._from_xbrl(a, out.xbrl)
        elif out.doc is not None:
            drafts = self._from_pdf(a, out.doc)
        if failed:
            # A first reading with a page missing: nothing from it is accepted, and a filing it calls "not an
            # order" goes to the review queue instead (the missing page may hold the order).
            for d in drafts:
                d.needs_review = True
                d.review_reasons.append("filing:ocr_failed")
            if not drafts and a.decision == "not_order":
                a.decision = "review"
                a.decision_reasons = [*(a.decision_reasons or []), f"ocr_failed:page {pages}"][:20]
        for idx, d in enumerate(drafts):
            a.items.append(self._item_row(a, d, idx))
        self.session.flush()
        self._apply_overrides(a)
        a.status = "processed"
        a.pipeline_version = PIPELINE_VERSION
        if failed:  # read again when a later run covers this day
            a.error = f"OCR failed on page {pages}: read from the other pages and held for review"
            a.pipeline_version = None
            st.ocr_partial += 1
        st.decisions[a.decision or "none"] += 1
        st.items += len(drafts)

    def _document(self, doc: Document, st: RunStats, *, tier: str) -> DocOutput:
        if doc.id in self._docs:
            self._docs.move_to_end(doc.id)
            return self._docs[doc.id]
        while len(self._docs) >= DOC_CACHE_SIZE:
            self._docs.popitem(last=False)
        t0 = time.monotonic()
        out = DocOutput()
        path = self.corpus_root / doc.path
        try:
            content = path.read_bytes()
        except OSError as exc:
            out.error = f"missing file {doc.path}: {exc}"
            self._docs[doc.id] = out
            return out
        try:
            if doc.ext == "xml":
                out.xbrl = parse_order_xbrl(content)
            elif doc.ext == "pdf":
                d = read_pdf(content, ocr=self.ocr and tier in ("order", "hint"), tesseract_cmd=self.tesseract_cmd)
                out.doc = d
                if d.error:
                    out.error = d.error if not d.encrypted else f"encrypted: {d.error}"
                body = twins.body_text(d.full_text)
                doc.n_pages, doc.quality, doc.ocr_pages = d.n_pages, round(d.quality, 3), d.ocr_pages or None
                doc.body_text, doc.text_hash = body[:200_000], twins.text_hash(body)
                doc.warnings = d.warnings[:20] or None
            else:
                out.error = f"unsupported attachment type: {doc.ext}"
        except Exception as exc:
            out.error = f"{type(exc).__name__}: {exc}"[:2000]
        doc.error, doc.version = out.error, PIPELINE_VERSION
        out.seconds = time.monotonic() - t0
        st.documents += 1
        self._docs[doc.id] = out
        return out

    # -- PDF filings --------------------------------------------------------------------------------
    def _from_pdf(self, a: Announcement, d: DocText) -> list[ItemDraft]:
        from govorders.ingest.announcements import clean_bse_text

        fields = {m.field for kv in d.kv if (m := match_label(kv.label))}
        atext = " ".join(v for kv in d.kv if (m := match_label(kv.label)) and m.field in ("nature", "terms")
                         for v in kv.values[:1])
        # headlines stored before "<BR>" tags were stripped at ingestion are read without them as well
        headline = clean_bse_text(a.headline) if a.headline and "<" in a.headline else a.headline
        dec = classify_document(subject=a.subject, headline=headline, tier=a.tier, text=d.narrative,
                                annexure_fields=fields, annexure_text=atext)
        a.decision = {"uncertain": "review"}.get(dec.decision, dec.decision)
        a.decision_kind, a.stage, a.direction = dec.kind, dec.stage, dec.direction
        a.decision_reasons = [str(r)[:300] for r in dec.reasons][:20]
        if dec.decision == "not_order":
            return []
        company = a.company
        ctx = ExtractionContext(
            company_name=a.company_name, subject=a.subject, headline=headline, exchange=a.exchange,
            disseminated=a.ist_date, bands=d.bands,
            profile=profile_for(nse_symbol=company.nse_symbol if company else None,
                                bse_scrip=company.bse_scrip if company else None),
        )
        drafts = assemble_items(d.kv, d.narrative, ctx, stage=dec.stage, direction=dec.direction, prose=d.prose)
        if dec.decision == "uncertain":
            for it in drafts:
                it.needs_review = True
                it.review_reasons.append(f"filing:{dec.reasons[-1] if dec.reasons else 'uncertain'}")
        return drafts

    # -- XBRL filings (NSE structured copies) -----------------------------------------------------------
    def _from_xbrl(self, a: Announcement, x: XbrlFiling) -> list[ItemDraft]:
        h = x.header
        if a.company is not None:
            try:
                scrip = int(h["bse_scrip"]) if h.get("bse_scrip") else None
            except ValueError:
                scrip = None
            self.companies.attach_codes(a.company, bse_scrip=scrip, nse_symbol=h.get("nse_symbol"), isin=h.get("isin"))
        subtype = " ".join(x.subtypes)
        if not x.is_orders_event or not x.orders:
            a.decision, a.decision_kind = "not_order", "xbrl:not_orders_event"
            a.decision_reasons = [f"xbrl_event:{h.get('event_type', '')}"[:200]]
            return []
        stage, _ = detect_stage_scoped(meta=f"{a.subject} {subtype}")
        if "termination" in subtype.lower():
            stage = "TERMINATION"
        elif "amendment" in subtype.lower():
            stage = "AMENDMENT"
        a.decision, a.decision_kind, a.stage, a.direction = "order", "xbrl", stage, "inbound"
        a.decision_reasons = [f"xbrl_subtype:{subtype}"[:200], f"announcement_type:{h.get('announcement_type', '')}"]
        drafts = []
        for o in x.orders:
            d = ItemDraft(stage=stage, direction="inbound")
            amt = o.get("amount")
            if isinstance(amt, int) and amt > 0:
                d.value = ValueInfo(basis="exact", currency="INR", amount=str(amt), level=E3, source="xbrl")
            elif amt == 0:
                # 0 is what the form takes when the value is withheld; only an explicit statement makes it E3
                cons = str(o.get("consideration") or "").strip()
                explicit = bool(UNDISCLOSED_VALUE_RE.search(cons)) and not re.search(r"\brefer\b", cons, re.I)
                d.value = ValueInfo(basis="undisclosed", undisclosed_reason=("XBRL amount 0; " + cons)[:200].rstrip("; "),
                                    level=E3 if explicit else E2, source="xbrl")
            d.xbrl_amount = str(amt) if amt is not None else None
            raw = str(o.get("awarder") or "").strip()
            cell = ent.parse_awarder_cell(raw)
            d.awarder_raw = raw
            if cell.undisclosed:
                # the labelled XBRL field itself withholds the name or describes the class only
                d.awarder_undisclosed = True
                d.awarder_descriptor = cell.descriptor or raw or None
                d.awarder_level = E3
            elif cell.name:
                d.awarder_name, d.awarder_unit, d.awarder_level = cell.name, cell.unit, E3
            # no awarder in the filing at all → the acceptance rule sends it to review ("awarder:missing")
            d.end_client = cell.end_client
            hints = jsonable(ent.awarder_hints(raw).__dict__)
            facts = counterparty_facts(o)
            if facts:
                hints["counterparty"] = jsonable(facts)
            d.awarder_hints = hints
            dom = str(o.get("domestic_intl") or "").strip().lower()
            d.domestic_intl = "INTERNATIONAL" if dom.startswith("inter") else ("DOMESTIC" if dom.startswith("dom") else None)
            d.country = o.get("country") or None
            d.counterparty_cin = ent.clean_cin(o.get("cin")) or cell.cin
            d.nature = (o.get("nature") or None)
            d.terms = (o.get("terms") or None)
            d.period_text = (o.get("period") or None)
            d.order_date = plausible_order_date(_parse_iso_date(o.get("order_date")), a.ist_date)
            per = parse_period(d.period_text, d.order_date or a.ist_date) if d.period_text else None
            d.period_months = per.months if per else None
            d.promoter_interest, d.related_party = o.get("promoter_interest"), o.get("related_party")
            d.evidence = {"value": [{"source": "xbrl", "text": f"AmountOfTheOrdersOrContracts={amt}; "
                                     f"{str(o.get('consideration') or '')[:200]}", "level": E3}],
                          "awarder": [{"source": "xbrl", "text": d.awarder_raw[:300], "level": E3}]}
            d.levels = {"value": d.value.level if d.value else 0, "awarder": d.awarder_level}
            drafts.append(apply_acceptance(d))
        return drafts

    # -- persistence ------------------------------------------------------------------------------------
    def _item_row(self, a: Announcement, d: ItemDraft, idx: int) -> OrderItem:
        v = d.value
        # FX as of the disclosure: order dates can be weeks earlier, and are missing or cited wrongly more
        # often than the dissemination date
        day = a.ist_date or d.order_date
        rate = None
        if v is not None and v.currency and v.currency != "INR" and not v.amount_inr_stated:
            rate = self.fx.inr_per_unit(v.currency, day)
        mn, mx, srt = inr_bounds(v, rate=rate)
        reasons = list(dict.fromkeys(d.review_reasons))
        if v is not None and v.currency != "INR" and v.basis != "undisclosed" and srt is None:
            reasons.append(f"value:no_fx_rate:{v.currency}")
        reasons += sanity_reasons(srt, mcap_cr=a.company.mcap_cr if a.company is not None else None)
        reasons = list(dict.fromkeys(reasons))
        evidence = dict(d.evidence or {})
        if v is not None and v.flags:
            evidence["flags"] = {"value": list(v.flags)}  # e.g. unit_from_narrative:crore, unit_from_words:lakh
        return OrderItem(
            item_index=idx, company_id=a.company_id, is_xbrl=a.is_xbrl,
            value_basis=v.basis if v else None, currency=v.currency if v else None,
            amount=v.amount if v else None, amount_high=v.amount_high if v else None,
            amount_inr_stated=v.amount_inr_stated if v else None, gst=v.gst if v else None,
            band=v.band if v else None, undisclosed_reason=v.undisclosed_reason if v else None,
            value_inr_min=mn, value_inr_max=mx, value_inr_sort=srt, fx_rate=float(rate) if rate else None,
            value_level=v.level if v else None, value_source=v.source if v else None,
            awarder_name=d.awarder_name, awarder_unit=d.awarder_unit or None, awarder_raw=d.awarder_raw or None,
            awarder_undisclosed=d.awarder_undisclosed, awarder_descriptor=d.awarder_descriptor,
            awarder_level=d.awarder_level, awarder_hints=jsonable(d.awarder_hints) if d.awarder_hints else None,
            end_client=d.end_client, recipient=d.recipient, share_pct=d.share_pct, domestic_intl=d.domestic_intl,
            country=d.country, stated_country=d.country, nature=d.nature, terms=d.terms, period_months=d.period_months,
            period_text=d.period_text, order_date=d.order_date, refs=jsonable(d.refs) if d.refs else None,
            promoter_interest=d.promoter_interest, related_party=d.related_party, stage=d.stage,
            counts_as_inflow=counts_as_inflow(d.stage), direction=d.direction, needs_review=bool(reasons) or d.needs_review,
            review_reasons=reasons or None, evidence=jsonable(evidence) if evidence else None,
            levels=jsonable(d.levels) if d.levels else None, counterparty_cin=d.counterparty_cin,
            xbrl_amount=d.xbrl_amount, version=PIPELINE_VERSION,
        )

    def _apply_overrides(self, a: Announcement) -> None:
        from govorders.review.overrides import apply_overrides

        apply_overrides(self.session, a, fx=self.fx, version=PIPELINE_VERSION)


def _parse_iso_date(v) -> date | None:
    if not v:
        return None
    s = str(v).strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


__all__ = ["CRORE", "PIPELINE_VERSION", "ExtractStage", "RunStats", "inr_bounds", "jsonable", "sanity_reasons"]
