"""Phase 4 tests: XLSX formulas, COM parity, Number-Lock, DOCX/PDF sync, Exception/Audit exports."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import docx
import openpyxl
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db.models import AuditEvent, CalculatedMetric, ExceptionRecord
from app.services.office_bridge import get_office_bridge
from app.services.number_lock import (
    NumberLockViolationError,
    build_number_lock_registry,
    resolve_number_lock_template,
)
from app.services.xlsx_exporter import verify_workbook_recalculation
from tests.test_phase3_engine import _make_isolated_env, _seed_deal_and_fields


def test_number_lock_enforces_tokens_and_rejects_unbound_literals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with session_factory() as db:
            deal, _ = _seed_deal_and_fields(db)
            reg = build_number_lock_registry(
                db=db,
                deal=deal,
                metrics=[],
                compliance_tests=[],
                active_scenario=None,
            )
            ok = resolve_number_lock_template(
                "Issuer {{field.issuer_legal_name}} price cap is {{field.price_band_cap}} and missing anchor {{field.anchor_total_shares}}.",
                reg,
                strict_reject_unbound=True,
            )
            assert ok.passed is True
            assert "[DATA UNAVAILABLE]" in ok.resolved_text
            assert "field.price_band_cap" in ok.tokens_referenced

            with pytest.raises(NumberLockViolationError):
                resolve_number_lock_template(
                    "Revenue jumped to INR 999.99 crore based on ungrounded LLM estimate.",
                    reg,
                    strict_reject_unbound=True,
                )
    finally:
        eng.dispose()


def _com_available() -> bool:
    """True only when Windows Word & Excel COM automation genuinely exist on this host.

    Uses the application's own OfficeCOMBridge.is_available() (win32 + pywin32 + registered
    Word.Application & Excel.Application ProgIDs), so on a Windows host with Office the COM test
    below always runs with every assertion enforced.
    """
    try:
        return get_office_bridge("com").is_available()
    except Exception:
        return False


@pytest.mark.skipif(
    not _com_available(),
    reason="Windows Excel/Word COM not available on this host (non-Windows, no pywin32, or Office not "
    "registered). LibreOffice parity is verified separately by "
    "test_libreoffice_recalc_parity_docx_pdf_sync_when_available. A skip is NOT a COM PASS.",
)
def test_full_phase4_export_bundle_com_parity_docx_pdf_sync_and_downloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pin the COM backend explicitly so this test can never silently exercise a different backend.
    monkeypatch.setattr(settings, "OFFICE_BACKEND", "com", raising=False)
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal, f_map = _seed_deal_and_fields(
                    db,
                    issuer_name="Synthetic Synchronized Export Ltd",
                    floor_price="95",
                    cap_price="100",
                    existing_exp_cr="42.00",
                    cap_conflict=False,
                )
                deal_id = deal.deal_id
                cap_fid = f_map["price_band_cap:IPO_OFFER"].field_id

            # Create bid scenario + reviewer override so lineage, overrides & scenarios populate exports
            sc_resp = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR",
                    "lots_or_shares": "6.00",
                    "assumed_price_inr": "100",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_export_test",
                },
            )
            assert sc_resp.status_code == 201

            ov_resp = client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": cap_fid,
                    "revised_value": "100",
                    "revised_unit": "INR",
                    "selected_src": "EXCHANGE_NSE_BSE:price_notice.pdf (p.1)",
                    "reason": "Confirmed cap price Rs. 100 before Phase 4 export.",
                    "reviewer_id": "reviewer_export_test",
                    "reviewer_role": "REVIEWER",
                },
            )
            assert ov_resp.status_code == 201

            # Trigger synchronized Phase 4 export pack (runs Windows Excel & Word COM)
            exp_resp = client.post(
                f"/api/cases/{deal_id}/exports/generate",
                json={"actor_id": "analyst_export_test"},
            )
            assert exp_resp.status_code == 200
            bundle = exp_resp.json()

            assert bundle["is_synthetic_demo"] is True
            assert bundle["has_unverified_clauses"] is True
            assert bundle["number_lock"]["number_lock_passed"] is True
            assert bundle["number_lock"]["unbound_literal_violations"] == []

            # Verify Windows Excel COM recalculation & Decimal parity
            parity = bundle["excel_parity"]
            assert parity["recalc_backend"] == "com"
            assert parity["recalc_succeeded"] is True
            assert parity["formula_error_cells"] == []
            assert parity["all_parity_passed"] is True
            assert len(parity["parity_checks"]) >= 8

            # Verify Word COM TOC/Header/Footer/Bookmark update & DOCX <-> PDF sync
            sync = bundle["docx_pdf_sync"]
            assert sync["conversion_backend"] == "com"
            assert sync["toc_updated"] is True
            assert sync["headers_footers_updated"] is True
            assert sync["pdf_page_count"] >= 3
            assert sync["headings_matched"] == sync["headings_total"] == 10
            assert sync["sync_passed"] is True
            assert len(sync["preview_image_urls"]) >= 1

            # Verify downloading ALL 7 artifacts + PNG preview and inspect contents
            by_key = {a["key"]: a for a in bundle["artifacts"]}
            expected_keys = {
                "ipo_working_xlsx",
                "ic_note_docx",
                "ic_note_pdf",
                "exception_report_xlsx",
                "exception_report_pdf",
                "audit_trail_csv",
                "audit_trail_json",
            }
            assert expected_keys.issubset(by_key.keys())

            # Inspect downloaded XLSX formulas (=IF used, ZERO =IFERROR) & cached values
            xlsx_bytes = client.get(by_key["ipo_working_xlsx"]["download_url"]).content
            tmp_xlsx = tmp_path / "dl_working.xlsx"
            tmp_xlsx.write_bytes(xlsx_bytes)

            wb_form = openpyxl.load_workbook(tmp_xlsx, data_only=False)
            assert len(wb_form.sheetnames) == 10
            formula_str = str(wb_form["01_Offer_Summary"]["C14"].value)
            assert formula_str.startswith("=IF(")
            assert "IFERROR" not in formula_str
            wb_form.close()

            wb_val = openpyxl.load_workbook(tmp_xlsx, data_only=True)
            assert wb_val["01_Offer_Summary"]["C14"].value == pytest.approx(400.0)   # 40M * 100 / 10^7
            assert wb_val["02_Valuation_&_Peers"]["C11"].value == pytest.approx(2500.0)  # 250M * 100 / 10^7
            assert "PASS" in str(wb_val["00_Control"]["B14"].value)
            wb_val.close()

            # Inspect DOCX & PDF synchronization & provisional disclaimers
            docx_bytes = client.get(by_key["ic_note_docx"]["download_url"]).content
            pdf_bytes = client.get(by_key["ic_note_pdf"]["download_url"]).content
            tmp_docx = tmp_path / "dl_note.docx"
            tmp_pdf = tmp_path / "dl_note.pdf"
            tmp_docx.write_bytes(docx_bytes)
            tmp_pdf.write_bytes(pdf_bytes)

            doc_obj = docx.Document(tmp_docx)
            docx_text = "\n".join(p.text for p in doc_obj.paragraphs)
            assert "9. Investment Policy Compliance Matrix (Deterministic)" in docx_text

            pdf_obj = pymupdf.open(str(tmp_pdf))
            pdf_text = "\n".join(pdf_obj.load_page(i).get_text("text") for i in range(pdf_obj.page_count))
            assert "{scenario.version}" not in pdf_text
            assert "v1 (ACTIVE)" in pdf_text
            assert "PROPOSED 10-SECTION IC NOTE STRUCTURE" in pdf_text
            assert "SYNTHETIC TEST CASE DISCLOSURE" in pdf_text
            assert "10. Bank Exposure Headroom, Scenarios & IC Sign-Off" in pdf_text
            assert "[  ] APPROVE" in pdf_text or "APPROVE" in pdf_text
            pdf_obj.close()

            # Inspect CSV & JSON Audit Trails
            csv_text = client.get(by_key["audit_trail_csv"]["download_url"]).text
            rows = list(csv.DictReader(csv_text.splitlines()))
            actions = {r["action_type"] for r in rows}
            assert {"SCENARIO_CREATED", "FIELD_OVERRIDDEN", "EXCEL_PARITY_VERIFIED", "IC_NOTE_DOCX_PDF_SYNCED", "EXPORT_BUNDLE_GENERATED"}.issubset(actions)

            audit_json = json.loads(client.get(by_key["audit_trail_json"]["download_url"]).text)
            assert audit_json["export_run_id"] == bundle["export_run_id"]
            assert len(audit_json["field_overrides"]) == 1

            # Inspect Preview PNG & Path Traversal defense
            prev_resp = client.get(sync["preview_image_urls"][0])
            assert prev_resp.status_code == 200
            assert prev_resp.headers["content-type"] == "image/png"

            trav = client.get(f"/api/cases/{deal_id}/exports/{bundle['export_run_id']}/download/..secret.txt")
            assert trav.status_code in {403, 404}

            # Verify GET /latest returns exact bundle manifest without regenerating
            latest_resp = client.get(f"/api/cases/{deal_id}/exports/latest")
            assert latest_resp.status_code == 200
            assert latest_resp.json()["export_run_id"] == bundle["export_run_id"]
    finally:
        eng.dispose()


def test_excel_parity_mismatch_is_flagged_never_silently_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with session_factory() as db:
            deal, _ = _seed_deal_and_fields(db)
            m = CalculatedMetric(
                calc_id="calc-tamper-1",
                deal_id=deal.deal_id,
                metric_code="post_issue_mcap_cap_cr",
                formula="=C6*C9/10000000",
                unrounded_dec_str="2500",
                rounded_display_str="2500.00",
                unit="INR_CRORE",
                period="IPO_OFFER",
                exc_status="OK",
            )
            db.add(m)
            db.commit()

            # Build dummy workbook whose cell contains intentionally wrong value 99999 instead of 2500
            bad_xlsx = tmp_path / "mismatch.xlsx"
            wb = openpyxl.Workbook()
            ws0 = wb.active
            ws0.title = "00_Control"
            ws2 = wb.create_sheet("02_Valuation_&_Peers")
            ws2["C11"] = 99999.0  # Tampered evaluated value != 2500
            wb.save(bad_xlsx)
            wb.close()

            class _NoOpBridge:
                name = "mock_com"
                def is_available(self): return True
                def recalculate_workbook(self, p): return p

            monkeypatch.setattr("app.services.xlsx_exporter.get_office_bridge", lambda _b: _NoOpBridge())

            res = verify_workbook_recalculation(
                db=db,
                deal=deal,
                xlsx_path=bad_xlsx,
                metrics_by_code={"post_issue_mcap_cap_cr": m},
                parity_cells={"post_issue_mcap_cap_cr": ("02_Valuation_&_Peers", "C11")},
                parity_stamp_row=14,
            )
            assert res.all_parity_passed is False
            assert res.parity_checks[0]["parity_ok"] is False
            assert m.parity_ok is False

            exc = (
                db.query(ExceptionRecord)
                .filter(ExceptionRecord.deal_id == deal.deal_id, ExceptionRecord.category == "UNSUPPORTED_CALCULATION")
                .first()
            )
            assert exc is not None
            assert exc.severity == "CRITICAL"

            evt = (
                db.query(AuditEvent)
                .filter(AuditEvent.deal_id == deal.deal_id, AuditEvent.action_type == "EXCEL_PARITY_MISMATCH")
                .first()
            )
            assert evt is not None
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# Wave 5A — Environment-aware LibreOffice recalc/parity/sync companion.
# Executes a REAL headless LibreOffice recalculation+conversion when `soffice` is installed,
# preserving the Windows COM test above. On Windows without LibreOffice it SKIPS with an explicit
# reason — a skip is NOT a LibreOffice PASS; the cross-platform requirement stays BLOCKED until this
# test actually runs and passes in a LibreOffice environment (Linux/Docker). Reproduce there with:
#   OFFICE_BACKEND=libreoffice python -m pytest -q \
#     tests/test_phase4_exports.py::test_libreoffice_recalc_parity_docx_pdf_sync_when_available
# ---------------------------------------------------------------------------

def _libreoffice_available() -> bool:
    try:
        return get_office_bridge("libreoffice").is_available()
    except Exception:
        return False


@pytest.mark.skipif(
    not _libreoffice_available(),
    reason="LibreOffice (soffice) not installed on this host — cross-platform parity remains BLOCKED "
    "(Windows COM parity is verified separately). Run on Linux/Docker with OFFICE_BACKEND=libreoffice.",
)
def test_libreoffice_recalc_parity_docx_pdf_sync_when_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OFFICE_BACKEND", "libreoffice", raising=False)
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal, _ = _seed_deal_and_fields(
                    db, floor_price="95", cap_price="100", existing_exp_cr="42.00", cap_conflict=False
                )
                deal_id = deal.deal_id
            sc = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR", "lots_or_shares": "6.00", "assumed_price_inr": "100",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO", "author": "analyst_libreoffice",
                },
            )
            assert sc.status_code == 201
            bundle = client.post(f"/api/cases/{deal_id}/exports/generate", json={}).json()

            # Real LibreOffice recalculation parity (not COM, not mocked).
            parity = bundle["excel_parity"]
            assert parity["recalc_backend"] == "libreoffice"
            assert parity["recalc_succeeded"] is True
            assert parity["all_parity_passed"] is True
            assert parity["formula_error_cells"] == []
            # Exact SHARES parity requirement preserved under LibreOffice.
            share_checks = [p for p in parity["parity_checks"] if p.get("share_exact_enforced")]
            assert share_checks and all(p["parity_ok"] for p in share_checks)

            # LibreOffice Writer DOCX -> PDF conversion & heading sync.
            sync = bundle["docx_pdf_sync"]
            assert sync["conversion_backend"] == "libreoffice"
            assert sync["headings_matched"] == sync["headings_total"] == 10
            assert sync["sync_passed"] is True
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# LibreOffice IC Note navigation regression: refreshed TOC, bookmarks, page numbers, headers/footers.
# Verified INDEPENDENTLY from the rendered PDF (does not reuse the exporter's validator).
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not _libreoffice_available(),
    reason="LibreOffice (soffice) not installed on this host — LibreOffice TOC refresh not verifiable here. "
    "Run on Linux/Docker with OFFICE_BACKEND=libreoffice.",
)
def test_libreoffice_ic_note_toc_bookmarks_and_page_fields_refreshed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import re

    from app.services.docx_note_exporter import SECTION_TITLES, TOC_FIELD_PLACEHOLDER

    monkeypatch.setattr(settings, "OFFICE_BACKEND", "libreoffice", raising=False)
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal, _ = _seed_deal_and_fields(
                    db, floor_price="95", cap_price="100", existing_exp_cr="42.00", cap_conflict=False
                )
                deal_id = deal.deal_id
            bundle = client.post(f"/api/cases/{deal_id}/exports/generate", json={}).json()

        sync = bundle["docx_pdf_sync"]
        assert sync["conversion_backend"] == "libreoffice"
        assert sync["toc_updated"] is True, sync["issues"]
        assert sync["headers_footers_updated"] is True, sync["issues"]
        assert sync["bookmarks_exported"] is True
        assert sync["sync_passed"] is True, sync["issues"]

        exp_dir = Path(settings.STORAGE_ROOT) / "exports" / deal_id / bundle["export_run_id"]
        arts = {a["key"]: exp_dir / a["file_name"] for a in bundle["artifacts"]}
        pdf = pymupdf.open(str(arts["ic_note_pdf"]))
        try:
            n = pdf.page_count
            pages = [" ".join(pdf.load_page(i).get_text("text").split()) for i in range(n)]
            bookmarks = {title: page for _lvl, title, page in pdf.get_toc()}
            toc_page_idx = next(i for i, t in enumerate(pages) if "TABLE OF CONTENTS" in t)
            toc_links = [lk for lk in pdf.load_page(toc_page_idx).get_links() if lk.get("kind") == pymupdf.LINK_GOTO]
        finally:
            pdf.close()

        assert n == sync["pdf_page_count"] and n > 0
        # 1. Cached placeholder gone everywhere.
        assert not any(TOC_FIELD_PLACEHOLDER in t for t in pages)
        # 2. All 10 TOC entries present, each page number == the PDF bookmark page of that heading,
        #    and that heading really is printed on that page.
        toc_text = pages[toc_page_idx]
        for title in SECTION_TITLES:
            # (?![\d.]): a number followed by "." is the NEXT entry's section number, never a page number.
            m = re.search(re.escape(title) + r"\s*(?:\.\s*)*(\d+)(?![\d.])", toc_text)
            assert m is not None, f"TOC entry missing: {title}"
            assert title in bookmarks, f"PDF bookmark missing: {title}"
            assert int(m.group(1)) == bookmarks[title], f"TOC page {m.group(1)} != bookmark {bookmarks[title]} for {title}"
            assert title in pages[bookmarks[title] - 1], f"{title} not printed on PDF page {bookmarks[title]}"
        # 3. Clickable TOC (\h switch): one internal link per section entry.
        assert len(toc_links) >= len(SECTION_TITLES)
        # 4. Running header and evaluated 'Page i of N' footer on every page.
        for i, t in enumerate(pages):
            assert "AUditor IC Note Draft · " in t, f"running header missing on page {i + 1}"
            assert re.search(rf"(?<!\d)Page {i + 1} of {n}(?!\d)", t), f"footer 'Page {i + 1} of {n}' missing on page {i + 1}"
    finally:
        eng.dispose()
