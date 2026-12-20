"""Regression tests for defects found in the pre-freeze walkthrough audit (Dec 2026).

Each test names the user-visible contradiction it guards against.
"""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import BASE_DIR, Settings, settings
from app.db.models import AuditEvent, ExceptionRecord, ExtractedField
from app.schemas.common import as_utc
from app.services.conflict_detector import CandidateObservation, collapse_basis_duplicates
from app.services.display_labels import label, with_unit
from app.services.extractor import sync_offer_type_from_fields
from app.services.office_bridge import get_office_bridge, office_backend_label
from app.services.policy_engine import compute_clearance_summary
from tests.test_phase3_engine import _make_isolated_env, _seed_deal_and_fields


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    app, engine, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        yield app, sessions
    finally:
        engine.dispose()


# ---------------------------------------------------------------- reviewer authentication


def test_reviewer_session_accepts_pasted_token_with_whitespace(workspace, monkeypatch):
    """401 on every review action: pasted tokens carried whitespace/newlines; UI had no way to check a token."""
    app, _ = workspace
    token = "pasted-reviewer-token"
    # .env values may carry stray whitespace and upper-case hex; validation canonicalises them.
    hashes = Settings.validate_reviewer_keys({" local_reviewer ": f" {sha256(token.encode()).hexdigest().upper()} "})
    monkeypatch.setattr(settings, "REVIEWER_TOKEN_HASHES", hashes)
    with TestClient(app) as client:
        ok = client.get("/api/reviewer/session", headers={"Authorization": f"Bearer {token}\n"})
        assert ok.status_code == 200 and ok.json()["reviewer_id"] == "local_reviewer"
        wrong = client.get("/api/reviewer/session", headers={"Authorization": "Bearer pasted-reviewer-tokeN"})
        assert wrong.status_code == 401
        assert client.get("/api/reviewer/session").status_code == 401


def test_env_file_resolves_from_backend_dir_not_cwd():
    """Starting uvicorn from the repo root silently ignored backend/.env (relative env_file)."""
    env_files = [Path(p) for p in Settings.model_config["env_file"]]
    assert BASE_DIR / ".env" in env_files and all(p.is_absolute() for p in env_files)
    assert env_files[-1] == BASE_DIR / ".env"  # backend/.env wins over a repo-root .env


# ---------------------------------------------------------------- gate must fail closed


def test_case_without_documents_is_not_ready_for_ic(workspace):
    """0-document case showed 'Ready for IC approval' because an empty check list cleared the gate."""
    app, sessions = workspace
    with sessions() as db:
        status, blockers = compute_clearance_summary(db, "deal-none", [])
    assert status == "NOT_EVALUATED" and blockers
    with TestClient(app) as client:
        deal = client.post("/api/cases", json={
            "issuer_name": "Empty Intake Ltd", "segment": "MAINBOARD",
            "appraisal_as_of_date": "2026-10-15", "prepared_by": "analyst_default",
        }).json()
        assert client.get(f"/api/cases/{deal['deal_id']}/phase3").json()["overall_clearance_status"] == "NOT_EVALUATED"
        summary = next(c for c in client.get("/api/cases").json() if c["deal_id"] == deal["deal_id"])
        assert summary["policy_gate_status"] == "NOT_EVALUATED"


# ---------------------------------------------------------------- cross-screen count consistency


