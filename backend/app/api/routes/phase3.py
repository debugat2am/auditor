"""Phase 3 endpoints: Financial Calculations, Policy Gates, Scenarios, Overrides & Audit."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import (
    AuditEvent,
    CalculatedMetric,
    ComplianceTest,
    Deal,
    FieldOverride,
    InvestmentScenario,
    PolicyRule,
    ReviewComment,
)
from app.schemas.phase3 import (
    CalculatedMetricView,
    ComplianceNoteUpdate,
    ComplianceTestView,
    EvaluateRequest,
    ExceptionResolveRequest,
    FieldOverrideCreate,
    FieldOverrideView,
    Phase3EvaluationSummary,
    PolicyRuleVerifyRequest,
    ReviewCommentCreate,
    ReviewCommentView,
    ScenarioApproveRequest,
    ScenarioCreate,
    ScenarioView,
)
from app.services.access_control import (
    EXPOSURE_DEPENDENT_RULE_IDS,
    REDACTED,
    AccessContext,
    require_access_context,
    require_write_access,
)
from app.services.financial_engine import compute_and_store_financial_metrics
from app.services.override_service import (
    add_review_comment,
    apply_field_override,
    resolve_exception_record,
    verify_policy_rule_clause,
)
from app.services.policy_engine import compute_clearance_summary, evaluate_policy_compliance
from app.services.scenario_service import (
    approve_scenario,
    create_or_fork_scenario,
    get_latest_scenario,
)

router = APIRouter(tags=["phase3-calculations-policy-review"])


def _get_deal_or_404(deal_id: str, db: Session) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Case '{deal_id}' was not found.",
        )
    return deal


def _metric_to_view(m: CalculatedMetric) -> CalculatedMetricView:
    try:
        lineage = json.loads(m.input_lineage_json or "{}")
    except Exception:
        lineage = {}
    return CalculatedMetricView(
        calc_id=m.calc_id,
        deal_id=m.deal_id,
        scenario_id=m.scenario_id,
        metric_code=m.metric_code,
        formula=m.formula,
        formula_variant=m.formula_variant,
        input_lineage=lineage if isinstance(lineage, dict) else {},
        unrounded_dec_str=m.unrounded_dec_str,
        rounded_display_str=m.rounded_display_str,
        unit=m.unit,
        period=m.period,
        stub_flag=m.stub_flag,
        parity_ok=m.parity_ok,
        excel_cell=m.excel_cell,
        exc_status=m.exc_status,
    )


def _compliance_to_view(
    t: ComplianceTest, rule_names: dict[str, str], ctx: AccessContext
) -> ComplianceTestView:
    try:
        lineage = json.loads(t.inputs_lineage_json or "{}")
    except Exception:
        lineage = {}
    lineage = lineage if isinstance(lineage, dict) else {}
    st = t.status_4state if t.status_4state in {"PASS", "FAIL", "CONDITIONAL", "MANUAL_REVIEW"} else "MANUAL_REVIEW"
    # GAP-15 (OQ-15 provisional): exposure-derived policy tests carry RESTRICTED_EXPOSURE evidence
    # (existing exposure, issuer/instrument limits, sector group). Mask their quantitative payload for
    # callers without restricted clearance while keeping rule id / stage / pass-fail verdict visible.
    threshold, actual_val, headroom, explanation = t.threshold, t.actual_val, t.headroom, (t.explanation or "")
    if t.rule_id in EXPOSURE_DEPENDENT_RULE_IDS and not ctx.can_view_restricted:
        threshold = REDACTED
        actual_val = REDACTED
        headroom = REDACTED
        explanation = REDACTED
        lineage = {}
    return ComplianceTestView(
        test_id=t.test_id,
        deal_id=t.deal_id,
        rule_id=t.rule_id,
        rule_name=rule_names.get(t.rule_id, t.rule_id),
        scenario_id=t.scenario_id,
        lifecycle_stage=t.lifecycle_stage,
        policy_clause=t.policy_clause,
        is_provisional_rule=bool(t.is_provisional_rule),
        threshold=threshold,
        actual_val=actual_val,
        headroom=headroom,
        status_4state=st,  # type: ignore[arg-type]
        auto_blocked_flag=bool(t.auto_blocked_flag),
        explanation=explanation,
        inputs_lineage=lineage,
        reviewer_note=t.reviewer_note,
    )


def _build_summary(db: Session, deal_id: str, ctx: AccessContext) -> Phase3EvaluationSummary:
    rule_names = {
        r.rule_id: (r.uc2_verbatim_rule or r.rule_id)
        for r in db.execute(select(PolicyRule)).scalars().all()
    }
    scenarios = list(
        db.execute(
            select(InvestmentScenario)
            .where(InvestmentScenario.deal_id == deal_id)
            .order_by(InvestmentScenario.scenario_ver.desc())
        )
        .scalars()
        .all()
    )
    active_sc = get_latest_scenario(db, deal_id)
    metrics = list(
        db.execute(
            select(CalculatedMetric)
            .where(CalculatedMetric.deal_id == deal_id)
            .order_by(CalculatedMetric.metric_code.asc())
        )
        .scalars()
        .all()
    )
    tests = list(
        db.execute(
            select(ComplianceTest)
            .where(ComplianceTest.deal_id == deal_id)
            .order_by(ComplianceTest.rule_id.asc())
        )
        .scalars()
        .all()
    )
    overrides = list(
        reversed(
            list(
                db.execute(
                    select(FieldOverride)
                    .where(FieldOverride.deal_id == deal_id)
                    .order_by(FieldOverride.created_at.asc())
                )
                .scalars()
                .all()
            )
        )
    )
    comments = list(
        db.execute(
            select(ReviewComment)
            .where(ReviewComment.deal_id == deal_id)
            .order_by(ReviewComment.created_at.desc())
        )
        .scalars()
        .all()
    )

    # Unit 4B: surface the backend Decimal stop-loss (already stored as a CalculatedMetric) on each
    # scenario view so the UI renders the authoritative value instead of recomputing in JS float.
    stop_loss_map = {
        m.scenario_id: m.rounded_display_str
        for m in metrics
        if m.metric_code == "scenario_stop_loss_trigger_inr" and m.scenario_id
    }

    def _scenario_to_view(s: InvestmentScenario) -> ScenarioView:
        view = ScenarioView.model_validate(s)
        view.stop_loss_trigger_inr = stop_loss_map.get(s.scenario_id)
        return view

    clearance, blockers = compute_clearance_summary(db, deal_id, tests)
    return Phase3EvaluationSummary(
        deal_id=deal_id,
        active_scenario=_scenario_to_view(active_sc) if active_sc else None,
        scenarios=[_scenario_to_view(s) for s in scenarios],
        metrics=[_metric_to_view(m) for m in metrics],
        compliance_tests=[_compliance_to_view(t, rule_names, ctx) for t in tests],
        overrides=[FieldOverrideView.model_validate(o) for o in overrides],
        comments=[ReviewCommentView.model_validate(c) for c in comments],
        overall_clearance_status=clearance,
        clearance_blockers=blockers,
        provisional_policy_notice=(
            "Policy gates PC-01 to PC-10 use configurable provisional rules until clauses are verified against AU Bank's 13-page Investment Policy on Day 1. All calculations run deterministically in Python Decimal (0 LLM calls)."
        ),
        llm_calls_made=0,
    )


@router.get("/api/cases/{deal_id}/phase3", response_model=Phase3EvaluationSummary)
def get_phase3_summary(
    deal_id: str,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> Phase3EvaluationSummary:
    """Return calculated metrics, compliance outcomes, scenario history, overrides & comments."""
    _get_deal_or_404(deal_id, db)
    return _build_summary(db, deal_id, ctx)


@router.post("/api/cases/{deal_id}/evaluate", response_model=Phase3EvaluationSummary)
def evaluate_phase3(
    deal_id: str,
    payload: EvaluateRequest | None = None,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> Phase3EvaluationSummary:
    """Execute deterministic Python Decimal calculations and 4-state policy checks (0 LLM calls)."""
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    req = payload or EvaluateRequest()
    scenario = get_latest_scenario(db, deal_id, scenario_id=req.scenario_id)

    compute_and_store_financial_metrics(db, deal, scenario=scenario)
    evaluate_policy_compliance(
        db,
        deal,
        scenario=scenario,
        strict_clause_verification=req.strict_clause_verification,
    )
    db.commit()
    return _build_summary(db, deal_id, ctx)


@router.post(
    "/api/cases/{deal_id}/scenarios",
    response_model=Phase3EvaluationSummary,
    status_code=status.HTTP_201_CREATED,
)
def create_scenario(
    deal_id: str,
    payload: ScenarioCreate,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> Phase3EvaluationSummary:
    """Create initial bid scenario or fork a new version (preserving any APPROVED version)."""
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    create_or_fork_scenario(db, deal, payload)
    return _build_summary(db, deal_id, ctx)


@router.post(
    "/api/cases/{deal_id}/scenarios/{scenario_id}/approve",
    response_model=Phase3EvaluationSummary,
)
def approve_case_scenario(
    deal_id: str,
    scenario_id: str,
    payload: ScenarioApproveRequest,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> Phase3EvaluationSummary:
    """Approve an active/awaiting-assessment scenario if no hard blockers remain."""
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    approve_scenario(db, deal, scenario_id, payload)
    return _build_summary(db, deal_id, ctx)


@router.post(
    "/api/cases/{deal_id}/overrides",
    response_model=Phase3EvaluationSummary,
    status_code=status.HTTP_201_CREATED,
)
def submit_field_override(
    deal_id: str,
    payload: FieldOverrideCreate,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> Phase3EvaluationSummary:
    """Override a field value or resolve a conflict while preserving original extractions."""
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    apply_field_override(db, deal, payload)
    return _build_summary(db, deal_id, ctx)


@router.post("/api/cases/{deal_id}/exceptions/{exception_id}/resolve")
def resolve_exception_endpoint(
    deal_id: str,
    exception_id: str,
    payload: ExceptionResolveRequest,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> dict[str, Any]:
    """Acknowledge or resolve a non-field exception and refresh policy evaluation."""
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    exc = resolve_exception_record(db, deal, exception_id, payload)
    active_sc = get_latest_scenario(db, deal_id)
    evaluate_policy_compliance(db, deal, scenario=active_sc)
    db.commit()
    return {
        "exception_id": exc.exception_id,
        "resolution_status": exc.resolution_status,
        "category": exc.category,
    }


@router.post(
    "/api/cases/{deal_id}/comments",
    response_model=ReviewCommentView,
    status_code=status.HTTP_201_CREATED,
)
def post_review_comment(
    deal_id: str,
    payload: ReviewCommentCreate,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> ReviewCommentView:
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    cmt = add_review_comment(db, deal, payload)
    return ReviewCommentView.model_validate(cmt)


@router.patch("/api/config/policy-rules/{rule_id}/verify")
def verify_policy_rule_endpoint(
    rule_id: str,
    payload: PolicyRuleVerifyRequest,
    deal_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> dict[str, Any]:
    """Allow human reviewer Day-1 verification of a PolicyRule clause ref."""
    require_write_access(ctx)
    rule = verify_policy_rule_clause(db, rule_id, payload, deal_id_for_audit=deal_id)
    return {
        "rule_id": rule.rule_id,
        "verified": rule.verified,
        "clause_ref": rule.clause_ref,
    }


@router.patch(
    "/api/cases/{deal_id}/compliance/{test_id}/note",
    response_model=ComplianceTestView,
)
def update_compliance_reviewer_note(
    deal_id: str,
    test_id: str,
    payload: ComplianceNoteUpdate,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> ComplianceTestView:
    """Persist a reviewer note on a compliance test with write authorization and audit logging (Unit 4B).

    Does not alter the computed verdict, threshold, or any provisional-governance gate.
    """
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    test = db.get(ComplianceTest, test_id)
    if test is None or test.deal_id != deal_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Compliance test not found.")

    new_note = (payload.reviewer_note or "").strip() or None
    before = {"reviewer_note": test.reviewer_note}
    test.reviewer_note = new_note
    db.flush()
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=payload.reviewer_id.strip() or ctx.effective_role,
            role=ctx.effective_role,
            action_type="COMPLIANCE_NOTE_UPDATED",
            source_ref=f"{test.test_id}:{test.rule_id}",
            before_json=json.dumps(before),
            after_json=json.dumps({"reviewer_note": new_note}),
            reason=(payload.reason or "Reviewer compliance note update").strip(),
            version_tag=deal.active_ver,
        )
    )
    db.commit()
    db.refresh(test)
    rule_names = {
        r.rule_id: (r.uc2_verbatim_rule or r.rule_id)
        for r in db.execute(select(PolicyRule)).scalars().all()
    }
    return _compliance_to_view(test, rule_names, ctx)


@router.get("/api/cases/{deal_id}/audit-events")
def get_deal_audit_events(
    deal_id: str,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> list[dict[str, Any]]:
    """Return full immutable AuditEvent ledger for compliance & verification."""
    _get_deal_or_404(deal_id, db)
    rows = (
        db.execute(
            select(AuditEvent)
            .where(AuditEvent.deal_id == deal_id)
            .order_by(AuditEvent.ts.desc())
        )
        .scalars()
        .all()
    )
    # GAP-15: audit payload fields (source_ref, before/after snapshots, reason) can embed restricted
    # source paths and exposure values; redact them for callers without restricted clearance while
    # keeping the tamper-evident event skeleton (who/what/when) visible.
    show = ctx.can_view_restricted
    return [
        {
            "event_id": r.event_id,
            "deal_id": r.deal_id,
            "actor_id": r.actor_id,
            "role": r.role,
            "action_type": r.action_type,
            "ts": r.ts.isoformat(),
            "source_ref": r.source_ref if show else REDACTED,
            "before_json": r.before_json if show else REDACTED,
            "after_json": r.after_json if show else REDACTED,
            "reason": r.reason if show else REDACTED,
            "version_tag": r.version_tag,
        }
        for r in rows
    ]
