"""[Proposal module M7] Versioned Investment Bid Scenarios & Approval Service (M7).

Strict non-destructive rule from the submitted Phase 3 proposal Section 7:
- Changing bid inputs creates a new `scenario_ver` rather than mutating history.
- Editing/creating a scenario after an APPROVED version forks with
  `status = 'AWAITING_ASSESSMENT'`, keeping the approved scenario intact.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import ROUND_FLOOR, Decimal, localcontext
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import AuditEvent, ComplianceTest, Deal, InvestmentScenario
from app.schemas.phase3 import ScenarioApproveRequest, ScenarioCreate
from app.services.case_integrity import current_lot_size, current_scenario, evidence_revision
from app.services.financial_engine import (
    ONE_CRORE,
    build_effective_field_map,
    compute_and_store_financial_metrics,
    parse_decimal_safe,
)
from app.services.policy_engine import compute_clearance_summary, evaluate_policy_compliance
from app.services.extraction_audit import finalize_extraction_audit


def get_latest_scenario(db: Session, deal_id: str, scenario_id: str | None = None) -> InvestmentScenario | None:
    if scenario_id:
        sc = db.get(InvestmentScenario, scenario_id)
        if sc and sc.deal_id == deal_id:
            return sc
        return None
    # Prefer active/awaiting/approved newest version
    return current_scenario(db, deal_id)


def require_current_scenario(db: Session, deal_id: str, scenario_id: str) -> InvestmentScenario:
    """Checks are stored per case, so only the newest bid version may be evaluated or approved."""
    sc = db.get(InvestmentScenario, scenario_id)
    if sc is None or sc.deal_id != deal_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found.")
    latest = current_scenario(db, deal_id)
    if latest is None or latest.scenario_id != scenario_id:
        newest = f" v{latest.scenario_ver}" if latest else ""
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "SCENARIO_NOT_CURRENT",
                "message": f"Bid v{sc.scenario_ver} has been replaced by a newer version{newest}. Refresh the case and use the current bid.",
            },
        )
    return sc


def expire_approval(db: Session, deal: Deal, reason: str) -> bool:
    """Withdraw a current approval in the caller's transaction, keeping who and what in the audit trail."""
    active_sc = get_latest_scenario(db, deal.deal_id)
    sc_approved = active_sc is not None and active_sc.status == "APPROVED"
    if deal.status != "APPROVED" and not sc_approved:
        return False
    before = {"deal_status": deal.status, "approved_by": deal.approved_by or (active_sc.approved_by if active_sc else None)}
    if sc_approved:
        before.update(scenario_ver=active_sc.scenario_ver, approved_at=str(active_sc.approved_at or ""))
        active_sc.status, active_sc.approved_by, active_sc.approved_at = "AWAITING_ASSESSMENT", None, None
    if deal.status == "APPROVED":
        deal.status = "AWAITING_REASSESSMENT"
        deal.approved_by = None
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id="system_guard",
            role="SYSTEM",
            action_type="APPROVAL_EXPIRED",
            source_ref=active_sc.scenario_id if active_sc else None,
            before_json=json.dumps(before),
            after_json=json.dumps({"deal_status": deal.status}),
            reason=reason,
            version_tag=deal.active_ver,
        )
    )
    return True


def reassess_after_input_change(db: Session, deal: Deal, reason: str = "A case input changed after approval.") -> None:
    """Invalidate current approvals and refresh checks in the caller's transaction."""
    expire_approval(db, deal, reason)
    active_sc = get_latest_scenario(db, deal.deal_id)
    compute_and_store_financial_metrics(db, deal, scenario=active_sc)
    evaluate_policy_compliance(db, deal, scenario=active_sc)
    # Record post-recalculation exception counts for any extraction run in this session (append-only).
    finalize_extraction_audit(db, deal)


