"""Finale review (Dec 2026): a verdict must belong to the bid, evidence and segment on screen.

Every case is synthetic. Each test names the contradiction a reviewer could otherwise see.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import AuditEvent, Deal, ExceptionRecord, ExposureSnapshot, ExtractedField, PolicyRule
from app.services.case_integrity import financial_year_label
from app.services.policy_engine import _parse_rating_grade, missing_critical_mandatory_fields
from app.services.scenario_service import get_latest_scenario
from tests.test_phase3_engine import _make_isolated_env, _seed_deal_and_fields


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    app, engine, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        yield app, sessions
    finally:
        engine.dispose()


def _bid(client, deal_id, qty, mode="ALLOTMENT_CR", price="100"):
    r = client.post(f"/api/cases/{deal_id}/scenarios", json={
        "input_mode": mode, "lots_or_shares": qty, "assumed_price_inr": price, "post_cutoff_mvmt": "CONFIRMED_ZERO",
    })
    assert r.status_code == 201, r.text
    return r.json()


def _rule(summary, rule_id):
    return next(t for t in summary["compliance_tests"] if t["rule_id"] == rule_id)


def _seed(sessions, **kw):
    with sessions() as db:
        deal, fields = _seed_deal_and_fields(db, **kw)
        db.commit()
        return deal.deal_id, {k: f.field_id for k, f in fields.items()}


def _upload(client, deal_id, text, doc_type="RHP_ADDENDUM", name="addendum.txt", **data):
    r = client.post(f"/api/cases/{deal_id}/documents", files={"file": (name, text.encode(), "text/plain")},
                    data={"doc_type": doc_type, **data})
    assert r.status_code == 201, r.text
    return r.json()["document"]["doc_id"]


def _mark_approved(sessions, deal_id):
    with sessions() as db:
        deal, sc = db.get(Deal, deal_id), get_latest_scenario(db, deal_id)
        deal.status = sc.status = "APPROVED"
        deal.approved_by = sc.approved_by = "reviewer_test"
        sc.approved_at = datetime.now(timezone.utc)
        db.commit()


# ---------------------------------------------------------------- the verdict belongs to the current bid


def test_an_older_or_unknown_scenario_cannot_replace_the_current_verdict(workspace):
    app, sessions = workspace
    deal_id, _ = _seed(sessions, existing_exp_cr="42")
    with TestClient(app) as client:
        small = _bid(client, deal_id, "1")
        assert _rule(small, "PC-06")["status_4state"] == "PASS"
        assert _rule(_bid(client, deal_id, "10"), "PC-06")["status_4state"] == "FAIL"
        before = client.get(f"/api/cases/{deal_id}/phase3").json()
        old = client.post(f"/api/cases/{deal_id}/evaluate", json={"scenario_id": small["active_scenario"]["scenario_id"]})
        missing = client.post(f"/api/cases/{deal_id}/evaluate", json={"scenario_id": "sc-unknown"})
        assert (old.status_code, missing.status_code) == (409, 404)
        assert client.get(f"/api/cases/{deal_id}/phase3").json() == before  # nothing was rewritten


def test_an_older_scenario_cannot_be_approved_over_a_newer_one(workspace, reviewer_headers):
    app, sessions = workspace
    deal_id, _ = _seed(sessions, existing_exp_cr="42")
    with TestClient(app, headers=reviewer_headers) as client:
        v1 = _bid(client, deal_id, "1")["active_scenario"]["scenario_id"]
        _mark_approved(sessions, deal_id)
        _bid(client, deal_id, "2")
        before = client.get(f"/api/cases/{deal_id}/phase3").json()
        r = client.post(f"/api/cases/{deal_id}/scenarios/{v1}/approve", json={"reason": "stale approval"})
        assert r.status_code == 409 and "newer" in r.json()["detail"]["message"]
        assert client.get(f"/api/cases/{deal_id}/phase3").json() == before
        assert client.get(f"/api/cases/{deal_id}").json()["approved_by"] is None


def test_verdicts_stored_for_another_version_block_clearance(workspace):
    """Cases saved by earlier builds may already hold a mixed result."""
    app, sessions = workspace
    deal_id, _ = _seed(sessions, existing_exp_cr="42")
    with TestClient(app) as client:
        v1 = _bid(client, deal_id, "1")["active_scenario"]["scenario_id"]
        _bid(client, deal_id, "10")
        with sessions() as db:
            from app.db.models import ComplianceTest
            for t in db.scalars(select(ComplianceTest).where(ComplianceTest.deal_id == deal_id)):
                t.scenario_id = v1
            db.commit()
        assert any("different bid version" in b for b in client.get(f"/api/cases/{deal_id}/phase3").json()["clearance_blockers"])


# ---------------------------------------------------------------- bid quantities follow their inputs


def test_corrected_lot_size_marks_the_bid_out_of_date_without_changing_it(workspace, reviewer_headers):
    app, sessions = workspace
    deal_id, ids = _seed(sessions)
    with sessions() as db:
        doc = db.get(ExtractedField, next(iter(ids.values()))).doc_id
        db.add(ExtractedField(field_id="fld-lot", deal_id=deal_id, doc_id=doc, field_name="lot_size_shares",
                              domain="offer_structure", sot_domain="OFFER", raw_value="50", raw_unit="SHARES",
                              norm_dec="50", norm_unit="SHARES", val_status="EXTRACTED", pdf_page_index=1))
        db.commit()
    with TestClient(app, headers=reviewer_headers) as client:
        sc = _bid(client, deal_id, "2", mode="LOTS")["active_scenario"]
        assert sc["proposed_shares_calc"] == "100" and sc["quantity_issue"] is None
        for value in ("100", "200"):
            r = client.post(f"/api/cases/{deal_id}/overrides", json={
                "field_id": "fld-lot", "revised_value": value, "revised_unit": "SHARES", "reason": "Corrected from cover"})
            assert r.status_code == 201, r.text
        summary = r.json()
        active = summary["active_scenario"]
        assert active["proposed_shares_calc"] == "100"  # the recorded bid is never rewritten
        assert "100" in active["quantity_issue"] and "400" in active["quantity_issue"]
        assert any("out of date" in b for b in summary["clearance_blockers"])
        assert _rule(summary, "PC-05")["status_4state"] == "MANUAL_REVIEW"

        events = client.get(f"/api/cases/{deal_id}/audit-events").json()
        before = json.loads(next(e for e in events if e["action_type"] == "FIELD_OVERRIDDEN")["before_json"])
        assert before["raw_value"] == "50" and before["effective_value"] == "100"

        renewed = _bid(client, deal_id, "2", mode="LOTS")
        assert renewed["active_scenario"]["proposed_shares_calc"] == "400"
        assert renewed["active_scenario"]["quantity_issue"] is None


@pytest.mark.parametrize("amount,shares", [("0.000014", "1"), ("0.000015", "1"), ("0.000016", "1"), ("0.00002", "2")])
def test_an_amount_is_a_ceiling_and_never_rounds_up(workspace, amount, shares):
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    with TestClient(app) as client:
        assert _bid(client, deal_id, amount)["active_scenario"]["proposed_shares_calc"] == shares


# ---------------------------------------------------------------- subscription and allotment


def test_a_bid_above_the_application_amount_cannot_clear_subscription_limits(workspace):
    app, sessions = workspace
    deal_id, _ = _seed(sessions, existing_exp_cr="1")
    with sessions() as db:
        snap = db.scalars(select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal_id)).first()
        snap.policy_inputs_json = json.dumps({**json.loads(snap.policy_inputs_json or "{}"),
                                              "previous_audited_net_worth_cr": "100", "application_cr": "5",
                                              "outstanding_subscriptions_cr": "0", "subscription_segment": "MAINBOARD"})
        snap.as_of_date = db.get(Deal, deal_id).appraisal_as_of_date
        db.commit()
    with TestClient(app) as client:
        ok = _bid(client, deal_id, "5")
        assert {_rule(ok, r)["status_4state"] for r in ("PC-08", "PC-10")} == {"PASS"}
        too_big = _bid(client, deal_id, "40")
        for rid in ("PC-08", "PC-10"):
            assert _rule(too_big, rid)["status_4state"] == "MANUAL_REVIEW"
            assert "exceeds the application" in _rule(too_big, rid)["explanation"]


# ---------------------------------------------------------------- overrides carry real values


@pytest.mark.parametrize("value,unit,status", [
    ("Not available", "INR", 400), ("about 100", "INR", 400), ("-5", "INR", 400), ("100", "SHARES", 400),
    ("90", "INR", 400),  # below the floor of 95
    ("₹1,020.50", "INR", 201),
])
def test_numeric_override_needs_a_valid_value(workspace, reviewer_headers, value, unit, status):
    app, sessions = workspace
    deal_id, ids = _seed(sessions, floor_price="95", cap_price="100", cap_conflict=True)
    fid = ids["price_band_cap:IPO_OFFER"]
    with TestClient(app, headers=reviewer_headers) as client:
        r = client.post(f"/api/cases/{deal_id}/overrides", json={
            "field_id": fid, "revised_value": value, "revised_unit": unit, "reason": "Checked the source"})
        assert r.status_code == status, r.text
        with sessions() as db:
            assert db.get(ExtractedField, fid).val_status == ("OVERRIDDEN" if status == 201 else "CONFLICTING")


def test_missing_annual_figure_needs_a_year_and_a_definite_unit(workspace, reviewer_headers):
    """An override without a year cleared the missing-data blocker while every ratio still ignored the value."""
    app, sessions = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        deal_id = client.post("/api/cases", json={"issuer_name": "Synthetic Gap Ltd", "segment": "MAINBOARD",
                              "offer_type": "FRESH", "appraisal_as_of_date": "2026-12-01", "prepared_by": "analyst"}).json()["deal_id"]
        _upload(client, deal_id, "RED HERRING PROSPECTUS\nSynthetic Gap Limited\n", "RHP", "rhp.txt")
        fields = client.post(f"/api/cases/{deal_id}/extract", json={}).json()["fields"]
        fid = next(f["field_id"] for f in fields if f["field_name"] == "net_worth")
        base = {"field_id": fid, "revised_value": "4,250", "reason": "From the restated balance sheet"}
        url = f"/api/cases/{deal_id}/overrides"
        assert client.post(url, json=base).status_code == 400
        assert client.post(url, json={**base, "revised_unit": "INR_MILLION"}).status_code == 400
        assert client.post(url, json={**base, "revised_unit": "INR_MILLION", "period": "FY26"}).status_code == 201
        with sessions() as db:
            assert db.get(ExtractedField, fid).period == "FY26"
            assert "net_worth" not in {f.field_name for f in missing_critical_mandatory_fields(db, deal_id)}


# ---------------------------------------------------------------- new evidence reopens the decision


def test_new_document_expires_approval_until_it_is_extracted(workspace):
    app, sessions = workspace
    with TestClient(app) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        _mark_approved(sessions, deal_id)
        _upload(client, deal_id, "ADDENDUM TO THE RED HERRING PROSPECTUS\nNothing material.\n")
        case, summary = client.get(f"/api/cases/{deal_id}").json(), client.get(f"/api/cases/{deal_id}/phase3").json()
        assert case["status"] == "AWAITING_REASSESSMENT" and case["approved_by"] is None
        assert summary["active_scenario"]["status"] == "AWAITING_ASSESSMENT"
        assert any("not been extracted" in b and "addendum.txt" in b for b in summary["clearance_blockers"])
        assert "PASS" not in {t["status_4state"] for t in summary["compliance_tests"]}
        expired = [e for e in client.get(f"/api/cases/{deal_id}/audit-events").json() if e["action_type"] == "APPROVAL_EXPIRED"]
        assert len(expired) == 1 and "reviewer_test" in expired[0]["before_json"]

        assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
        summary = client.get(f"/api/cases/{deal_id}/phase3").json()
        assert not any("not been extracted" in b for b in summary["clearance_blockers"])


def test_template_upload_does_not_reopen_the_decision(workspace):
    app, _ = workspace
    with TestClient(app) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        _upload(client, deal_id, "Sample layout only", "SAMPLE_TEMPLATE", "sample_template.txt")
        assert not any("not been extracted" in b for b in client.get(f"/api/cases/{deal_id}/phase3").json()["clearance_blockers"])


def test_later_document_that_disagrees_with_an_override_raises_a_conflict(workspace, reviewer_headers):
    app, sessions = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        with sessions() as db:
            fid = db.scalars(select(ExtractedField.field_id).where(
                ExtractedField.deal_id == deal_id, ExtractedField.field_name == "price_band_cap")).first()
        override = {"field_id": fid, "revised_value": "220", "revised_unit": "INR", "reason": "Exchange notice"}
        assert client.post(f"/api/cases/{deal_id}/overrides", json=override).status_code == 201

        def open_conflicts():
            assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
            with sessions() as db:
                return db.scalars(select(ExceptionRecord).where(
                    ExceptionRecord.linked_entity_id == fid, ExceptionRecord.resolution_status == "OPEN")).all()

        assert open_conflicts() == []  # evidence the reviewer already saw is not raised again
        _upload(client, deal_id, "ADDENDUM TO THE RED HERRING PROSPECTUS\nCap Price: Rs. 300 per Equity Share\n")
        raised = open_conflicts()
        assert len(raised) == 1 and raised[0].severity == "CRITICAL"
        assert "220" in raised[0].trigger_detail and "300" in raised[0].trigger_detail
        with sessions() as db:
            assert db.get(ExtractedField, fid).val_status == "OVERRIDDEN"  # the reviewer still decides

        r = client.post(f"/api/cases/{deal_id}/overrides", json={**override, "revised_value": "300", "reason": "Addendum"})
        assert r.status_code == 201
        assert open_conflicts() == []


# ---------------------------------------------------------------- the right rule pack


def test_segment_mismatch_holds_verdicts_until_a_reviewer_corrects_it(workspace, reviewer_headers):
    app, sessions = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        deal_id = client.post("/api/cases", json={"issuer_name": "Synthetic Dairy Ltd", "segment": "MAINBOARD",
                              "offer_type": "FRESH", "appraisal_as_of_date": "2026-12-01", "prepared_by": "analyst"}).json()["deal_id"]
        _upload(client, deal_id, "RED HERRING PROSPECTUS\nThe Equity Shares are proposed to be listed on the SME "
                "Platform of BSE Limited (BSE SME) in terms of Chapter IX of the SEBI ICDR Regulations.\n", "RHP", "rhp.txt")
        assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
        summary = client.get(f"/api/cases/{deal_id}/phase3").json()
        assert summary["segment_conflict"] == {"case": "MAINBOARD", "document": "SME"}
        assert any("Mainboard" in b and "SME" in b for b in summary["clearance_blockers"])

        url = f"/api/cases/{deal_id}/segment"
        assert client.post(url, json={"segment": "SME", "reason": "x"}).status_code == 422
        fixed = client.post(url, json={"segment": "SME", "reason": "Cover page states BSE SME"})
        assert fixed.status_code == 200 and fixed.json()["segment_conflict"] is None
        assert _rule(fixed.json(), "PC-04")["threshold"].startswith(">= 20")
        assert "CASE_SEGMENT_CHANGED" in {e["action_type"] for e in client.get(f"/api/cases/{deal_id}/audit-events").json()}
    with TestClient(app, headers={}) as anonymous:
        assert anonymous.post(url, json={"segment": "MAINBOARD", "reason": "not allowed"}).status_code == 401


# ---------------------------------------------------------------- PC-09 annual limit


@pytest.fixture
def annual_case(workspace, reviewer_headers):
    app, sessions = workspace
    deal_id, _ = _seed(sessions, existing_exp_cr="1")
    with TestClient(app, headers=reviewer_headers) as client:
        policy = _upload(client, deal_id, "Investment policy extract\nAnnual equity IPO limit FY27: INR 200 Cr\n",
                         "INVESTMENT_POLICY", "policy_note.txt")
        usage = _upload(client, deal_id, "Utilisation register\nUtilised in FY27 to date: INR 150 Cr\n",
                        "EXPOSURE_SUMMARY", "usage_note.txt")
        _mark_read(sessions, deal_id)
        yield client, sessions, deal_id, _review_body(client, deal_id, _bid(client, deal_id, "5"), policy, usage)


def _mark_read(sessions, deal_id):
    """Stand in for an extraction that read every file, keeping the seeded values."""
    from app.db.models import DocumentRecord, ExtractionRun
    with sessions() as db:
        ids = list(db.scalars(select(DocumentRecord.doc_id).where(DocumentRecord.deal_id == deal_id, DocumentRecord.is_active)))
        db.add(ExtractionRun(run_id=f"run-{uuid4().hex[:8]}", deal_id=deal_id, model_name="synthetic-seed",
                             prompt_hash="seed", doc_ids_json=json.dumps(ids)))
        db.commit()


def _review(client, deal_id, body, **changes):
    return client.post(f"/api/cases/{deal_id}/annual-limit-review", json={**body, **changes})


def test_annual_limit_clears_only_with_cited_evidence_and_arithmetic(annual_case):
    client, _, deal_id, body = annual_case
    assert _rule(client.get(f"/api/cases/{deal_id}/phase3").json(), "PC-09")["status_4state"] == "MANUAL_REVIEW"
    for bad in ({"financial_year": "FY26"}, {"limit_page": 9}, {"usage_doc_id": "doc-none"}, {"scenario_id": "sc-x"},
                {"approved_limit_cr": "999"}):  # figure is not on the cited page
        assert _review(client, deal_id, body, **bad).status_code in {400, 404, 409}, bad
    r = _review(client, deal_id, body)
    assert r.status_code == 201, r.text
    pc9 = _rule(r.json(), "PC-09")
    assert (pc9["status_4state"], pc9["is_provisional_rule"]) == ("PASS", False)
    assert "155.00" in pc9["actual_val"] and "45.00" in pc9["headroom"]
    assert not any("PC-09" in b for b in r.json()["clearance_blockers"])
    # An evaluation, including strict mode, keeps the reviewed result.
    again = client.post(f"/api/cases/{deal_id}/evaluate", json={"strict_clause_verification": True}).json()
    assert _rule(again, "PC-09")["status_4state"] == "PASS"


def test_annual_limit_breach_fails(annual_case):
    client, _, deal_id, body = annual_case
    sc = _bid(client, deal_id, "51")["active_scenario"]["scenario_id"]
    pc9 = _rule(_review(client, deal_id, body, scenario_id=sc).json(), "PC-09")
    assert pc9["status_4state"] == "FAIL" and "-1.00" in pc9["headroom"]


def test_annual_limit_review_expires_with_the_bid_or_the_evidence(annual_case):
    client, sessions, deal_id, body = annual_case
    assert _review(client, deal_id, body).status_code == 201
    renewed = _bid(client, deal_id, "6")
    assert _rule(renewed, "PC-09")["status_4state"] == "MANUAL_REVIEW"
    assert _review(client, deal_id, body, scenario_id=renewed["active_scenario"]["scenario_id"]).status_code == 201
    _upload(client, deal_id, "Utilisation register\nUtilised in FY27 to date: INR 190 Cr\n", "EXPOSURE_SUMMARY",
            "usage_v2.txt", supersedes_doc_id=body["usage_doc_id"])
    _mark_read(sessions, deal_id)
    assert _rule(client.post(f"/api/cases/{deal_id}/evaluate", json={}).json(), "PC-09")["status_4state"] == "MANUAL_REVIEW"


def test_a_fully_evidenced_synthetic_case_can_be_approved_and_then_expires(annual_case):
    """The positive path: before this, no case could ever reach approval."""
    client, sessions, deal_id, body = annual_case
    with sessions() as db:
        for rule in db.scalars(select(PolicyRule)):
            rule.verified = rule.rule_id != "PC-09"
        snap = db.scalars(select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal_id)).first()
        snap.as_of_date = db.get(Deal, deal_id).appraisal_as_of_date
        snap.policy_inputs_json = json.dumps({
            "previous_audited_net_worth_cr": "1000", "application_cr": "10", "outstanding_subscriptions_cr": "0",
            "subscription_segment": "MAINBOARD", "eligible_float_shares": "40000000",
            "industry_allotment_cr": "1", "group_allotment_cr": "1"})
        db.commit()
    url = f"/api/cases/{deal_id}/scenarios/{body['scenario_id']}/approve"
    blocked = client.post(url, json={"reason": "Annual evidence missing"})
    assert blocked.status_code == 409 and "PC-09" in str(blocked.json()["detail"]["blockers"])
    assert _review(client, deal_id, body).status_code == 201
    approved = client.post(url, json={"reason": "Evidence complete"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["active_scenario"]["status"] == "APPROVED"
    _upload(client, deal_id, "Utilisation register v2\nUtilised: INR 190 Cr\n", "EXPOSURE_SUMMARY", "u2.txt")
    assert client.get(f"/api/cases/{deal_id}").json()["status"] == "AWAITING_REASSESSMENT"
    # Neither resubmitting the old evidence nor approving again may skip the unread register.
    assert _review(client, deal_id, body).status_code == 409
    assert client.post(url, json={"reason": "Try again"}).status_code == 409


@pytest.mark.parametrize("day,label", [("2026-03-31", "FY26"), ("2026-04-01", "FY27"), ("2026-12-15", "FY27"), ("soon", None)])
def test_financial_year_follows_the_appraisal_date(day, label):
    assert financial_year_label(day) == label


# ---------------------------------------------------------------- smaller defects


@pytest.mark.parametrize("text,grade", [
    ("Issuer rating: a long-term rating of CRISIL BB+ (Stable)", "BB+"),
    ("A long-term rating of CRISIL BB+ (Stable)", "BB+"),
    ("[ICRA]A (Stable) issuer", "A"), ("A", "A"), ("CARE A; Stable", "A"), ("IND A/Stable", "A"),
    ("upgraded from CRISIL BBB- to CRISIL A-", None),  # two grades: a person must choose
])
def test_rating_grade_is_not_read_from_an_article(text, grade):
    assert _parse_rating_grade(text)[0] == grade


def test_exception_pdf_prints_rupee_and_devanagari(workspace, tmp_path):
    import pymupdf
    from app.services.bundle_exporter import export_exception_report

    _, sessions = workspace
    deal_id, _ = _seed(sessions, cap_conflict=True)
    with sessions() as db:
        exc = db.scalars(select(ExceptionRecord).where(ExceptionRecord.deal_id == deal_id)).first()
        exc.trigger_detail = "Cap ₹225 – ₹230 कंपनी"
        db.flush()
        export_exception_report(db, db.get(Deal, deal_id), tmp_path / "e.xlsx", tmp_path / "e.pdf", "run")
    with pymupdf.open(tmp_path / "e.pdf") as pdf:
        text = " ".join("".join(p.get_text() for p in pdf).split())
    assert "₹225 – ₹230" in text and "कंपनी" in text


def test_upload_runs_outside_the_event_loop():
    """An async route doing blocking OCR froze every other user for the length of the upload."""
    import inspect
    from app.api.routes.documents import upload_document
    assert not inspect.iscoroutinefunction(upload_document)


def test_workbook_repeats_the_subscription_and_annual_limit_results(annual_case, tmp_path):
    """The live formulas must reach the engine's PC-08 to PC-10 outcome, not a looser one."""
    import openpyxl

    client, sessions, deal_id, body = annual_case
    with sessions() as db:
        snap = db.scalars(select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal_id)).first()
        snap.policy_inputs_json = json.dumps({"previous_audited_net_worth_cr": "1000", "application_cr": "5",
                                              "outstanding_subscriptions_cr": "0", "subscription_segment": "MAINBOARD"})
        snap.as_of_date = db.get(Deal, deal_id).appraisal_as_of_date
        db.commit()
    sc = _bid(client, deal_id, "40")["active_scenario"]["scenario_id"]
    assert _review(client, deal_id, body, scenario_id=sc).status_code == 201
    bundle = client.post(f"/api/cases/{deal_id}/exports/generate")
    assert bundle.status_code == 200, bundle.text
    parity = bundle.json()["excel_parity"]
    if not parity["recalc_succeeded"]:
        pytest.skip("No office backend to recalculate the workbook")
    assert parity["formula_cell_count"] > len(parity["parity_checks"]) and parity["formula_cells_not_compared"]
    path = tmp_path / "w.xlsx"
    url = next(f["download_url"] for f in bundle.json()["artifacts"] if f["key"] == "ipo_working_xlsx")
    path.write_bytes(client.get(url).content)
    wb = openpyxl.load_workbook(path, data_only=True)
    cells = {row[0]: row[4] for row in wb["07_Policy_Compliance"].values if row[0] in {"PC-08", "PC-09", "PC-10"}}
    wb.close()
    assert cells == {"PC-08": "N/A - Bid exceeds application", "PC-09": 10, "PC-10": "N/A - Bid exceeds application"}


