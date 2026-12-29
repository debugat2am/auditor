"""Finale features on synthetic data: the register conflict story, draft exports, Key risks and hand-worked arithmetic."""

from __future__ import annotations

import io
import json
import unicodedata
from decimal import Decimal
from pathlib import Path

import openpyxl
import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.services.risk_draft as risk_draft
from app.db.models import CalculatedMetric, Deal, ExceptionRecord
from app.services.llm_adapter import LLMResponse
from tests.test_decision_integrity import _bid, _review, _review_body, _rule, workspace  # noqa: F401

DEMO = Path(__file__).resolve().parents[2] / "demo"
REASON = "Synthetic value for the demo"


def _file(client, deal_id, name, doc_type, **data):
    r = client.post(f"/api/cases/{deal_id}/documents", files={"file": (name, (DEMO / name).read_bytes(), "text/plain")},
                    data={"doc_type": doc_type, **data})
    assert r.status_code == 201, r.text
    return r.json()["document"]["doc_id"]


@pytest.fixture
def story(workspace, reviewer_headers):  # noqa: F811
    """The demo case with the synthetic files in demo/, read by a real extraction."""
    app, sessions = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        deal_id = client.post("/api/cases/demo/ensure").json()["deal_id"]
        old = next(d for d in client.get(f"/api/cases/{deal_id}/documents").json() if d["doc_type"] == "EXPOSURE_SUMMARY")
        _file(client, deal_id, "exposure_15oct_42cr.csv", "EXPOSURE_SUMMARY", supersedes_doc_id=old["doc_id"])
        policy = _file(client, deal_id, "annual_limit_policy.txt", "INVESTMENT_POLICY")
        usage = _file(client, deal_id, "annual_usage_v1.txt", "EXPOSURE_SUMMARY")
        assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
        yield client, sessions, deal_id, policy, usage


def test_demo_story_from_pass_to_conflict_to_breach(story):
    client, _, deal_id, policy, usage = story
    url = f"/api/cases/{deal_id}"
    small, large = _bid(client, deal_id, "1", price="220"), _bid(client, deal_id, "10", price="220")
    assert (_rule(small, "PC-06")["status_4state"], _rule(large, "PC-06")["status_4state"]) == ("PASS", "FAIL")

    summary = _bid(client, deal_id, "5", price="220")
    assert _rule(summary, "PC-06")["status_4state"] == "PASS"
    assert client.get(f"{url}/changes").json()["since"] is None
    assert _review(client, deal_id, _review_body(client, deal_id, summary, policy, usage)).status_code == 201

    new = _file(client, deal_id, "annual_usage_v2.txt", "EXPOSURE_SUMMARY")
    change = client.get(f"{url}/changes").json()
    assert change["since"]["action"] == "ANNUAL_LIMIT_REVIEWED"
    assert [(d["file_name"], d["extracted"]) for d in change["documents"]] == [("annual_usage_v2.txt", False)]
    assert "199" in change["documents"][0]["lines"][-1]["text"] and "150" in change["reviewed_source"]["lines"][-1]["text"]
    pc9 = next(v for v in change["verdicts"] if v["rule_id"] == "PC-09")
    assert (pc9["before"], pc9["after"]) == ("PASS", "MANUAL_REVIEW")

    stale = client.get(f"{url}/binding-constraints").json()
    assert next(c for c in stale["constraints"] if c["rule_id"] == "PC-09")["max_ticket_cr"] is None
    assert client.post(f"{url}/extract", json={}).status_code == 200
    summary = client.get(f"{url}/phase3").json()
    settled = _review_body(client, deal_id, summary, policy, new, used="199", source_choice_reason="Version 2 replaces version 1")
    assert "-4.00" in _rule(_review(client, deal_id, settled).json(), "PC-09")["headroom"]
    change = client.get(f"{url}/changes").json()
    pc9 = next(v for v in change["verdicts"] if v["rule_id"] == "PC-09")
    assert (pc9["before"], pc9["after"]) == ("PASS", "FAIL") and change["reviewed_source"]["replaced_by_new_review"]
    # The ticket card must not offer more than the annual limit has left.
    ticket = client.get(f"{url}/binding-constraints").json()
    assert (ticket["binding_rule_id"], ticket["max_ticket_cr"]) == ("PC-09", "1")


