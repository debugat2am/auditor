"""Two exposure files that disagree must never yield a green rule, a ticket size or a printed balance."""

from __future__ import annotations

import io

import docx
import openpyxl
import pytest

from app.db.models import ExtractedField
from app.services.exposure_source import iso_date
from app.services.risk_draft import must_quote, sentence_problem
from tests.conftest import reviewer_headers  # noqa: F401
from tests.test_decision_integrity import _rule, _upload
from tests.test_finale_features import DEMO, _bid, story, workspace  # noqa: F401

BASE = (DEMO / "exposure_15oct_42cr.csv").read_text()
UPDATED = BASE.replace("42.00", "49.00").replace("1000,10,0,", "1000,10,500,")
RULES = ("PC-06", "PC-10")


def _verdicts(summary, rules=RULES):
    return {r: _rule(summary, r)["status_4state"] for r in rules}


def _extracted(client, deal_id):
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
    return client.get(f"/api/cases/{deal_id}/phase3").json()


def _outputs(client, deal_id):
    bundle = client.post(f"/api/cases/{deal_id}/exports/generate").json()
    raw = {a["key"]: client.get(a["download_url"]).content for a in bundle["artifacts"]}
    note = docx.Document(io.BytesIO(raw["ic_note_docx"]))
    text = "\n".join([p.text for p in note.paragraphs] + [c.text for t in note.tables for r in t.rows for c in r.cells])
    sheet = openpyxl.load_workbook(io.BytesIO(raw["ipo_working_xlsx"]))["06_Anchor_&_Exposure"]
    limits = {row.cells[0].text[:5]: [c.text for c in row.cells] for t in note.tables if t.rows[0].cells[0].text == "Limit" for row in t.rows}
    return text, sheet, bundle, limits


def _choose(client, deal_id, summary, name, **change):
    option = next(o for o in summary["exposure_conflict"][0]["options"] if o["file_name"] == name)
    body = {"doc_id": option["doc_id"], "evidence_revision": summary["evidence"]["revision"], "reason": "Treasury confirmed", **change}
    return client.post(f"/api/cases/{deal_id}/exposure-source", json=body)


def test_a_conflict_blocks_every_output_until_a_reviewer_chooses(story):  # noqa: F811
    client, _, deal_id, _, _ = story
    url = f"/api/cases/{deal_id}"
    assert set(_verdicts(_bid(client, deal_id, "5", price="220")).values()) == {"PASS"}
    _upload(client, deal_id, UPDATED, "EXPOSURE_SUMMARY", "updated.csv")
    assert client.get(f"{url}/binding-constraints").json()["binding_rule_id"] is None  # unread evidence
    held = _extracted(client, deal_id)
    assert set(_verdicts(held).values()) == {"MANUAL_REVIEW"}
    assert _rule(held, "PC-08")["status_4state"] == "PASS"  # both files agree on what PC-08 reads
    why = _rule(held, "PC-06")["explanation"]
    assert "42.00 (exposure_15oct_42cr.csv)" in why and "49.00 (updated.csv)" in why
    assert any("Exposure files disagree" in b for b in held["clearance_blockers"])
    ticket = client.get(f"{url}/binding-constraints").json()
    assert ticket["max_ticket_cr"] is None and "disagree" in ticket["notice"]
    text, sheet, _, limits = _outputs(client, deal_id)
    assert "UNRESOLVED. Exposure files disagree" in text and limits["PC-06"][1:3] == ["Not available", "Not available"]
    assert sheet["C7"].value is None and sheet["C24"].value is None

    assert _choose(client, deal_id, held, "updated.csv", evidence_revision="0" * 12).status_code == 409
    assert _choose(client, deal_id, held, "updated.csv", reason="   ").status_code == 422
    assert _choose(client, deal_id, held, "updated.csv", doc_id="doc-other").status_code == 400
    settled = _choose(client, deal_id, held, "updated.csv").json()
    assert _verdicts(settled) == {"PC-06": "FAIL", "PC-10": "FAIL"} and settled["exposure_conflict"] == []
    ticket = client.get(f"{url}/binding-constraints").json()
    assert ticket["binding_rule_id"] == "PC-06" and ticket["max_ticket_cr"] in {"1", "1.00"}
    text, sheet, bundle, limits = _outputs(client, deal_id)
    assert "updated.csv, as of 2026-10-15, chosen by" in text and "UNRESOLVED" not in text
    assert limits["PC-06"][1] == "INR 49.00 Cr" and limits["PC-06"][2] == _rule(settled, "PC-06")["actual_val"] == "INR 54.00 Cr"
    assert (sheet["C7"].value, sheet["C24"].value) == (49, 500)
    if bundle["excel_parity"]["recalc_succeeded"]:
        assert bundle["excel_parity"]["all_parity_passed"]

    # The choice was made on this evidence. A clean re-run keeps it; another file reopens the question.
    assert _verdicts(_extracted(client, deal_id)) == {"PC-06": "FAIL", "PC-10": "FAIL"}
    _upload(client, deal_id, BASE.replace("42.00", "30.00"), "EXPOSURE_SUMMARY", "third.csv")
    assert set(_verdicts(_extracted(client, deal_id)).values()) == {"MANUAL_REVIEW"}


