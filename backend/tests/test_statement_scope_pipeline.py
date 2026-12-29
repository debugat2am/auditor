"""Whole-pipeline checks: no reader may bring back a figure that is not the issuer's. Synthetic filings only."""
from __future__ import annotations

import pymupdf
import pytest
from fastapi.testclient import TestClient

from tests.test_phase2_rhp_robustness import _make_isolated_client, _upload_and_extract

COLUMNS = (330, 410, 490)


def _page(doc, *tables):
    page, y = doc.new_page(), 60
    page.insert_text((60, y), "Notes to the Restated Consolidated Financial Statements (Rs. in million)", fontsize=9)
    for caption, rows in tables:
        y += 34
        page.insert_text((60, y), caption, fontsize=9)
        y += 18
        for x, text in zip((60, *COLUMNS), ("Particulars", "Fiscal 2026", "Fiscal 2025", "Fiscal 2024")):
            page.insert_text((x, y), text, fontsize=9)
        for label, values in rows:
            y += 14
            for x, text in zip((60, *COLUMNS), (label, *values)):
                page.insert_text((x, y), text, fontsize=9)


def _case(tmp_path, monkeypatch, headers, *pages):
    doc = pymupdf.open()
    for tables in pages:
        _page(doc, *tables)
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=headers) as client:
            deal_id, body = _upload_and_extract(client, doc.tobytes())
            return body["fields"], client.get(f"/api/cases/{deal_id}/phase3").json()
    finally:
        app.dependency_overrides.clear()


def test_no_reader_brings_back_figures_of_another_scope(tmp_path, monkeypatch, reviewer_headers):
    other = [("Revenue from operations", ("90.00", "80.00", "70.00")), ("EBITDA", ("19.00", "18.00", "17.00"))]
    fields, _ = _case(tmp_path, monkeypatch, reviewer_headers, [
        ("Results of Delta Ltd, our wholly owned subsidiary", other),
        ("Restated Consolidated Statement of Profit and Loss", [("Revenue from operations", ("900.00", "800.00", "700.00"))]),
    ], [("Unaudited pro forma consolidated financial information", [("Total borrowings", ("55.00", "54.00", "53.00"))])])
    read = {(f["field_name"], f["period"]): f["raw_value"] for f in fields if f["raw_value"]}
    assert read[("revenue_from_operations", "FY26")] == "900.00"
    assert not {"90.00", "80.00", "70.00", "19.00", "18.00", "17.00", "55.00", "54.00", "53.00"} & set(read.values())


@pytest.mark.parametrize("second,field_status,verdict", [("0.04", "EXTRACTED", "PASS"), ("(0.04)", "CONFLICTING", "MANUAL_REVIEW")])
def test_profitability_cannot_pass_on_a_disputed_sign(tmp_path, monkeypatch, reviewer_headers, second, field_status, verdict):
    fields, phase3 = _case(
        tmp_path, monkeypatch, reviewer_headers,
        [("Summary of financial results", [("Profit for the year", ("0.04", "5.00", "4.00"))])],
        [("Summary of financial results", [("Profit for the year", (second, "5.00", "4.00"))])])
    pat = next(f for f in fields if f["field_name"] == "pat" and f["period"] == "FY26")
    assert pat["val_status"] == field_status
    rule = next(t for t in phase3["compliance_tests"] if t["rule_id"] == "PC-03")
    assert rule["status_4state"] == verdict, rule["explanation"]


def test_a_figure_with_an_unclear_owner_needs_review(tmp_path, monkeypatch, reviewer_headers):
    fields, _ = _case(tmp_path, monkeypatch, reviewer_headers, [
        ("Segment information", [("Revenue from operations", ("90.00", "80.00", "70.00"))]),
        ("Consolidated statement of profit and loss", [("Total income", ("910.00", "810.00", "710.00"))])])
    total = next(f for f in fields if f["field_name"] == "total_income" and f["period"] == "FY26")
    assert total["val_status"] == "NEEDS_REVIEW" and "Segment information" in total["confidence_basis"]
