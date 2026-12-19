"""Regression tests for the Phase 1 independent-review findings (F1, F2, F6; Dec 2026).

Each test names the reviewer-visible contradiction it guards against.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import AuditEvent, ComplianceTest, Deal, ExceptionRecord, PolicyRule
from app.schemas.phase3 import ScenarioApproveRequest
from app.services.financial_engine import compute_and_store_financial_metrics
from app.services.policy_engine import (
    compute_clearance_summary,
    evaluate_policy_compliance,
    missing_critical_mandatory_fields,
)
from app.services.scenario_service import approve_scenario, get_latest_scenario, reassess_after_input_change
from tests.test_phase3_engine import _make_isolated_env, _seed_deal_and_fields


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    app, engine, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        yield app, sessions
    finally:
        engine.dispose()


# ---------------------------------------------------------------- F1: missing mandatory data stays a blocker


def test_acknowledging_every_missing_field_exception_keeps_the_missing_data_blocker(workspace, reviewer_headers):
    """R7: acknowledging all critical exceptions removed the blocker while 12 mandatory fields were still empty."""
    app, sessions = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        with sessions() as db:
            missing = missing_critical_mandatory_fields(db, deal_id)
            open_excs = db.execute(select(ExceptionRecord).where(
                ExceptionRecord.deal_id == deal_id, ExceptionRecord.resolution_status == "OPEN",
            )).scalars().all()
            missing_exc = [e for e in open_excs if e.category == "MISSING_MANDATORY_FIELD"]
        assert missing and missing_exc, "demo case must carry missing mandatory fields for this test"

        # RESOLVED is refused while the field has no value; ACKNOWLEDGED (disclosure) is allowed.
        first = missing_exc[0]
        refused = client.post(f"/api/cases/{deal_id}/exceptions/{first.exception_id}/resolve",
                              json={"resolution_status": "RESOLVED", "reason": "looks fine"})
        assert refused.status_code == 400 and "still has no value" in refused.json()["detail"]
        for exc in open_excs:
            r = client.post(f"/api/cases/{deal_id}/exceptions/{exc.exception_id}/resolve",
                            json={"resolution_status": "ACKNOWLEDGED", "reason": "Disclosed gap for IC"})
            assert r.status_code == 200, r.text

        summary = client.get(f"/api/cases/{deal_id}/phase3").json()
        assert summary["overall_clearance_status"] != "READY_FOR_IC_APPROVAL"
        blocker = next(b for b in summary["clearance_blockers"] if b.startswith("Mandatory data missing"))
        assert f"for {len({f.field_name for f in missing})} critical field" in blocker
        assert "accepted by a reviewer as disclosed gaps" in blocker


def test_missing_data_blocks_even_when_every_policy_check_passes(workspace):
    """The gate must not depend on exceptions alone: a missing mandatory field blocks a clean policy run."""
    _, sessions = workspace
    with sessions() as db:
        deal, fields = _seed_deal_and_fields(db)
        target = next(iter(fields.values()))
        target.raw_value, target.norm_dec, target.val_status = None, None, "MISSING_CRITICAL"
        db.commit()
        if not any(f.field_id == target.field_id for f in missing_critical_mandatory_fields(db, deal.deal_id)):
            pytest.skip("first seeded field is not mandatory in the catalog")

        class _Pass:
            rule_id, status_4state, is_provisional_rule, auto_blocked_flag = "PC-01", "PASS", False, False

        status, blockers = compute_clearance_summary(db, deal.deal_id, [_Pass()])
        assert status == "BLOCKED_EXCEPTIONS_OR_MANUAL_REVIEW"
        assert any(b.startswith("Mandatory data missing") for b in blockers)


# ---------------------------------------------------------------- F2: every explicit evaluation is audited


def _seed_with_unverified_pc02(db):
    """Every shipped rule but PC-09 is human-verified, so strict mode needs an unverified passing rule.

    Only this temp database is changed; policy_rules.yaml is untouched.
    """
    deal, fields = _seed_deal_and_fields(db)
    db.get(PolicyRule, "PC-02").verified = False
    db.commit()
    return deal


def _verdicts(db, deal_id):
    return {t.rule_id: t.status_4state for t in db.execute(select(ComplianceTest).where(ComplianceTest.deal_id == deal_id)).scalars()}


def test_every_explicit_evaluation_is_audited_with_strict_setting_and_outcomes(workspace):
    """R1: a strict-mode re-run changed verdicts with no audit event (14 → 14 events)."""
    app, sessions = workspace
    with sessions() as db:
        deal_id = _seed_with_unverified_pc02(db).deal_id
    with TestClient(app) as client:
        assert client.post(f"/api/cases/{deal_id}/evaluate", json={}).status_code == 200
        with sessions() as db:
            assert _verdicts(db, deal_id)["PC-02"] == "PASS"
        strict = client.post(f"/api/cases/{deal_id}/evaluate", json={"strict_clause_verification": True})
        assert strict.status_code == 200 and strict.json()["strict_clause_verification"] is True
        again = client.post(f"/api/cases/{deal_id}/evaluate", json={})  # omitted flag keeps the stored setting
        assert again.json()["strict_clause_verification"] is True

    with sessions() as db:
        events = db.execute(select(AuditEvent).where(
            AuditEvent.deal_id == deal_id, AuditEvent.action_type == "POLICY_RE_EVALUATED",
        ).order_by(AuditEvent.ts)).scalars().all()
        assert len(events) == 3
        before, after = json.loads(events[1].before_json), json.loads(events[1].after_json)
        assert before["strict_clause_verification"] is False and after["strict_clause_verification"] is True
        assert after["changed"] == {"PC-02": {"before": "PASS", "after": "MANUAL_REVIEW"}}
        assert after["verdicts"]["PC-09"] == "MANUAL_REVIEW"
        assert "in strict mode" in events[1].reason and "PC-02 PASS → MANUAL_REVIEW" in events[1].reason
        assert json.loads(events[2].after_json)["changed"] == {} and "no verdict changed" in events[2].reason


# ---------------------------------------------------------------- F6: evaluation, export and approval agree


def test_export_reassessment_and_approval_use_the_case_strict_setting(workspace):
    """F6: export/approval re-evaluated without strict mode, silently reverting MANUAL_REVIEW to PASS."""
    app, sessions = workspace
    with sessions() as db:
        deal_id = _seed_with_unverified_pc02(db).deal_id
    with TestClient(app) as client:
        client.post(f"/api/cases/{deal_id}/evaluate", json={"strict_clause_verification": True})
        created = client.post(f"/api/cases/{deal_id}/scenarios", json={
            "input_mode": "SHARES", "lots_or_shares": "1000", "assumed_price_inr": "100", "author": "analyst_test",
        })
        assert created.status_code == 201, created.text
    with sessions() as db:
        deal = db.get(Deal, deal_id)
        held = _verdicts(db, deal_id)
        assert held["PC-02"] == "MANUAL_REVIEW" and held["PC-09"] == "MANUAL_REVIEW"

        # Reproduction of the defect: the pre-fix callers evaluated with strict_clause_verification=False.
        legacy = {t.rule_id: t.status_4state for t in evaluate_policy_compliance(db, deal, strict_clause_verification=False)}
        assert legacy["PC-02"] == "PASS", "non-strict evaluation must differ here, or the test proves nothing"
        db.rollback()

        # Export path (bundle_exporter step 1) and reassessment now inherit the case setting.
        sc = get_latest_scenario(db, deal_id)
        compute_and_store_financial_metrics(db, deal, scenario=sc)
        assert {t.rule_id: t.status_4state for t in evaluate_policy_compliance(db, deal, scenario=sc)} == held
        reassess_after_input_change(db, deal)
        assert _verdicts(db, deal_id) == held

        # Approval sees the same strict verdicts, so acknowledging provisional rules cannot bypass them.
        assert sc is not None
        with pytest.raises(Exception) as blocked:
            approve_scenario(db, deal, sc.scenario_id, ScenarioApproveRequest(
                reviewer_id="reviewer_test", reason="IC approval", acknowledge_provisional_rules=True))
        assert getattr(blocked.value, "status_code", None) == 409
        assert _verdicts(db, deal_id) == held  # approval re-evaluated in strict mode, as the analyst saw it


# ---------------------------------------------------------------- F4: export freshness fails closed


def _event(action: str, before: dict | None = None, after: dict | None = None) -> AuditEvent:
    return AuditEvent(event_id="evt-x", deal_id="deal-x", actor_id="a", role="ANALYST", action_type=action,
                      before_json=json.dumps(before) if before is not None else None,
                      after_json=json.dumps(after) if after is not None else None)


def test_export_staleness_fails_closed_for_unknown_actions():
    """F4: a hard-coded list of 'stale' actions let new action types (e.g. strict re-runs) leave packs 'fresh'."""
    from app.services.audit_actions import changes_export_content

    assert changes_export_content(_event("SOME_FUTURE_ACTION"))
    for action in ("FIELD_OVERRIDDEN", "EXCEPTION_RESOLVED", "SCENARIO_CREATED", "POLICY_CLAUSE_VERIFIED", "CASE_CREATED"):
        assert changes_export_content(_event(action)), action
    for action in ("EXPORT_BUNDLE_GENERATED", "EXCEL_PARITY_VERIFIED", "IC_NOTE_DOCX_PDF_SYNCED",
                   "REVIEW_COMMENT_ADDED", "EXTRACTION_EXCEPTIONS_RECOUNTED", "RE_OCR_RUN"):
        assert not changes_export_content(_event(action)), action

    plain = {"strict_clause_verification": False}
    strict = {"strict_clause_verification": True}
    assert not changes_export_content(_event("POLICY_RE_EVALUATED", plain, {**plain, "changed": {}}))
    assert changes_export_content(_event("POLICY_RE_EVALUATED", plain, {**strict, "changed": {}}))
    assert changes_export_content(_event("POLICY_RE_EVALUATED", plain,
                                         {**plain, "changed": {"PC-02": {"before": "PASS", "after": "FAIL"}}}))
    assert changes_export_content(_event("POLICY_RE_EVALUATED", None, None))  # outcome not recorded: fail closed


# ---------------------------------------------------------------- F5: concurrent recounts of one run


def _committed_unrecounted_run(app, sessions):
    from app.services.extractor import run_deal_extraction

    with TestClient(app) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
    with sessions() as db:
        run_id = run_deal_extraction(db, db.get(Deal, deal_id), use_llm_if_configured=False, actor_id="script")["run"].run_id
        db.commit()
    return deal_id, run_id


def _race_before_insert(session, other):
    """Run `other` (a full commit in another session) after `session` has passed every check, just before it writes."""
    from sqlalchemy import event as sa_event

    fired = []

    def race():
        if not fired:
            fired.append(True)
            other()

    def on_flush(sess, _ctx, _instances):  # the recount written as an ORM object
        if any(getattr(o, "action_type", None) == "EXTRACTION_EXCEPTIONS_RECOUNTED" for o in sess.new):
            race()

    def on_execute(state):  # the recount written as an INSERT statement
        if state.is_insert and "EXTRACTION_EXCEPTIONS_RECOUNTED" in str(state.statement.compile().params):
            race()

    sa_event.listen(session, "before_flush", on_flush)
    sa_event.listen(session, "do_orm_execute", on_execute)
    return fired


def test_concurrent_recounts_of_one_run_append_exactly_one_event(workspace):
    """F5: two requests recounting one run both passed the existence check; the loser failed with IntegrityError."""
    from app.services.extraction_audit import finalize_extraction_audit, follow_up_event_id

    app, sessions = workspace
    deal_id, run_id = _committed_unrecounted_run(app, sessions)

    def winner():
        with sessions() as other:
            finalize_extraction_audit(other, deal_id)
            other.commit()

    with sessions() as db:
        fired = _race_before_insert(db, winner)
        open_count = finalize_extraction_audit(db, deal_id)  # must not raise
        db.commit()
        assert fired, "the race window was not exercised"
        assert open_count == db.query(ExceptionRecord).filter_by(deal_id=deal_id, resolution_status="OPEN").count()
    with sessions() as db:
        assert [e.event_id for e in db.query(AuditEvent).filter_by(source_ref=run_id, action_type="EXTRACTION_EXCEPTIONS_RECOUNTED")] == [follow_up_event_id(run_id)]


@pytest.mark.filterwarnings("ignore:New instance .* conflicts with persistent instance")
def test_recount_race_handling_does_not_swallow_unrelated_integrity_errors(workspace):
    """Only the duplicate recount is tolerated; a caller's own conflicting row must still fail."""
    from sqlalchemy.exc import IntegrityError

    from app.services.extraction_audit import finalize_extraction_audit

    app, sessions = workspace
    deal_id, _ = _committed_unrecounted_run(app, sessions)
    with sessions() as db:
        existing = db.query(AuditEvent).filter_by(deal_id=deal_id).first()
        db.expunge(existing)
        db.add(AuditEvent(event_id=existing.event_id, deal_id=deal_id, actor_id="x", role="ANALYST", action_type="DUPLICATE"))
        with pytest.raises(IntegrityError):
            finalize_extraction_audit(db, deal_id)
