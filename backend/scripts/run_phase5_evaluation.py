"""Reproducible Phase 5 UC2 L1-L6 Verification & Synthetic Scorecard Script.

Executes end-to-end checks on clearly labeled SYNTHETIC test cases without
mutating production/real Tonbo datasets or making unverified policy claims.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

# Ensure backend root is on sys.path when executed directly
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.reviewer import require_reviewer
from app.config import settings
from app.db.database import get_db
from app.db.init_db import init_db
from app.main import create_app


def run_synthetic_scorecard() -> dict:
    started = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        db_path = tmp_path / "phase5_eval.db"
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
        settings.STORAGE_ROOT = storage_dir
        settings.DATABASE_URL = f"sqlite:///{db_path.as_posix()}"

        app = create_app()

        def _override_db():
            with session_factory() as s:
                yield s

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[require_reviewer] = lambda: "eval_reviewer"

        try:
            with TestClient(app) as client:
                c = client.post(
                    "/api/cases",
                    json={
                        "issuer_name": "Synthetic Benchmark Aero Ltd",
                        "segment": "MAINBOARD",
                        "offer_type": "MIXED",
                        "appraisal_as_of_date": "2026-10-15",
                        "prepared_by": "eval_harness",
                        "is_synthetic_demo": True,
                    },
                ).json()
                deal_id = c["deal_id"]
                uploads = client.post(f"/api/cases/{deal_id}/load-synthetic-demo").raise_for_status().json()
                ad_ocr = any(u["ocr_pages"] and u["document"]["doc_type"] == "PRICE_BAND_AD" for u in uploads)
                ext = client.post(f"/api/cases/{deal_id}/extract", json={}).json()

                # Resolve 2-source cap price conflict via override (L2 post-review step)
                cap_f = next(f for f in ext["fields"] if f["field_name"] == "price_band_cap")
                client.post(
                    f"/api/cases/{deal_id}/overrides",
                    json={
                        "field_id": cap_f["field_id"],
                        "revised_value": "220",
                        "revised_unit": "INR",
                        "selected_src": "PRICE_BAND_AD:synthetic_fe_price_band_scanned.pdf (p.1)",
                        "reason": "Synthetic benchmark conflict resolution",
                        "reviewer_id": "eval_reviewer",
                        "reviewer_role": "REVIEWER",
                    },
                ).raise_for_status()
                scenario = client.post(
                    f"/api/cases/{deal_id}/scenarios",
                    json={
                        "input_mode": "ALLOTMENT_CR",
                        "lots_or_shares": "5.00",
                        "assumed_price_inr": "220",
                        "post_cutoff_mvmt": "CONFIRMED_ZERO",
                        "author": "eval_harness",
                    },
                )
                bundle = client.post(f"/api/cases/{deal_id}/exports/generate", json={}).json()

                elapsed_s = round(time.perf_counter() - started, 2)
                report = {
                    "notice": "SYNTHETIC TEST BENCHMARK ONLY — NOT REAL TONBO IMAGING OR AU BANK PRODUCTION METRICS",
                    "elapsed_seconds": elapsed_s,
                    "python_version": sys.version.split()[0],
                    "L1_ocr_status": "PASS (RapidOCR extracted scanned FE ad on Python 3.12)" if ad_ocr and any(
                        f["doc_type"] == "PRICE_BAND_AD" and f["raw_value"] and f["crop_url"]
                        for f in ext["fields"]
                    ) else "FAIL",
                    "L2_synthetic_coverage": {
                        "populated_fields": ext["coverage"]["populated_catalog_fields"],
                        "catalog_total_provisional": ext["coverage"]["total_catalog_fields"],
                        "cited_pct": ext["coverage"]["cited_pct"],
                        "reconciled_with_detailed_data_doc": ext["coverage"]["catalog_reconciled_with_detailed_data_doc"],
                    },
                    "L3_numerical_com_parity": {
                        "backend": bundle["excel_parity"]["recalc_backend"],
                        "cells_checked": len(bundle["excel_parity"]["parity_checks"]),
                        "formula_errors": len(bundle["excel_parity"]["formula_error_cells"]),
                        "all_parity_passed": bundle["excel_parity"]["all_parity_passed"],
                    },
                    "L4_policy_gates_executed": len(scenario.raise_for_status().json()["compliance_tests"]),
                    "L5_provenance_and_sync": {
                        "number_lock_passed": bundle["number_lock"]["number_lock_passed"],
                        "unbound_literals": bundle["number_lock"]["unbound_literal_violations"],
                        "docx_pdf_sync_passed": bundle["docx_pdf_sync"]["sync_passed"],
                        "headings_matched": bundle["docx_pdf_sync"]["headings_matched"],
                        "local_isolated_docs": len(ext["local_only_isolated_docs"]),
                        "external_llm_calls": ext["coverage"]["external_llm_calls_made"],
                    },
                }
                return report
        finally:
            eng.dispose()


if __name__ == "__main__":
    out = run_synthetic_scorecard()
    cache_out = BACKEND_DIR / "storage" / "cache" / "phase5_synthetic_scorecard.json"
    cache_out.parent.mkdir(parents=True, exist_ok=True)
    cache_out.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