def test_a_usage_register_does_not_replace_the_exposure_balances(workspace):
    """A register without balances created an empty, newer snapshot, and PC-06 lost its inputs."""
    app, sessions = workspace
    with TestClient(app) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        _upload(client, deal_id, "Utilisation register\nUtilised in FY27 to date: INR 150 Cr\n", "EXPOSURE_SUMMARY", "usage.txt")
        assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
        with sessions() as db:
            snaps = db.scalars(select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal_id)).all()
            assert [s.existing_exposure_cr for s in snaps] == ["12.50"]
        small = _rule(_bid(client, deal_id, "1", price="220"), "PC-06")
        assert small["actual_val"] == "INR 13.50 Cr" and "industry and group" in small["explanation"]
        assert _rule(_bid(client, deal_id, "40", price="220"), "PC-06")["status_4state"] == "FAIL"


# ---------------------------------------------------------------- independent review: evidence revisions


REGISTER_V2 = "Utilisation register, updated\nUtilised in FY27 to date: INR 199 Cr\n"


@pytest.fixture
def register_story(workspace, reviewer_headers):
    """The standard demo with a reviewed INR 150 Cr register, through the API only."""
    app, sessions = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        policy = _upload(client, deal_id, "Annual equity IPO limit FY27: INR 200 Cr\n", "INVESTMENT_POLICY", "annual.txt")
        usage = _upload(client, deal_id, "Utilised in FY27 to date: INR 150 Cr\n", "EXPOSURE_SUMMARY", "usage.txt")
        assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
        summary = _bid(client, deal_id, "5", price="220")
        body = _review_body(client, deal_id, summary, policy, usage)
        assert _review(client, deal_id, body).status_code == 201
        assert _rule(client.get(f"/api/cases/{deal_id}/phase3").json(), "PC-09")["status_4state"] == "PASS"
        yield client, sessions, deal_id, body