def test_derived_field_is_not_counted_missing_and_counts_agree(workspace):
    """'Missing Critical: 6' vs '5 open CRITICAL exceptions': D/E satisfied by a metric stayed MISSING_CRITICAL."""
    app, _ = workspace
    with TestClient(app) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        fields = client.get(f"/api/cases/{deal_id}/fields").json()
        excs = client.get(f"/api/cases/{deal_id}/exceptions").json()
        open_excs = [e for e in excs if e["resolution_status"] == "OPEN"]
        by_id = {f["field_id"]: f for f in fields["fields"]}
        # Every MISSING_CRITICAL field has an open critical exception, and vice versa.
        missing_crit_ids = {f["field_id"] for f in fields["fields"] if f["val_status"] == "MISSING_CRITICAL"}
        missing_exc_ids = {
            e["linked_entity_id"] for e in open_excs
            if e["category"] == "MISSING_MANDATORY_FIELD" and e["severity"] == "CRITICAL"
        }
        assert missing_crit_ids == missing_exc_ids
        assert fields["coverage"]["missing_critical_count"] == len(missing_crit_ids)
        assert fields["coverage"]["open_exceptions_count"] == len(open_excs)
        for f in by_id.values():
            if f["val_status"] == "DERIVED":
                assert f["raw_value"] is None  # nothing fabricated

        # The extraction event keeps what extraction raised; one appended follow-up records both counts.
        events = client.get(f"/api/cases/{deal_id}/audit-events").json()
        run_events = [e for e in events if e["action_type"] == "EXTRACTION_RUN_COMPLETED"]
        follow_ups = [e for e in events if e["action_type"] == "EXTRACTION_EXCEPTIONS_RECOUNTED"]
        assert len(run_events) == 1 and len(follow_ups) == 1
        raised = json.loads(run_events[0]["after_json"])["exceptions"]
        counts = json.loads(follow_ups[0]["after_json"])
        assert counts["exceptions_raised_at_extraction"] == raised
        assert counts["open_exceptions_after_recalculation"] == len(open_excs)
        assert counts["open_critical_after_recalculation"] == sum(1 for e in open_excs if e["severity"] == "CRITICAL")


def _recounts(db, deal_id, run_id=None):
    rows = db.query(AuditEvent).filter_by(deal_id=deal_id, action_type="EXTRACTION_EXCEPTIONS_RECOUNTED").all()
    return [e for e in rows if run_id is None or e.source_ref == run_id]


def _demo_deal(app):
    with TestClient(app) as client:
        return client.post("/api/cases/demo/ensure").json()["deal_id"]


def test_direct_extraction_callers_get_one_appended_count_event(workspace):
    """Scripts calling run_deal_extraction + reassess directly kept the extraction-time count (14 vs 13 open)."""
    from app.db.models import Deal
    from app.services.extraction_audit import finalize_extraction_audit
    from app.services.extractor import run_deal_extraction
    from app.services.scenario_service import reassess_after_input_change

    app, sessions = workspace
    deal_id = _demo_deal(app)
    for commit_between in (False, True):
        with sessions() as db:
            deal = db.get(Deal, deal_id)
            run_id = run_deal_extraction(db, deal, use_llm_if_configured=False, actor_id="script")["run"].run_id
            if commit_between:
                db.commit()  # the extraction event is now persisted and must never be edited
            run_event = next(e for e in db.query(AuditEvent).filter_by(deal_id=deal_id, action_type="EXTRACTION_RUN_COMPLETED")
                             if e.source_ref.startswith(run_id))
            run_payload_before = run_event.after_json
            reassess_after_input_change(db, deal)  # the recalculation itself appends the count event
            assert len(_recounts(db, deal_id, run_id)) == 1
            finalize_extraction_audit(db, deal)  # retry: no second event
            reassess_after_input_change(db, deal)
            db.commit()

            open_now = db.query(ExceptionRecord).filter_by(deal_id=deal_id, resolution_status="OPEN").count()
            [recount] = _recounts(db, deal_id, run_id)
            counts = json.loads(recount.after_json)
            assert counts["exceptions_raised_at_extraction"] == json.loads(run_payload_before)["exceptions"]
            assert counts["open_exceptions_after_recalculation"] == open_now
            db.refresh(run_event)
            assert run_event.after_json == run_payload_before  # append-only: original event untouched


