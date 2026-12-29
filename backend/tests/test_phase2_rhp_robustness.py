"""Phase 2: real-format long-RHP extraction robustness (synthetic 45-page fixture, no LLM)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services.restated_table_parser import detect_basis, detect_unit, normalise_period
from app.services.section_index import build_section_index, classify_heading
from app.services.synthetic_rhp_fixture import GROUND_TRUTH, build_synthetic_rhp
from test_phase2_pipeline import _make_isolated_client

import pymupdf


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Fiscal 2026", "FY26"),
        ("Fiscal Year 2024-25", "FY25"),
        ("FY2025", "FY25"),
        ("For the year ended March 31, 2024", "FY24"),
        ("As at March 31, 2025", "FY25"),
        ("Three months ended June 30, 2026", "3MFY27"),
        ("Nine months ended December 31, 2025", "9MFY26"),
        ("Six months ended September 30, 2025", "6MFY26"),
        ("As at June 30, 2026", "3MFY27"),
        ("Particulars", None),
    ],
)
def test_period_normalisation(text: str, expected: str | None) -> None:
    assert normalise_period(text) == expected


@pytest.mark.parametrize(
    "text,code,mult",
    [
        ("(₹ in million)", "INR_MILLION", "0.1"),
        ("(Rs. in millions, except per share data)", "INR_MILLION", "0.1"),
        ("(₹ in lakhs)", "INR_LAKH", "0.01"),
        ("All amounts in ₹ crore", "INR_CRORE", "1"),
        ("(INR in thousand)", "INR_THOUSAND", "0.0001"),
    ],
)
def test_unit_detection(text: str, code: str, mult: str) -> None:
    unit = detect_unit(text)
    assert unit is not None and unit[0] == code and str(unit[1]) == mult


def test_basis_detection_prefers_title() -> None:
    assert detect_basis("Restated Consolidated Statement of Profit and Loss") == "CONSOLIDATED"
    assert detect_basis("Restated Standalone Statement of Assets and Liabilities") == "STANDALONE"
    assert detect_basis("Particulars") == "NOT_APPLICABLE"
    # A shop, a product or a price that stands alone says nothing about the accounts.
    assert detect_basis("We operate five standalone cafés and outlets") == "NOT_APPLICABLE"
    assert detect_basis("Stand-alone selling prices, from the restated consolidated financial statements") == "CONSOLIDATED"
    assert detect_basis("prepared on a standalone basis") == detect_basis("Standalone Particulars") == "STANDALONE"


def test_section_index_from_outline_and_from_headings(tmp_path: Path) -> None:
    pdf = build_synthetic_rhp(with_outline=True)
    path = tmp_path / "rhp.pdf"
    path.write_bytes(pdf)
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    texts = {i + 1: doc[i].get_text() for i in range(doc.page_count)}
    assert doc.page_count >= 40

    for src, expect_source in ((path, "OUTLINE"), (None, "HEADINGS")):
        idx = build_section_index(src, texts)
        assert idx.source == expect_source and idx.is_reliable
        keys = {s.key for s in idx.spans}
        for k in ("COVER", "OFFER", "BASIS_FOR_OFFER_PRICE", "RESTATED_FINANCIALS", "OBJECTS", "RISK_FACTORS", "CAPITAL_STRUCTURE"):
            assert k in keys, k
        assert idx.chapter_of(1) == "COVER"
        assert idx.chapter_of(10) == "RISK_FACTORS"
        assert idx.chapter_of(36) == "RESTATED_FINANCIALS"
        # domain scoping: financial fields may not be read from Risk Factors
        assert not idx.allows("financials_kpis", 10)
        assert idx.allows("financials_kpis", 36)
        assert idx.allows("risks_governance", 10)
    assert classify_heading("Section II - Risk Factors") == "RISK_FACTORS"
    assert classify_heading("This paragraph discusses nothing relevant at all.") is None


def _upload_and_extract(client: TestClient, pdf: bytes):
    deal_id = client.post(
        "/api/cases",
        json={
            "issuer_name": "Synthetic Aero Optics Limited (DEMO)", "segment": "MAINBOARD", "offer_type": "MIXED",
            "appraisal_as_of_date": "2026-10-15", "prepared_by": "analyst_test", "is_synthetic_demo": True,
        },
    ).json()["deal_id"]
    up = client.post(
        f"/api/cases/{deal_id}/documents",
        files={"file": ("synthetic_long_rhp.pdf", pdf, "application/pdf")},
        data={"doc_type": "RHP", "confidentiality": "PUBLIC_FILING", "is_synthetic_doc": "true"},
    )
    assert up.status_code == 201, up.text
    ext = client.post(f"/api/cases/{deal_id}/extract", json={})
    assert ext.status_code == 200, ext.text
    return deal_id, ext.json()


@pytest.mark.parametrize("with_outline", [True, False])
def test_long_rhp_extraction_values_scoping_units_and_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_outline: bool, reviewer_headers,
) -> None:
    app, eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    monkeypatch.setattr("app.services.llm_adapter.get_llm_adapter", lambda *a, **k: (_ for _ in ()).throw(AssertionError("LLM used")))
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, body = _upload_and_extract(client, build_synthetic_rhp(with_outline=with_outline))
            doc_id = client.get(f"/api/cases/{deal_id}/documents").json()[0]["doc_id"]
            si = client.get(f"/api/cases/{deal_id}/documents/{doc_id}/section-index")
            assert si.status_code == 200 and si.json()["reliable"] is True
            assert si.json()["source"] == ("OUTLINE" if with_outline else "HEADINGS")
            fields = body["fields"]
            populated = [f for f in fields if f["raw_value"] is not None and not f["val_status"].startswith("MISSING")]
            # Before Phase 2 this fixture populated 25 distinct fields / 25 rows (no financials at all).
            assert len({f["field_name"] for f in populated}) >= 40
            assert len(populated) >= 80
            assert all(f["verbatim_quote"] and f["pdf_page_index"] for f in populated), "every populated field is cited"

            def pick(name: str, period: str, basis: str = "CONSOLIDATED"):
                return next(f for f in populated if f["field_name"] == name and f["period"] == period and f["acct_basis"] == basis)

            # Ground truth incl. unit normalisation (INR million -> crore) and the stub period
            for fname, per in GROUND_TRUTH.items():
                for period, crore in per.items():
                    f = pick(fname, period)
                    assert float(f["norm_dec"]) == pytest.approx(float(crore))
                    assert f["raw_unit"] == "INR_MILLION" and f["norm_unit"] == "INR_CRORE"
            assert pick("revenue_from_operations", "3MFY27")["raw_value"] == "905.00"

            # Standalone numbers never leak into consolidated fields
            assert float(pick("revenue_from_operations", "FY26", "STANDALONE")["norm_dec"]) == pytest.approx(240.0)
            assert float(pick("revenue_from_operations", "FY26")["norm_dec"]) == pytest.approx(310.0)

            # Decoys in Risk Factors / MD&A (999 / 888 / 111) are never extracted
            decoys = {"999.00", "888.00", "111.00"}
            assert not [f for f in populated if f["raw_value"] in decoys]
            assert not [f for f in populated if f["field_name"] == "registrar_name" and "Peer" in (f["raw_value"] or "")]

            # Cover / offer fields from the right chapters, dual citations present
            assert pick("price_band_floor", "IPO_OFFER", "NOT_APPLICABLE")["raw_value"] == "95"
            assert pick("price_band_cap", "IPO_OFFER", "NOT_APPLICABLE")["raw_value"] == "100"
            assert pick("pre_post_issue_share_count", "IPO_OFFER", "NOT_APPLICABLE")["norm_dec"] == "220000000"
            assert pick("bid_open_date", "IPO_OFFER", "NOT_APPLICABLE")["raw_value"].startswith("October 19")
            assert pick("accounting_basis", "IPO_OFFER", "CONSOLIDATED")["raw_value"] == "CONSOLIDATED"

            # Self-reconciliation on the Basis-for-Offer-Price table is clean on consistent data
            p3 = client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()
            recon = [m for m in p3["metrics"] if m["metric_code"].startswith("self_reconcile_")]
            codes = {m["metric_code"] for m in recon}
            assert {"self_reconcile_ronw_fy26", "self_reconcile_nav_fy26", "self_reconcile_eps_fy26", "self_reconcile_pe_cap"} <= codes
            assert all(m["exc_status"] == "OK" for m in recon), [(m["metric_code"], m["rounded_display_str"]) for m in recon if m["exc_status"] != "OK"]
            # No mixed-basis YoY exception: series is built from one basis only
            assert not [m for m in p3["metrics"] if m["exc_status"] == "NON_COMPARABLE_PERIOD"]

            # Planted error: wrong PAT FY26 is caught by self-reconciliation (quote still matched) and raises an exception
            pat = pick("pat", "FY26")
            ov = client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": pat["field_id"], "revised_value": "4200.00", "revised_unit": "INR_MILLION",
                    "selected_src": "PLANTED_ERROR_TEST", "reason": "Planted 10x PAT error to test self-reconciliation.",
                    "reviewer_id": "reviewer_demo", "reviewer_role": "REVIEWER",
                },
            )
            assert ov.status_code == 201, ov.text
            p3b = client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()
            bad = {m["metric_code"] for m in p3b["metrics"] if m["exc_status"] == "SELF_RECONCILE_MISMATCH"}
            assert {"self_reconcile_ronw_fy26", "self_reconcile_eps_fy26"} <= bad
            excs = client.get(f"/api/cases/{deal_id}/exceptions").json()
            assert any(e["category"] == "UNSUPPORTED_CALCULATION" and e["linked_entity_id"].startswith("self_reconcile_") and e["resolution_status"] == "OPEN" for e in excs)
    finally:
        eng.dispose()


def test_amount_in_lakhs_is_normalised_not_assumed_crore() -> None:
    """A table captioned (₹ in lakhs) must convert /100 and never silently be read as crore."""
    from app.services.restated_table_parser import lines_from_text, parse_financial_tables

    text = (
        "Restated Standalone Statement of Profit and Loss\n"
        "(₹ in lakhs)\n"
        "Particulars                 Fiscal 2026    Fiscal 2025\n"
        "Revenue from operations     310,000.00     242,000.00\n"
    )
    rows = parse_financial_tables(lines_from_text(text), text)
    vals = {(r.field_name, r.period): r for r in rows}
    assert vals[("revenue_from_operations", "FY26")].norm_dec == "3100.0000"
    assert vals[("revenue_from_operations", "FY26")].raw_unit == "INR_LAKH"
    assert vals[("revenue_from_operations", "FY26")].basis == "STANDALONE"
    # no unit caption -> amount rows are not guessed
    rows2 = parse_financial_tables(lines_from_text(text.replace("(₹ in lakhs)\n", "")), "")
    assert not [r for r in rows2 if r.kind == "amount"]