def _review_body(client, deal_id, summary, policy, usage, used="150", **changes):
    docs = client.get(f"/api/cases/{deal_id}/documents").json()
    others = [d["doc_id"] for d in docs if d["is_active"] and d["doc_type"] in {"INVESTMENT_POLICY", "EXPOSURE_SUMMARY"}
              and d["doc_id"] not in {policy, usage}]
    return {"scenario_id": summary["active_scenario"]["scenario_id"], "financial_year": "FY27",
            "evidence_revision": summary["evidence"]["revision"], "approved_limit_cr": "200", "utilised_cr": used,
            "basis": "ALLOTMENT", "clause_ref": "Annual limit, p.1", "limit_doc_id": policy, "limit_page": 1,
            "usage_doc_id": usage, "usage_page": 1, "reason": "Register agreed with treasury",
            "set_aside_doc_ids": others, "source_choice_reason": "The others do not state the annual limit", **changes}


def _pc09(client, deal_id):
    return _rule(client.get(f"/api/cases/{deal_id}/phase3").json(), "PC-09")


def test_a_stale_annual_review_is_refused_while_the_new_register_is_unread(register_story):
    client, _, deal_id, body = register_story
    _upload(client, deal_id, REGISTER_V2, "EXPOSURE_SUMMARY", "usage_v2.txt")
    assert _review(client, deal_id, body).status_code == 409
    current = client.get(f"/api/cases/{deal_id}/phase3").json()["evidence"]
    assert current["pending_files"] == ["usage_v2.txt"] and current["revision"] != body["evidence_revision"]
    assert _review(client, deal_id, body, evidence_revision=current["revision"]).status_code == 409  # still unread
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
    assert _pc09(client, deal_id)["status_4state"] == "MANUAL_REVIEW"


