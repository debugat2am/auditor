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

from app.db.models import AuditEvent, CalculatedMetric, ExceptionRecord, ExtractedField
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


def test_full_phase4_export_bundle_com_parity_docx_pdf_sync_and_downloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers,
) -> None:
    from app.services.config_loader import get_policy_rules_yaml

    stop_loss = next(r for r in get_policy_rules_yaml()["rules"] if r["rule_id"] == "PC-07")
    monkeypatch.setitem(stop_loss, "stop_loss_pct", "6.5")
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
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

                db.add(ExtractedField(
                    field_id="synthetic-anchor-value", deal_id=deal_id, doc_id=f_map["price_band_cap:IPO_OFFER"].doc_id,
                    field_name="anchor_amount_inr", domain="anchor_book", sot_domain="anchor_book",
                    raw_value="1,20,00,000", raw_unit="INR", norm_dec="1.2", norm_unit="INR_CRORE",
                    pdf_page_index=1, verbatim_quote="Total allocated INR 1,20,00,000", val_status="EXTRACTED",
                ))
                db.commit()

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
            assert parity["recalc_backend"] in {"com", "libreoffice"}
            assert parity["recalc_succeeded"] is True
            assert parity["formula_error_cells"] == []
            assert parity["all_parity_passed"] is True
            assert len(parity["parity_checks"]) >= 8

            # Verify Word COM TOC/Header/Footer/Bookmark update & DOCX <-> PDF sync
            sync = bundle["docx_pdf_sync"]
            assert sync["conversion_backend"] in {"com", "libreoffice"}
            if sync["conversion_backend"] == "com":  # Word-COM-only assertions (Windows)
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
            summary = "9/10 policy clauses verified · 1 pending manual review"
            assert all(sheet["A2"].value.startswith(summary) for sheet in wb_form)
            assert wb_form["00_Control"]["B10"].value == summary
            assert wb_form["00_Control"]["D10"].value == "PC-09"
            for sheet, cell in (("01_Offer_Summary", "C14"), ("02_Valuation_&_Peers", "C13"),
                                ("03_Restated_Financials", "E17"), ("07_Policy_Compliance", "E10")):
                formula = wb_form[sheet][cell]
                assert formula.data_type == "f" and formula.number_format == "0.00"
                assert "ROUND(" not in formula.value
            assert wb_form["01_Offer_Summary"]["C24"].number_format == "#,##0"
            formula_str = str(wb_form["01_Offer_Summary"]["C14"].value)
            assert formula_str.startswith("=IF(")
            assert "IFERROR" not in formula_str
            wb_form.close()

            wb_val = openpyxl.load_workbook(tmp_xlsx, data_only=True)
            assert wb_val["01_Offer_Summary"]["C14"].value == pytest.approx(400.0)   # 40M * 100 / 10^7
            assert wb_val["02_Valuation_&_Peers"]["C11"].value == pytest.approx(2500.0)  # 250M * 100 / 10^7
            assert "PASS" in str(wb_val["00_Control"]["B14"].value)
            assert wb_val["06_Anchor_&_Exposure"]["C15"].value == pytest.approx(93.5)
            assert wb_val["06_Anchor_&_Exposure"]["B18"].value == "INR_CRORE"
            assert wb_val["06_Anchor_&_Exposure"]["C18"].value == pytest.approx(1.2)
            # The fixture has only one net worth observation. Other years must stay blank.
            financials = wb_val["03_Restated_Financials"]
            assert [financials[cell].value for cell in ("C10", "D10", "E10")] == [None, None, 150]
            policy = wb_val["07_Policy_Compliance"]
            headroom = {row[0]: row[4] for row in policy.values if row[0] in {"PC-08", "PC-09", "PC-10"}}
            assert headroom == {"PC-08": -5, "PC-09": "N/A - Annual limit unverified", "PC-10": 0}
            wb_val.close()

            # Inspect DOCX & PDF synchronization and policy notices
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
            assert "v1 (Active)" in pdf_text  # readable scenario status
            assert "9/10 policy clauses verified" in " ".join(pdf_text.split())
            assert "SUBJECT TO DAY-1" not in pdf_text
            assert summary in doc_obj.sections[0].footer.paragraphs[0].text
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
            reports = client.get(f"/api/cases/{deal_id}/effort-ledger").json()["automated"]["reports"]
            assert reports["exports"] == reports["measured"] == 1 and reports["seconds"] > 0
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
            assert latest_resp.json()["stale_since"] is None

            # F3: section records carry the calculated figures each section cites, with real lineage,
            # and report review state honestly (drafts; no approval is invented).
            secs = client.get(f"/api/cases/{deal_id}/exports/ic-note/sections").json()
            assert [x["order_idx"] for x in secs["sections"]] == list(range(1, 11))
            assert all(x["rev_status"] == "DRAFT" for x in secs["sections"])
            assert secs["approved_by"] is None and "no per-section reviewer sign-off" in secs["review_note"]
            valuation = next(x for x in secs["sections"] if x["order_idx"] == 7)
            mcap = valuation["calculated_facts"]["calc.post_issue_mcap_cap_cr"]
            metrics = {m["metric_code"]: m for m in client.get(f"/api/cases/{deal_id}/phase3").json()["metrics"]}
            assert mcap["unrounded_value"] == metrics["post_issue_mcap_cap_cr"]["unrounded_dec_str"]
            assert mcap["excel_cell"] and mcap["unit"] and mcap["input_lineage"]
            assert mcap["display_text"] in "".join(r[1] for r in valuation["verified_facts"])
            cited = {t for x in secs["sections"] for t in x["calculated_facts"]}
            assert all(t.startswith("calc.") for t in cited) and len(cited) >= 5
            revised = client.post(f"/api/cases/{deal_id}/overrides", json={
                "field_id": cap_fid, "revised_value": "99", "revised_unit": "INR",
                "reason": "New price after export", "reviewer_id": "reviewer_export_test",
            })
            assert revised.status_code == 201
            older = client.get(f"/api/cases/{deal_id}/exports/latest").json()
            assert older["stale_reason"] == "FIELD_OVERRIDDEN"
            assert older["stale_since"] and older["export_run_id"] == bundle["export_run_id"]
            assert older["artifacts"] == bundle["artifacts"]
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


