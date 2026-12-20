"""Not-applicable fields, provisional tier-5 values and SME exchange-page readings (Dec 2026 review round).

Every value is synthetic. Only the wording mirrors real SME offer documents: a cover whose Offer for Sale cell
reads NA, an Issue Structure QIB row, the Definitions entry for Anchor Investors, the equity-only rating
sentence, a BSE SME issue page read through OCR (no spaces) and a BSE listing notice table.
"""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.db.models import ExceptionRecord, ExtractedField
from app.services.applicability import ANCHOR_FIELDS, OFS_FIELDS, ApplicabilityScanner
from app.services.config_loader import get_field_catalog
from app.services.conflict_detector import CandidateObservation, reconcile_candidates
from app.services.extractor import _REFERENCE_NUMBER_RE, _valid_label_value
from app.services.filing_terms import terms
from app.services.restated_table_parser import lines_from_text, normalise_period, parse_financial_tables
from tests.test_phase3_engine import _make_isolated_env

ROWS_KEY = "value_rows"
DOC = SimpleNamespace(doc_id="rhp", file_name="synthetic_rhp.pdf", doc_type="RHP")


def _page(n):
    return SimpleNamespace(page_id=f"pg-{n}", pdf_page_index=n, printed_page_label=str(n))


ANCHOR_RULE = ("Our Company may, in consultation with the BRLM, allocate up to 60% of the QIB Portion to Anchor "
               "Investors on a discretionary basis.")
ANCHOR_DEF = ("Anchor Investor(s) A Qualified Institutional Buyer, applying under the Anchor Investor Portion in "
              "accordance with the requirements specified in the SEBI ICDR Regulations and who has Bid for an amount "
              "of at least ₹200.00 lakhs.")


def _qib(shares, lakhs):
    return (f"A. Allocation to Qualified Institutional Buyers(3) Not more than {shares} Equity Shares of ₹ 10.00/- "
            f"each at a price of ₹ 50 per Equity Share (including a premium of ₹ 40 per Equity Share) aggregating "
            f"to ₹ {lakhs} lakhs.")


def _mode(value="Fresh Issue", doc_type="RHP"):
    return SimpleNamespace(field_name="issue_mode", doc_id="rhp", doc_name="synthetic_rhp.pdf", doc_type=doc_type,
                           page_id="pg-1", pdf_page_index=1, printed_page_label="1", raw_value=value,
                           verbatim_quote=f"Fresh Issue {value} NA Up to 1,000 Equity Shares")


def _scan(*pages):
    s = ApplicabilityScanner()
    for i, text in enumerate(pages, start=1):
        s.scan(DOC, _page(i), text)
    return s


def test_small_qib_portion_makes_every_anchor_field_not_applicable_with_its_arithmetic():
    # 60% of a ₹40.00 lakh QIB portion is ₹24.00 lakh: no anchor investor can meet a ₹200 lakh minimum bid.
    out = _scan(_qib("80,000", "40.00"), ANCHOR_RULE, ANCHOR_DEF).decide({})
    assert set(ANCHOR_FIELDS) <= set(out)
    basis = out["anchor_total_shares"]
    assert basis.citation.pdf_page_index == 1 and "40.00" in basis.citation.quote
    assert "₹24.00 lakh" in basis.reason and "₹200 lakh" in basis.reason
    assert [c.pdf_page_index for c in basis.supporting] == [2, 3]