def test_a_stale_annual_review_is_refused_after_extraction_and_the_conflict_must_be_settled(register_story):
    client, _, deal_id, body = register_story
    new = _upload(client, deal_id, REGISTER_V2, "EXPOSURE_SUMMARY", "usage_v2.txt")
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
    assert _review(client, deal_id, body).status_code == 409  # the form was opened before the new register
    revision = client.get(f"/api/cases/{deal_id}/phase3").json()["evidence"]["revision"]
    hidden = _review(client, deal_id, body, evidence_revision=revision)
    assert hidden.status_code == 409 and "usage_v2.txt" in str(hidden.json()["detail"])  # competing register not addressed
    assert _pc09(client, deal_id)["status_4state"] == "MANUAL_REVIEW"

    summary = client.get(f"/api/cases/{deal_id}/phase3").json()
    settled = _review_body(client, deal_id, summary, body["limit_doc_id"], new, used="199",
                           source_choice_reason="usage_v2 is the later register")
    assert _review(client, deal_id, settled, source_choice_reason="   ").status_code == 422
    pc9 = _rule(_review(client, deal_id, settled).json(), "PC-09")
    assert pc9["status_4state"] == "FAIL" and "-4.00" in pc9["headroom"]


def test_a_clean_rerun_keeps_a_valid_review_and_a_failed_run_keeps_the_hold(register_story, monkeypatch):
    client, _, deal_id, _body = register_story
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
    assert _pc09(client, deal_id)["status_4state"] == "PASS"

    _upload(client, deal_id, REGISTER_V2, "EXPOSURE_SUMMARY", "usage_v2.txt")
    import app.services.extractor as extractor
    monkeypatch.setattr(extractor, "reconcile_candidates", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        client.post(f"/api/cases/{deal_id}/extract", json={})
    summary = client.get(f"/api/cases/{deal_id}/phase3").json()
    assert _rule(summary, "PC-09")["status_4state"] == "MANUAL_REVIEW"
    assert summary["evidence"]["pending_files"] == ["usage_v2.txt"]


def test_an_annual_review_ends_when_the_segment_changes(register_story):
    client, _, deal_id, _body = register_story
    r = client.post(f"/api/cases/{deal_id}/segment", json={"segment": "SME", "reason": "Test change"})
    assert r.status_code == 200 and _rule(r.json(), "PC-09")["status_4state"] == "MANUAL_REVIEW"


def test_evidence_never_extracted_blocks_clearance(workspace):
    """Before the first run nothing has been read, so nothing may clear."""
    from app.db.models import ExtractionRun
    app, sessions = workspace
    deal_id, _ = _seed(sessions, existing_exp_cr="1")
    with sessions() as db:
        for run in db.scalars(select(ExtractionRun).where(ExtractionRun.deal_id == deal_id)):
            db.delete(run)
        db.commit()
    with TestClient(app) as client:
        summary = _bid(client, deal_id, "1")
        assert "PASS" not in {t["status_4state"] for t in summary["compliance_tests"]}
        assert any("not been extracted" in b for b in summary["clearance_blockers"])


@pytest.mark.parametrize("ids", [["missing"], ["REAL", "missing"], ["FOREIGN"], ["INACTIVE"], []])
def test_an_invalid_partial_extraction_changes_nothing(register_story, ids):
    client, sessions, deal_id, body = register_story
    names = {}
    if "FOREIGN" in ids:
        other = client.post("/api/cases", json={"issuer_name": "Other Synthetic Ltd", "segment": "MAINBOARD", "offer_type": "FRESH",
                            "appraisal_as_of_date": "2026-10-15", "prepared_by": "analyst"}).json()["deal_id"]
        names["FOREIGN"] = _upload(client, other, "RED HERRING PROSPECTUS", "RHP", "o.txt")
    if "INACTIVE" in ids:
        _upload(client, deal_id, REGISTER_V2, "EXPOSURE_SUMMARY", "v2.txt", supersedes_doc_id=body["usage_doc_id"])
        names["INACTIVE"] = body["usage_doc_id"]
    names["REAL"] = body["usage_doc_id"]

    def state():
        with sessions() as db:
            fields = db.scalars(select(ExtractedField).where(ExtractedField.deal_id == deal_id)).all()
            snaps = db.scalars(select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal_id)).all()
            return (sorted((f.field_id, f.raw_value or "", f.val_status) for f in fields),
                    sorted((s.snapshot_id, s.existing_exposure_cr) for s in snaps))

    before = state()
    assert len(before[0]) > 50 and before[1]
    r = client.post(f"/api/cases/{deal_id}/extract", json={"doc_ids": [names.get(i, i) for i in ids]})
    assert r.status_code == 400, r.text
    assert state() == before