def _text(client, bundle, key):
    raw = client.get(next(a["download_url"] for a in bundle["artifacts"] if a["key"] == key)).content
    if key.endswith("xlsx"):
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
        ws = wb.worksheets[0]
        return "\n".join(str(c) for row in ws.values for c in row if c is not None)
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        # Embedded fonts draw "ff" as one ligature, which broke this check whenever the random revision contained it.
        return unicodedata.normalize("NFKC", " ".join(pdf[0].get_text().split()))


def test_a_blocked_export_says_so_on_the_first_page_of_every_file(story):
    client, _, deal_id, _policy, _usage = story
    _bid(client, deal_id, "5", price="220")
    _file(client, deal_id, "annual_usage_v2.txt", "EXPOSURE_SUMMARY")
    bundle = client.post(f"/api/cases/{deal_id}/exports/generate").json()
    status = bundle["review_status"]
    assert status["heading"] == "DRAFT — REVIEW BLOCKED" and status["pending_files"] == ["annual_usage_v2.txt"]
    assert status["scenario_version"] and status["extracted_at"] and status["reasons"]
    if not bundle["excel_parity"]["recalc_succeeded"]:
        pytest.skip("No office backend")
    for key in ("ipo_working_xlsx", "ic_note_pdf", "exception_report_xlsx", "exception_report_pdf"):
        first = _text(client, bundle, key)
        for expected in (status["heading"], status["evidence_revision"], "Figures are historical", "annual_usage_v2.txt"):
            assert expected in first, (key, expected)
    assert bundle["excel_parity"]["all_parity_passed"] and bundle["docx_pdf_sync"]["sync_passed"]

    assert client.get(f"/api/cases/{deal_id}/exports/history").json() == []
    second = client.post(f"/api/cases/{deal_id}/exports/generate").json()
    history = client.get(f"/api/cases/{deal_id}/exports/history").json()
    assert [h["export_run_id"] for h in history] == [bundle["export_run_id"]] and second["export_run_id"] != bundle["export_run_id"]
    assert history[0]["heading"] == status["heading"]


def test_an_evidenced_case_reaches_approval_through_the_api_alone(story):
    """No seeded verdicts and no direct database edits: real extraction, reviewed gaps, cited limits."""
    client, _, deal_id, policy, usage = story
    url = f"/api/cases/{deal_id}"
    fixed = {"post_issue_total_shares": "100000000", "price_band_cap": "220", "total_offer_shares": None}
    units = {"SHARES": "1000000", "INR": "220", "INR_CRORE": "50", "INR_MILLION_OR_CRORE": "50", "RATIO": "2", "PERCENT": "15",
             "COUNT": "2", "DAYS": "40"}
    for f in client.get(f"{url}/fields").json()["fields"]:
        critical = f["val_status"] in {"MISSING_CRITICAL", "CONFLICTING"}
        value = fixed.get(f["field_name"]) or (units.get(f["norm_unit"], "Synthetic disclosure") if critical else None)
        if value is None:
            continue
        unit = "INR_CRORE" if f["norm_unit"] == "INR_MILLION_OR_CRORE" else f["norm_unit"]
        body = {"field_id": f["field_id"], "revised_value": value, "revised_unit": unit, "reason": REASON}
        if f["domain"] == "financials_kpis" and f["period"] == "IPO_OFFER":
            body["period"] = "FY26"
        r = client.post(f"{url}/overrides", json=body)
        assert r.status_code == 201, (f["field_name"], r.text)
    summary = _bid(client, deal_id, "5", price="220")
    _review(client, deal_id, _review_body(client, deal_id, summary, policy, usage))
    for e in client.get(f"{url}/exceptions").json():
        if e["resolution_status"] == "OPEN":
            client.post(f"{url}/exceptions/{e['exception_id']}/resolve", json={"resolution_status": "ACKNOWLEDGED", "reason": REASON})
    summary = client.get(f"{url}/phase3").json()
    approve = f"{url}/scenarios/{summary['active_scenario']['scenario_id']}/approve"
    r = client.post(approve, json={"reason": "All evidence reviewed"})
    assert r.status_code == 200, (r.json(), {t["rule_id"]: (t["status_4state"], t["explanation"]) for t in summary["compliance_tests"]})
    _file(client, deal_id, "annual_usage_v2.txt", "EXPOSURE_SUMMARY")
    assert client.get(url).json()["status"] == "AWAITING_REASSESSMENT"
    assert client.post(approve, json={"reason": "Trying again"}).status_code == 409


