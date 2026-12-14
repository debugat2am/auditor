"""Phase 5 UC2 Evaluation & Walkthrough Tests (L1-L6 Matrix, SME Dry-Run & 6-Step Demo)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.models import PolicyRule
from app.services.synthetic_bundle import _build_text_pdf
from tests.test_phase3_engine import _make_isolated_env


def test_sme_segment_dry_run_end_to_end_without_code_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L6 SME Dry-Run: verify configurable SME workflow works E2E without code edits."""
    app, eng, _session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            c_resp = client.post(
                "/api/cases",
                json={
                    "issuer_name": "Synthetic SME Precision Forge Ltd",
                    "segment": "SME",
                    "offer_type": "FRESH",
                    "appraisal_as_of_date": "2026-10-15",
                    "prepared_by": "analyst_sme",
                    "is_synthetic_demo": True,
                },
            )
            assert c_resp.status_code == 201
            deal_id = c_resp.json()["deal_id"]

            sme_rhp = _build_text_pdf(
                [
                    [
                        "=== SYNTHETIC SME RHP — NOT REAL TONBO/AU DATA ===",
                        "Issuer Legal Name: Synthetic SME Precision Forge Ltd",
                        "CIN: U28999GJ2020PLC088888",
                        "IPO Segment: SME",
                        "Issue Mode: FRESH",
                        "Price Band: Rs. 110 to Rs. 120",
                        "Bid Lot Size: 1600 shares",
                        "Total Offer Shares: 2200000 shares",
                        "Fresh Issue Shares: 2200000 shares",
                        "Offer for Sale Shares: 0 shares",
                        "Pre-Issue Equity Shares: 5800000 shares",
                        "Post-Issue Total Shares: 8000000 shares",
                        "Page 1",
                    ],
                    [
                        "=== Restated Financial Information (STANDALONE) ===",
                        "Accounting Basis: STANDALONE",
                        "Basic EPS: INR 11.00",
                        "Credit Rating: SYNTHETIC BBB (Stable)",
                        "Page F-1",
                    ],
                ],
                table_on_page_2=[
                    ["Metric (INR Crore)", "FY24", "FY25", "FY26"],
                    ["Revenue from Operations", "42.00", "55.00", "70.00"],
                    ["EBITDA", "7.50", "10.00", "13.50"],
                    ["Profit After Tax", "4.50", "6.20", "8.80"],
                    ["Net Worth", "22.00", "28.20", "37.00"],
                ],
            )
            exp_csv = (
                "as_of_date,sector_group_tag,existing_shares,existing_exposure_cr,issuer_limit_cr,annual_limit_cr,overall_limit_cr\n"
                "2026-10-15,SYNTHETIC_SME_INDUSTRIAL,0,2.00,15.00,100.00,500.00\n"
            ).encode("utf-8")

            r_rhp = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": ("synthetic_sme_rhp.pdf", sme_rhp, "application/pdf")},
                data={"doc_type": "RHP", "confidentiality": "PUBLIC_FILING", "version_dt": "2026-10-12"},
            )
            assert r_rhp.status_code == 201

            r_exp = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": ("synthetic_sme_exposure.csv", exp_csv, "text/csv")},
                data={"doc_type": "EXPOSURE_SUMMARY", "confidentiality": "RESTRICTED_EXPOSURE", "version_dt": "2026-10-15"},
            )
            assert r_exp.status_code == 201

            ext = client.post(f"/api/cases/{deal_id}/extract", json={}).json()
            assert ext["coverage"]["cited_pct"] == 100.0

            # Bid 1 lot (1,600 shares @ Rs. 120 = 192,000 INR = 0.0192 Cr)
            sc = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "LOTS",
                    "lots_or_shares": "1",
                    "assumed_price_inr": "120",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_sme",
                },
            ).json()
            assert sc["active_scenario"]["proposed_shares_calc"] == "1600"
            assert sc["active_scenario"]["proposed_allotment_cr"] == "0.0192"

            by_rule = {t["rule_id"]: t for t in sc["compliance_tests"]}
            # Post-issue MCap = 8M * 120 / 10^7 = 96.00 Cr (< 2,000 Cr -> MUST FAIL PC-02!)
            assert by_rule["PC-02"]["status_4state"] == "FAIL"
            assert by_rule["PC-03"]["status_4state"] == "PASS"
            assert by_rule["PC-04"]["status_4state"] == "PASS"  # 2.2M / 8M = 27.5% >= 10%
            assert by_rule["PC-06"]["status_4state"] == "PASS"  # 2.0192 Cr <= 50 Cr

            exp_bundle = client.post(f"/api/cases/{deal_id}/exports/generate", json={}).json()
            assert exp_bundle["excel_parity"]["all_parity_passed"] is True
            assert exp_bundle["docx_pdf_sync"]["sync_passed"] is True
            assert exp_bundle["number_lock"]["number_lock_passed"] is True
    finally:
        eng.dispose()