def test_rolled_back_extraction_is_never_recounted(workspace):
    """Phantom event: extraction rolled back, then reassess in the same session recorded a recount for it."""
    from app.db.models import Deal, ExtractionRun
    from app.services.extractor import run_deal_extraction
    from app.services.scenario_service import reassess_after_input_change

    app, sessions = workspace
    deal_id = _demo_deal(app)
    with sessions() as db:
        before = len(_recounts(db, deal_id))
        deal = db.get(Deal, deal_id)
        run_id = run_deal_extraction(db, deal, use_llm_if_configured=False, actor_id="script")["run"].run_id
        db.rollback()
        deal = db.get(Deal, deal_id)
        reassess_after_input_change(db, deal)
        db.commit()
        assert db.get(ExtractionRun, run_id) is None
        assert _recounts(db, deal_id, run_id) == []
        assert len(_recounts(db, deal_id)) == before  # the earlier run is not recounted twice either


def test_recount_survives_a_new_session(workspace):
    """Lost recount: extraction committed, session closed, reassess in a fresh session recorded nothing."""
    from app.db.models import Deal
    from app.services.extractor import run_deal_extraction
    from app.services.scenario_service import reassess_after_input_change

    app, sessions = workspace
    deal_id = _demo_deal(app)
    with sessions() as db:
        run_id = run_deal_extraction(db, db.get(Deal, deal_id), use_llm_if_configured=False, actor_id="script")["run"].run_id
        raised = json.loads(next(e for e in db.query(AuditEvent).filter_by(action_type="EXTRACTION_RUN_COMPLETED")
                                 if e.source_ref.startswith(run_id)).after_json)["exceptions"]
        db.commit()
    with sessions() as db:
        reassess_after_input_change(db, db.get(Deal, deal_id))
        db.commit()
    with sessions() as db:
        [recount] = _recounts(db, deal_id, run_id)
        counts = json.loads(recount.after_json)
        assert counts["exceptions_raised_at_extraction"] == raised
        assert counts["open_exceptions_after_recalculation"] == db.query(ExceptionRecord).filter_by(
            deal_id=deal_id, resolution_status="OPEN").count()


def test_counts_are_never_attributed_to_a_superseded_run_or_across_an_override(workspace):
    from datetime import timedelta
    from uuid import uuid4
    from app.db.models import Deal
    from app.db.models import utcnow as model_utcnow
    from app.services.extractor import run_deal_extraction
    from app.services.scenario_service import reassess_after_input_change

    app, sessions = workspace
    deal_id = _demo_deal(app)
    # Two extractions without recalculation in between: only the newer one is recounted.
    with sessions() as db:
        deal = db.get(Deal, deal_id)
        older = run_deal_extraction(db, deal, use_llm_if_configured=False, actor_id="script")["run"].run_id
        db.commit()
        newer = run_deal_extraction(db, deal, use_llm_if_configured=False, actor_id="script")["run"].run_id
        db.commit()
        reassess_after_input_change(db, deal)
        db.commit()
        assert _recounts(db, deal_id, older) == [] and len(_recounts(db, deal_id, newer)) == 1
    # Extraction committed, then an override before any recalculation: that run's count is not recounted.
    with sessions() as db:
        deal = db.get(Deal, deal_id)
        run_id = run_deal_extraction(db, deal, use_llm_if_configured=False, actor_id="script")["run"].run_id
        db.commit()
        db.add(AuditEvent(event_id=f"evt-{uuid4().hex[:12]}", deal_id=deal_id, actor_id="reviewer", role="REVIEWER",
                          action_type="FIELD_OVERRIDDEN", ts=model_utcnow() + timedelta(seconds=1), reason="test override"))
        db.commit()
        reassess_after_input_change(db, deal)
        db.commit()
        assert _recounts(db, deal_id, run_id) == []


