"""Phase 4 tests: binding-constraint finder and 'Why this number?' lineage (deterministic, no LLM)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.test_phase3_engine import _make_isolated_env, _post_scenario, _seed_deal_and_fields


def test_binding_constraint_matches_policy_engine_boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal, _ = _seed_deal_and_fields(db, existing_exp_cr="10.00")  # limits issuer 20 / annual 100 / overall 500
                deal_id = deal.deal_id
            _post_scenario(client, deal_id, "5.00")
            bc = client.get(f"/api/cases/{deal_id}/binding-constraints").json()
            assert bc["provisional"] is True
            by = {c["rule_id"]: c for c in bc["constraints"]}
            assert by["PC-06"]["max_ticket_cr"] == "40.00" or float(by["PC-06"]["max_ticket_cr"]) == 40.0
            assert by["PC-08"]["max_ticket_cr"] is None
            assert bc["binding_rule_id"] == "PC-05"
            assert float(bc["max_ticket_cr"]) < 25
            # An allotment revision cannot change the separately supplied subscription.
            for amount in ("10.00", "10.01"):
                rules = {t["rule_id"]: t for t in _post_scenario(client, deal_id, amount)["compliance_tests"]}
                assert rules["PC-08"]["status_4state"] == "FAIL"
                assert rules["PC-09"]["status_4state"] == "MANUAL_REVIEW"
    finally:
        eng.dispose()


def test_metric_lineage_chain_and_404(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal, _ = _seed_deal_and_fields(db, existing_exp_cr="10.00")
                deal_id = deal.deal_id
            summary = _post_scenario(client, deal_id, "5.00")
            metrics = summary["metrics"]
            assert metrics
            res = client.get(f"/api/cases/{deal_id}/metrics/{metrics[0]['calc_id']}/lineage")
            assert res.status_code == 200
            body = res.json()
            assert body["llm_used"] is False
            assert "injected" not in body["ic_note_sentence"]
            assert "IC Note sentence" not in body["chain"]
            assert body["metric_code"] in body["ic_note_sentence"]
            assert body["formula"] and body["chain"][0] == "source crop"
            assert client.get(f"/api/cases/{deal_id}/metrics/nope/lineage").status_code == 404
    finally:
        eng.dispose()