def test_anchor_fields_stay_missing_when_an_anchor_book_is_possible_or_unknown():
    # A ₹1,000 lakh QIB portion allows ₹600 lakh of anchors: the anchor book is possible, so nothing is N/A.
    assert not set(ANCHOR_FIELDS) & set(_scan(_qib("20,00,000", "1,000.00"), ANCHOR_RULE, ANCHOR_DEF).decide({}))
    # A draft prints "[●]": nothing is computed and nothing is inferred from silence.
    draft = "A. Allocation to Qualified Institutional Buyers Not more than [●] Equity Shares aggregating to ₹ [●] lakhs."
    assert not set(ANCHOR_FIELDS) & set(_scan(draft, ANCHOR_RULE, ANCHOR_DEF).decide({}))
    # Any one input missing: no decision.
    assert not set(ANCHOR_FIELDS) & set(_scan(_qib("80,000", "40.00"), ANCHOR_DEF).decide({}))
    # An anchor value actually read wins over the rule.
    assert not set(ANCHOR_FIELDS) & set(
        _scan(_qib("80,000", "40.00"), ANCHOR_RULE, ANCHOR_DEF).decide({"anchor_total_shares": object()}))


def test_fresh_issue_marks_ofs_fields_not_applicable_but_never_from_a_non_offer_document():
    out = _scan().decide({"issue_mode": _mode()})
    assert set(OFS_FIELDS) <= set(out) and out["ofs_shares"].citation.key == "Fresh Issue"
    assert not set(OFS_FIELDS) & set(_scan().decide({"issue_mode": _mode(doc_type="PUBLIC_SNAPSHOT")}))
    assert not set(OFS_FIELDS) & set(_scan().decide({"issue_mode": _mode("Fresh Issue and Offer for Sale")}))


def test_equity_only_rating_sentence_affects_the_issue_rating_not_the_issuer_rating():
    out = _scan("CREDIT RATING As this is an Issue consisting only of Equity Shares, there is no requirement to "
                "obtain credit rating for the Issue.").decide({})
    assert "issue_credit_rating" in out
    assert "credit_rating_grade" not in out and "credit_rating_agency_outlook" not in out
    spec = {s.name: s for s in get_field_catalog()}["issue_credit_rating"]
    assert spec.mandatory is False


def test_snapshot_only_values_are_provisional_not_extracted():
    def cand(doc_type, tier):
        return CandidateObservation(
            field_name="total_subscription_times", domain="market_liquidity", sot_domain="X", is_mandatory=True,
            missing_severity="CRITICAL", doc_id=doc_type, doc_name=f"{doc_type}.pdf", doc_type=doc_type,
            source_tier=tier, confidentiality="PUBLIC_FILING", page_id="p", pdf_page_index=2, printed_page_label=None,
            section_ref=None, raw_value="3.50", raw_unit="RATIO", norm_dec="3.50", norm_unit="RATIO",
            period="IPO_OFFER", acct_basis="NOT_APPLICABLE", verbatim_quote="Overall subscription 3.50 times",
            extraction_method="FILING_TERMS", confidence=0.99, confidence_basis="t")

    catalog = get_field_catalog()
    [d] = [d for d in reconcile_candidates([cand("PUBLIC_SNAPSHOT", 5)], catalog, 0.5, Decimal("0.5"))[0]]
    assert d.val_status == "NEEDS_REVIEW"
    [d] = [d for d in reconcile_candidates([cand("EXCHANGE_NSE_BSE", 2)], catalog, 0.5, Decimal("0.5"))[0]]
    assert d.val_status == "EXTRACTED"


def test_bse_sme_issue_page_read_through_ocr():
    ocr = ("Symbol EXMPL Issue Period 01 Mar 2027 to 03 Mar 2027 IssueSize-No.ofShares 12,34,000 Price Band "
           "90.00-95.00 Price-BandAdvertisement Click Here Face Value 10.00 Tick Size 1.00 Market Lot 1000 "
           "Minimum Bid Quantity 2000 eXCHANGE_PLATFORM SME")
    got = {n: (raw, norm) for n, raw, _q, norm in terms("EXCHANGE_NSE_BSE", ocr)}
    assert got["price_band_floor"] == ("90.00", "90.00") and got["price_band_cap"] == ("95.00", "95.00")
    assert got["lot_size_shares"] == ("1000", "1000")  # the SME minimum bid is two lots
    assert got["total_offer_shares"][1] == "1234000"
    assert got["face_value_per_share"][0] == "10.00"
    # A minimum bid that is not a whole number of lots is inconsistent: no lot is read.
    odd = ocr.replace("Minimum Bid Quantity 2000", "Minimum Bid Quantity 1500")
    assert "lot_size_shares" not in {n for n, *_ in terms("EXCHANGE_NSE_BSE", odd)}