def _cand(basis: str, value: str, doc: str = "doc-1", page: int = 10, tier: int = 1) -> CandidateObservation:
    return CandidateObservation(
        field_name="pat", domain="financials_kpis", sot_domain="RESTATED_FINANCIALS", doc_id=doc,
        doc_type="RHP", source_tier=tier, page_id=f"pg-{page}", pdf_page_index=page, printed_page_label=str(page - 2),
        section_ref="Restated", raw_value=value, raw_unit="INR_CRORE", norm_dec=value, norm_unit="INR_CRORE",
        period="FY26", acct_basis=basis, verbatim_quote=f"PAT {value} p{page}", crop_uri=None, bbox_json=None,
        extraction_method="DETERMINISTIC_TEXT", confidence=0.95, confidence_basis="test",
        missing_severity="CRITICAL", is_mandatory=True, doc_name=f"{doc}.pdf", confidentiality="PUBLIC_FILING",
    )


def test_basis_less_duplicate_is_folded_into_one_row_with_its_citation_kept():
    """Same FY value shown twice (FY26 · CONSOLIDATED and FY26 · NOT_APPLICABLE): one row, both citations."""
    kept = collapse_basis_duplicates([_cand("CONSOLIDATED", "50.88", page=94), _cand("NOT_APPLICABLE", "50.880", page=432)])
    assert [c.acct_basis for c in kept] == ["CONSOLIDATED"]
    [ref] = kept[0].corroborating
    assert ref["pdf_page_index"] == 432 and ref["acct_basis"] == "NOT_APPLICABLE"
    assert ref["verbatim_quote"] == "PAT 50.880 p432" and ref["doc_name"] == "doc-1.pdf"
    # The same page read twice with different digit grouping is one reference, not two.
    a, b = _cand("NOT_APPLICABLE", "230.13", page=433), _cand("NOT_APPLICABLE", "230.130", page=433)
    a.raw_value, b.raw_value = "2,301.30", "2301.30"
    kept = collapse_basis_duplicates([_cand("CONSOLIDATED", "230.13", page=92), a, b])
    assert len(kept) == 1 and len(kept[0].corroborating) == 1
    # A basis-less reading with a different value is a real ambiguity: keep it as its own row, not as evidence.
    kept = collapse_basis_duplicates([_cand("CONSOLIDATED", "50.88"), _cand("NOT_APPLICABLE", "51.00", page=432)])
    assert len(kept) == 2 and not any(c.corroborating for c in kept)


def test_corroborating_references_survive_candidate_selection_and_reach_the_api(workspace):
    from decimal import Decimal
    from app.services.config_loader import get_field_catalog
    from app.services.conflict_detector import reconcile_candidates

    # The basis-less reading matches the lower-ranked consolidated reading; it must follow the selected one.
    cands = [_cand("CONSOLIDATED", "50.88", doc="rhp", page=94, tier=1),
             _cand("CONSOLIDATED", "50.88", doc="ad", page=3, tier=3),
             _cand("NOT_APPLICABLE", "50.88", doc="rhp", page=417, tier=1),
             _cand("NOT_APPLICABLE", "50.88", doc="rhp", page=432, tier=1)]
    decisions, _ = reconcile_candidates(cands, get_field_catalog(), 0.5, Decimal("0.5"))
    [dec] = [d for d in decisions if d.selected and d.selected.field_name == "pat"]
    assert dec.val_status == "EXTRACTED"
    # Basis-less duplicates from the RHP come first; the agreeing price-band ad (another document) follows.
    assert [(r["doc_id"], r["pdf_page_index"]) for r in dec.selected.corroborating] == [("rhp", 417), ("rhp", 432), ("ad", 3)]

    app, sessions = workspace
    with TestClient(app) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        with sessions() as db:
            row = db.query(ExtractedField).filter_by(deal_id=deal_id, val_status="EXTRACTED").first()
            row.corroborating_sources_json = json.dumps(dec.selected.corroborating)
            field_id = row.field_id
            db.commit()
        api_field = next(f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["field_id"] == field_id)
    assert [r["pdf_page_index"] for r in api_field["corroborating_sources"]] == [417, 432, 3]
    assert api_field["corroborating_sources"][0]["verbatim_quote"] == "PAT 50.88 p417"


