from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.db.models import ComplianceTest, Deal, ExtractedField, InvestmentScenario
from app.schemas.phase3 import FieldOverrideCreate, ScenarioCreate
from app.services.extractor import _parse_number_and_unit
from app.services.financial_engine import parse_decimal_safe
from app.services.override_service import apply_field_override
from app.services.scenario_service import create_or_fork_scenario
from tests.test_phase3_engine import _make_isolated_env, _seed_deal_and_fields


@pytest.mark.parametrize("raw, expected", [
    ("(45.00 Cr)", "-45.00"), ("(Rs. 45)", "-45"), ("(₹45.00)", "-45.00"),
    ("(45.00)", "-45.00"), ("( 1,234.50 )", "-1234.50"),
    ("(₹ 10.75)", "-10.75"), ("-45.00", "-45.00"), ("45.00", "45.00"),
])
def test_accounting_sign_in_override_and_label_or_table_value(raw, expected):
    assert parse_decimal_safe(raw) == Decimal(expected)
    assert _parse_number_and_unit(raw, "amount", "") == (raw, "INR_CRORE", expected, "INR_CRORE")


def test_parenthesised_units_and_losses():
    assert _parse_number_and_unit("(45.00 Cr)", "amount", "(₹ in million)")[2] == "-45.00"
    assert _parse_number_and_unit("(Rs. 45.00 mn)", "amount", "")[2] == "-4.5000"
    assert _parse_number_and_unit("(45.00) mn", "amount", "")[2] == "-4.5000"
    assert _parse_number_and_unit("(12.5%)", "percent", "")[2] == "-12.5"
    assert _parse_number_and_unit("45.00", "amount", "(₹ in million)")[2] == "4.5000"


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    app, engine, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        yield app, sessions
    finally:
        engine.dispose()


def test_loss_override_invalidates_approval_and_fails_profitability(workspace):
    _, sessions = workspace
    with sessions() as db:
        deal, fields = _seed_deal_and_fields(db)
        scenario = create_or_fork_scenario(db, deal, ScenarioCreate(
            input_mode="SHARES", lots_or_shares="100", assumed_price_inr="100",
        ))
        # Simulate an existing approval without changing the live approval gate.
        deal.status = scenario.status = "APPROVED"
        deal.approved_by = scenario.approved_by = "prior_reviewer"
        scenario.approved_at = datetime.now(timezone.utc)
        db.commit()
        override = apply_field_override(db, deal, FieldOverrideCreate(
            field_id=fields["pat:FY26"].field_id, revised_value="(45.00)",
            revised_unit="INR_CRORE", reason="Correct audited loss",
        ))
        db.expire_all()
        assert override.normalized_revised_dec == "-45.00"
        assert deal.status == "AWAITING_REASSESSMENT" and deal.approved_by is None
        assert scenario.status == "AWAITING_ASSESSMENT"
        assert scenario.approved_by is None and scenario.approved_at is None
        tests = {t.rule_id: t.status_4state for t in db.query(ComplianceTest).all()}
        assert tests["PC-03"] == "FAIL"
        assert tests["PC-09"] == "MANUAL_REVIEW"


@pytest.mark.parametrize("approved", [True, False])
def test_reextraction_replaces_stale_metrics_and_policy(workspace, approved):
    app, sessions = workspace
    with sessions() as db:
        deal, _ = _seed_deal_and_fields(db)
        scenario = create_or_fork_scenario(db, deal, ScenarioCreate(
            input_mode="SHARES", lots_or_shares="100", assumed_price_inr="100",
        ))
        if approved:
            deal.status = scenario.status = "APPROVED"
            deal.approved_by = scenario.approved_by = "prior_reviewer"
            scenario.approved_at = datetime.now(timezone.utc)
            db.commit()
        deal_id, original_status = deal.deal_id, deal.status
        url = f"/api/cases/{deal_id}"
        scenario_id = scenario.scenario_id
    with TestClient(app) as client:
        before = client.get(url + "/phase3").json()
        # The seeded document has no indexed pages. Extraction removes the prior evidence.
        result = client.post(url + "/extract", json={})
        assert result.status_code == 200, result.text
        after = client.get(url + "/phase3").json()
        assert after["active_scenario"]["scenario_id"] == scenario_id
        assert before["metrics"] and after["metrics"]
        assert {m["calc_id"] for m in before["metrics"]}.isdisjoint(m["calc_id"] for m in after["metrics"])
        for summary, verdict in ((before, "PASS"), (after, "MANUAL_REVIEW")):
            assert next(t["status_4state"] for t in summary["compliance_tests"] if t["rule_id"] == "PC-03") == verdict

    with sessions() as db:
        current = db.get(Deal, deal_id)
        active = db.get(InvestmentScenario, scenario_id)
        assert current.status == ("AWAITING_REASSESSMENT" if approved else original_status)
        assert active.status == ("AWAITING_ASSESSMENT" if approved else "ACTIVE")
        assert current.approved_by is None and active.approved_by is None and active.approved_at is None


def test_failed_policy_refresh_rolls_back_extraction(workspace, monkeypatch):
    app, sessions = workspace
    with sessions() as db:
        deal, fields = _seed_deal_and_fields(db)
        field_id = fields["pat:FY26"].field_id
        url = f"/api/cases/{deal.deal_id}/extract"

    def fail(*args, **kwargs):
        raise RuntimeError("Policy refresh failed")

    monkeypatch.setattr("app.services.scenario_service.evaluate_policy_compliance", fail)
    with TestClient(app) as client, pytest.raises(RuntimeError, match="Policy refresh failed"):
        client.post(url, json={})
    with sessions() as db:
        assert db.get(ExtractedField, field_id) is not None