# ---------------------------------------------------------------- Key risks


class _FakeModel:
    provider_name = "gemini"
    _model = "fake-model"

    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def generate(self, request):
        self.prompts.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return LLMResponse(provider="gemini", model="fake-model", mode="cloud_api", text=self.reply)


def _draft(client, deal_id, monkeypatch, reply):
    model = _FakeModel(reply)
    monkeypatch.setattr(risk_draft, "get_llm_adapter", lambda: model)
    r = client.post(f"/api/cases/{deal_id}/key-risks")
    assert r.status_code == 201, r.text
    return r.json(), model


def _reply(sentence):
    return f'```json\n{json.dumps([{"excerpt_id": "E1", "sentence": sentence}])}\n```'


GOOD = "Revenue is concentrated in the top 3 institutional customers, at 68% in FY26."


def test_key_risks_keep_only_supported_sentences(story, monkeypatch):
    client, _, deal_id, _policy, _usage = story
    draft, model = _draft(client, deal_id, monkeypatch, _reply(GOOD))
    assert draft["origin"] == "AI" and draft["status"] == "PENDING"
    assert draft["sentences"][0]["page"] >= 1 and "68%" in draft["sentences"][0]["text"]
    sent = model.prompts[0].prompt
    assert "42.00" not in sent and "INR 200 Cr" not in sent and model.prompts[0].confidentiality == "PUBLIC_FILING"
    for bad in (
        GOOD.replace("68%", "86%"),
        "Revenue is concentrated in the top 3 institutional customers because of 68% in FY26.",
        "Revenue is not concentrated in the top 3 institutional customers, at 68% in FY26.",
        "Revenue is concentrated in the top 3 institutional customers, a serious bankruptcy danger.",
        "We recommend caution: revenue concentration in top 3 institutional customers is 68% in FY26.",
    ):
        draft, _ = _draft(client, deal_id, monkeypatch, _reply(bad))
        assert draft["origin"] == "TEMPLATE" and "refused" in draft["note"], bad


@pytest.mark.parametrize("reply", ["not json", "[]", '[{"excerpt_id": "E9", "sentence": "x"}]', '["text"]', RuntimeError("quota")])
def test_key_risks_fall_back_to_quoted_text(story, monkeypatch, reply):
    client, _, deal_id, _policy, _usage = story
    draft, _ = _draft(client, deal_id, monkeypatch, reply)
    assert draft["origin"] == "TEMPLATE" and draft["sentences"][0]["text"][:40] in draft["sentences"][0]["sentence"]


