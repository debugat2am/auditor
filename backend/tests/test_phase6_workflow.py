"""Phase 6 tests: End-to-end dashboard counts, synthetic demo ensure, multi-doc workflow & audit."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import docx
import openpyxl
import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.database import get_db
from app.db.init_db import init_db
from app.db.models import ExceptionRecord
from app.main import create_app
from app.services.synthetic_bundle import generate_synthetic_demo_bundle


def _isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "phase6_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(eng, "connect")
    def _set_pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.close()

    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=eng, future=True)
    init_db(target_engine=eng, session_factory=session_factory)
    monkeypatch.setattr(settings, "STORAGE_ROOT", storage_dir)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setattr("app.main.init_db", lambda: None)

    app = create_app()

    def _override_db():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    return app, eng, session_factory


def test_dashboard_summary_counts_and_demo_ensure_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, eng, _sf = _isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            demo1 = client.post("/api/cases/demo/ensure")
            assert demo1.status_code == 200
            d1 = demo1.json()
            assert d1["issuer_name"] == "Synthetic Aero Optics Ltd (DEMO)"
            assert d1["is_synthetic_demo"] is True
            assert d1["document_count"] == 5
            assert d1["extracted_fields_count"] >= 40
            assert d1["pending_fields_count"] > 0
            assert d1["open_conflicts_count"] == 1
            assert d1["policy_gate_status"].startswith("BLOCKED")

            # Idempotent second call must return the exact same deal without duplicating records
            demo2 = client.post("/api/cases/demo/ensure")
            assert demo2.status_code == 200
            d2 = demo2.json()
            assert d2["deal_id"] == d1["deal_id"]
            assert d2["document_count"] == 5

            # Dashboard list exposes complete operational counts
            cases = client.get("/api/cases").json()
            assert len(cases) == 1
            row = cases[0]
            assert row["deal_id"] == d1["deal_id"]
            assert row["document_count"] == 5
            assert row["open_conflicts_count"] == 1
            assert row["pending_fields_count"] > 0
            assert row["policy_gate_status"].startswith("BLOCKED")
    finally:
        eng.dispose()


def test_end_to_end_phase6_workflow_evidence_scenarios_exports_and_parity_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers,
) -> None:
    app, eng, session_factory = _isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            # 1. Create deal explicitly labeled synthetic
            created = client.post(
                "/api/cases",
                json={
                    "issuer_name": "Synthetic Aero Optics Ltd (DEMO)",
                    "segment": "MAINBOARD",
                    "offer_type": "MIXED",
                    "appraisal_as_of_date": "2026-10-15",
                    "prepared_by": "analyst_p6",
                    "is_synthetic_demo": True,
                },
            ).json()
            deal_id = created["deal_id"]

            # 2. Multi-file sequential intake (including duplicate rejection check)
            bundle = generate_synthetic_demo_bundle("Synthetic Aero Optics Ltd (DEMO)")
            for spec in bundle:
                resp = client.post(
                    f"/api/cases/{deal_id}/documents",
                    files={"file": (spec.file_name, spec.content, "application/octet-stream")},
                    data={
                        "doc_type": spec.doc_type,
                        "confidentiality": spec.confidentiality,
                        "version_dt": spec.version_dt,
                        "source_owner": "phase6_test",
                        "is_synthetic_doc": "true",
                        "allow_ocr": "true",
                    },
                )
                assert resp.status_code == 201
                assert len(resp.json()["document"]["sha256"]) == 64

            dup = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": (bundle[0].file_name, bundle[0].content, "application/pdf")},
            )
            assert dup.status_code == 409

            # 3. Extract & verify scanned RapidOCR dates + conflict detection + local isolation
            ext = client.post(f"/api/cases/{deal_id}/extract", json={}).json()
            assert ext["coverage"]["cited_pct"] == 100.0
            assert ext["coverage"]["external_llm_calls_made"] == 0
            assert len(ext["local_only_isolated_docs"]) == 2
            by_name = {f["field_name"]: f for f in ext["fields"]}
            assert by_name["bid_open_date"]["raw_value"] == "2026-10-12"
            assert by_name["bid_close_date"]["raw_value"] == "2026-10-14"
            assert by_name["price_band_cap"]["val_status"] == "CONFLICTING"

            # Resolve cap conflict via reviewer override + resolve stale exposure exception with rationale
            cap_f = by_name["price_band_cap"]
            client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": cap_f["field_id"],
                    "revised_value": "220",
                    "revised_unit": "INR",
                    "selected_src": "PRICE_BAND_AD:synthetic_fe_price_band_scanned.pdf (p.1)",
                    "reason": "Confirmed Rs. 220 upper band via RapidOCR crop review.",
                    "reviewer_id": "reviewer_p6",
                    "reviewer_role": "REVIEWER",
                },
            )

            excs = client.get(f"/api/cases/{deal_id}/exceptions").json()
            stale_exc = next(e for e in excs if e["category"] == "STALE_SUPERSEDED_DATA")
            res_exc = client.post(
                f"/api/cases/{deal_id}/exceptions/{stale_exc['exception_id']}/resolve",
                json={
                    "resolution_status": "ACKNOWLEDGED",
                    "reviewer_id": "reviewer_p6",
                    "role": "REVIEWER",
                    "reason": "Confirmed 0 movement since 30-Sep-2026 cut-off.",
                },
            )
            assert res_exc.status_code == 200

            # 4. Compare Scenario v1 (within limits) vs v2 (breaches PC-08 issuer cap) & confirm aligned excel_cell tags
            sc1 = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR",
                    "lots_or_shares": "5.00",
                    "assumed_price_inr": "220",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_p6",
                    "notes": "Scenario v1 within INR 25 Cr issuer cap",
                },
            ).json()
            metrics_map = {m["metric_code"]: m for m in sc1["metrics"]}
            assert metrics_map["scenario_proposed_allotment_cr"]["excel_cell"] == "06_Anchor_&_Exposure!C14"
            assert metrics_map["scenario_stop_loss_trigger_inr"]["excel_cell"] == "06_Anchor_&_Exposure!C15"

            # Approval must stay BLOCKED while missing CRITICAL fields & unverified rules exist
            v1_id = sc1["active_scenario"]["scenario_id"]
            blocked_appr = client.post(
                f"/api/cases/{deal_id}/scenarios/{v1_id}/approve",
                json={"reviewer_id": "reviewer_p6", "role": "REVIEWER", "reason": "Attempt approve", "acknowledge_provisional_rules": False},
            )
            assert blocked_appr.status_code == 409

            # Fork v2 -> INR 15.00 Cr + 12.50 existing = 27.50 > 25 Cr issuer cap -> FAIL on PC-08
            sc2 = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR",
                    "lots_or_shares": "15.00",
                    "assumed_price_inr": "220",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_p6",
                    "notes": "Scenario v2 stress test exceeding issuer cap",
                },
            ).json()
            assert len(sc2["scenarios"]) == 2
            pc8 = next(t for t in sc2["compliance_tests"] if t["rule_id"] == "PC-08")
            assert pc8["status_4state"] == "MANUAL_REVIEW"
            assert "subscription" in pc8["explanation"]

            # 5. Simulate an earlier OPEN workbook parity exception, then export & verify auto-resolution on COM PASS + readable outputs
            with session_factory() as db:
                db.add(
                    ExceptionRecord(
                        exception_id="exc-prior-parity-test",
                        deal_id=deal_id,
                        category="UNSUPPORTED_CALCULATION",
                        severity="CRITICAL",
                        linked_entity_type="WORKBOOK",
                        linked_entity_id="prior_v1.xlsx",
                        conflict_candidates_json="[]",
                        trigger_detail="Simulated historical parity failure before cleanup.",
                        resolution_status="OPEN",
                    )
                )
                db.commit()

            exp = client.post(f"/api/cases/{deal_id}/exports/generate", json={"actor_id": "analyst_p6"})
            assert exp.status_code == 200
            bundle_out = exp.json()
            assert bundle_out["excel_parity"]["all_parity_passed"] is True
            assert bundle_out["number_lock"]["number_lock_passed"] is True
            assert bundle_out["docx_pdf_sync"]["sync_passed"] is True

            # Verify prior OPEN parity exception resolved cleanly on full parity pass
            excs_after = client.get(f"/api/cases/{deal_id}/exceptions").json()
            prior_rec = next(e for e in excs_after if e["exception_id"] == "exc-prior-parity-test")
            assert prior_rec["resolution_status"] == "RESOLVED"

            # Verify every artifact actually opens and parses cleanly from disk
            exp_dir = Path(settings.STORAGE_ROOT) / "exports" / deal_id / bundle_out["export_run_id"]
            for art in bundle_out["artifacts"]:
                fpath = exp_dir / art["file_name"]
                assert fpath.exists() and fpath.stat().st_size > 0
                if art["format"] == "XLSX":
                    wb = openpyxl.load_workbook(fpath)
                    assert len(wb.sheetnames) >= 2
                    wb.close()
                elif art["format"] == "DOCX":
                    d = docx.Document(str(fpath))
                    assert len(d.paragraphs) > 10
                elif art["format"] == "PDF":
                    pdf = pymupdf.open(fpath)
                    assert pdf.page_count >= 1
                    pdf.close()
                elif art["format"] == "CSV":
                    rows = list(csv.DictReader(fpath.read_text(encoding="utf-8").splitlines()))
                    assert any(r["action_type"] == "EXPORT_BUNDLE_GENERATED" for r in rows)
                elif art["format"] == "JSON":
                    payload = json.loads(fpath.read_text(encoding="utf-8"))
                    assert payload["deal"]["deal_id"] == deal_id

            # Verify full audit-events endpoint includes complete Phase 6 lifecycle actions
            audit_rows = client.get(f"/api/cases/{deal_id}/audit-events").json()
            actions = {r["action_type"] for r in audit_rows}
            assert {
                "CASE_CREATED",
                "DUPLICATE_DOCUMENT_REJECTED",
                "EXTRACTION_RUN_COMPLETED",
                "FIELD_OVERRIDDEN",
                "EXCEPTION_RESOLVED",
                "SCENARIO_CREATED",
                "EXPORT_BUNDLE_GENERATED",
            }.issubset(actions)
    finally:
        eng.dispose()