def test_workbook_lineage_sheet_lists_additional_source_references():
    from types import SimpleNamespace
    from app.services.xlsx_exporter import _corroborating_text
    refs = [_cand("NOT_APPLICABLE", "50.88", page=417).to_reference(), _cand("STANDALONE", "50.88", page=500).to_reference()]
    text = _corroborating_text(json.dumps(refs))
    assert text.splitlines() == [
        'doc-1.pdf (PDF p.417 / Pr.415, basis not stated): 50.88 — "PAT 50.88 p417"',
        'doc-1.pdf (PDF p.500 / Pr.498, Standalone): 50.88 — "PAT 50.88 p500"',
    ]
    assert _corroborating_text(None) == "—" and _corroborating_text("not json") == "—"


def test_offer_structure_filled_from_cited_issue_mode(workspace):
    """Header/IC Note printed 'MAINBOARD / UNKNOWN' after issue_mode had been extracted."""
    _, sessions = workspace
    with sessions() as db:
        deal, fields = _seed_deal_and_fields(db)
        deal.offer_type = "UNKNOWN"
        any_field = next(iter(fields.values()))
        db.add(ExtractedField(
            field_id="fld-issue-mode", deal_id=deal.deal_id, doc_id=any_field.doc_id, page_id=any_field.page_id,
            run_id=any_field.run_id, field_name="issue_mode", domain="offer_structure", sot_domain=any_field.sot_domain,
            is_mandatory=True, missing_severity="CRITICAL", raw_value="OFS", raw_unit="ENUM", norm_unit="ENUM",
            period="IPO_OFFER", acct_basis="NOT_APPLICABLE", val_status="EXTRACTED", confidence=1.0,
            extraction_method="FILING_TERMS", verbatim_quote="Offer for Sale",
        ))
        db.flush()
        assert sync_offer_type_from_fields(db, deal) == "OFS"
        assert deal.offer_type == "OFS"
        assert db.query(AuditEvent).filter_by(deal_id=deal.deal_id, action_type="OFFER_STRUCTURE_SET_FROM_EVIDENCE").count() == 1
        # An analyst-chosen structure is never overwritten.
        deal.offer_type = "MIXED"
        assert sync_offer_type_from_fields(db, deal) is None and deal.offer_type == "MIXED"


# ---------------------------------------------------------------- presentation contracts


def test_pc03_profit_series_uses_crore_units_and_two_decimals(workspace):
    """PC-03 printed 'FY24=68.5430' (4 dp, no unit) next to PC-02 in crores."""
    app, sessions = workspace
    with sessions() as db:
        deal, _ = _seed_deal_and_fields(db)
        db.commit()
        deal_id = deal.deal_id
    with TestClient(app) as client:
        tests = client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()["compliance_tests"]
    pc03 = next(t for t in tests if t["rule_id"] == "PC-03")
    assert "=" not in pc03["actual_val"]
    for part in pc03["actual_val"].split(" · "):
        assert part.startswith("FY") and " Cr" in part and part.split("INR ")[1].split(" ")[0].count(".") == 1
        assert len(part.split("INR ")[1].split(" ")[0].split(".")[1]) == 2


def test_timestamps_carry_explicit_utc_offset(workspace):
    """Audit timestamps were naive UTC and displayed 5.5h behind IST."""
    app, _ = workspace
    with TestClient(app) as client:
        deal = client.post("/api/cases", json={
            "issuer_name": "Clock Ltd", "segment": "MAINBOARD",
            "appraisal_as_of_date": "2026-10-15", "prepared_by": "analyst_default",
        }).json()
        assert deal["created_at"].endswith(("+00:00", "Z"))
        events = client.get(f"/api/cases/{deal['deal_id']}/audit-events").json()
        assert events and all(e["ts"].endswith("+00:00") for e in events)
        assert all("Phase" not in (e["reason"] or "") for e in events)


def test_labels_and_backend_names_are_banker_readable():
    assert label("BLOCKED_EXCEPTIONS_OR_MANUAL_REVIEW") == "Blocked — open exceptions or manual review"
    assert label("MANUAL_REVIEW") == "Manual review" and label("ALLOTMENT_CR") == "Allotment (INR Cr)"
    assert label("SOME_NEW_CODE") == "Some new code"
    assert office_backend_label("libreoffice") == "LibreOffice (headless)"
    assert "COM" not in office_backend_label("libreoffice")


