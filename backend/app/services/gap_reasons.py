"""Why a critical figure is missing, which source has it, and what to do next.

Worked out when it is shown, from the case as it stands, so a corrected bidding date changes the answer. It never supplies a
value and never changes a status: a missing critical figure blocks approval whatever the reason.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Deal, DocumentPage, DocumentRecord, ExceptionRecord
from app.services.config_loader import get_field_catalog
from app.services.conflict_detector import _date_key
from app.services.display_labels import field_label
from app.services.exposure_source import iso_date
from app.services.financial_engine import _pick_single, build_effective_field_map
from app.services.policy_engine import missing_critical_mandatory_fields

SUBSCRIPTION = ("total_subscription_times", "qib_subscription_times", "nii_subscription_times", "rii_subscription_times")
_EV = r"\b(?:EV|Enterprise Value) ?(?:/|to) ?"
_EV_EBITDA = re.compile(rf"{_EV}(?:Operating )?EBITDA\b", re.I)
_EV_ADJUSTED = re.compile(rf"{_EV}(?:\w+ )?Adjusted (?:Operating )?EBITDA\b", re.I)
_DEMAND = re.compile(r"\b(?:Demand Schedule|times subscribed|subscribed [\d.]+ times)\b", re.I)


@dataclass(frozen=True)
class Gap:
    names: tuple[str, ...]
    why: str
    source: str
    action: str
    waits: bool = False  # nobody can supply it yet

    @property
    def labels(self) -> str:
        return ", ".join(field_label(n) for n in self.names)


def _day(text: str | None) -> str | None:
    """The one calendar date that the whole text states. "31 November" and "1 or 5 December" state none."""
    raw = " ".join((text or "").split())
    found = iso_date(raw) if re.fullmatch(r"\d{4}-\d\d-\d\d|\d\d([-/.])\d\d\1\d{4}", raw) else (_date_key(raw) or "")[3:]
    try:
        return date.fromisoformat(found).isoformat() if found else None
    except ValueError:
        return None


def _documents(db: Session, deal: Deal, *types: str) -> list[DocumentRecord]:
    return list(db.scalars(select(DocumentRecord).where(
        DocumentRecord.deal_id == deal.deal_id, DocumentRecord.is_active.is_(True), DocumentRecord.doc_type.in_(types))))


def _mentions(db: Session, docs: list[DocumentRecord], pattern: re.Pattern) -> tuple[list[str], str]:
    """Where the words are printed ("file p.N"), and how much of the files could be searched."""
    found, unread, read = [], 0, 0
    names = {d.doc_id: d.file_name for d in docs}
    for page in db.scalars(select(DocumentPage).where(DocumentPage.doc_id.in_(names)).order_by(DocumentPage.doc_id, DocumentPage.pdf_page_index)):
        path = settings.STORAGE_ROOT / page.text_uri if page.text_uri else None
        text = path.read_text(encoding="utf-8") if path is not None and path.is_file() else ""
        if not text.strip():
            unread += 1
            continue
        read += 1
        if pattern.search(" ".join(text.split())):
            found.append(f"{names[page.doc_id]} p.{page.pdf_page_index}")
    return found, f"{read} readable page(s) searched" + (f"; {unread} page(s) without readable text were not searched" if unread else "")


def _listed(places: list[str]) -> str:
    return ", ".join(places[:3]) + (f" and {len(places) - 3} more" if len(places) > 3 else "")


def _subscription(db: Session, deal: Deal, names: tuple[str, ...]) -> Gap:
    source = "The final demand schedule published by the NSE or BSE"
    _keys, by_name = build_effective_field_map(db, deal.deal_id)
    closing = _pick_single(by_name, "bid_close_date")
    closes = _day(closing.value_text) if closing is not None and closing.is_usable_text and closing.val_status != "NEEDS_REVIEW" else None
    as_of = _day(deal.appraisal_as_of_date)
    if closes and as_of and as_of <= closes:
        why = (f"Bidding is scheduled to close on {closes} ({closing.source_desc}), after the appraisal date {as_of}." if as_of < closes else
               f"Bidding closes on the appraisal date, {closes} ({closing.source_desc}). The files do not show whether final figures were out by then.")
        return Gap(names, why, source, f"Analyst: after bidding closes on {closes}, upload the exchange's final figures and appraise on the new date.", waits=True)
    docs = _documents(db, deal, "EXCHANGE_NSE_BSE")
    found, searched = _mentions(db, docs, _DEMAND)
    if found:
        others = [n for n in SUBSCRIPTION if n not in names and (v := _pick_single(by_name, n)) is not None and v.is_usable_numeric]
        why = f"A demand schedule is mentioned in {_listed(found)}, but no row was read there for: {', '.join(field_label(n) for n in names)}."
        why += f" Read or supplied: {', '.join(field_label(n) for n in others)}." if others else ""
        action = "Reviewer: read that page and enter the figures with the source."
    else:
        why = f"No demand schedule was found in the exchange files of this case ({searched})." if docs else "This case has no exchange file."
        action = "Analyst: upload the exchange's final figures."
    if not closes:
        why += " No single valid closing date is settled either, so the figures may not be out yet."
    return Gap(names, why, source, action)


def _peer_ev_ebitda(db: Session, deal: Deal) -> Gap:
    source = "The peers' own filings, or a licensed market data source with its date"
    action = "Reviewer: enter it with the source. The issuer's own EV / EBITDA does not replace it."
    docs = _documents(db, deal, "RHP", "RHP_ADDENDUM")
    if not docs:
        return Gap(("peer_ev_ebitda",), "This case has no prospectus.", source, action)
    found, searched = _mentions(db, docs, _EV_EBITDA)
    if found:
        why = f"EV / EBITDA is mentioned in {_listed(found)}, but no peer figure was read there."
    else:
        why = f"No mention of EV / EBITDA was found in the prospectus ({searched})."
        if adjusted := _mentions(db, docs, _EV_ADJUSTED)[0]:
            why += f" {_listed(adjusted)} mentions a multiple of adjusted EBITDA, which is a different measure."
    return Gap(("peer_ev_ebitda",), why, source, action)


def critical_gaps(db: Session, deal: Deal) -> list[Gap]:
    """One entry for each reason. Figures with the same reason are together."""
    missing = sorted({f.field_name for f in missing_critical_mandatory_fields(db, deal.deal_id)})
    gaps, others = [], {}
    if subscription := tuple(n for n in SUBSCRIPTION if n in missing):
        gaps.append(_subscription(db, deal, subscription))
    if "peer_ev_ebitda" in missing:
        gaps.append(_peer_ev_ebitda(db, deal))
    specs = {s.name: s for s in get_field_catalog()}
    for name in missing:
        if name in SUBSCRIPTION or name == "peer_ev_ebitda":
            continue
        spec = specs.get(name)
        others.setdefault((bool(spec and spec.derived_metric), spec.target_chapter if spec else "The filed offer documents"), []).append(name)
    for (derived, chapter), names in others.items():
        why = ("It is not printed, and the figures needed to calculate it are missing or held." if derived
               else "No figure with a checked page and quote was found in the active files. It may be absent, or printed in a form that was not read.")
        gaps.append(Gap(tuple(names), why, chapter, "Reviewer: look in that source, and enter the value with its page."))
    return gaps


def exception_details(db: Session, deal: Deal, exceptions: Iterable[ExceptionRecord]) -> dict[str, str]:
    """The stored detail of each exception, followed by the reason while a critical figure is still missing."""
    rows = list(exceptions)
    details = {e.exception_id: e.trigger_detail for e in rows}
    still = [e for e in rows if e.category == "MISSING_MANDATORY_FIELD" and e.severity == "CRITICAL" and e.linked_entity_type == "FIELD"]
    if not still:
        return details
    fields = {f.field_id: f.field_name for f in missing_critical_mandatory_fields(db, deal.deal_id)}
    by_name = {name: gap for gap in critical_gaps(db, deal) for name in gap.names}
    for e in still:
        if gap := by_name.get(fields.get(e.linked_entity_id, "")):
            details[e.exception_id] = f"{e.trigger_detail} Why: {gap.why} Source needed: {gap.source}. Next: {gap.action}"
    return details
