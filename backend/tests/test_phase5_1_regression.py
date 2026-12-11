"""Phase 5.1 regression tests: export exception ordering, latest override selection,
IC Note cell citations, untruncated details, Exception Report severity breakdown, and PC-01 rating regex.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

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
from app.services.policy_engine import _parse_rating_grade
from tests.test_phase3_engine import _make_isolated_env, _seed_deal_and_fields


def _contains_cell_ref(text: str, ref: str) -> bool:
    """Wrap-tolerant exact match for a workbook cell reference inside extracted PDF text.

    PDF renderers may break a long reference such as ``02_Valuation_&_Peers!C11`` across lines inside a
    table cell (LibreOffice Writer does; Word COM does not), so page-text extraction yields
    ``02_Valuation_&_Peers! C11``. Whitespace is tolerated ONLY between the reference's own characters —
    every character must still appear in exact order. The reference must not be glued to a preceding
    word character, and must not be followed by a further digit (so ``...!C1`` never matches ``...!C11``).
    """
    import re

    body = r"\s*".join(re.escape(ch) for ch in ref)
    return re.search(rf"(?<![\w!]){body}(?!\s*\d)", text) is not None


def _isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "phase5_1_test.db"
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


@pytest.mark.parametrize(
    ("raw_text", "expected_grade", "expected_watch"),
    [
        ("SYNTHETIC BBB+ (Stable) SynthRating Agency / Stable", "BBB+", False),
        ("CRISIL BBB+", "BBB+", False),
        ("ICRA BBB-", "BBB-", False),
        ("BBB- (Negative Watch)", "BBB-", True),
        ("CARE AA+ (Stable)", "AA+", False),
        ("IND AA- / Negative", "AA-", True),
        ("CRISIL A+ (Stable)", "A+", False),
        ("CARE AAA", "AAA", False),
        ("IND BB+ (Stable)", "BB+", False),
        ("CARE BB-", "BB-", False),
        ("ICRA D", "D", False),
        ("ICRA A1+", None, False),
    ],
)
def test_pc01_rating_regex_preserves_plus_minus_and_formats(
    raw_text: str,
    expected_grade: str | None,
    expected_watch: bool,
) -> None:
    grade, _rank, watch = _parse_rating_grade(raw_text)
    assert grade == expected_grade
    assert watch is expected_watch


def test_pc01_policy_engine_headroom_and_eligibility_for_bbb_plus_and_bbb_minus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal_plus, _ = _seed_deal_and_fields(
                    db,
                    issuer_name="Synthetic BBB Plus Issuer Ltd",
                    rating="SYNTHETIC BBB+ (Stable)",
                    cap_conflict=False,
                )
                deal_minus, _ = _seed_deal_and_fields(
                    db,
                    issuer_name="Synthetic BBB Minus Issuer Ltd",
                    rating="CRISIL BBB- (Negative Watch)",
                    cap_conflict=False,
                )
                deal_bb_plus, _ = _seed_deal_and_fields(
                    db,
                    issuer_name="Synthetic BB Plus Issuer Ltd",
                    rating="IND BB+ (Stable)",
                    cap_conflict=False,
                )
                plus_id, minus_id, bbp_id = deal_plus.deal_id, deal_minus.deal_id, deal_bb_plus.deal_id

            p_plus = client.post(f"/api/cases/{plus_id}/evaluate", json={}).json()
            pc01_plus = next(t for t in p_plus["compliance_tests"] if t["rule_id"] == "PC-01")
            assert pc01_plus["status_4state"] == "PASS"
            assert pc01_plus["headroom"] == "+2 notch(es) above BBB-"
            assert "Rating BBB+ meets minimum BBB-" in pc01_plus["explanation"]

            p_minus = client.post(f"/api/cases/{minus_id}/evaluate", json={}).json()
            pc01_minus = next(t for t in p_minus["compliance_tests"] if t["rule_id"] == "PC-01")
            assert pc01_minus["status_4state"] == "CONDITIONAL"
            assert pc01_minus["headroom"] == "+0 notch(es) (Watch/Negative)"
            assert "Rating BBB-" in pc01_minus["explanation"]

            p_bbp = client.post(f"/api/cases/{bbp_id}/evaluate", json={}).json()
            pc01_bbp = next(t for t in p_bbp["compliance_tests"] if t["rule_id"] == "PC-01")
            assert pc01_bbp["status_4state"] == "FAIL"
            assert pc01_bbp["headroom"] == "-1 notch(es) below BBB-"
            assert "Rating BB+" in pc01_bbp["explanation"]
    finally:
        eng.dispose()


def test_export_reconciliation_ordering_latest_override_citations_and_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify P1-P3 fixes end-to-end: finalized exception order, latest override, cell refs, and text integrity."""
    app, eng, session_factory = _isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/cases",
                json={
                    "issuer_name": "Synthetic Aero Optics Ltd (DEMO)",
                    "segment": "MAINBOARD",
                    "offer_type": "MIXED",
                    "appraisal_as_of_date": "2026-10-15",
                    "prepared_by": "analyst_p51",
                    "is_synthetic_demo": True,
                },
            ).json()
            deal_id = created["deal_id"]

            assert client.post(f"/api/cases/{deal_id}/load-synthetic-demo").status_code == 200
            ext = client.post(f"/api/cases/{deal_id}/extract", json={}).json()
            cap_f = next(f for f in ext["fields"] if f["field_name"] == "price_band_cap")
            assert cap_f["val_status"] == "CONFLICTING"

            # First historical override on price_band_cap: 225 -> 223
            r1 = client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": cap_f["field_id"],
                    "revised_value": "223",
                    "revised_unit": "INR",
                    "selected_src": "EXCHANGE_NSE_BSE:synthetic_nse_issue_info.pdf (p.1)",
                    "reason": "First provisional cap check at Rs. 223 pending second review.",
                    "reviewer_id": "reviewer_first",
                    "reviewer_role": "REVIEWER",
                },
            )
            assert r1.status_code == 201

            # Second latest override on SAME field: 225 -> 220 with >140-char rationale
            long_rationale = (
                "Final verified upper cap INR 220 confirmed from scanned FE Price-Band Ad OCR crop "
                "after dual review; original NSE figure INR 225 preserved intact for full audit lineage."
            )
            r2 = client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": cap_f["field_id"],
                    "revised_value": "220",
                    "revised_unit": "INR",
                    "selected_src": "PRICE_BAND_AD:synthetic_fe_price_band_scanned.pdf (p.1)",
                    "reason": long_rationale,
                    "reviewer_id": "reviewer_second",
                    "reviewer_role": "REVIEWER",
                },
            )
            assert r2.status_code == 201

            assert (
                client.post(
                    f"/api/cases/{deal_id}/scenarios",
                    json={
                        "input_mode": "ALLOTMENT_CR",
                        "lots_or_shares": "5.00",
                        "assumed_price_inr": "220",
                        "post_cutoff_mvmt": "CONFIRMED_ZERO",
                        "author": "analyst_p51",
                        "notes": "Scenario v1",
                    },
                ).status_code
                == 201
            )

            # Seed an OPEN prior WORKBOOK parity exception that COM parity PASS will auto-resolve during export!
            with session_factory() as db:
                db.add(
                    ExceptionRecord(
                        exception_id="exc-8028caaa32",
                        deal_id=deal_id,
                        category="UNSUPPORTED_CALCULATION",
                        severity="CRITICAL",
                        linked_entity_type="WORKBOOK",
                        linked_entity_id=f"IPO_Working_{deal_id}_v1_0.xlsx",
                        conflict_candidates_json="[]",
                        trigger_detail=f"Excel recalculation parity/formula check failed on IPO_Working_{deal_id}_v1_0.xlsx.",
                        resolution_status="OPEN",
                    )
                )
                db.commit()

            exp_resp = client.post(f"/api/cases/{deal_id}/exports/generate", json={"actor_id": "analyst_p51"})
            assert exp_resp.status_code == 200
            bundle = exp_resp.json()
            assert bundle["excel_parity"]["all_parity_passed"] is True
            assert bundle["number_lock"]["number_lock_passed"] is True
            assert bundle["docx_pdf_sync"]["sync_passed"] is True
            assert bundle["clearance_status"] == "BLOCKED_POLICY_FAIL"

            exp_dir = Path(settings.STORAGE_ROOT) / "exports" / deal_id / bundle["export_run_id"]
            # Resolve actual artifact filename from bundle
            arts = {a["key"]: exp_dir / a["file_name"] for a in bundle["artifacts"]}

            # 1. Verify Excel 00_Control, 01_Offer_Summary, 08_Lineage, and 09_Exceptions
            wb_val = openpyxl.load_workbook(arts["ipo_working_xlsx"], data_only=True)
            ws0 = wb_val["00_Control"]
            assert ws0["B12"].value == "1 field(s) / 2 event(s)"
            assert ws0["B13"].value == 28  # Finalized OPEN count AFTER exc-8028caaa32 resolved!
            assert "PASS" in str(ws0["B14"].value)
            assert wb_val["01_Offer_Summary"]["C11"].value == 220  # Latest override, NOT 223!
            assert wb_val["01_Offer_Summary"]["C14"].value == pytest.approx(264.0)  # 12M * 220 / 10^7

            ws8_rows = {row[0]: row for row in wb_val["08_Lineage_&_Sources"].iter_rows(min_row=6, values_only=True) if row[0]}
            assert ws8_rows["price_band_cap"][3] == "225 (INR)"  # Original preserved
            assert "220 (INR)" in str(ws8_rows["price_band_cap"][4])
            assert "LATEST OVERRIDE" in str(ws8_rows["price_band_cap"][4])

            ws9_rows = {row[0]: row for row in wb_val["09_Exceptions"].iter_rows(min_row=6, values_only=True) if row[0]}
            assert ws9_rows["exc-8028caaa32"][3] == "RESOLVED"
            assert sum(1 for row in ws9_rows.values() if row[3] == "OPEN") == 28

            ws7_rows = {row[0]: row for row in wb_val["07_Policy_Compliance"].iter_rows(min_row=6, values_only=True) if row[0]}
            assert ws7_rows["PC-01"][5] == "+2 notch(es) above BBB-"
            assert "Rating BBB+ meets minimum BBB-" in str(ws7_rows["PC-01"][7])
            assert ws7_rows["PC-02"][6] == "FAIL"
            wb_val.close()

            # 2. Verify Exception Report XLSX & PDF reconcile identically (28 Open / 30 Total: 27 missing + 1 stale + 1 conflict RESOLVED + 1 parity RESOLVED)
            wb_ex = openpyxl.load_workbook(arts["exception_report_xlsx"], data_only=True)
            ex_sum = {row[0]: row for row in wb_ex["01_Exception_Summary"].iter_rows(min_row=5, values_only=True) if row[0]}
            assert ex_sum["MISSING_MANDATORY_FIELD"][1] == 27
            assert ex_sum["MISSING_MANDATORY_FIELD"][2] == 27
            assert ex_sum["MISSING_MANDATORY_FIELD"][4] == 12  # CRITICAL open
            assert ex_sum["CONFLICTING_SOURCE_VALUES"][1] == 1
            assert ex_sum["CONFLICTING_SOURCE_VALUES"][2] == 0   # RESOLVED by override
            assert ex_sum["UNSUPPORTED_CALCULATION"][1] == 1
            assert ex_sum["UNSUPPORTED_CALCULATION"][2] == 0   # RESOLVED by COM parity
            assert ex_sum["TOTAL (ALL CATEGORIES)"][1] == 30
            assert ex_sum["TOTAL (ALL CATEGORIES)"][2] == 28
            assert ex_sum["TOTAL (ALL CATEGORIES)"][4] == 12
            wb_ex.close()

            pdf_ex = pymupdf.open(str(arts["exception_report_pdf"]))
            ex_pdf_txt = " ".join(" ".join(pdf_ex.load_page(i).get_text("text").split()) for i in range(pdf_ex.page_count))
            pdf_ex.close()
            assert "30 Total | 28 Open | 2 Resolved/Ack" in ex_pdf_txt
            assert "CRITICAL=12, HIGH=1, MEDIUM=0, LOW=15 | Resolved CRITICAL=2" in ex_pdf_txt
            assert "MISSING_MANDATORY_FIELD: 27 total | 27 open | 0 resolved" in ex_pdf_txt
            assert "CONFLICTING_SOURCE_VALUES: 1 total | 0 open | 1 resolved" in ex_pdf_txt
            assert "UNSUPPORTED_CALCULATION: 1 total | 0 open | 1 resolved" in ex_pdf_txt
            assert "post-cutoff exposure movements require reviewer sign-off." in ex_pdf_txt

            # 3. Verify IC Note PDF: Section 1 == 12 open CRITICAL, Bid Close Date present,
            #    exact cell coordinates, untruncated Section 8 & both historical overrides, PC-01 BBB+, PC-02 FAIL!
            pdf_ic = pymupdf.open(str(arts["ic_note_pdf"]))
            ic_pages = [" ".join(pdf_ic.load_page(i).get_text("text").split()) for i in range(pdf_ic.page_count)]
            pdf_ic.close()
            # Pagination normalization: the running page header/footer ("AUditor IC Note Draft · … · Page N of M")
            # is extracted inline with body text. When a sentence crosses a page break (LibreOffice Writer
            # paginates differently from Word COM), that boilerplate lands mid-sentence. Strip ONLY that fixed
            # running-header pattern before content assertions — and first prove it is present on every page,
            # so the stripping can never mask a missing header.
            import re

            running_header = re.compile(r"AUditor IC Note Draft · .*?· Page \d+ of \d+")
            pages_with_header = sum(1 for page_txt in ic_pages if running_header.search(page_txt))
            assert pages_with_header == len(ic_pages), (
                f"running header found on {pages_with_header}/{len(ic_pages)} IC Note PDF pages"
            )
            ic_txt = " ".join(" ".join(running_header.sub(" ", page_txt).split()) for page_txt in ic_pages)

            assert "12 open CRITICAL exception(s)" in ic_txt
            assert "13 open CRITICAL exception(s)" not in ic_txt
            assert "Bid Open Date" in ic_txt and "2026-10-12" in ic_txt
            assert "Bid Close Date" in ic_txt and "2026-10-14" in ic_txt
            # Exact cell coordinates must be cited; line wrapping inside a reference is tolerated (see
            # _contains_cell_ref) because LibreOffice Writer wraps long references in table cells.
            for cell_ref in ("01_Offer_Summary!C14", "02_Valuation_&_Peers!C11", "02_Valuation_&_Peers!C13", "03_Restated_Financials!E16"):
                assert _contains_cell_ref(ic_txt, cell_ref), f"IC Note PDF does not cite {cell_ref}"
            for stale_ref in ("01_Offer_Summary!D10", "02_Valuation!D12", "02_Valuation!D15", "03_Restated_Fin!G10", "08_Lineage_&_Sources!E6"):
                assert stale_ref not in ic_txt
                assert not _contains_cell_ref(ic_txt, stale_ref), f"IC Note PDF still cites stale {stale_ref}"
            assert "28 open exception(s) (12 CRITICAL:" in ic_txt
            assert "1 open / 3 total non-missing" in ic_txt
            assert "1 unique overridden field(s) across 2 historical override event(s)" in ic_txt
            assert "post-cutoff exposure movements require reviewer sign-off." in ic_txt
            assert long_rationale in ic_txt
            assert "225 -> 223 (INR)" in ic_txt and "225 -> 220 (INR)" in ic_txt
            assert "SYNTHETIC BBB+" in ic_txt
            assert "+2 notch(es) above BBB-" in ic_txt
            assert "PC-02" in ic_txt and "BLOCKED_POLICY_FAIL" in ic_txt

            # 4. Verify Audit Trail CSV & JSON preserve BOTH override events cleanly
            csv_rows = list(csv.DictReader(arts["audit_trail_csv"].read_text(encoding="utf-8").splitlines()))
            ov_events = [r for r in csv_rows if r["action_type"] == "FIELD_OVERRIDDEN"]
            assert len(ov_events) == 2
            assert all(json.loads(r["before_json"])["raw_value"] == "225" for r in ov_events)

            audit_json = json.loads(arts["audit_trail_json"].read_text(encoding="utf-8"))
            assert audit_json["unique_overridden_fields"] == 1
            assert audit_json["override_events_count"] == 2
            assert len(audit_json["field_overrides"]) == 2
    finally:
        eng.dispose()
