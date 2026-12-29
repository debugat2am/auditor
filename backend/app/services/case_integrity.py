"""Does a stored result still describe the bid, evidence and segment the case holds now?

Every check is computed when read, never stored, so the screen, the approval gate and the exports
cannot disagree about it. Nothing here changes a bid, a source value or a verdict.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import AnnualLimitReview, Deal, DocumentRecord, ExtractionRun, InvestmentScenario
from app.services.config_loader import get_field_catalog
from app.services.display_labels import field_label, label as code_label
from app.services.financial_engine import EffectiveValue, build_effective_field_map, parse_decimal_safe

FULL_RUN = "ALL"
# Verdicts that depend on the bid quantity.
BID_RULES = frozenset({"PC-05", "PC-06", "PC-07", "PC-08", "PC-09", "PC-10"})


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; objects still in the session carry a timezone."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def current_scenario(db: Session, deal_id: str) -> InvestmentScenario | None:
    return db.execute(
        select(InvestmentScenario)
        .where(
            InvestmentScenario.deal_id == deal_id,
            InvestmentScenario.status.in_(["ACTIVE", "AWAITING_ASSESSMENT", "APPROVED"]),
        )
        .order_by(InvestmentScenario.scenario_ver.desc())
    ).scalars().first()


def is_evidence(doc_type: str) -> bool:
    """Sample templates are layout references; they never supply a fact."""
    return doc_type != "SAMPLE_TEMPLATE"


def active_evidence(db: Session, deal_id: str) -> list[DocumentRecord]:
    docs = db.execute(
        select(DocumentRecord)
        .where(DocumentRecord.deal_id == deal_id, DocumentRecord.is_active.is_(True))
        .order_by(DocumentRecord.ingest_ts, DocumentRecord.doc_id)
    ).scalars()
    return [d for d in docs if is_evidence(d.doc_type)]


def evidence_revision(db: Session, deal_id: str) -> str:
    """Fingerprint of the active evidence. Adding or replacing a file changes it; re-reading does not."""
    lines = sorted(f"{d.doc_id}:{d.sha256}" for d in active_evidence(db, deal_id))
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:12]


def last_full_run(db: Session, deal_id: str) -> ExtractionRun | None:
    return db.execute(
        select(ExtractionRun)
        .where(ExtractionRun.deal_id == deal_id, ExtractionRun.scope_domains == FULL_RUN)
        .order_by(ExtractionRun.run_ts.desc())
    ).scalars().first()


def unread_documents(db: Session, deal_id: str) -> list[str]:
    """Active evidence that the last completed extraction did not read, so no figure reflects it."""
    docs = active_evidence(db, deal_id)
    run = last_full_run(db, deal_id)
    if run is None:
        return [d.file_name for d in docs]
    if run.doc_ids_json is not None:
        read = set(json.loads(run.doc_ids_json))
        return [d.file_name for d in docs if d.doc_id not in read]
    # Runs saved by earlier builds did not list their documents.
    return [d.file_name for d in docs if as_utc(d.ingest_ts) > as_utc(run.run_ts)]


def _segment(text: str | None) -> str | None:
    up = (text or "").upper()
    if re.search(r"\bSME\b", up):
        return "SME"
    return "MAINBOARD" if re.search(r"\bMAIN[\s_-]?(?:BOARD|LINE)\b", up) else None


def segment_conflict(deal: Deal, by_name: dict[str, list[EffectiveValue]]) -> dict[str, str] | None:
    """The case segment selects the rule pack, so it must match the cited listing segment."""
    values = [v for v in by_name.get("ipo_segment", []) if v.is_usable_text]
    values.sort(key=lambda v: not v.is_overridden)
    stated = next((s for s in (_segment(v.value_text) for v in values) if s), None)
    if stated is None or stated == deal.segment.upper():
        return None
    return {"case": deal.segment.upper(), "document": stated}


def current_lot_size(by_name: dict[str, list[EffectiveValue]]) -> Decimal | None:
    lots = [v for v in by_name.get("lot_size_shares", []) if v.is_usable_numeric and v.dec_val and v.dec_val > 0]
    lots.sort(key=lambda v: not v.is_overridden)
    return lots[0].dec_val if lots else None


def bid_quantity_issue(scenario: InvestmentScenario | None, by_name: dict[str, list[EffectiveValue]]) -> str | None:
    """A bid entered in lots stops matching its share count when the lot size is corrected."""
    if scenario is None or (scenario.input_mode or "").upper() != "LOTS":
        return None
    lots, stored = parse_decimal_safe(scenario.lots_or_shares), parse_decimal_safe(scenario.proposed_shares_calc)
    lot_size = current_lot_size(by_name)
    if lots is None or stored is None:
        return None
    if lot_size is None:
        return f"The lot size behind {stored:,f} shares is now missing or disputed. Resolve it, then save a new bid version."
    expected = lots * lot_size
    if expected == stored:
        return None
    return (f"Saved bid is {stored:,f} shares, but {lots:f} lots at the current lot size of {lot_size:,f} is "
            f"{expected:,f} shares. Save a new bid version to use the corrected quantity.")


def verdict_holds(db: Session, deal: Deal, scenario: InvestmentScenario | None,
                  by_name: dict[str, list[EffectiveValue]]) -> tuple[str | None, str | None]:
    """(reason to hold every verdict, reason to hold only bid-dependent verdicts)."""
    case_reason = None
    if names := unread_documents(db, deal.deal_id):
        case_reason = f"New evidence has not been extracted yet: {_names(names)}."
    elif clash := segment_conflict(deal, by_name):
        case_reason = _segment_text(clash)
    return case_reason, bid_quantity_issue(scenario, by_name)


def _names(names: list[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _segment_text(clash: dict[str, str]) -> str:
    return (f"This case uses the {code_label(clash['case'])} rules, but the offer document says "
            f"{code_label(clash['document'])}. A reviewer must correct the case segment.")


def integrity_blockers(db: Session, deal_id: str, compliance_tests: list[Any]) -> list[str]:
    deal = db.get(Deal, deal_id)
    if deal is None:
        return []
    _, by_name = build_effective_field_map(db, deal_id)
    scenario = current_scenario(db, deal_id)
    out: list[str] = []
    # A website suggestion can replace the missing-field row. The analyst still needs
    # a verified critical value even after acknowledging its low-confidence warning.
    held = sorted(spec.name for spec in get_field_catalog()
                  if spec.mandatory and spec.severity == "CRITICAL"
                  and any(v.is_held for v in by_name.get(spec.name, [])))
    if held:
        out.append("Unconfirmed critical inputs — " + ", ".join(field_label(name) for name in held)
                   + ". Verify the source and record a correction before approval.")
    if names := unread_documents(db, deal_id):
        out.append(f"{len(names)} document(s) have not been extracted: "
                   f"{_names(names)}. Run extraction and review what changed.")
    if clash := segment_conflict(deal, by_name):
        out.append(_segment_text(clash))
    from app.services.exposure_source import governing_exposure  # that module imports this one

    if (exposure := governing_exposure(db, deal)) and (clash_text := exposure.dispute_text()):
        out.append(clash_text)
    if issue := bid_quantity_issue(scenario, by_name):
        out.append(f"The bid is out of date. {issue}")
    current_id = scenario.scenario_id if scenario else None
    if any(getattr(t, "scenario_id", current_id) != current_id for t in compliance_tests):
        out.append("Stored policy checks belong to a different bid version. Re-run the policy checks.")
    return out


# ---------------------------------------------------------------- PC-09 annual limit evidence


def financial_year_label(day: str | None) -> str | None:
    """Indian financial year of an ISO date: 2026-04-01 to 2027-03-31 is FY27."""
    try:
        d = date.fromisoformat((day or "")[:10])
    except ValueError:
        return None
    return f"FY{(d.year + (d.month >= 4)) % 100:02d}"


ANNUAL_SOURCE_TYPES = {"INVESTMENT_POLICY", "EXPOSURE_SUMMARY"}


def competing_annual_sources(db: Session, deal_id: str, cited: set[str]) -> list[DocumentRecord]:
    """Other active policy and exposure files. The reviewer must say why each does not govern."""
    return [d for d in active_evidence(db, deal_id) if d.doc_type in ANNUAL_SOURCE_TYPES and d.doc_id not in cited]


def latest_annual_review(db: Session, deal_id: str) -> AnnualLimitReview | None:
    return db.execute(
        select(AnnualLimitReview).where(AnnualLimitReview.deal_id == deal_id)
        .order_by(AnnualLimitReview.created_at.desc())
    ).scalars().first()


def annual_review_gap(db: Session, deal: Deal, scenario: InvestmentScenario | None,
                      review: AnnualLimitReview, tested_bid: Decimal | None) -> str | None:
    """Why a recorded review no longer describes the case, or None while it does."""
    if scenario is None or review.scenario_id != scenario.scenario_id or review.bid_allotment_cr != scenario.proposed_allotment_cr:
        return "The bid changed after the annual limit review."
    if review.financial_year != financial_year_label(deal.appraisal_as_of_date):
        return "The appraisal date moved to another financial year."
    if review.segment != deal.segment:
        return "The case segment changed after the annual limit review."
    if review.evidence_revision != evidence_revision(db, deal.deal_id):
        return "The evidence changed after the annual limit review. Review the current files."
    if review.tested_bid_cr != (str(tested_bid) if tested_bid is not None else None):
        return "The amount tested against the annual limit changed after the review."
    return None


def figure_on_page(page_text: str, amount: Decimal) -> bool:
    """True when the page prints this amount as a whole number token (1,200.50 matches 1200.5)."""
    if amount == 0 and re.search(r"\bnil\b", page_text, re.I):
        return True
    # A financial-year label ("FY27") is not an amount.
    tokens = re.findall(r"(?<![\d,])(?<!\d\.)(?<!FY)(?<!FY )\d[\d,]*(?:\.\d+)?(?!\d)", page_text, re.I)
    return any(Decimal(token.replace(",", "")) == amount for token in tokens)


def page_text_of(page: Any) -> str:
    path = settings.STORAGE_ROOT / page.text_uri if page is not None and page.text_uri else None
    return path.read_text(encoding="utf-8") if path is not None and path.exists() else ""
