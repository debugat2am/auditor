from app.services.filing_disclosures import (
    ProspectusDisclosures, basic_cap_multiple, exchange_status, financial_headers, legal_disclosures,
)


def test_snapshot_status_requires_explicit_exchange_context():
    page = "Market Watch Active Example Ltd Issue Period 1-May-2029 /issue-information?symbol=ABC&type=Active"
    assert list(exchange_status(page))[0][:3] == ("issue_status", "Active", "Market Watch Active")
    assert not list(exchange_status(page.replace("type=Active", "type=Closed")))
    assert not list(exchange_status("Market Watch Active Bid Details Demand Data"))
    assert not list(exchange_status("Issue Period 1-May-2029"))


def test_categories_continue_across_adjacent_pages_only():
    parser = ProspectusDisclosures()
    first = "Our products are grouped into the following categories:\n1) Paper - product\n2) Ink - product"
    assert [x[1] for x in parser.scan(first, 14)] == ["Paper", "Ink"]
    assert list(parser.scan("3) Pencils - description", 15))[0][-1] == "PRODUCT_03"
    assert not list(parser.scan("4) Notes - unrelated", 17))
    assert not list(ProspectusDisclosures().scan("1) First - unrelated", 1))


def test_risk_values_need_financial_evidence_and_preserve_order():
    parser = ProspectusDisclosures()
    text = ("Internal Risk Factors\n1. Our revenue declined by 17.1% in the prior year.\n"
            "2. We maintain additional inventory.\n3. Our costs were ₹24 million in total.")
    results = list(parser.scan(text, 1))
    assert [r[-1] for r in results] == ["RISK_001", "RISK_003"]
    assert all(r[1] == r[2] and r[1] in text for r in results)
    assert not list(ProspectusDisclosures().scan("1. Our revenue fell by 17%.", 1))


def test_no_blanket_nil_inference_and_no_conflation_of_civil_and_tax_counts():
    text = ("A summary of outstanding legal proceedings is set out below. Criminal proceedings "
            "Tax proceedings Statutory or regulatory actions Disciplinary actions Material civil litigations "
            "Aggregate amount involved Against our Company Nil 3 Nil N.A. 2# 82.11 By our Company Nil "
            "There is no outstanding action taken by statutory and regulatory authorities involving our Company.")
    entries = {item[0]: item for item in legal_disclosures(text)}
    assert entries["material_litigations"][1].endswith("Against our Company Nil 3 Nil N.A. 2# 82.11")
    assert "Tax proceedings" in entries["material_litigations"][2]
    assert "no outstanding" in entries["statutory_regulatory_flags"][1]
    assert not list(legal_disclosures("Except as stated below, there are no proceedings."))


def test_fiscal_columns_do_not_assign_note_marker_to_interim_period():
    text = ("For the period ended March 31, 2029 For the period ended March 31, 2028 "
            "Working Capital Days(4) No of Days Refer note 2# 120 85")
    assert [(r[-1], r[3]) for r in financial_headers(text)] == [("FY29", "120"), ("FY28", "85")]
    assert not list(financial_headers(text + " 40"))
    assert not list(financial_headers("Working Capital Days No of Days 50 40"))


def test_basic_multiple_ignores_diluted_or_unlabelled_rows():
    header = "P/E at Floor Price P/E at Cap Price "
    row = "Based on basic EPS for Fiscal 2028 17.30 19.82"
    assert list(basic_cap_multiple(header + row)) == [
        ("pe_ratio_at_cap_printed", "19.82", row, "19.82", "FY28")]
    assert not list(basic_cap_multiple(row))
    assert not list(basic_cap_multiple(header + row.replace("basic", "diluted")))
