"""Wave 4 Unit 4C — Synchronized M9 deliverables & LibreOffice/COM alignment regression suite.

Covers:
  * TypedComparisonAssertion integration (contradiction / unit-mismatch recorded as non-verified
    failures; assertion-builder only emits multi-period, observed-direction claims).
  * Exception Report enumerating all six UC2 categories, including live Category 4
    (UNSUPPORTED_CALCULATION) and Category 6 (POLICY_BREACH_OR_AMBIGUITY) rows.
  * Full export bundle (Office-backend-gated): calculated_facts_json populated from real
    CalculatedMetric data (no fabrication), comparison-assertion audit event present, dynamic
    backend name stamped in the Excel & DOCX audit reasons, and SHARES parity cells enforced exactly.
  * A LibreOffice companion check that SKIPS when `soffice` is unavailable (never falsely claims it ran).
"""

from __future__ import annotations

import json
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import settings
from app.db.models import AuditEvent, CalculatedMetric, Deal, ExceptionRecord, ICNoteSection
from app.services.bundle_exporter import export_exception_report
from app.services.docx_note_exporter import _build_ic_comparison_assertions, _period_sort_key
from app.services.number_lock import TypedComparisonAssertion, verify_comparison_assertions
from app.services.office_bridge import get_office_bridge
from tests.test_phase4_exports import _make_isolated_env, _seed_deal_and_fields


def _office_available() -> bool:
    try:
        return get_office_bridge(settings.OFFICE_BACKEND).is_available()
    except Exception:
        return False


# ---------------------------------------------------------------------------
# A. Typed comparison assertions (no Office backend needed)
# ---------------------------------------------------------------------------

def test_4c_comparison_contradiction_recorded_not_verified() -> None:
    obs = {
        ("revenue_from_operations", "FY24"): {"value": "100", "unit": "INR_CRORE", "basis": "RESTATED"},
        ("revenue_from_operations", "FY25"): {"value": "80", "unit": "INR_CRORE", "basis": "RESTATED"},
    }
    a = TypedComparisonAssertion(metric="revenue_from_operations", base_period="FY24",
                                 target_period="FY25", direction="UP")
    (res,) = verify_comparison_assertions([a], obs)
    assert res.passed is False
    assert res.observed_direction == "DOWN"
    assert "CONTRADICTED" in res.reason


def test_4c_comparison_unit_mismatch_fails_non_verified() -> None:
    obs = {
        ("pat", "FY24"): {"value": "10", "unit": "INR_CRORE", "basis": "RESTATED"},
        ("pat", "FY25"): {"value": "12", "unit": "INR", "basis": "RESTATED"},
    }
    a = TypedComparisonAssertion(metric="pat", base_period="FY24", target_period="FY25", direction="UP")
    (res,) = verify_comparison_assertions([a], obs)
    assert res.passed is False
    assert "Incompatible units" in res.reason


def test_4c_build_assertions_only_multiperiod_observed_direction() -> None:
    obs = {
        ("pat", "FY24"): {"value": "10", "unit": "INR_CRORE", "basis": "R"},
        ("pat", "FY25"): {"value": "15", "unit": "INR_CRORE", "basis": "R"},
        ("net_worth", "FY25"): {"value": "50", "unit": "INR_CRORE", "basis": "R"},  # single period -> skipped
    }
    assertions = _build_ic_comparison_assertions(obs)
    by_metric = {a.metric: a for a in assertions}
    assert "pat" in by_metric and "net_worth" not in by_metric
    assert by_metric["pat"].base_period == "FY24"
    assert by_metric["pat"].target_period == "FY25"
    assert by_metric["pat"].direction == "UP"  # observed 10 -> 15
    results = verify_comparison_assertions(assertions, obs)
    assert results and all(r.passed for r in results)


def test_4c_period_sort_key_orders_fiscal_years() -> None:
    assert _period_sort_key("FY24") < _period_sort_key("FY25")
    assert _period_sort_key("FY2024") < _period_sort_key("FY2025")
    assert _period_sort_key("FY24") < _period_sort_key("FY2025")  # 2-digit normalized to 4-digit


# ---------------------------------------------------------------------------
# B. Exception Report — all six categories incl. live Category 4 & 6 (no Office backend)
# ---------------------------------------------------------------------------

_SIX_CATEGORIES = [
    ("MISSING_MANDATORY_FIELD", "HIGH"),
    ("CONFLICTING_SOURCE_VALUES", "HIGH"),
    ("STALE_SUPERSEDED_DATA", "MEDIUM"),
    ("UNSUPPORTED_CALCULATION", "CRITICAL"),      # Category 4 (live math/parity)
    ("LOW_CONFIDENCE_OR_TABLE", "LOW"),
    ("POLICY_BREACH_OR_AMBIGUITY", "CRITICAL"),   # Category 6 (live policy)
]


