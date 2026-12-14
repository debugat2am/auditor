"""[Proposal module M10] Reviewer Override, Conflict Resolution, and Audit Trail Service (M10).

Enforces AUditor Task 6 & Requirement #7:
- Mandatory non-empty rationale, reviewer identity, and timestamp.
- Preserves original extracted values and page citations untouched in `extracted_fields`.
- Automatically resolves linked field exceptions & triggers zero-LLM recalculation.
"""

from __future__ import annotations

import json
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AuditEvent,
    Deal,
    ExceptionRecord,
    ExtractedField,
    FieldOverride,
    PolicyRule,
    ReviewComment,
)
from app.schemas.phase3 import (
    ExceptionResolveRequest,
    FieldOverrideCreate,
    PolicyRuleVerifyRequest,
    ReviewCommentCreate,
)
from app.services.financial_engine import (
    compute_and_store_financial_metrics,
    normalize_override_decimal,
)
from app.services.policy_engine import evaluate_policy_compliance
from app.services.scenario_service import get_latest_scenario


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

    eff_unit = (req.revised_unit or field.raw_unit or field.norm_unit or "TEXT").strip()
    norm_dec, norm_u = normalize_override_decimal(req.revised_value.strip(), eff_unit)

    override = FieldOverride(
        override_id=f"ovr-{uuid4().hex[:10]}",
        deal_id=deal.deal_id,
        field_id=field.field_id,
        field_name=field.field_name,
        user_id=req.reviewer_id.strip(),
        reviewer_role=req.reviewer_role,
        original_value=field.raw_value,
        original_unit=field.raw_unit,
        revised_value=req.revised_value.strip(),
        revised_unit=eff_unit,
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
                    "prior_val_status": prior_status,
                }
            ),
            after_json=json.dumps(
                {
                    "revised_value": override.revised_value,
                    "revised_unit": override.revised_unit,
                    "normalized_revised_dec": override.normalized_revised_dec,
                    "val_status": "OVERRIDDEN",
                }
            ),
            reason=req.reason.strip(),
            version_tag=deal.active_ver,
        )
    )

    # Deterministically recompute financial metrics & policy gates with zero LLM calls
    active_sc = get_latest_scenario(db, deal.deal_id)
    if deal.status == "APPROVED":
        deal.status = "AWAITING_REASSESSMENT"
        deal.approved_by = None
    if active_sc and active_sc.status == "APPROVED":
        active_sc.status = "AWAITING_ASSESSMENT"
        active_sc.approved_by = None
        active_sc.approved_at = None
    compute_and_store_financial_metrics(db, deal, scenario=active_sc)
    evaluate_policy_compliance(db, deal, scenario=active_sc)

    db.commit()
    db.refresh(override)
    return override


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
        raise HTTPException(status_code=409, detail="Annual envelope requires a policy pack update.")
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