def test_upload_order_does_not_decide(story):  # noqa: F811
    client, _, deal_id, _, _ = story
    old = next(d for d in client.get(f"/api/cases/{deal_id}/documents").json() if d["file_name"] == "exposure_15oct_42cr.csv")
    r = client.post(f"/api/cases/{deal_id}/documents", files={"file": ("updated.csv", UPDATED.encode(), "text/csv")},
                    data={"doc_type": "EXPOSURE_SUMMARY", "supersedes_doc_id": old["doc_id"]})
    assert r.status_code == 201
    _bid(client, deal_id, "5", price="220")
    assert _verdicts(_extracted(client, deal_id)) == {"PC-06": "FAIL", "PC-10": "FAIL"}  # explicit replacement settles it
    _upload(client, deal_id, BASE.replace("SYNTHETIC_GROUP", "SYNTHETIC_GROUP "), "EXPOSURE_SUMMARY", "older_again.csv")
    assert set(_verdicts(_extracted(client, deal_id)).values()) == {"MANUAL_REVIEW"}


@pytest.mark.parametrize("name,text,verdict", [
    ("same.csv", BASE.replace("42.00", "42.0"), "PASS"),
    ("register.txt", "Utilisation register\nUtilised in FY27 to date: INR 199 Cr\n", "PASS"),
    ("earlier.csv", UPDATED.replace("2026-10-15", "2026-09-01"), "PASS"),
    ("printed_date.csv", UPDATED.replace("2026-10-15", "15-Oct-2026"), "MANUAL_REVIEW"),
    ("undated.csv", UPDATED.replace("2026-10-15", ""), "MANUAL_REVIEW"),
    ("one_balance.csv", "as_of_date,sector_group_tag,existing_exposure_cr\n2026-10-15,SYNTHETIC_GROUP,49.00\n", "MANUAL_REVIEW"),
])
def test_only_a_real_disagreement_holds_the_group_limit(story, name, text, verdict):  # noqa: F811
    client, _, deal_id, _, _ = story
    _bid(client, deal_id, "5", price="220")
    _upload(client, deal_id, text, "EXPOSURE_SUMMARY", name)
    assert _verdicts(_extracted(client, deal_id), ("PC-06",)) == {"PC-06": verdict}


def test_dates_are_compared_as_dates():
    assert {iso_date(t) for t in ("2026-10-15", "15-10-2026", "15/10/2026", "15 October 2026", "15-Oct-2026", "October 15, 2026")} == {"2026-10-15"}
    assert iso_date("UNDATED") is None and iso_date("H1 FY27") is None


@pytest.mark.parametrize("sentence,source", [
    ("Litigation costs were 10 crore.", "Litigation costs were above 10 crore."),
    ("Customer A accounted for 20% of revenue.", "Customer A accounted for 80% and customer B for 20% of revenue."),
    ("The supplier sued the promoter over unpaid invoices.", "The promoter sued the supplier for unpaid invoices."),
    ("Margins fell in the last financial year.", "Margins rose in the last financial year."),
])
def test_a_reworded_risk_cannot_change_the_relationship(sentence, source):
    assert sentence_problem(sentence, source)


def test_plain_risks_can_still_be_reworded():
    source = "Top Risk Factors: Revenue concentration in top 3 institutional customers (68% in FY26)"
    assert must_quote(source) is None
    assert sentence_problem("Revenue is concentrated in the top 3 institutional customers, at 68% in FY26.", source) is None


def test_the_note_names_each_peer_and_shows_every_extracted_year(story):  # noqa: F811
    client, sessions, deal_id, _, _ = story
    text, _, _, _ = _outputs(client, deal_id)
    assert "Peer comparison is unavailable" in text and "First reported peer" not in text
    with sessions() as db:
        like = db.query(ExtractedField).filter_by(deal_id=deal_id, field_name="revenue_from_operations").first()
        common = {"deal_id": deal_id, "doc_id": like.doc_id, "page_id": like.page_id, "run_id": like.run_id, "sot_domain": "RHP",
                  "is_mandatory": True, "missing_severity": "CRITICAL", "pdf_page_index": like.pdf_page_index, "printed_page_label": "3",
                  "verbatim_quote": "synthetic", "confidence": 1.0, "confidence_basis": "test", "val_status": "EXTRACTED", "section_ref": "test"}
        for i, (name, dom, value, unit, period) in enumerate([
            ("peer_company_names", "valuation_peers", "Synthetic Peer Ltd", "TEXT", "PEER_0001"),
            ("peer_pe_ratio", "valuation_peers", "31.5", "RATIO", "PEER_0001"),
            ("ebitda", "financials_kpis", "28", "INR_CRORE", "FY24"),
            ("pat", "financials_kpis", "9", "INR_CRORE", "3MFY27"),
        ]):
            db.add(ExtractedField(field_id=f"fld-peer-{i}", field_name=name, domain=dom, raw_value=value, raw_unit=unit,
                                  norm_dec=None if unit == "TEXT" else value, norm_unit=unit, period=period,
                                  acct_basis="NOT_APPLICABLE", **common))
        db.commit()
    text, _, _, _ = _outputs(client, deal_id)
    assert "Synthetic Peer Ltd" in text and "31.5" in text and "Peer comparison is unavailable" not in text
    lines = text.splitlines()
    assert lines[lines.index("INR Crore") + 1] == "FY24" and "3MFY27 (interim, not annualised)" in lines and "No interim" not in text
    # The file states a consolidated EBITDA for FY24, so the added figure without a basis is not the one shown or used.
    assert lines[lines.index("EBITDA") + 1] == "37.00" and "28.00" not in lines and "9.00" in lines[lines.index("PAT"):lines.index("PAT") + 6]