def test_a_valid_partial_extraction_keeps_the_other_documents(register_story):
    client, sessions, deal_id, body = register_story

    def values():
        fields = client.get(f"/api/cases/{deal_id}/fields").json()["fields"]
        return sorted((f["field_name"], f["period"], f["raw_value"] or "") for f in fields)

    before = values()
    r = client.post(f"/api/cases/{deal_id}/extract", json={"doc_ids": [body["usage_doc_id"]]})
    assert r.status_code == 200 and values() == before
    assert _pc09(client, deal_id)["status_4state"] == "PASS"


def test_a_template_cannot_replace_evidence(register_story):
    client, _, deal_id, body = register_story
    r = client.post(f"/api/cases/{deal_id}/documents", files={"file": ("t.txt", b"layout only", "text/plain")},
                    data={"doc_type": "SAMPLE_TEMPLATE", "supersedes_doc_id": body["usage_doc_id"]})
    assert r.status_code == 400 and "template" in r.text.lower()
    docs = {d["doc_id"]: d["is_active"] for d in client.get(f"/api/cases/{deal_id}/documents").json()}
    assert docs[body["usage_doc_id"]] and len(docs) == len([a for a in docs.values() if a])
    assert _pc09(client, deal_id)["status_4state"] == "PASS"


@pytest.mark.parametrize("path,body", [
    ("scenarios/any/approve", {"reason": "   "}), ("scenarios/any/approve", {}),
    ("segment", {"segment": "SME", "reason": " \t "}),
    ("overrides", {"field_id": "fld-any", "revised_value": "5", "reason": "   "}),
    ("overrides", {"field_id": "fld-any", "revised_value": "   ", "reason": "Checked"}),
    ("exceptions/any/resolve", {"reason": "   "}),
])
def test_blank_reasons_are_refused(workspace, reviewer_headers, path, body):
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    with TestClient(app, headers=reviewer_headers) as client:
        assert client.post(f"/api/cases/{deal_id}/{path}", json=body).status_code == 422


