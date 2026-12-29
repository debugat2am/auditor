"""Phase 3 endpoints: Financial Calculations, Policy Gates, Scenarios, Overrides & Audit."""

from __future__ import annotations

import json
from uuid import uuid4
from typing import Any

from decimal import Decimal
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.reviewer import require_reviewer
from app.services.extractor import sync_offer_type_from_fields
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
from app.schemas.common import utc_iso
from app.schemas.phase3 import (
    AnnualLimitReviewCreate,
    CalculatedMetricView,
    ComplianceTestView,
    EvaluateRequest,
    EvidenceStateView,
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
    ExposureSourceRequest,
    SegmentChangeRequest,
)
from app.services.exposure_source import LABELS, governing_exposure
from app.services.exposure_template import FILE_NAME, template_bytes
from app.services.case_integrity import bid_quantity_issue, evidence_revision, last_full_run, segment_conflict, unread_documents
from app.services.financial_engine import build_effective_field_map, compute_and_store_financial_metrics, fiscal_window
from app.services.financial_table import history_view
from app.services.override_service import (
    add_review_comment,
    apply_field_override,
    change_case_segment,
    choose_exposure_source,
    record_annual_limit_review,
    resolve_exception_record,
    verify_policy_rule_clause,
)
from app.services.evidence_service import (
    BASELINE_METHODS,
    TIMING_MODES,
    correction_walkthrough,
    effort_ledger,
    extraction_coverage_report,
    record_manual_baseline,
    traceability_audit,
)
from app.services.insight_service import build_metric_lineage, find_binding_constraints
from app.services.policy_engine import compute_clearance_summary, evaluate_policy_compliance
from app.services.scenario_service import (
    approve_scenario,
    create_or_fork_scenario,
    get_latest_scenario,
    require_current_scenario,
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


def _compliance_to_view(t: ComplianceTest, rule_names: dict[str, str]) -> ComplianceTestView:
    try:
        lineage = json.loads(t.inputs_lineage_json or "{}")
    except Exception:
        lineage = {}
    st = t.status_4state if t.status_4state in {"PASS", "FAIL", "CONDITIONAL", "MANUAL_REVIEW"} else "MANUAL_REVIEW"
    return ComplianceTestView(
        test_id=t.test_id,
        deal_id=t.deal_id,
        rule_id=t.rule_id,
        rule_name=rule_names.get(t.rule_id, t.rule_id),
        scenario_id=t.scenario_id,
        lifecycle_stage=t.lifecycle_stage,
        policy_clause=t.policy_clause,
        is_provisional_rule=bool(t.is_provisional_rule),
        threshold=t.threshold,
        actual_val=t.actual_val,
        headroom=t.headroom,
        status_4state=st,  # type: ignore[arg-type]
        auto_blocked_flag=bool(t.auto_blocked_flag),
        explanation=t.explanation or "",
        inputs_lineage=lineage if isinstance(lineage, dict) else {},
        reviewer_note=t.reviewer_note,
    )


def _build_summary(db: Session, deal_id: str) -> Phase3EvaluationSummary:
    rule_names = {
        r.rule_id: (r.uc2_verbatim_rule or r.rule_id)
        for r in db.execute(select(PolicyRule).where(PolicyRule.rule_id != "PC-08_10")).scalars().all()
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

    clearance, blockers = compute_clearance_summary(db, deal_id, tests)
    deal = _get_deal_or_404(deal_id, db)
    _, by_name = build_effective_field_map(db, deal_id)
    exposure = governing_exposure(db, deal)
    scenario_views = [ScenarioView.model_validate(s) for s in scenarios]
    current_view = next((v for v in scenario_views if active_sc and v.scenario_id == active_sc.scenario_id), None)
    if current_view is not None:
        current_view.quantity_issue = bid_quantity_issue(active_sc, by_name)
    years = fiscal_window(by_name)
    return Phase3EvaluationSummary(
        financial_history=None if years[-1].startswith("FY_MISSING") else history_view(by_name, years),
        deal_id=deal_id,
        active_scenario=current_view,
        scenarios=scenario_views,
        metrics=[_metric_to_view(m) for m in metrics],
        compliance_tests=[_compliance_to_view(t, rule_names) for t in tests],
        overrides=[FieldOverrideView.model_validate(o) for o in overrides],
        comments=[ReviewCommentView.model_validate(c) for c in comments],
        overall_clearance_status=clearance,
        clearance_blockers=blockers,
        strict_clause_verification=bool(deal.policy_strict_mode),
        segment_conflict=segment_conflict(deal, by_name),
        exposure_conflict=[{"label": LABELS[key], "options": options} for key, options in exposure.disputed.items()] if exposure else [],
        evidence=EvidenceStateView(
            revision=evidence_revision(db, deal_id),
            extracted_at=run.run_ts if (run := last_full_run(db, deal_id)) else None,
            pending_files=unread_documents(db, deal_id),
        ),
        provisional_policy_notice=(
            "Segment-specific checks require supporting evidence. PC-09 stays in manual review until a reviewer records the annual limit and usage, with page evidence, for the current bid. All calculations run deterministically in Python Decimal (0 LLM calls)."
        ),
        llm_calls_made=0,
    )


@router.get("/api/cases/{deal_id}/phase3", response_model=Phase3EvaluationSummary)
def get_phase3_summary(deal_id: str, db: Session = Depends(get_db)) -> Phase3EvaluationSummary:
    """Return calculated metrics, compliance outcomes, scenario history, overrides & comments."""
    _get_deal_or_404(deal_id, db)
    return _build_summary(db, deal_id)


@router.get("/api/exposure-template")
def exposure_template() -> Response:
    """An empty sheet for the bank balances that the exposure limits need."""
    return Response(template_bytes(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{FILE_NAME}"'})


@router.post("/api/cases/{deal_id}/evaluate", response_model=Phase3EvaluationSummary)
def evaluate_phase3(
    deal_id: str,
    payload: EvaluateRequest | None = None,
    db: Session = Depends(get_db),
) -> Phase3EvaluationSummary:
    """Execute deterministic Python Decimal calculations and 4-state policy checks (0 LLM calls)."""
    deal = _get_deal_or_404(deal_id, db)
    req = payload or EvaluateRequest()
    # Checked before anything is written: an older bid must not replace the current verdicts.
    scenario = (
        require_current_scenario(db, deal_id, req.scenario_id) if req.scenario_id else get_latest_scenario(db, deal_id)
    )

    def verdicts() -> dict[str, str]:
        db.flush()  # sessions run with autoflush off; read the rows just written, not the deleted set
        return {
            t.rule_id: t.status_4state
            for t in db.execute(select(ComplianceTest).where(ComplianceTest.deal_id == deal_id)).scalars()
        }

    before = verdicts()
    strict_before = bool(deal.policy_strict_mode)
    if req.strict_clause_verification is not None:
        deal.policy_strict_mode = req.strict_clause_verification
    compute_and_store_financial_metrics(db, deal, scenario=scenario)
    evaluate_policy_compliance(db, deal, scenario=scenario)
    after = verdicts()
    changed = {r: {"before": before.get(r), "after": s} for r, s in sorted(after.items()) if before.get(r) != s}
    # Every explicit evaluation is recorded, including its strict setting and any verdict change.
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal_id,
            actor_id=req.actor_id,
            role="ANALYST",
            action_type="POLICY_RE_EVALUATED",
            source_ref=scenario.scenario_id if scenario else None,
            before_json=json.dumps({"strict_clause_verification": strict_before, "verdicts": before}),
            after_json=json.dumps({
                "strict_clause_verification": bool(deal.policy_strict_mode),
                "verdicts": after,
                "changed": changed,
            }),
            reason=(
                f"Policy checks re-run{' in strict mode' if deal.policy_strict_mode else ''}: "
                + (", ".join(f"{r} {c['before'] or 'new'} → {c['after']}" for r, c in changed.items()) or "no verdict changed")
            ),
            version_tag=deal.active_ver,
        )
    )
    db.commit()
    return _build_summary(db, deal_id)


@router.post(
    "/api/cases/{deal_id}/scenarios",
    response_model=Phase3EvaluationSummary,
    status_code=status.HTTP_201_CREATED,
)
def create_scenario(
    deal_id: str,
    payload: ScenarioCreate,
    db: Session = Depends(get_db),
) -> Phase3EvaluationSummary:
    """Create initial bid scenario or fork a new version (preserving any APPROVED version)."""
    deal = _get_deal_or_404(deal_id, db)
    create_or_fork_scenario(db, deal, payload)
    return _build_summary(db, deal_id)


@router.get("/api/reviewer/session")
def reviewer_session(reviewer: str = Depends(require_reviewer)) -> dict[str, str]:
    """Confirm a reviewer token without side effects, so the UI can show who is signed in."""
    return {"reviewer_id": reviewer, "role": "REVIEWER"}


@router.post(
    "/api/cases/{deal_id}/scenarios/{scenario_id}/approve",
    response_model=Phase3EvaluationSummary,
)
def approve_case_scenario(
    deal_id: str,
    scenario_id: str,
    payload: ScenarioApproveRequest,
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> Phase3EvaluationSummary:
    """Approve an active/awaiting-assessment scenario if no hard blockers remain."""
    deal = _get_deal_or_404(deal_id, db)
    approve_scenario(db, deal, scenario_id, payload.model_copy(update={"reviewer_id": reviewer, "role": "REVIEWER"}))
    return _build_summary(db, deal_id)


@router.post(
    "/api/cases/{deal_id}/overrides",
    response_model=Phase3EvaluationSummary,
    status_code=status.HTTP_201_CREATED,
)
def submit_field_override(
    deal_id: str,
    payload: FieldOverrideCreate,
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> Phase3EvaluationSummary:
    """Override a field value or resolve a conflict while preserving original extractions."""
    deal = _get_deal_or_404(deal_id, db)
    apply_field_override(db, deal, payload.model_copy(update={"reviewer_id": reviewer, "reviewer_role": "REVIEWER"}))
    if sync_offer_type_from_fields(db, deal, actor_id=reviewer):
        db.commit()
    return _build_summary(db, deal_id)


@router.post("/api/cases/{deal_id}/segment", response_model=Phase3EvaluationSummary)
def change_segment(
    deal_id: str,
    payload: SegmentChangeRequest,
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> Phase3EvaluationSummary:
    """Correct the case segment, which selects the Mainboard or SME rule pack."""
    change_case_segment(db, _get_deal_or_404(deal_id, db), payload, reviewer)
    return _build_summary(db, deal_id)


@router.post("/api/cases/{deal_id}/exposure-source", response_model=Phase3EvaluationSummary)
def set_exposure_source(
    deal_id: str,
    payload: ExposureSourceRequest,
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> Phase3EvaluationSummary:
    """Settle which exposure file governs when two for the same date disagree."""
    choose_exposure_source(db, _get_deal_or_404(deal_id, db), payload, reviewer)
    return _build_summary(db, deal_id)


@router.post(
    "/api/cases/{deal_id}/annual-limit-review",
    response_model=Phase3EvaluationSummary,
    status_code=status.HTTP_201_CREATED,
)
def submit_annual_limit_review(
    deal_id: str,
    payload: AnnualLimitReviewCreate,
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> Phase3EvaluationSummary:
    """Record cited annual-limit evidence for the current bid (PC-09)."""
    record_annual_limit_review(db, _get_deal_or_404(deal_id, db), payload, reviewer)
    return _build_summary(db, deal_id)


@router.post("/api/cases/{deal_id}/exceptions/{exception_id}/resolve")
def resolve_exception_endpoint(
    deal_id: str,
    exception_id: str,
    payload: ExceptionResolveRequest,
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Acknowledge or resolve a non-field exception and refresh policy evaluation."""
    deal = _get_deal_or_404(deal_id, db)
    exc = resolve_exception_record(db, deal, exception_id, payload.model_copy(update={"reviewer_id": reviewer, "role": "REVIEWER"}))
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
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> ReviewCommentView:
    deal = _get_deal_or_404(deal_id, db)
    cmt = add_review_comment(db, deal, payload.model_copy(update={"user_id": reviewer}))
    return ReviewCommentView.model_validate(cmt)


@router.patch("/api/config/policy-rules/{rule_id}/verify")
def verify_policy_rule_endpoint(
    rule_id: str,
    payload: PolicyRuleVerifyRequest,
    deal_id: str | None = Query(default=None),
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Allow human reviewer Day-1 verification of a PolicyRule clause ref."""
    rule = verify_policy_rule_clause(db, rule_id, payload.model_copy(update={"reviewer_id": reviewer}), deal_id_for_audit=deal_id)
    return {
        "rule_id": rule.rule_id,
        "verified": rule.verified,
        "clause_ref": rule.clause_ref,
    }


@router.get("/api/cases/{deal_id}/audit-events")
def get_deal_audit_events(deal_id: str, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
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
    return [
        {
            "event_id": r.event_id,
            "deal_id": r.deal_id,
            "actor_id": r.actor_id,
            "role": r.role,
            "action_type": r.action_type,
            "ts": utc_iso(r.ts),
            "source_ref": r.source_ref,
            "before_json": r.before_json,
            "after_json": r.after_json,
            "reason": r.reason,
            "version_tag": r.version_tag,
        }
        for r in rows
    ]


@router.get("/api/cases/{deal_id}/binding-constraints")
def get_binding_constraints(deal_id: str, scenario_id: str | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Largest ticket each holding/exposure rule allows (provisional, deterministic)."""
    deal = _get_deal_or_404(deal_id, db)
    return find_binding_constraints(db, deal, scenario_id)


@router.get("/api/cases/{deal_id}/metrics/{calc_id}/lineage")
def get_metric_lineage(deal_id: str, calc_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """'Why this number?' chain for one calculated metric."""
    deal = _get_deal_or_404(deal_id, db)
    res = build_metric_lineage(db, deal, calc_id)
    if res is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Metric not found for this case.")
    return res


class ManualBaselineRequest(BaseModel):
    minutes: Decimal = Field(gt=0, le=100000)
    method: str = Field(description="STOPWATCH_TIMED or SELF_REPORTED_ESTIMATE")
    mode: str = Field(default="MANUAL", description="MANUAL or TOOL_ASSISTED")
    scope: str = Field(min_length=3, max_length=300, description="What the manual timing covered")
    notes: str | None = Field(default=None, max_length=2000)


@router.get("/api/cases/{deal_id}/effort-ledger")
def get_effort_ledger(deal_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Measured runtime, recorded reviewer actions and any manual baseline. No claim without a baseline."""
    return effort_ledger(db, _get_deal_or_404(deal_id, db))


@router.post("/api/cases/{deal_id}/effort-ledger/baseline", status_code=status.HTTP_201_CREATED)
def post_manual_baseline(
    deal_id: str,
    payload: ManualBaselineRequest,
    reviewer: str = Depends(require_reviewer),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Record a manual-process timing as an append-only audit event."""
    deal = _get_deal_or_404(deal_id, db)
    if payload.method not in BASELINE_METHODS:
        raise HTTPException(status_code=422, detail=f"method must be one of {', '.join(BASELINE_METHODS)}")
    if payload.mode not in TIMING_MODES:
        raise HTTPException(status_code=422, detail=f"mode must be one of {', '.join(TIMING_MODES)}")
    record_manual_baseline(
        db, deal, minutes=payload.minutes, method=payload.method, measured_by=reviewer,
        scope=payload.scope, notes=payload.notes, mode=payload.mode,
    )
    return effort_ledger(db, deal)


@router.get("/api/cases/{deal_id}/walkthrough")
def get_walkthrough(deal_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Read-only replay: conflict, reviewer decision, recalculation and the live approval gate."""
    return correction_walkthrough(db, _get_deal_or_404(deal_id, db))


@router.get("/api/cases/{deal_id}/extraction-coverage")
def get_extraction_coverage(deal_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Mandatory-field coverage with every gap listed. Coverage only, not accuracy."""
    return extraction_coverage_report(db, _get_deal_or_404(deal_id, db))


@router.get("/api/cases/{deal_id}/traceability-audit")
def get_traceability_audit(deal_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Independent re-check of every value and metric the IC Note can use."""
    return traceability_audit(db, _get_deal_or_404(deal_id, db))