def _compute_bid_quantities(
    db: Session,
    deal_id: str,
    input_mode: str,
    lots_or_shares_str: str,
    assumed_price_str: str,
) -> tuple[Decimal, Decimal]:
    qty = parse_decimal_safe(lots_or_shares_str)
    price = parse_decimal_safe(assumed_price_str)
    if qty is None or qty <= Decimal("0"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bid quantity (lots/shares/amount) must be a positive number.",
        )
    if price is None or price <= Decimal("0"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="assumed_price_inr must be a positive number.",
        )

    with localcontext() as ctx:
        ctx.prec = settings.DECIMAL_PRECISION
        mode = input_mode.upper().strip()
        if mode in {"SHARES", "LOTS"} and qty != qty.to_integral_value():
            raise HTTPException(400, "Shares and lots must be whole numbers.")
        if mode == "SHARES":
            shares = qty
        elif mode == "LOTS":
            _by_k, by_name = build_effective_field_map(db, deal_id)
            lot_size = current_lot_size(by_name)
            if lot_size is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Cannot convert LOTS to shares: lot_size_shares is missing or unresolved.",
                )
            shares = qty * lot_size
        elif mode == "ALLOTMENT_CR":
            raw_shares = (qty * ONE_CRORE) / price
            if raw_shares < 1:
                raise HTTPException(400, "The allotment must cover at least one share.")
            # The amount is a ceiling: rounding up would bid more than the analyst entered.
            shares = raw_shares.to_integral_value(rounding=ROUND_FLOOR)
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported input_mode '{input_mode}'.",
            )
        if shares != shares.to_integral_value():
            raise HTTPException(400, "The lot size must yield whole shares.")
        amount = (shares * price) / ONE_CRORE
        if amount.adjusted() >= settings.DECIMAL_PRECISION - 4:
            raise HTTPException(400, "The bid exceeds the supported amount precision.")
        return shares, amount


def create_or_fork_scenario(
    db: Session,
    deal: Deal,
    payload: ScenarioCreate,
) -> InvestmentScenario:
    """Create v1 or fork vN+1 without overwriting earlier approved scenarios."""
    prop_shares, prop_cr = _compute_bid_quantities(
        db=db,
        deal_id=deal.deal_id,
        input_mode=payload.input_mode,
        lots_or_shares_str=payload.lots_or_shares,
        assumed_price_str=payload.assumed_price_inr,
    )
    mvmt_cr_clean: str | None = None
    if payload.post_cutoff_mvmt == "QUANTIFIED":
        mvmt_cr_clean = payload.post_cutoff_mvmt_cr
    elif payload.post_cutoff_mvmt == "CONFIRMED_ZERO":
        mvmt_cr_clean = "0"

    existing = (
        db.execute(
            select(InvestmentScenario)
            .where(InvestmentScenario.deal_id == deal.deal_id)
            .order_by(InvestmentScenario.scenario_ver.desc())
        )
        .scalars()
        .all()
    )
    prev = existing[0] if existing else None
    prev_status = prev.status if prev else None
    next_ver = (prev.scenario_ver + 1) if prev else 1

    had_approved = any(s.status == "APPROVED" for s in existing)
    # Mark only unapproved active scenarios SUPERSEDED; NEVER touch APPROVED rows!
    for sc in existing:
        if sc.status in {"ACTIVE", "AWAITING_ASSESSMENT"}:
            sc.status = "SUPERSEDED"

    new_status = "AWAITING_ASSESSMENT" if had_approved else "ACTIVE"
    if had_approved and deal.status == "APPROVED":
        deal.status = "AWAITING_REASSESSMENT"
        deal.approved_by = None

    q4 = prop_cr.quantize(Decimal("0.0001"))
    prop_cr_str = str(q4) if prop_cr == q4 else format(prop_cr.normalize(), "f")

    new_sc = InvestmentScenario(
        scenario_id=f"sc-{uuid4().hex[:10]}",
        deal_id=deal.deal_id,
        input_mode=payload.input_mode,
        lots_or_shares=payload.lots_or_shares.strip(),
        assumed_price_inr=payload.assumed_price_inr.strip(),
        proposed_shares_calc=format(prop_shares.to_integral_value(), "f"),
        proposed_allotment_cr=prop_cr_str,
        observed_price_inr=format(payload.observed_price_inr, "f") if payload.observed_price_inr is not None else None,
        post_cutoff_mvmt=payload.post_cutoff_mvmt,
        post_cutoff_mvmt_cr=mvmt_cr_clean,
        scenario_ver=next_ver,
        parent_scenario_id=prev.scenario_id if prev else None,
        author=payload.author.strip(),
        status=new_status,
        notes=payload.notes,
    )
    db.add(new_sc)
    db.flush()

    deal.active_ver = f"v{next_ver}.0"
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=payload.author.strip(),
            role="ANALYST",
            action_type="SCENARIO_FORKED_FROM_APPROVED" if had_approved else "SCENARIO_CREATED",
            source_ref=f"{new_sc.scenario_id} (v{next_ver})",
            before_json=json.dumps({"prev_scenario_id": prev.scenario_id, "prev_status": prev_status}) if prev else None,
            after_json=json.dumps(
                {
                    "scenario_ver": next_ver,
                    "status": new_status,
                    "observed_price_inr": new_sc.observed_price_inr,
                    "assumed_price_inr": new_sc.assumed_price_inr,
                    "proposed_shares_calc": new_sc.proposed_shares_calc,
                    "proposed_allotment_cr": new_sc.proposed_allotment_cr,
                    "post_cutoff_mvmt": new_sc.post_cutoff_mvmt,
                    "post_cutoff_mvmt_cr": new_sc.post_cutoff_mvmt_cr,
                }
            ),
            reason=payload.notes or "Created/updated bid scenario",
            version_tag=deal.active_ver,
        )
    )

    compute_and_store_financial_metrics(db, deal, scenario=new_sc)
    evaluate_policy_compliance(db, deal, scenario=new_sc)
    db.commit()
    db.refresh(new_sc)
    return new_sc