def test_units_render_for_bankers_without_changing_numbers():
    assert with_unit("852.18", "INR_CRORE") == "INR 852.18 Cr"
    assert with_unit("14.54", "PERCENT") == "14.54%"
    assert with_unit("76.17", "RATIO") == "76.17x"
    assert with_unit("3,648,013", "SHARES") == "3,648,013 shares"
    assert with_unit("700", "INR") == "INR 700"
    assert with_unit("Crisil BBB+", "TEXT") == "Crisil BBB+"


def test_as_utc_marks_naive_values():
    from datetime import datetime
    assert as_utc(datetime(2026, 12, 16, 13, 18, 42)).isoformat() == "2026-12-16T13:18:42+00:00"


# ---------------------------------------------------------------- deliverables


@pytest.mark.skipif(not get_office_bridge("libreoffice").is_available(), reason="LibreOffice not installed")
def test_ic_note_has_populated_toc_all_previews_and_honest_engine_reasons(workspace, monkeypatch):
    """Blank page-2 TOC, preview capped at 10 pages, and audit reasons claiming Windows COM on LibreOffice."""
    app, sessions = workspace
    monkeypatch.setattr(settings, "OFFICE_BACKEND", "libreoffice")
    import pymupdf

    with TestClient(app) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        res = client.post(f"/api/cases/{deal_id}/exports/generate", json={"actor_id": "analyst_default"})
        assert res.status_code == 200, res.text
        sync = res.json()["docx_pdf_sync"]
        assert sync["sync_passed"] and sync["toc_updated"] and sync["headers_footers_updated"]
        assert len(sync["preview_image_urls"]) == sync["pdf_page_count"]
        events = client.get(f"/api/cases/{deal_id}/audit-events").json()

    reasons = " ".join(e["reason"] or "" for e in events if e["action_type"] in {"EXCEL_PARITY_VERIFIED", "IC_NOTE_DOCX_PDF_SYNCED"})
    assert "LibreOffice" in reasons and "COM" not in reasons

    pdf_path = next(Path(settings.STORAGE_ROOT).rglob("IC_Note_*.pdf"))
    doc = pymupdf.open(str(pdf_path))
    try:
        toc_text = " ".join(doc.load_page(1).get_text("text").split())
        body = [" ".join(doc.load_page(i).get_text("text").split()) for i in range(doc.page_count)]
    finally:
        doc.close()
    assert "TABLE OF CONTENTS" in toc_text and "updated on Word export" not in toc_text
    import re
    from app.services.docx_note_exporter import SECTION_TITLES
    for title in SECTION_TITLES:
        m = re.search(re.escape(title) + r"[ .…]*(\d+)", toc_text)
        assert m, title
        assert title in body[int(m.group(1)) - 1]  # the TOC page number points at the real heading page
    # Verdict labels are human-readable, not wrapped enum codes.
    all_text = " ".join(body)
    assert "MANUAL_REVIEW" not in all_text and "PRE_IC" not in all_text
    # Units are readable and an unavailable placeholder is not followed by a duplicate raw tag.
    assert "INR_CRORE" not in all_text and "[DATA_UNAVAILABLE]" not in all_text
    assert re.search(r"INR [\d,]+\.\d{2} Cr", all_text)
    # Table rows never split across pages, so a value is never interrupted by the page footer/header.
    import docx
    from docx.oxml.ns import qn
    note = docx.Document(str(next(Path(settings.STORAGE_ROOT).rglob("IC_Note_*.docx"))))
    data_rows = [tr for t in note.tables if len(t.columns) > 1 for tr in t._tbl.tr_lst]
    assert data_rows and all(tr.trPr is not None and tr.trPr.find(qn("w:cantSplit")) is not None for tr in data_rows)
