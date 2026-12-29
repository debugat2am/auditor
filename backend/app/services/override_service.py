"""[Proposal module M10] Reviewer Override, Conflict Resolution, and Audit Trail Service (M10).

Enforces AUditor Task 6 & Requirement #7:
- Mandatory non-empty rationale, reviewer identity, and timestamp.
- Preserves original extracted values and page citations untouched in `extracted_fields`.
- Automatically resolves linked field exceptions & triggers zero-LLM recalculation.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AnnualLimitReview,
    AuditEvent,
    Deal,
    DocumentPage,
    DocumentRecord,
    ExceptionRecord,
    ExtractedField,
    FieldOverride,
    PolicyRule,
    ReviewComment,
)
from app.schemas.phase3 import (
    AnnualLimitReviewCreate,
    ExposureSourceRequest,
    ExceptionResolveRequest,
    FieldOverrideCreate,
    PolicyRuleVerifyRequest,
    ReviewCommentCreate,
    SegmentChangeRequest,
)
from app.services.case_integrity import (
    competing_annual_sources,
    evidence_revision,
    figure_on_page,
    financial_year_label,
    page_text_of,
    unread_documents,
)
from app.services.config_loader import CatalogFieldSpec, get_field_catalog
from app.services.exposure_source import governing_exposure
from app.services.financial_engine import (
    build_effective_field_map,
    exposure_amount,
    normalize_override_decimal,
    parse_decimal_safe,
)
from app.services.scenario_service import reassess_after_input_change, require_current_scenario

_CRORE_UNITS = frozenset({"INR_CRORE", "INR_MILLION", "MILLION", "INR_LAKH", "LAKH"})
_UNITS_ALLOWED = {
    "INR": frozenset({"INR"}),
    "INR_CRORE": _CRORE_UNITS,
    "INR_MILLION_OR_CRORE": _CRORE_UNITS,
    "SHARES": frozenset({"SHARES", "LAKH_SHARES", "CRORE_SHARES", "MILLION_SHARES"}),
    "PERCENT": frozenset({"PERCENT"}),
    "RATIO": frozenset({"RATIO"}),
    "COUNT": frozenset({"COUNT"}),
    "DAYS": frozenset({"DAYS"}),
}
# These rows can hold several figures in one text, so a single number is not required.
_LIST_FIELDS = frozenset({"object_amounts_inr", "anchor_per_investor_shares", "pre_post_issue_share_count"})
_MAY_BE_NEGATIVE = frozenset({
    "pat", "ebitda", "net_worth", "average_equity", "operating_cash_flow", "eps_basic_or_diluted", "diluted_eps",
    "nav_per_share", "indicative_gmp_snapshot", "roe_ronw_pct", "roce_pct", "debt_to_equity",
    "working_capital_days", "pe_ratio_at_cap_printed",
})
_MUST_BE_POSITIVE = frozenset({
    "price_band_floor", "price_band_cap", "lot_size_shares", "face_value_per_share", "post_issue_total_shares",
    "total_offer_shares",
})
_NUMBER = re.compile(
    r"(?:₹|Rs\.?|INR)?\s*(?P<open>\()?\s*(?P<sign>[+-])?\s*(?:₹|Rs\.?|INR)?\s*(?:\d[\d,]*(?:\.\d+)?|\.\d+)\s*(?P<close>\))?"
    r"\s*(?P<suffix>%|x|times|days|shares|equity shares|crores?|cr\.?|millions?|mn|lakhs?)?",
    re.IGNORECASE,
)
_SUFFIX_UNIT = (
    ("%", "PERCENT"), ("x", "RATIO"), ("times", "RATIO"), ("days", "DAYS"), ("shares", "SHARES"),
    ("equity", "SHARES"), ("cr", "INR_CRORE"), ("m", "INR_MILLION"), ("lakh", "INR_LAKH"),
)


def _reject(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=message)


def _validated_number(db: Session, field: ExtractedField, spec: CatalogFieldSpec, value: str, unit: str) -> Decimal:
    """One real number, in a unit this field can hold, that does not contradict its paired field."""
    label = field.field_name.replace("_", " ")
    match = _NUMBER.fullmatch(value)
    if match is None or bool(match["open"]) != bool(match["close"]):
        raise _reject(f"Enter one number for {label}. If the source gives no figure, leave the gap open.")
    allowed = _UNITS_ALLOWED[spec.unit]
    if unit not in allowed:
        raise _reject(f"Choose the unit for {label}: {', '.join(sorted(allowed))}.")
    if suffix := (match["suffix"] or "").lower():
        stated = next(u for prefix, u in _SUFFIX_UNIT if suffix.startswith(prefix))
        if stated != unit and not (stated == "INR_MILLION" and unit == "MILLION" or stated == "INR_LAKH" and unit == "LAKH"):
            raise _reject(f"The value says '{match['suffix']}' but the unit is {unit}. Make them agree.")
    number, _ = normalize_override_decimal(value, unit)
    if number is None:
        raise _reject(f"Enter one number for {label}.")
    if field.field_name in _MUST_BE_POSITIVE and number <= 0:
        raise _reject(f"{label} must be greater than zero.")
    if number < 0 and field.field_name not in _MAY_BE_NEGATIVE:
        raise _reject(f"{label} cannot be negative.")
    if spec.unit in {"SHARES", "COUNT"} and number != number.to_integral_value():
        raise _reject(f"{label} must be a whole number.")
    _check_price_band(db, field, number)
    return number


def _check_price_band(db: Session, field: ExtractedField, number: Decimal) -> None:
    pair = {"price_band_cap": "price_band_floor", "price_band_floor": "price_band_cap"}.get(field.field_name)
    if pair is None:
        return
    _, by_name = build_effective_field_map(db, field.deal_id)
    other = next((v.dec_val for v in by_name.get(pair, []) if v.is_usable_numeric and v.period == field.period), None)
    if other is None:
        return
    floor, cap = (other, number) if pair == "price_band_floor" else (number, other)
    if cap < floor:
        raise _reject(f"The cap price ({cap}) cannot be below the floor price ({floor}). Correct the other price first if it is wrong.")


def _annual_period(field: ExtractedField, spec: CatalogFieldSpec, requested: str | None) -> str | None:
    """Placeholder rows for missing annual figures have no year, and every ratio ignores a value without one."""
    if not (field.domain == "financials_kpis" and field.val_status.startswith("MISSING") and field.period == "IPO_OFFER"
            and spec.unit in _UNITS_ALLOWED and field.field_name not in _LIST_FIELDS):
        return None
    if not requested:
        raise _reject("Enter the financial year this figure belongs to, for example FY26.")
    return requested


def _check_stated_basis(field: ExtractedField, basis: str | None) -> None:
    """A reviewer may state a basis the source leaves out. A basis printed in the source is not changed here."""
    if basis in {None, "NOT_STATED", field.acct_basis}:
        return
    label = field.field_name.replace("_", " ")
    if field.domain != "financials_kpis":
        raise _reject(f"{label} has no accounting basis.")
    if field.acct_basis != "NOT_APPLICABLE":
        raise _reject(f"The source states {label} on a {field.acct_basis.lower()} basis. Correct the {basis.lower()} figure instead.")


def apply_field_override(
    db: Session,
    deal: Deal,
    req: FieldOverrideCreate,
) -> FieldOverride:
    """Record a reviewer override without erasing original extracted values/citations."""
    field = db.get(ExtractedField, req.field_id)
    if field is None or field.deal_id != deal.deal_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"ExtractedField '{req.field_id}' not found in deal '{deal.deal_id}'.",
        )

    value = req.revised_value.strip()
    if not value:
        raise _reject("Enter a revised value.")
    eff_unit = (req.revised_unit or field.raw_unit or field.norm_unit or "TEXT").strip()
    spec = next((s for s in get_field_catalog() if s.name == field.field_name), None)
    new_period = None
    if spec is not None and spec.unit in _UNITS_ALLOWED and field.field_name not in _LIST_FIELDS and not field.field_name.startswith("peer_"):
        new_period = _annual_period(field, spec, req.period)
        eff_unit = eff_unit.upper()
        norm_dec: Decimal | None = _validated_number(db, field, spec, value, eff_unit)
    else:
        norm_dec, _ = normalize_override_decimal(value, eff_unit)
    # What the case used until now: an earlier override, or the extracted value.
    prior_override = db.execute(
        select(FieldOverride).where(FieldOverride.field_id == field.field_id).order_by(FieldOverride.created_at.desc())
    ).scalars().first()
    effective_value = prior_override.revised_value if prior_override else field.raw_value
    effective_unit = prior_override.revised_unit if prior_override else field.raw_unit
    prior_period = field.period
    _check_stated_basis(field, req.acct_basis)
    if new_period:
        field.period = new_period

    # A stated basis is carried forward under the name of the reviewer who stated it. A new amount is not new evidence of it.
    basis = prior_override.revised_basis if prior_override else None
    basis_by = prior_override.basis_stated_by if prior_override else None
    if req.acct_basis and req.acct_basis not in {basis, field.acct_basis}:
        basis, basis_by = (None, None) if req.acct_basis == "NOT_STATED" else (req.acct_basis, req.reviewer_id.strip())

    override = FieldOverride(
        override_id=f"ovr-{uuid4().hex[:10]}",
        deal_id=deal.deal_id,
        field_id=field.field_id,
        field_name=field.field_name,
        user_id=req.reviewer_id.strip(),
        reviewer_role=req.reviewer_role,
        original_value=field.raw_value,
        original_unit=field.raw_unit,
        revised_value=value,
        revised_unit=eff_unit,
        revised_basis=basis,
        basis_stated_by=basis_by,
        normalized_revised_dec=str(norm_dec) if norm_dec is not None else None,
        selected_src=(req.selected_src or "REVIEWER_MANUAL_OVERRIDE").strip(),
        reason=req.reason.strip(),
    )
    db.add(override)

    # Preserve original raw_value, raw_unit, norm_dec, doc_id, pdf_page_index, verbatim_quote untouched!
    prior_status = field.val_status
    field.val_status = "OVERRIDDEN"

    # Resolve linked field exceptions cleanly
    linked_exceptions = (
        db.execute(
            select(ExceptionRecord).where(
                ExceptionRecord.deal_id == deal.deal_id,
                ExceptionRecord.linked_entity_type == "FIELD",
                ExceptionRecord.linked_entity_id == field.field_id,
                ExceptionRecord.resolution_status == "OPEN",
            )
        )
        .scalars()
        .all()
    )
    for exc in linked_exceptions:
        exc.resolution_status = "RESOLVED"

    db.flush()

    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=req.reviewer_id.strip(),
            role=req.reviewer_role,
            action_type="FIELD_OVERRIDDEN",
            source_ref=f"{field.field_id}:{field.field_name} ({override.selected_src})",
            before_json=json.dumps(
                {
                    "raw_value": field.raw_value,
                    "raw_unit": field.raw_unit,
                    "effective_value": effective_value,
                    "effective_unit": effective_unit,
                    "effective_basis": prior_override.revised_basis if prior_override else None,
                    "period": prior_period,
                    "prior_val_status": prior_status,
                }
            ),
            after_json=json.dumps(
                {
                    "revised_value": override.revised_value,
                    "revised_unit": override.revised_unit,
                    "revised_basis": override.revised_basis,
                    "basis_stated_by": override.basis_stated_by,
                    "normalized_revised_dec": override.normalized_revised_dec,
                    "period": field.period,
                    "val_status": "OVERRIDDEN",
                }
            ),
            reason=req.reason.strip(),
            version_tag=deal.active_ver,
        )
    )

    reassess_after_input_change(db, deal, f"{field.field_name} was overridden after approval.")
    db.commit()
    db.refresh(override)
    return override


def _field_has_value(db: Session, field_id: str) -> bool:
    field = db.get(ExtractedField, field_id)
    if field is None:
        return False
    if field.val_status == "DERIVED" or field.raw_value or field.norm_dec is not None:
        return True
    return db.execute(select(FieldOverride.override_id).where(FieldOverride.field_id == field_id).limit(1)).first() is not None


def resolve_exception_record(
    db: Session,
    deal: Deal,
    exception_id: str,
    req: ExceptionResolveRequest,
) -> ExceptionRecord:
    """Resolve or acknowledge an open exception with logged rationale and audit trail."""
    exc = db.get(ExceptionRecord, exception_id)
    if exc is None or exc.deal_id != deal.deal_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exception not found.")

    if (
        req.resolution_status == "RESOLVED"
        and exc.category == "MISSING_MANDATORY_FIELD"
        and exc.linked_entity_type == "FIELD"
        and not _field_has_value(db, exc.linked_entity_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "This mandatory field still has no value, so it cannot be marked resolved. "
                "Record a reviewer override with its source, or acknowledge the gap to disclose it."
            ),
        )

    before = {"resolution_status": exc.resolution_status}
    exc.resolution_status = req.resolution_status
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=req.reviewer_id.strip(),
            role=req.role,
            action_type="EXCEPTION_RESOLVED",
            source_ref=f"{exc.exception_id}:{exc.category}",
            before_json=json.dumps(before),
            after_json=json.dumps({"resolution_status": exc.resolution_status}),
            reason=req.reason.strip(),
            version_tag=deal.active_ver,
        )
    )
    db.commit()
    db.refresh(exc)
    return exc


def add_review_comment(
    db: Session,
    deal: Deal,
    req: ReviewCommentCreate,
) -> ReviewComment:
    comment = ReviewComment(
        comment_id=f"cmt-{uuid4().hex[:10]}",
        deal_id=deal.deal_id,
        user_id=req.user_id.strip(),
        target_type=req.target_type,
        target_id=req.target_id.strip(),
        comment_text=req.comment_text.strip(),
    )
    db.add(comment)
    db.flush()
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=req.user_id.strip(),
            role="REVIEWER",
            action_type="REVIEW_COMMENT_ADDED",
            source_ref=f"{req.target_type}:{req.target_id}",
            after_json=json.dumps({"comment_text": comment.comment_text}),
            reason="Reviewer annotation logged",
            version_tag=deal.active_ver,
        )
    )
    db.commit()
    db.refresh(comment)
    return comment


def verify_policy_rule_clause(
    db: Session,
    rule_id: str,
    req: PolicyRuleVerifyRequest,
    deal_id_for_audit: str | None = None,
) -> PolicyRule:
    """Explicit Day-1 policy verification update on a configurable PolicyRule row."""
    rule = db.get(PolicyRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"PolicyRule '{rule_id}' not found.")

    if rule_id == "PC-09" and req.verified:
        raise HTTPException(
            status_code=409,
            detail="PC-09 cannot be verified once for all cases. Record the annual limit and usage evidence for the current bid.",
        )
    before = {"verified": rule.verified, "clause_ref": rule.clause_ref}
    rule.verified = req.verified
    rule.clause_ref = req.clause_ref.strip()
    if deal_id_for_audit:
        db.add(
            AuditEvent(
                event_id=f"evt-{uuid4().hex[:12]}",
                deal_id=deal_id_for_audit,
                actor_id=req.reviewer_id.strip(),
                role="REVIEWER",
                action_type="POLICY_CLAUSE_VERIFIED",
                source_ref=rule.rule_id,
                before_json=json.dumps(before),
                after_json=json.dumps({"verified": rule.verified, "clause_ref": rule.clause_ref}),
                reason=req.reason.strip(),
                version_tag="policy-config",
            )
        )
    db.commit()
    db.refresh(rule)
    return rule


def change_case_segment(db: Session, deal: Deal, req: SegmentChangeRequest, reviewer: str) -> None:
    """Switch the rule pack (Mainboard or SME) with a named reviewer and a reason, then re-check."""
    if deal.segment == req.segment:
        raise _reject("The case already uses this segment.")
    before, deal.segment = deal.segment, req.segment
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=reviewer,
            role="REVIEWER",
            action_type="CASE_SEGMENT_CHANGED",
            source_ref=deal.deal_id,
            before_json=json.dumps({"segment": before}),
            after_json=json.dumps({"segment": req.segment}),
            reason=req.reason.strip(),
            version_tag=deal.active_ver,
        )
    )
    db.flush()
    reassess_after_input_change(db, deal, "The case segment changed after approval.")
    db.commit()


def choose_exposure_source(db: Session, deal: Deal, req: ExposureSourceRequest, reviewer: str) -> None:
    """Record which of the disagreeing exposure files governs, for the current evidence only."""
    if pending := unread_documents(db, deal.deal_id):
        raise _conflict("EVIDENCE_NOT_EXTRACTED", f"Extract the new evidence first: {', '.join(pending[:3])}.")
    revision = evidence_revision(db, deal.deal_id)
    if req.evidence_revision != revision:
        raise _conflict("EVIDENCE_CHANGED", "The evidence changed after this page was opened. Reload it and review the current files.")
    view = governing_exposure(db, deal)
    if view is None or not view.disputed:
        raise _reject("The exposure files do not disagree, so there is nothing to choose.")
    if req.doc_id not in {o["doc_id"] for options in view.disputed.values() for o in options}:
        raise _reject("Choose one of the exposure files that disagree.")
    before = deal.exposure_source_json
    deal.exposure_source_json = json.dumps({"doc_id": req.doc_id, "evidence_revision": revision, "reviewer": reviewer, "reason": req.reason})
    if (settled := governing_exposure(db, deal)) and settled.disputed:
        deal.exposure_source_json = before
        raise _reject(f"That file cannot govern. {settled.dispute_text()}")
    db.add(AuditEvent(
        event_id=f"evt-{uuid4().hex[:12]}", deal_id=deal.deal_id, actor_id=reviewer, role="REVIEWER",
        action_type="EXPOSURE_SOURCE_CHOSEN", source_ref=req.doc_id, before_json=json.dumps(view.disputed),
        after_json=deal.exposure_source_json, reason=req.reason, version_tag=deal.active_ver,
    ))
    db.flush()
    reassess_after_input_change(db, deal, "The governing exposure file was chosen.")
    db.commit()


def _conflict(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"error": code, "message": message})


def _amount_tested(db: Session, deal: Deal, basis: str, allotment: str) -> str | None:
    if basis == "ALLOTMENT":
        return str(parse_decimal_safe(allotment))
    snapshot = governing_exposure(db, deal)
    value = exposure_amount(json.loads(snapshot.policy_inputs_json or "{}").get("application_cr")) if snapshot else None
    return str(value) if value is not None else None


def record_annual_limit_review(
    db: Session, deal: Deal, req: AnnualLimitReviewCreate, reviewer: str
) -> AnnualLimitReview:
    """Record cited PC-09 evidence for the current bid. The verdict is computed, never entered."""
    scenario = require_current_scenario(db, deal.deal_id, req.scenario_id)
    if scenario.proposed_allotment_cr is None:
        raise _reject("The bid has no amount yet. Save a complete bid first.")
    if pending := unread_documents(db, deal.deal_id):
        raise _conflict("EVIDENCE_NOT_EXTRACTED", f"Extract the new evidence first: {', '.join(pending[:3])}.")
    revision = evidence_revision(db, deal.deal_id)
    if req.evidence_revision != revision:
        raise _conflict("EVIDENCE_CHANGED", "The evidence changed after this form was opened. Reload it and review the current files.")
    others = competing_annual_sources(db, deal.deal_id, {req.limit_doc_id, req.usage_doc_id})
    if {d.doc_id for d in others} != set(req.set_aside_doc_ids) or (others and not req.source_choice_reason):
        names = ", ".join(d.file_name for d in others) or "none"
        raise _conflict("COMPETING_SOURCES", f"Say why these other policy and exposure files do not govern: {names}.")
    expected = financial_year_label(deal.appraisal_as_of_date)
    if req.financial_year != expected:
        raise _reject(f"The appraisal date falls in {expected}. Use the limit and usage for that year.")
    limit, used = exposure_amount(req.approved_limit_cr), exposure_amount(req.utilised_cr)
    if limit is None or limit <= 0 or used is None:
        raise _reject("Enter the approved limit and the amount used as plain amounts in INR crore.")
    for doc_id, page_no, amount, doc_type, name in (
        (req.limit_doc_id, req.limit_page, limit, "INVESTMENT_POLICY", "approved limit"),
        (req.usage_doc_id, req.usage_page, used, "EXPOSURE_SUMMARY", "amount used"),
    ):
        doc = db.get(DocumentRecord, doc_id)
        if doc is None or doc.deal_id != deal.deal_id or not doc.is_active:
            raise HTTPException(status_code=404, detail=f"The document cited for the {name} is not active in this case.")
        if doc.doc_type != doc_type:
            raise _reject(f"Cite the {name} from a document filed as {doc_type}.")
        page = db.execute(
            select(DocumentPage).where(DocumentPage.doc_id == doc_id, DocumentPage.pdf_page_index == page_no)
        ).scalars().first()
        if page is None:
            raise _reject(f"{doc.file_name} has no page {page_no}.")
        if not figure_on_page(page_text_of(page), amount):
            raise _reject(f"The {name} ({amount}) is not printed on page {page_no} of {doc.file_name}.")

    review = AnnualLimitReview(
        review_id=f"alr-{uuid4().hex[:10]}",
        deal_id=deal.deal_id,
        scenario_id=scenario.scenario_id,
        bid_allotment_cr=scenario.proposed_allotment_cr,
        financial_year=req.financial_year,
        approved_limit_cr=str(limit),
        utilised_cr=str(used),
        basis=req.basis,
        clause_ref=req.clause_ref.strip(),
        limit_doc_id=req.limit_doc_id,
        limit_page=req.limit_page,
        usage_doc_id=req.usage_doc_id,
        usage_page=req.usage_page,
        evidence_revision=revision,
        segment=deal.segment,
        tested_bid_cr=_amount_tested(db, deal, req.basis, scenario.proposed_allotment_cr),
        set_aside_docs_json=json.dumps(sorted(req.set_aside_doc_ids)),
        source_choice_reason=req.source_choice_reason,
        reviewer_id=reviewer,
        reason=req.reason.strip(),
    )
    db.add(review)
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=reviewer,
            role="REVIEWER",
            action_type="ANNUAL_LIMIT_REVIEWED",
            source_ref=review.review_id,
            after_json=json.dumps(req.model_dump()),
            reason=review.reason,
            version_tag=deal.active_ver,
        )
    )
    db.flush()
    reassess_after_input_change(db, deal, "The annual limit evidence changed after approval.")
    db.commit()
    return review