def test_draft_cover_with_placeholders_still_reads_the_offer_type():
    cover = ("TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL ISSUE SIZE ELIGIBILITY AND RESERVATIONS AMONG QIBs, "
             "NIBs AND RBIs Fresh Issuee Fresh Issue of upto 12,34,000 Equity Shares aggregating up to ₹ [●] lakhs "
             "NA Up to 12,34,000 Equity Shares aggregating up to ₹ [●] lakhs")
    got = {n: raw for n, raw, *_ in terms("RHP", cover)}
    assert got["issue_mode"] == "Fresh Issue" and got["pure_ofs_na_flag"] == "Fresh Issue"
    assert got["total_offer_shares"] == "12,34,000"
    assert "[●]" not in " ".join(got.values())


def test_issuer_name_rejects_a_table_header_and_references_are_not_amounts():
    def c(raw):
        return SimpleNamespace(field_name="issuer_legal_name", raw_value=raw, domain="issuer_basics", period="IPO_OFFER",
                               doc_type="EXCHANGE_NSE_BSE", verbatim_quote=raw)
    assert not _valid_label_value(c("Scrip Code | Symbol | ISIN No."))
    assert _valid_label_value(c("Example Foods Limited")) and _valid_label_value(c("Synthetic Aero Optics Ltd (DEMO)"))
    assert not any(ch.isdigit() for ch in _REFERENCE_NUMBER_RE.sub(" ", "(as per Accounting Standard 3: Cash flow)"))
    assert "1,234.56" in _REFERENCE_NUMBER_RE.sub(" ", "1,234.56 (Note 12)")


def test_bare_year_columns_under_an_ordinal_march_heading():
    text = ("Restated Statement of Assets and Liabilities\n(₹ in lakhs)\n"
            "Particulars                         As at March 31st\n"
            "                          2027          2026          2025\n"
            "Total Equity              1,200.00      800.00        500.00\n"
            "b. Cash and Cash Equivalents   300.00   20.00     10.00\n")
    got = {(v.field_name, v.period): v.raw_value for v in parse_financial_tables(lines_from_text(text), text)}
    assert got[("net_worth", "FY27")] == "1,200.00" and got[("net_worth", "FY25")] == "500.00"
    assert got[("cash_and_equivalents", "FY26")] == "20.00"
    assert normalise_period("As at March 31st 2026") == "FY26"


# ---------------------------------------------------------------------------- through the pipeline
@pytest.fixture
def workspace(tmp_path, monkeypatch):
    app, engine, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        yield app, sessions
    finally:
        engine.dispose()


def _pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page(width=900, height=1200)
        # The base-14 font has no rupee glyph; offer documents also print "Rs.", which every pattern accepts.
        page.insert_textbox(pymupdf.Rect(30, 30, 870, 1170), text.replace("₹", "Rs. "), fontsize=8)
    return doc.tobytes()