def test_4c_exception_report_enumerates_all_six_categories(tmp_path, monkeypatch) -> None:
    _app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        deal_id = "deal-exc6"
        with session_factory() as db:
            db.add(Deal(deal_id=deal_id, issuer_name="ExcCo", segment="MAINBOARD", offer_type="MIXED",
                        appraisal_as_of_date="2026-10-15", prepared_by="analyst_default"))
            db.flush()
            for i, (cat, sev) in enumerate(_SIX_CATEGORIES):
                db.add(ExceptionRecord(
                    exception_id=f"exc-{i}", deal_id=deal_id, category=cat, severity=sev,
                    linked_entity_type="TEST", linked_entity_id=f"e{i}",
                    trigger_detail=f"{cat} live row", resolution_status="OPEN",
                ))
            db.commit()

        xlsx_path = tmp_path / "exc_report.xlsx"
        pdf_path = tmp_path / "exc_report.pdf"
        with session_factory() as db:
            deal = db.get(Deal, deal_id)
            export_exception_report(db, deal, xlsx_path, pdf_path, export_run_id="run-4c")

        assert xlsx_path.exists() and pdf_path.exists()
        wb = openpyxl.load_workbook(xlsx_path)
        ws_sum = wb["01_Exception_Summary"]
        # Category summary rows start at row 5 (one per UC2 category).
        summary_cats = {ws_sum.cell(r, 1).value for r in range(5, 11)}
        for cat, _sev in _SIX_CATEGORIES:
            assert cat in summary_cats, f"category {cat} missing from Exception Report summary"

        # Detail sheet must list every live exception, including Category 4 and Category 6.
        ws_det = wb["02_Exceptions_Detail"]
        detail_cats = {ws_det.cell(r, 2).value for r in range(2, 2 + len(_SIX_CATEGORIES))}
        assert "UNSUPPORTED_CALCULATION" in detail_cats       # Cat-4 live row present
        assert "POLICY_BREACH_OR_AMBIGUITY" in detail_cats    # Cat-6 live row present
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# C/D. Full bundle — calculated_facts, comparison-assertion audit, dynamic backend, share-exact parity
#      (gated on an available Office backend so CI without COM/LibreOffice skips honestly)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _office_available(), reason="No Office backend (COM/LibreOffice) available in this environment")
def test_4c_bundle_calculated_facts_assertions_dynamic_backend_and_share_parity(tmp_path, monkeypatch) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal, _f_map = _seed_deal_and_fields(
                    db, issuer_name="M9 Deliverable Co", floor_price="95", cap_price="100",
                    existing_exp_cr="42.00", cap_conflict=False,
                )
                deal_id = deal.deal_id

            sc = client.post(f"/api/cases/{deal_id}/scenarios", json={
                "input_mode": "ALLOTMENT_CR", "lots_or_shares": "6.00", "assumed_price_inr": "100",
                "post_cutoff_mvmt": "CONFIRMED_ZERO", "author": "analyst_4c",
            })
            assert sc.status_code == 201

            exp = client.post(f"/api/cases/{deal_id}/exports/generate", json={"actor_id": "analyst_4c"})
            assert exp.status_code == 200, exp.text
            bundle = exp.json()

            # (1) calculated_facts_json populated from REAL CalculatedMetric data (no fabrication).
            with session_factory() as db:
                sections = db.execute(
                    select(ICNoteSection).where(ICNoteSection.deal_id == deal_id)
                ).scalars().all()
                assert sections, "no ICNoteSection rows persisted"
                populated = [s for s in sections if s.calculated_facts_json not in (None, "{}")]
                assert populated, "no section populated calculated_facts_json"
                metrics = {
                    m.metric_code: m
                    for m in db.execute(
                        select(CalculatedMetric).where(CalculatedMetric.deal_id == deal_id)
                    ).scalars().all()
                }
                for s in populated:
                    facts = json.loads(s.calculated_facts_json)
                    for tok, fact in facts.items():
                        assert tok.startswith("calc."), f"non-calc token in calculated_facts: {tok}"
                        code = tok[len("calc."):]
                        assert code in metrics, f"calc token {tok} not backed by a CalculatedMetric"
                        assert fact["unrounded_value"] == metrics[code].unrounded_dec_str

                # (2) typed comparison assertion audit event recorded (non-blocking).
                assertion_ev = db.execute(
                    select(AuditEvent).where(
                        AuditEvent.deal_id == deal_id,
                        AuditEvent.action_type == "IC_NOTE_COMPARISON_ASSERTIONS_VERIFIED",
                    )
                ).scalars().first()
                assert assertion_ev is not None

                # (3) dynamic backend name stamped in BOTH audit reasons (truthful COM/LibreOffice alignment).
                xlsx_ev = db.execute(
                    select(AuditEvent).where(
                        AuditEvent.deal_id == deal_id, AuditEvent.action_type == "EXCEL_PARITY_VERIFIED"
                    )
                ).scalars().first()
                assert xlsx_ev is not None
                assert bundle["excel_parity"]["recalc_backend"] in (xlsx_ev.reason or "")
                docx_ev = db.execute(
                    select(AuditEvent).where(
                        AuditEvent.deal_id == deal_id, AuditEvent.action_type == "IC_NOTE_DOCX_PDF_SYNCED"
                    )
                ).scalars().first()
                assert docx_ev is not None
                assert bundle["docx_pdf_sync"]["conversion_backend"] in (docx_ev.reason or "")

            # (4) SHARES parity cells enforced exactly and passing.
            share_checks = [p for p in bundle["excel_parity"]["parity_checks"] if p.get("share_exact_enforced")]
            assert share_checks, "expected at least one share-exact parity cell"
            assert all(p["parity_ok"] for p in share_checks)
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# E. LibreOffice companion — honest skip when soffice is unavailable
# ---------------------------------------------------------------------------

def test_4c_libreoffice_companion_bridge_or_skip() -> None:
    bridge = get_office_bridge("libreoffice")
    if not bridge.is_available():
        pytest.skip("LibreOffice (soffice) not installed; LibreOffice parity not verified in this environment.")
    # Only asserted when soffice truly exists (e.g., Linux/Docker CI) — never falsely claimed on Windows.
    assert bridge.name == "libreoffice"
    assert bridge.is_available() is True
