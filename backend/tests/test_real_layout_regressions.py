"""Regressions found by running the pipeline on a real mainboard IPO filing set (Dec 2026).

Every value below is synthetic; only the *layouts* mirror the real documents:
spanning period headers over bare years, the "Total equity and liabilities" row, BSE issue and demand
pages, the exchange anchor notice, an anchor letter whose allocation table runs over several pages, and
anchor rows whose price or fund name looked like a printed page label.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import extractor
from app.services.config_loader import get_field_catalog
from app.services.filing_layouts import subscription_terms
from app.services.filing_terms import demand_schedule_terms, terms
from app.services.pdf_parser import detect_printed_page_label
from app.services.restated_table_parser import Cell, Line, parse_financial_tables

X = [400, 480, 560, 640, 720]


def _num(vals, y, label):
    return Line(y=y, cells=[Cell(40, 200, label)] + [Cell(x - 40, x, v) for x, v in zip(X, vals)])


def _years(y):
    return Line(y=y, cells=[Cell(x - 20, x, v) for x, v in zip(X, ["2026", "2025", "2026", "2025", "2024"])])


ROWS = [
    Line(y=125, cells=[Cell(560, 640, "(₹ in million)")]),
    _num(["5,100.00", "3,400.00", "7,000.00", "5,500.00", "4,000.00"], 140, "Revenue from operations"),
    _num(["900.00", "800.00", "700.00", "600.00", "500.00"], 150, "Total borrowings ((C) = (A) + (B))"),
]
EXPECTED = {"6MFY27": "5,100.00", "6MFY26": "3,400.00", "FY26": "7,000.00", "FY25": "5,500.00", "FY24": "4,000.00"}


@pytest.mark.parametrize("header", [
    [Line(y=100, cells=[Cell(40, 100, "Particulars"), Cell(370, 470, "As at September 30,"), Cell(570, 690, "As at March 31,")]), _years(110)],
    [Line(y=100, cells=[Cell(40, 100, "Particulars"), Cell(370, 470, "As of September 30,"), Cell(570, 690, "As of March 31,")]), _years(110)],
    [Line(y=98, cells=[Cell(40, 100, "Particulars"), Cell(370, 470, "Six month period ended")]),
     Line(y=105, cells=[Cell(380, 460, "September 30,"), Cell(580, 680, "Financial Year")]), _years(112)],
], ids=["as_at", "as_of", "six_month_financial_year"])
def test_spanning_period_header_never_labels_interim_column_as_fiscal_year(header):
    parsed = parse_financial_tables(header + ROWS, "(₹ in million)")
    revenue = {p.period: p.raw_value for p in parsed if p.field_name == "revenue_from_operations"}
    assert revenue == EXPECTED
    debt = {p.period: p.raw_value for p in parsed if p.field_name == "total_debt"}
    assert debt["6MFY26"] == "800.00" and debt["FY25"] == "600.00"


def test_total_equity_and_liabilities_is_not_net_worth():
    header = [Line(y=100, cells=[Cell(40, 100, "Particulars")] + [Cell(x - 60, x, f"As at March 31, {y}") for x, y in zip(X[:3], (2026, 2025, 2024))])]
    lines = header + [
        Line(y=115, cells=[Cell(40, 200, "Total Equity")] + [Cell(x - 40, x, v) for x, v in zip(X[:3], ["1,800.00", "900.00", "2,000.00"])]),
        Line(y=125, cells=[Cell(40, 200, "Total equity and liabilities")] + [Cell(x - 40, x, v) for x, v in zip(X[:3], ["9,900.00", "9,500.00", "8,400.00"])]),
    ]
    worth = {(p.period, p.raw_value) for p in parse_financial_tables(lines, "(₹ in million)") if p.field_name == "net_worth"}
    assert worth == {("FY26", "1,800.00"), ("FY25", "900.00"), ("FY24", "2,000.00")}


def test_printed_page_label_ignores_fund_names_and_repeated_table_cells():
    assert detect_printed_page_label("Sr. No.\nPGIM INDIA SMALL CAP FUND") is None
    assert detect_printed_page_label("Name\n101\nFUND A\n101\nFUND B\n101") is None
    assert detect_printed_page_label("body text\nPage 4") == "4"
    assert detect_printed_page_label("body text\nPg. 12") == "12"
    assert detect_printed_page_label("body text\n- 23 -") == "23"


def test_bse_issue_page_terms():
    page = ("Issue Period 01 Dec 2026 to 03 Dec 2026 Face Value 10.00 Tick Size 1.00 Market Lot 150 "
            "Minimum Bid Quantity 150 Maximum Bid Quantity 9,99,000 eXCHANGE_PLATFORM MainBoard")
    got = {name: (raw, norm) for name, raw, _quote, norm in terms("EXCHANGE_NSE_BSE", page)}
    assert got["lot_size_shares"] == ("150", "150")
    assert got["ipo_segment"][0] == "MainBoard"
    assert got["bid_open_date"][0] == "01 Dec 2026"
    mismatched = page.replace("Minimum Bid Quantity 150", "Minimum Bid Quantity 300")
    assert "lot_size_shares" not in {name for name, *_ in terms("EXCHANGE_NSE_BSE", mismatched)}


def test_exchange_anchor_notice_and_anchor_letter_wording():
    notice = ("under Anchor Investors (AIs) portion in the Public Issue of SYNTHETIC DEMO LIMITED 1,20,000 "
              "Equity Shares have been subscribed today at Rs. 250/- per equity share.")
    got = {name: norm for name, _raw, _quote, norm in terms("EXCHANGE_NSE_BSE", notice)}
    assert got == {"anchor_total_shares": "120000", "anchor_issue_price": "250"}

    letter = ("have finalized allocation of 1,20,000 Equity Shares, to Anchor Investors at Anchor Investor "
              "Allocation Price of ₹250 per Equity Share. Out of the total allocation of 1,20,000 Equity Shares to the "
              "Anchor Investors, 60,000 Equity Shares (i.e., 50.00% of the total allocation to Anchor Investors) were "
              "allocated to 3 domestic mutual funds, which have applied through a total of 5 schemes.")
    got = {name: norm for name, _raw, _quote, norm in terms("ANCHOR_LETTER", letter)}
    assert got["anchor_total_shares"] == "120000"
    assert got["anchor_issue_price"] == "250"
    assert got["anchor_scheme_count"] == "5"


DEMAND = ("BSE Demand Schedule Synthetic Demo Limited Last updated on 03 Dec 2026 | 05:00:00 PM "
          "Qualified Institutional Buyers (QIBs) 1,000 25,000 25.00 1(a) Mutual Funds - 5,000 - "
          "Non Institutional Investors (NIIs) 500 6,000 12.00 Retail Individual Investors (RIIs) 400 1,000 2.50 "
          "Employee Reserved 100 50 0.50 Total 2,000 32,050 16.03")


def test_demand_schedule_multiples_are_arithmetic_checked():
    got = {name: norm for name, _raw, _quote, norm in demand_schedule_terms(DEMAND)}
    assert got == {"qib_subscription_times": "25.00", "nii_subscription_times": "12.00", "rii_subscription_times": "2.50",
                   "total_subscription_times": "16.03", "subscription_timestamp": None}
    shifted = DEMAND.replace("1,000 25,000 25.00", "1,000 25,000 52.00")
    assert "qib_subscription_times" not in {name for name, *_ in demand_schedule_terms(shifted)}
    assert list(demand_schedule_terms(DEMAND.replace("Demand Schedule", "Bid Details"))) == []


SME_DEMAND = ("BSE Demand Schedule Synthetic Small Limited Last updated on 03 Dec 2026 | 05:00:00 PM No.of Applications Received "
              "1 Qualified Institutional Buyers (QIBs) 1,000 2 3,000 3.00 1(a) Mutual Funds - 1 1,000 - "
              "2 Non Institutional Investors 5,000 40 12,500 2.50 2.1 Non-Institutional Investors (Bid amount of more than Ten Lakh Rupees) 3,000 9 6,000 2.00 "
              "2.2(b) Individuals (IND category bidding for more than 2 Lots ) - 30 4,000 - "
              "3 Individual Investors (IND category bidding for 2 Lots) 10,000 700 11,000 1.10 Total 16,000 742 26,500 1.66")


@pytest.mark.parametrize("read", [demand_schedule_terms, subscription_terms])
def test_sme_demand_schedule_has_a_column_for_applications(read):
    def multiples(text):
        return {row[0]: row[3] for row in read(text) if row[0].endswith("_times")}
    want = {"qib_subscription_times": "3.00", "nii_subscription_times": "2.50", "rii_subscription_times": "1.10", "total_subscription_times": "1.66"}
    assert multiples(SME_DEMAND) == want
    # The number of applications is never taken as shares, and a multiple that is not bid / offered is not used.
    assert "qib_subscription_times" not in multiples(SME_DEMAND.replace("1,000 2 3,000 3.00", "1,000 2 3,000 1500.00"))
    assert "nii_subscription_times" not in multiples(SME_DEMAND.replace("5,000 40 12,500 2.50", "- 40 12,500 2.50"))
    assert "total_subscription_times" not in multiples(SME_DEMAND.replace("16,000 742 26,500 1.66", "16,000 742 20,000 1.25"))


def test_anchor_allocation_table_continues_across_pages_and_skips_sub_tables(monkeypatch):
    monkeypatch.setattr(extractor, "create_citation_crop", lambda *a, **k: (None, None))
    specs = {s.name: s for s in get_field_catalog()}
    doc = SimpleNamespace(deal_id="d", doc_id="doc", file_name="anchor.pdf", doc_type="ANCHOR_LETTER",
                          source_tier=2, confidentiality="PUBLIC_FILING")
    header = ["Sr. No.", "Name of the Anchor Investor", "No. of Equity Shares Allocated", "%", "Bid price", "Total Amount"]
    pages = [
        [[header, ["1.", "FUND ALPHA", "6,000", "50.00%", "250", "15,00,000"], ["2.", "FUND BETA", "3,000", "25.00%", "250", "7,50,000"]]],
        [[["3.", "FUND GAMMA", "3,000", "25.00%", "250", "7,50,000"], ["", "Total", "12,000", "100.00%", "", "30,00,000"]],
         [["Sr. No.", "Name of Mutual Fund Scheme", "No. of Equity Shares", "%", "Bid price", "Total Amount"],
          ["1.", "FUND ALPHA", "6,000", "50.00%", "250", "15,00,000"]]],
    ]
    state: dict = {}
    rows = []
    for idx, tables in enumerate(pages, start=1):
        text = "\n".join(" | ".join(r) for t in tables for r in t)
        page = SimpleNamespace(page_id=f"p{idx}", pdf_page_index=idx, printed_page_label=None, ocr_used=False, ocr_conf=None)
        rows += [c for c in extractor._filing_terms(doc, page, text, specs, "Anchor", tables, None, state)
                 if c.field_name == "anchor_per_investor_shares"]
    assert [(c.period, c.norm_dec) for c in rows] == [
        ("ALLOCATION_0001", "6000"), ("ALLOCATION_0002", "3000"), ("ALLOCATION_0003", "3000")]


def test_mixed_offer_cover_table_never_infers_fresh_issue_shares():
    cover = ("TYPE FRESH ISSUE SIZE SIZE OF THE OFFER FOR SALE TOTAL OFFER SIZE ELIGIBILITY AND RESERVATION "
             "Fresh Issue and Offer for Sale Up to [●] Equity Shares of face value of ₹10 each aggregating up to "
             "₹1,500.00 million Up to 2,000,000 Equity Shares of face value of ₹10 each aggregating up to ₹[●] million "
             "Equity Shares outstanding prior to the Offer (as on the date of this Red Herring Prospectus) "
             "50,000,000 Equity Shares of face value of ₹10 each")
    got = {name: (raw, norm) for name, raw, _quote, norm in terms("RHP", cover)}
    assert got["issue_mode"][0] == "Fresh Issue and Offer for Sale"
    assert got["ofs_shares"] == ("2,000,000", "2000000")
    assert got["fresh_issue_amount_cr"] == ("1,500.00", "150.000")
    assert got["pre_post_issue_share_count"] == ("50,000,000", "50000000")
    assert "fresh_issue_shares" not in got and "total_offer_shares" not in got and "post_issue_total_shares" not in got