def test_key_risks_reach_the_note_only_after_acceptance_and_expire_with_the_evidence(story, monkeypatch):
    client, sessions, deal_id, _policy, _usage = story
    draft, _ = _draft(client, deal_id, monkeypatch, _reply(GOOD))
    url = f"/api/cases/{deal_id}/key-risks/{draft['draft_id']}/decision"
    with sessions() as db:
        assert risk_draft.accepted_risk_draft(db, deal_id) is None
    assert client.post(url, json={"accept": True, "reason": "   "}).status_code == 422
    assert client.post(url, json={"accept": True, "reason": "Matches page"}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post(url, json={"accept": True, "reason": "Matches the cited page"}).json()["status"] == "ACCEPTED"
    assert client.post(url, json={"accept": False, "reason": "Changed my mind"}).status_code == 409

    bundle = client.post(f"/api/cases/{deal_id}/exports/generate").json()
    import docx
    raw = client.get(next(a["download_url"] for a in bundle["artifacts"] if a["key"] == "ic_note_docx")).content
    text = "\n".join(p.text for p in docx.Document(io.BytesIO(raw)).paragraphs)
    assert "AI-GENERATED NARRATIVE (fake-model), accepted by" in text and GOOD in text and "PDF p." in text

    _file(client, deal_id, "annual_usage_v2.txt", "EXPOSURE_SUMMARY")
    with sessions() as db:
        assert risk_draft.accepted_risk_draft(db, deal_id) is None
    assert client.post(f"/api/cases/{deal_id}/key-risks").status_code == 409  # unread evidence


# ---------------------------------------------------------------- arithmetic worked by hand


def test_high_impact_figures_match_hand_worked_answers(workspace):  # noqa: F811
    """Expected values were worked out on paper from the inputs in the comments, not copied from the engine."""
    from tests.test_decision_integrity import _seed
    app, sessions = workspace
    deal_id, _ = _seed(sessions, existing_exp_cr="42", existing_shares="500000")
    with TestClient(app) as client:
        s = _bid(client, deal_id, "5")
    got = {m["metric_code"]: Decimal(m["unrounded_dec_str"]) for m in s["metrics"] if m["unrounded_dec_str"]}
    assert got["post_issue_mcap_cap_cr"] == 2500          # 25,00,00,000 shares x 100 = 25,000,000,000 = 2,500 Cr
    assert got["post_issue_mcap_floor_cr"] == 2375        # 25,00,00,000 x 95 = 2,375 Cr
    assert got["issue_size_cap_cr"] == 400                # 4,00,00,000 x 100 = 400 Cr
    assert round(got["implied_pe_cap"], 4) == Decimal("11.7647")   # 100 / 8.50
    assert got["pat_margin_latest_pct"] == 12             # 30 / 250
    assert got["revenue_yoy_growth_fy26_pct"] == 25       # 250 / 200 - 1
    assert got["scenario_proposed_allotment_cr"] == 5     # 5,00,000 shares x 100 = 5 Cr
    assert got["scenario_stop_loss_trigger_inr"] == 95    # 100 less 5%
    assert got["scenario_bank_holding_pct"] == Decimal("0.4")          # (5,00,000 + 5,00,000) / 25,00,00,000
    assert got["scenario_post_deal_group_exposure_cr"] == 47           # 42 + 0 + 5


def test_a_wrong_workbook_formula_is_caught(workspace, tmp_path):  # noqa: F811
    from app.services.office_bridge import get_office_bridge
    from app.services.xlsx_exporter import verify_workbook_recalculation
    from tests.test_decision_integrity import _seed

    if not get_office_bridge("libreoffice").is_available():
        pytest.skip("No office backend")
    app, sessions = workspace
    deal_id, _ = _seed(sessions, existing_exp_cr="42")
    with TestClient(app) as client:
        _bid(client, deal_id, "5")
        bundle = client.post(f"/api/cases/{deal_id}/exports/generate").json()
        path = tmp_path / "w.xlsx"
        path.write_bytes(client.get(next(a["download_url"] for a in bundle["artifacts"] if a["key"] == "ipo_working_xlsx")).content)
    assert bundle["excel_parity"]["all_parity_passed"]
    wb = openpyxl.load_workbook(path)
    cell = wb["02_Valuation_&_Peers"]["C11"]
    assert "/10000000" in cell.value.replace(" ", "")
    cell.value = cell.value.replace("10000000", "1000000")  # crore typed as ten lakh
    wb.save(path)
    with sessions() as db:
        metrics = {m.metric_code: m for m in db.scalars(select(CalculatedMetric).where(CalculatedMetric.deal_id == deal_id))}
        res = verify_workbook_recalculation(db=db, deal=db.get(Deal, deal_id), xlsx_path=path, metrics_by_code=metrics,
                                            parity_cells={"post_issue_mcap_cap_cr": ("02_Valuation_&_Peers", "C11")}, parity_stamp_row=14)
        assert not res.all_parity_passed
        assert db.scalars(select(ExceptionRecord).where(ExceptionRecord.deal_id == deal_id,
                          ExceptionRecord.category == "UNSUPPORTED_CALCULATION")).first() is not None