def approve_scenario(
    db: Session,
    deal: Deal,
    scenario_id: str,
    req: ScenarioApproveRequest,
) -> InvestmentScenario:
    """Approve a scenario only if blocking critical/policy gates are clear."""
    sc = db.get(InvestmentScenario, scenario_id)
    if sc is None or sc.deal_id != deal.deal_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found.")
    if sc.status == "SUPERSEDED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot approve a superseded scenario.",
        )
    sc = require_current_scenario(db, deal.deal_id, scenario_id)

    compute_and_store_financial_metrics(db, deal, scenario=sc)
    tests = evaluate_policy_compliance(db, deal, scenario=sc)
    clearance, blockers = compute_clearance_summary(db, deal.deal_id, tests)

    remaining_blockers = list(blockers)
    # Earlier builds could persist a rounded share count beside an unrounded ticket amount.
    shares = parse_decimal_safe(sc.proposed_shares_calc)
    price = parse_decimal_safe(sc.assumed_price_inr)
    amount = parse_decimal_safe(sc.proposed_allotment_cr)
    if shares is None or price is None or shares <= 0 or shares * price / ONE_CRORE != amount:
        remaining_blockers.append("Stored shares and allotment do not reconcile. Create a corrected scenario.")
    if remaining_blockers:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "APPROVAL_BLOCKED",
                "clearance_status": clearance,
                "blockers": remaining_blockers,
            },
        )

    before = {"scenario_status": sc.status, "deal_status": deal.status}
    sc.status = "APPROVED"
    sc.approved_by = req.reviewer_id.strip()
    sc.approved_at = datetime.now(timezone.utc)
    deal.status = "APPROVED"
    deal.approved_by = req.reviewer_id.strip()

    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=req.reviewer_id.strip(),
            role=req.role,
            action_type="SCENARIO_APPROVED",
            source_ref=f"{sc.scenario_id} (v{sc.scenario_ver})",
            before_json=json.dumps(before),
            after_json=json.dumps(
                {
                    "scenario_status": "APPROVED",
                    "approved_by": sc.approved_by,
                    "evidence_revision": evidence_revision(db, deal.deal_id),
                    # The preparer's name is typed in, so this record does not prove separation of duties.
                    "prepared_by_self_declared": sc.author,
                }
            ),
            reason=req.reason.strip(),
            version_tag=deal.active_ver,
        )
    )
    db.commit()
    db.refresh(sc)
    return sc
