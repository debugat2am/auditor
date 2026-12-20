"""Judging-evidence endpoints: effort ledger, correction walkthrough, extraction coverage.

Uses the synthetic demo bundle only. Nothing here claims accuracy or time saved without data.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services.synthetic_bundle import generate_synthetic_demo_bundle
from tests.test_phase6_workflow import _isolated_client


def _demo_case(client: TestClient) -> tuple[str, dict]:
    deal_id = client.post(
        "/api/cases",
        json={
            "issuer_name": "Synthetic Aero Optics Ltd (DEMO)",
            "segment": "MAINBOARD",
            "offer_type": "MIXED",
            "appraisal_as_of_date": "2026-10-15",
            "prepared_by": "analyst_ev",
            "is_synthetic_demo": True,
        },
    ).json()["deal_id"]
    for spec in generate_synthetic_demo_bundle("Synthetic Aero Optics Ltd (DEMO)"):
        r = client.post(
            f"/api/cases/{deal_id}/documents",
            files={"file": (spec.file_name, spec.content, "application/octet-stream")},
            data={"doc_type": spec.doc_type, "confidentiality": spec.confidentiality,
                  "version_dt": spec.version_dt, "source_owner": "ev_test",
                  "is_synthetic_doc": "true", "allow_ocr": "true"},
        )
        assert r.status_code == 201
    ext = client.post(f"/api/cases/{deal_id}/extract", json={}).json()
    return deal_id, {f["field_name"]: f for f in ext["fields"]}


def test_effort_ledger_claims_nothing_without_baseline_then_reports_basis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers,
) -> None:
    app, eng, _ = _isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, fields = _demo_case(client)
            led = client.get(f"/api/cases/{deal_id}/effort-ledger").json()
            assert led["automated"]["measured_runs"] >= 1
            assert led["time_saved"]["available"] is False
            assert led["manual_baseline"] is None

            client.post(f"/api/cases/{deal_id}/overrides", json={
                "field_id": fields["price_band_cap"]["field_id"], "revised_value": "220", "revised_unit": "INR",
                "selected_src": "PRICE_BAND_AD", "reason": "Ad crop reviewed.",
            })
            bad = client.post(f"/api/cases/{deal_id}/effort-ledger/baseline",
                              json={"minutes": "240", "method": "GUESS", "scope": "full note"})
            assert bad.status_code == 422
            ok = client.post(f"/api/cases/{deal_id}/effort-ledger/baseline",
                             json={"minutes": "240", "method": "STOPWATCH_TIMED", "scope": "full IC note, same bundle"})
            assert ok.status_code == 201, ok.text
            body = ok.json()
            assert body["manual_baseline"]["method"] == "STOPWATCH_TIMED"
            assert body["manual_baseline"]["measured_by"] == "reviewer_test"
            # One side only: still no claim, however few clicks the tool took.
            assert body["time_saved"]["available"] is False
            assert "tool-assisted timing" in body["time_saved"]["reason"]
            both = client.post(f"/api/cases/{deal_id}/effort-ledger/baseline",
                               json={"minutes": "90", "method": "SELF_REPORTED_ESTIMATE", "mode": "TOOL_ASSISTED",
                                     "scope": "full IC note, same bundle"}).json()
            ts = both["time_saved"]
            assert ts["available"] is True and ts["pct_saved"] == "62.5"
            assert ts["evidence_grade"] == "ESTIMATE"
    finally:
        eng.dispose()


def test_baseline_requires_reviewer_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers) -> None:
    app, eng, _ = _isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, _ = _demo_case(client)
        with TestClient(app) as anon:
            r = anon.post(f"/api/cases/{deal_id}/effort-ledger/baseline",
                          json={"minutes": "60", "method": "STOPWATCH_TIMED", "scope": "x" * 5})
            assert r.status_code == 401
    finally:
        eng.dispose()


def test_walkthrough_and_coverage_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers) -> None:
    app, eng, _ = _isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, fields = _demo_case(client)
            wt = client.get(f"/api/cases/{deal_id}/walkthrough").json()
            kinds = [s["kind"] for s in wt["steps"]]
            assert "CONFLICT_DETECTED" in kinds
            assert "RECALCULATED" not in kinds
            assert kinds[-1] == "APPROVAL_GATE"

            client.post(f"/api/cases/{deal_id}/overrides", json={
                "field_id": fields["price_band_cap"]["field_id"], "revised_value": "220", "revised_unit": "INR",
                "selected_src": "PRICE_BAND_AD", "reason": "Ad crop reviewed.",
            })
            wt = client.get(f"/api/cases/{deal_id}/walkthrough").json()
            dec = [s for s in wt["steps"] if s["kind"] == "REVIEWER_DECISION"]
            assert dec and "220" in dec[0]["detail"] and dec[0]["reason"] == "Ad crop reviewed."
            assert any(s["kind"] == "RECALCULATED" for s in wt["steps"])
            gate = wt["steps"][-1]
            assert gate["approval_possible"] is (not gate["blockers"])

            cov = client.get(f"/api/cases/{deal_id}/extraction-coverage").json()
            assert cov["accuracy"]["measured"] is False
            c = cov["counts"]
            assert sum(c.values()) == cov["mandatory_total"]
            populated = c["CITED"] + c["REVIEWER_SET"]
            assert cov["raw_coverage"] == f"{populated}/{cov['mandatory_total']}"
            assert len(cov["gaps"]) == cov["mandatory_total"] - populated
            cap = next(f for f in cov["fields"] if f["field"] == "price_band_cap")
            assert cap["state"] == "REVIEWER_SET"
    finally:
        eng.dispose()


def test_seeded_demo_actions_are_not_counted_as_reviewer_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers,
) -> None:
    app, eng, _ = _isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
            led = client.get(f"/api/cases/{deal_id}/effort-ledger").json()
            assert led["reviewer"]["actions"] == 0
            assert led["reviewer"]["automated_events_excluded"] > 0
            assert led["time_saved"]["available"] is False
    finally:
        eng.dispose()


def test_traceability_audit_rechecks_pages_and_catches_tampering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers,
) -> None:
    from app.db.models import ExtractedField

    app, eng, session_factory = _isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, fields = _demo_case(client)
            au = client.get(f"/api/cases/{deal_id}/traceability-audit").json()
            assert au["values"]["total"] > 20
            assert au["values"].get("FAIL", 0) == 0, au["failures"][:3]
            assert au["metrics"].get("PASS", 0) > 0

            # Tamper with a stored value: the re-check must catch it even though citation flags are unchanged.
            with session_factory() as db:
                f = db.get(ExtractedField, fields["face_value_per_share"]["field_id"])
                f.raw_value = "99"
                db.commit()
            au2 = client.get(f"/api/cases/{deal_id}/traceability-audit").json()
            bad = [r for r in au2["failures"] if r.get("field") == "face_value_per_share"]
            assert bad and "not supported" in bad[0]["reason"]
    finally:
        eng.dispose()