def test_clause_summary_counts_verification_independently_of_deal_verdict():
    from app.db.models import ComplianceTest
    from app.services.policy_engine import policy_clause_summary

    tests = [ComplianceTest(is_provisional_rule=False, status_4state="MANUAL_REVIEW"),
             ComplianceTest(is_provisional_rule=False, status_4state="FAIL")]
    assert policy_clause_summary(tests) == "2/2 policy clauses verified · 0 pending manual review"
    tests[1].is_provisional_rule = True
    assert policy_clause_summary(tests) == "1/2 policy clauses verified · 1 pending manual review"
    assert "unavailable" in policy_clause_summary([])


def test_missing_ratio_exception_tracks_current_calculation(tmp_path, monkeypatch):
    from app.services.financial_engine import compute_and_store_financial_metrics

    _, eng, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with sessions() as db:
            deal, fields = _seed_deal_and_fields(db)
            source = fields["net_worth:FY26"]
            common = dict(deal_id=deal.deal_id, domain=source.domain, sot_domain=source.sot_domain)
            missing = ExtractedField(**common, field_id="missing-ratio", field_name="debt_to_equity",
                                     is_mandatory=True, val_status="MISSING_CRITICAL", norm_unit="RATIO")
            db.add(missing)
            db.add(ExceptionRecord(exception_id="missing-exc", deal_id=deal.deal_id,
                                   category="MISSING_MANDATORY_FIELD", severity="CRITICAL",
                                   linked_entity_type="FIELD", linked_entity_id=missing.field_id))
            db.flush()
            def recalculate():
                compute_and_store_financial_metrics(db, deal)
                return db.query(ExceptionRecord).filter_by(
                    linked_entity_id=missing.field_id, category="MISSING_MANDATORY_FIELD",
                    severity="CRITICAL", resolution_status="OPEN").count()

            assert recalculate() == 1
            db.add(ExtractedField(**common, field_id="debt", field_name="total_debt",
                                  period=source.period, acct_basis=source.acct_basis, norm_unit="INR_CRORE",
                                  raw_value="0", norm_dec="0", val_status="EXTRACTED"))
            db.flush()
            assert recalculate() == 0
            # Satisfied by the calculated metric: DERIVED (not missing), and no raw value is invented.
            assert missing.raw_value is None and missing.val_status == "DERIVED"
            source.norm_dec = "0"
            db.flush()
            assert recalculate() == 1
            assert missing.val_status == "MISSING_CRITICAL"
            assert recalculate() == 1
    finally:
        eng.dispose()