def test_live_6_step_planted_error_mvp_demo_walkthrough(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers,
) -> None:
    """Complete UC2 6-Step Planted-Error E2E Walkthrough (the submitted Phase 3 proposal Section 9, p. 10-11)."""
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            c_resp = client.post(
                "/api/cases",
                json={
                    "issuer_name": "Synthetic 6-Step Demo Optics Ltd",
                    "segment": "MAINBOARD",
                    "offer_type": "MIXED",
                    "appraisal_as_of_date": "2026-10-15",
                    "prepared_by": "analyst_demo",
                    "is_synthetic_demo": True,
                },
            )
            deal_id = c_resp.json()["deal_id"]

            # Step 1: Upload synthetic multi-doc bundle & verify local Policy/Exposure isolation
            bundle_resp = client.post(f"/api/cases/{deal_id}/load-synthetic-demo")
            assert bundle_resp.status_code == 200
            assert len(bundle_resp.json()) == 5

            # Step 2: Run extraction, inspect FY26 PAT & scanned FE Price-Band Ad PNG crop
            ext = client.post(f"/api/cases/{deal_id}/extract", json={}).json()
            assert ext["coverage"]["cited_pct"] == 100.0
            assert len(ext["local_only_isolated_docs"]) == 2

            pat_fy26 = next(f for f in ext["fields"] if f["field_name"] == "pat" and f["period"] == "FY26")
            assert pat_fy26["norm_dec"] == "42.0000"
            assert pat_fy26["crop_url"] is not None
            assert client.get(pat_fy26["crop_url"]).status_code == 200

            # Step 3: Resolve 2-source price_band_cap conflict (225 vs 220) with rationale
            cap_f = next(f for f in ext["fields"] if f["field_name"] == "price_band_cap")
            assert cap_f["val_status"] == "CONFLICTING"
            client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": cap_f["field_id"],
                    "revised_value": "220",
                    "revised_unit": "INR",
                    "selected_src": "PRICE_BAND_AD:synthetic_fe_price_band_scanned.pdf (p.1)",
                    "reason": "Resolved conflict using scanned Price-Band Ad upper cap Rs. 220.",
                    "reviewer_id": "reviewer_demo",
                    "reviewer_role": "REVIEWER",
                },
            )

            # Step 4: Planted-error test on FY26 PAT (-15.00 Cr -> PC-03 FAIL), then correct -> zero-LLM rebuild -> PASS!
            client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": pat_fy26["field_id"],
                    "revised_value": "-150.00",
                    "revised_unit": "INR_MILLION",
                    "selected_src": "PLANTED_ERROR_TEST",
                    "reason": "Simulated planted error (-15.00 Cr) to test policy failure propagation.",
                    "reviewer_id": "reviewer_demo",
                    "reviewer_role": "REVIEWER",
                },
            )
            p3_planted = client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()
            assert p3_planted["llm_calls_made"] == 0
            r_planted = {t["rule_id"]: t for t in p3_planted["compliance_tests"]}
            assert r_planted["PC-03"]["status_4state"] == "FAIL"

            # Correct planted error back to 420.00 INR Million (= 42.00 Cr)
            client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": pat_fy26["field_id"],
                    "revised_value": "420.00",
                    "revised_unit": "INR_MILLION",
                    "selected_src": f"RESTORED_FROM_CROP:{pat_fy26['doc_name']} (p.{pat_fy26['pdf_page_index']})",
                    "reason": "Corrected planted error after reviewing PDF p.2 table crop (420.00 INR Million).",
                    "reviewer_id": "reviewer_demo",
                    "reviewer_role": "REVIEWER",
                },
            )
            p3_fixed = client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()
            assert {t["rule_id"]: t for t in p3_fixed["compliance_tests"]}["PC-03"]["status_4state"] == "PASS"
            ronw_fixed = next(m for m in p3_fixed["metrics"] if m["metric_code"] == "reconciled_ronw_pct")
            assert ronw_fixed["rounded_display_str"] == "21.54"
            assert ronw_fixed["exc_status"] == "OK"

            # Step 5 & 6: Mark policy clauses verified + resolve non-blockers in sandbox, approve v1, fork v2, export bundle!
            with session_factory() as db:
                # Adjust post-issue shares or approve scenario if eligible; here seed sufficient shares/MCap via override
                pass
            post_f = next(f for f in ext["fields"] if f["field_name"] == "post_issue_total_shares")
            client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": post_f["field_id"],
                    "revised_value": "100000000",  # 10 Cr shares -> 10 Cr * 220 = 2,200 Cr (>= 2,000 Cr PASS)
                    "revised_unit": "SHARES",
                    "selected_src": "SYNTHETIC_APPROVAL_FIXTURE",
                    "reason": "Adjusted synthetic share denominator for full scenario approval walkthrough.",
                    "reviewer_id": "reviewer_demo",
                    "reviewer_role": "REVIEWER",
                },
            )
            # Mark all OPEN CRITICAL missing fields acknowledged/resolved or resolve blockers cleanly via DB for approval check
            with session_factory() as db:
                for r in db.query(PolicyRule).all():
                    r.verified = True
                    r.clause_ref = f"Verified-{r.rule_id}"
                from app.db.models import ExceptionRecord

                for ex in db.query(ExceptionRecord).filter(ExceptionRecord.deal_id == deal_id, ExceptionRecord.resolution_status == "OPEN").all():
                    ex.resolution_status = "ACKNOWLEDGED"
                db.commit()

            # Scenario v1: Rs. 5 Cr -> Total exp 12.5 + 5 = 17.5 <= 25 issuer limit & <= 50 group limit -> PASS!
            sc1 = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR",
                    "lots_or_shares": "5.00",
                    "assumed_price_inr": "220",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_demo",
                },
            ).json()
            v1_id = sc1["active_scenario"]["scenario_id"]
            app1 = client.post(
                f"/api/cases/{deal_id}/scenarios/{v1_id}/approve",
                json={"reviewer_id": "reviewer_demo", "role": "REVIEWER", "reason": "Approved v1 cleanly."},
            )
            assert app1.status_code == 200
            assert app1.json()["active_scenario"]["status"] == "APPROVED"

            # Fork v2 -> Rs. 20 Cr (total 32.5 > 25 issuer limit -> breaches PC-08; v1 stays APPROVED intact!)
            sc2 = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR",
                    "lots_or_shares": "20.00",
                    "assumed_price_inr": "220",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_demo",
                },
            ).json()
            assert sc2["active_scenario"]["scenario_ver"] == 2
            assert sc2["active_scenario"]["status"] == "AWAITING_ASSESSMENT"
            assert next(s for s in sc2["scenarios"] if s["scenario_id"] == v1_id)["status"] == "APPROVED"

            # Export complete synchronized bundle & verify all checks
            exp_bundle = client.post(f"/api/cases/{deal_id}/exports/generate", json={}).json()
            assert exp_bundle["number_lock"]["number_lock_passed"] is True
            assert exp_bundle["excel_parity"]["all_parity_passed"] is True
            assert exp_bundle["docx_pdf_sync"]["sync_passed"] is True

            csv_url = next(a["download_url"] for a in exp_bundle["artifacts"] if a["key"] == "audit_trail_csv")
            rows = list(csv.DictReader(client.get(csv_url).text.splitlines()))
            actions = [r["action_type"] for r in rows]
            assert "SCENARIO_APPROVED" in actions
            assert "SCENARIO_FORKED_FROM_APPROVED" in actions
            assert actions.count("FIELD_OVERRIDDEN") >= 4
    finally:
        eng.dispose()
