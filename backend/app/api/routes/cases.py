"""Baseline Deal / Case persistence endpoints for Phase 1."""

from __future__ import annotations

import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import (
    AuditEvent,
    ComplianceTest,
    Deal,
    DocumentRecord,
    ExceptionRecord,
    ExtractedField,
    PolicyRule,
)
from app.schemas.case import AuditEventSummary, CaseCreate, CaseDetail, CaseSummary
from app.services.access_control import AccessContext, require_access_context, require_write_access
from app.services.extractor import run_deal_extraction
from app.services.financial_engine import compute_and_store_financial_metrics
from app.services.page_indexer import DuplicateDocumentError, ingest_and_index_document
from app.services.policy_engine import compute_clearance_summary, evaluate_policy_compliance
from app.services.scenario_service import create_or_fork_scenario, get_latest_scenario
from app.services.synthetic_bundle import generate_synthetic_demo_bundle
from app.schemas.phase3 import ScenarioCreate

router = APIRouter(prefix="/api/cases", tags=["cases"])


def _case_metrics_summary(deal: Deal, db: Session) -> dict:
    """Compute operational dashboard counts and clearance verdict for a Deal."""
    doc_count = (
        db.execute(
            select(func.count()).select_from(DocumentRecord).where(DocumentRecord.deal_id == deal.deal_id)
        ).scalar()
        or 0
    )
    fields = list(
        db.execute(select(ExtractedField).where(ExtractedField.deal_id == deal.deal_id)).scalars().all()
    )
    pending_fields = sum(
        1
        for f in fields
        if f.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "CONFLICTING", "NEEDS_REVIEW"}
    )
    total_excs = (
        db.execute(select(func.count()).select_from(ExceptionRecord).where(ExceptionRecord.deal_id == deal.deal_id)).scalar()
        or 0
    )
    open_excs = list(
        db.execute(
            select(ExceptionRecord).where(
                ExceptionRecord.deal_id == deal.deal_id,
                ExceptionRecord.resolution_status == "OPEN",
            )
        )
        .scalars()
        .all()
    )
    open_conflicts = sum(1 for e in open_excs if e.category == "CONFLICTING_SOURCE_VALUES")
    tests = list(
        db.execute(select(ComplianceTest).where(ComplianceTest.deal_id == deal.deal_id)).scalars().all()
    )
    gate_status = "NOT_EVALUATED"
    if tests:
        gate_status, _blockers = compute_clearance_summary(db, deal.deal_id, tests)
    elif open_excs:
        gate_status = "PENDING_POLICY_EVALUATION"

    return {
        "document_count": int(doc_count),
        "extracted_fields_count": len(fields),
        "pending_fields_count": int(pending_fields),
        "open_conflicts_count": int(open_conflicts),
        "open_exceptions_count": len(open_excs),
        "exceptions_count": int(total_excs),
        "policy_gate_status": gate_status,
    }


def _to_case_summary(deal: Deal, db: Session) -> CaseSummary:
    counts = _case_metrics_summary(deal, db)
    return CaseSummary(
        deal_id=deal.deal_id,
        issuer_name=deal.issuer_name,
        segment=deal.segment,
        offer_type=deal.offer_type,
        appraisal_as_of_date=deal.appraisal_as_of_date,
        active_ver=deal.active_ver,
        status=deal.status,
        is_synthetic_demo=deal.is_synthetic_demo,
        prepared_by=deal.prepared_by,
        approved_by=deal.approved_by,
        created_at=deal.created_at,
        updated_at=deal.updated_at,
        document_count=counts["document_count"],
        extracted_fields_count=counts["extracted_fields_count"],
        pending_fields_count=counts["pending_fields_count"],
        open_conflicts_count=counts["open_conflicts_count"],
        open_exceptions_count=counts["open_exceptions_count"],
        policy_gate_status=counts["policy_gate_status"],
    )


@router.get("", response_model=list[CaseSummary])
def list_cases(db: Session = Depends(get_db)) -> list[CaseSummary]:
    """List all IPO appraisal cases ordered newest-first with operational counts."""
    stmt = select(Deal).order_by(Deal.created_at.desc())
    deals = list(db.execute(stmt).scalars().all())
    return [_to_case_summary(d, db) for d in deals]