def test_blank_clause_references_are_refused(workspace, reviewer_headers):
    app, _ = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        r = client.patch("/api/config/policy-rules/PC-02/verify", json={"clause_ref": "   ", "reason": "Checked"})
        assert r.status_code == 422


def test_unverified_clauses_cannot_be_waved_through(annual_case):
    """The "test only" acknowledgement removed a real blocker from a signed approval."""
    client, sessions, deal_id, body = annual_case
    r = client.post(f"/api/cases/{deal_id}/scenarios/{body['scenario_id']}/approve",
                    json={"reason": "Trying the bypass", "acknowledge_provisional_rules": True})
    assert r.status_code == 409 and any("Provisional" in b for b in r.json()["detail"]["blockers"])


@pytest.mark.parametrize("field,value,note", [("subscription_segment", "SME", "segment"), ("as_of", "2026-01-01", "appraisal date")])
def test_annual_subscription_basis_uses_the_same_checks_as_the_other_limits(annual_case, field, value, note):
    client, sessions, deal_id, body = annual_case

    def verdicts(**inputs):
        with sessions() as db:
            snap = db.scalars(select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal_id)).first()
            snap.as_of_date = inputs.pop("as_of", db.get(Deal, deal_id).appraisal_as_of_date)
            snap.policy_inputs_json = json.dumps({"previous_audited_net_worth_cr": "1000", "application_cr": "15",
                                                  "outstanding_subscriptions_cr": "0", "subscription_segment": "MAINBOARD", **inputs})
            db.commit()
        return _review(client, deal_id, body, basis="SUBSCRIPTION").json()

    assert _rule(verdicts(), "PC-09")["status_4state"] == "PASS"
    held = _rule(verdicts(**{field: value}), "PC-09")
    assert held["status_4state"] == "MANUAL_REVIEW" and note in held["explanation"]
    # A bid above the application cannot pass, but a breach that is already proven stays a breach.
    verdicts()
    body["scenario_id"] = _bid(client, deal_id, "51")["active_scenario"]["scenario_id"]
    assert _rule(verdicts(), "PC-09")["status_4state"] == "MANUAL_REVIEW"
    assert _rule(verdicts(application_cr="50.5"), "PC-09")["status_4state"] == "FAIL"


def test_each_unsupported_sme_rule_names_its_evidence_action_and_escalation():
    from app.services.policy_engine import SME_REVIEW_GUIDANCE

    assert set(SME_REVIEW_GUIDANCE) == {"PC-01", "PC-02", "PC-06"}
    assert len(set(SME_REVIEW_GUIDANCE.values())) == 3
    for text in SME_REVIEW_GUIDANCE.values():
        assert all(part in text for part in ("Evidence needed:", "Reviewer action:", "Escalate to:", "not approved"))