def test_pipeline_records_cited_not_applicable_fields_and_excludes_them_from_coverage(workspace):
    app, sessions = workspace
    cover = ("Synthetic Demo Offer Limited (DEMO) TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL ISSUE SIZE "
             "ELIGIBILITY AND RESERVATIONS AMONG QIBs, NIBs AND RBIs Fresh Issue Fresh Issue of 12,34,000 Equity "
             "Shares aggregating up to ₹ 617.00 lakhs NA Up to 12,34,000 Equity Shares aggregating up to ₹ 617.00 "
             "lakhs. The Equity Shares are proposed to be listed on the SME Platform of BSE Limited.")
    pages = [cover, ANCHOR_DEF + " " + ANCHOR_RULE, _qib("80,000", "40.00"),
             "As this is an Issue consisting only of Equity Shares, there is no requirement to obtain credit rating "
             "for the Issue."]
    with TestClient(app) as client:
        deal_id = client.post("/api/cases", json={
            "issuer_name": "Synthetic Demo Offer Limited (DEMO)", "segment": "SME", "offer_type": "FRESH",
            "appraisal_as_of_date": "2027-03-01", "prepared_by": "test", "is_synthetic_demo": True}).json()["deal_id"]
        up = client.post(f"/api/cases/{deal_id}/documents",
                         files={"file": ("synthetic_rhp.pdf", _pdf(pages), "application/pdf")},
                         data={"doc_type": "RHP", "confidentiality": "PUBLIC_FILING", "is_synthetic_doc": "true"})
        assert up.status_code == 201, up.text
        run = client.post(f"/api/cases/{deal_id}/extract", json={})
        assert run.status_code == 200, run.text
        cov = run.json()["coverage"]
        assert cov["not_applicable_fields"] == len(ANCHOR_FIELDS) + len(OFS_FIELDS) + 1
        assert cov["applicable_catalog_fields"] == cov["total_catalog_fields"] - cov["not_applicable_fields"]

        with sessions() as db:
            na = {f.field_name: f for f in db.query(ExtractedField).filter_by(deal_id=deal_id, val_status="NOT_APPLICABLE")}
            assert set(ANCHOR_FIELDS) | set(OFS_FIELDS) | {"issue_credit_rating"} == set(na)
            for f in na.values():  # cited, never a value, never zero
                assert f.raw_value is None and f.norm_dec is None and f.doc_id and f.pdf_page_index and f.verbatim_quote
            grade = db.query(ExtractedField).filter_by(deal_id=deal_id, field_name="credit_rating_grade").one()
            assert grade.val_status == "MISSING_CRITICAL"  # the issuer rating (PC-01) is untouched
            na_ids = {f.field_id for f in na.values()}
            assert not db.query(ExceptionRecord).filter(ExceptionRecord.linked_entity_id.in_(na_ids)).count()

        audit = client.get(f"/api/cases/{deal_id}/traceability-audit").json()
        basis_rows = [r for r in audit[ROWS_KEY] if r.get("kind") == "NOT_APPLICABLE_BASIS"]
        assert {r["field"] for r in basis_rows} == set(na) and all(r["status"] == "PASS" for r in basis_rows)
        coverage = client.get(f"/api/cases/{deal_id}/extraction-coverage").json()
        mandatory = {s.name for s in get_field_catalog() if s.mandatory}
        assert coverage["counts"]["NOT_APPLICABLE"] == len(set(na) & mandatory)
        populated, total = map(int, coverage["raw_coverage"].split("/"))
        assert coverage["eligible_coverage"] == f"{populated}/{total - len(set(na) & mandatory)}"


def test_misaligned_bare_years_never_borrow_a_neighbouring_date():
    """Bare years that do not sit under the columns left one column headed only by a stray dated fragment; it was
    read as the interim period although it held the oldest full year (a false value)."""
    from app.services.restated_table_parser import Cell, Line

    xs = [520, 600, 680, 760, 840]
    lines = [
        Line(y=243, cells=[Cell(720, 780, "as of for the Financial"), Cell(828, 860, "as of")]),
        Line(y=251, cells=[Cell(719, 780, "for the six month period"), Cell(809, 860, "September 30, 2026")]),
        Line(y=260, cells=[Cell(20 + 19 * i, 37 + 19 * i, y) for i, y in enumerate(["2026", "2025", "2026", "2025", "2024"])]),
        Line(y=334, cells=[Cell(20, 157, "Revenue from operations (₹ in million)")]
             + [Cell(x - 30, x, v) for x, v in zip(xs, ["900.00", "600.00", "1,200.00", "950.00", "700.00"])]),
    ]
    assert not [v for v in parse_financial_tables(lines, "") if v.raw_value == "700.00" and v.period != "FY24"]