@router.post("", response_model=CaseSummary, status_code=status.HTTP_201_CREATED)
def create_case(
    payload: CaseCreate,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> Deal:
    """Create a new IPO appraisal deal workspace and record an audit event."""
    require_write_access(ctx)
    deal_id = f"deal-{uuid4().hex[:10]}"
    deal = Deal(
        deal_id=deal_id,
        issuer_name=payload.issuer_name.strip(),
        segment=payload.segment,
        offer_type=payload.offer_type,
        appraisal_as_of_date=payload.appraisal_as_of_date.strip(),
        active_ver="v0.1",
        status="DRAFT",
        is_synthetic_demo=payload.is_synthetic_demo,
        prepared_by=payload.prepared_by.strip(),
    )
    db.add(deal)
    db.flush()

    audit = AuditEvent(
        event_id=f"evt-{uuid4().hex[:12]}",
        deal_id=deal_id,
        actor_id=payload.prepared_by.strip(),
        role="ANALYST",
        action_type="CASE_CREATED",
        source_ref="UI_CASE_CREATION",
        before_json=None,
        after_json=json.dumps(
            {
                "issuer_name": deal.issuer_name,
                "segment": deal.segment,
                "offer_type": deal.offer_type,
                "appraisal_as_of_date": deal.appraisal_as_of_date,
                "is_synthetic_demo": deal.is_synthetic_demo,
            }
        ),
        reason="Initial Phase 1 IPO appraisal deal creation",
        version_tag="v0.1",
    )
    db.add(audit)
    db.commit()
    db.refresh(deal)
    return _to_case_summary(deal, db)


@router.post("/demo/ensure", response_model=CaseDetail)
def ensure_synthetic_demo_case(
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> CaseDetail:
    """Create or retrieve the cleanly labeled `Synthetic Aero Optics Ltd (DEMO)` workspace."""
    require_write_access(ctx)
    existing = (
        db.execute(
            select(Deal)
            .where(Deal.is_synthetic_demo.is_(True))
            .order_by(Deal.created_at.asc())
        )
        .scalars()
        .all()
    )
    demo_deal = next(
        (d for d in existing if "aero optics" in d.issuer_name.lower()),
        existing[0] if existing else None,
    )
    if demo_deal is None:
        demo_deal = Deal(
            deal_id=f"deal-{uuid4().hex[:10]}",
            issuer_name="Synthetic Aero Optics Ltd (DEMO)",
            segment="MAINBOARD",
            offer_type="MIXED",
            appraisal_as_of_date="2026-10-15",
            active_ver="v0.1",
            status="DRAFT",
            is_synthetic_demo=True,
            prepared_by="analyst_demo",
        )
        db.add(demo_deal)
        db.flush()
        db.add(
            AuditEvent(
                event_id=f"evt-{uuid4().hex[:12]}",
                deal_id=demo_deal.deal_id,
                actor_id="analyst_demo",
                role="ANALYST",
                action_type="CASE_CREATED",
                source_ref="DEMO_INITIALIZER",
                after_json=json.dumps({"issuer_name": demo_deal.issuer_name, "is_synthetic_demo": True}),
                reason="Initialized synthetic demonstration case",
                version_tag="v0.1",
            )
        )
        db.commit()

    doc_cnt = (
        db.execute(select(func.count()).select_from(DocumentRecord).where(DocumentRecord.deal_id == demo_deal.deal_id)).scalar()
        or 0
    )
    if doc_cnt == 0:
        for spec in generate_synthetic_demo_bundle(issuer_name=demo_deal.issuer_name):
            try:
                ingest_and_index_document(
                    db=db,
                    deal=demo_deal,
                    file_name=spec.file_name,
                    content=spec.content,
                    doc_type=spec.doc_type,
                    confidentiality=spec.confidentiality,
                    version_dt=spec.version_dt,
                    source_owner="synthetic_demo_generator",
                    retrieval_ts=spec.version_dt,
                    is_synthetic_doc=True,
                    allow_ocr=True,
                    actor_id="synthetic_demo",
                )
            except DuplicateDocumentError:
                continue

    fld_cnt = (
        db.execute(select(func.count()).select_from(ExtractedField).where(ExtractedField.deal_id == demo_deal.deal_id)).scalar()
        or 0
    )
    if fld_cnt == 0:
        run_deal_extraction(db, demo_deal, use_llm_if_configured=False, actor_id="synthetic_demo")
        if get_latest_scenario(db, demo_deal.deal_id) is None:
            create_or_fork_scenario(
                db,
                demo_deal,
                ScenarioCreate(
                    input_mode="ALLOTMENT_CR",
                    lots_or_shares="5.00",
                    assumed_price_inr="220",
                    post_cutoff_mvmt="CONFIRMED_ZERO",
                    author="analyst_demo",
                    notes="Initial synthetic benchmark bid scenario (INR 5.00 Cr @ INR 220).",
                ),
            )
        else:
            compute_and_store_financial_metrics(db, demo_deal, scenario=get_latest_scenario(db, demo_deal.deal_id))
            evaluate_policy_compliance(db, demo_deal, scenario=get_latest_scenario(db, demo_deal.deal_id))
            db.commit()

    return get_case(demo_deal.deal_id, db)


@router.get("/{deal_id}", response_model=CaseDetail)
def get_case(deal_id: str, db: Session = Depends(get_db)) -> CaseDetail:
    """Return a single IPO case plus recent audit trail, operational counts, and policy rule count."""
    deal = db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Case '{deal_id}' was not found.",
        )

    events = (
        db.execute(
            select(AuditEvent)
            .where(AuditEvent.deal_id == deal_id)
            .order_by(AuditEvent.ts.desc())
            .limit(20)
        )
        .scalars()
        .all()
    )
    policy_count = db.execute(select(func.count()).select_from(PolicyRule)).scalar() or 0
    counts = _case_metrics_summary(deal, db)

    return CaseDetail(
        deal_id=deal.deal_id,
        issuer_name=deal.issuer_name,
        segment=deal.segment,
        offer_type=deal.offer_type,
        appraisal_as_of_date=deal.appraisal_as_of_date,
        active_ver=deal.active_ver,
        status=deal.status,
        is_synthetic_demo=deal.is_synthetic_demo,
        prepared_by=deal.prepared_by,
        approved_by=deal.approved_by,
        created_at=deal.created_at,
        updated_at=deal.updated_at,
        recent_audit_events=[AuditEventSummary.model_validate(e) for e in events],
        seeded_policy_rules_count=int(policy_count),
        **counts,
    )
