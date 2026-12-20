"""Regressions found by running the pipeline on a real SME (Chapter IX) prospectus set (Dec 2026).

Every value below is synthetic; only the *wording and layouts* mirror the real documents: the SME cover and
Definitions wording, a newspaper corrigendum read through OCR, an allotment-day news snapshot, restated
annexures with dd-mm-yyyy headers, serial-numbered row captions and "March 31,2025" without a space, a KPI
table whose unit caption sits lower on the page, and a peer footnote saying "consolidated".
"""
from __future__ import annotations

from types import SimpleNamespace

from app.services.conflict_detector import _date_key, check_pair_conflict
from app.services.filing_terms import terms
from app.services.restated_table_parser import Cell, Line, normalise_period, parse_financial_tables

X = [400, 480, 560, 640]


def _row(y, label, vals):
    return Line(y=y, cells=[Cell(40, 220, label)] + [Cell(x - 40, x, v) for x, v in zip(X, vals)])


def _found(kind, text):
    return {name: (raw, norm) for name, raw, _q, norm in terms(kind, text)}


COVER = (
    "TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL ISSUE SIZE ELIGIBILITY AND RESERVATIONS AMONG QIBs, NIBs AND RBIs "
    "Fresh Issue Fresh Issue of 12,34,000 Equity Shares aggregating up to ₹ 1,111.11 lakhs NA Up to 12,34,000 Equity "
    "Shares aggregating up to ₹ 1,111.11 lakhs OUR PROMOTER: ASHA RAO DETAILS OF THE ISSUE "
    "COMPRISING A FRESH ISSUE OF UP TO 12,34,000 EQUITY SHARES OF FACE VALUE OF ₹ 10.00 EACH AGGREGATING UP TO "
    "₹ 1,111.11 LAKHS BY OUR COMPANY (“FRESH ISSUE”). The Equity Shares offered through the Prospectus are proposed "
    "to be listed on the SME Platform of BSE Limited(“ BSE SME”). BID/ISSUE OPENS ON Monday, March 1, 2027 "
    "BID/ISSUE CLOSES ON Wednesday. March 3, 2027"
)
DEFINITIONS = (
    "Bid Lot 2,000 Equity Shares and in multiples of 1,000 Equity Shares thereafter. "
    "Price Band Price band of a minimum price of ₹ 90 per Equity Share (Floor Price) and the maximum price of ₹ 95 "
    "per Equity Share (Cap Price) including any revisions thereof. Book Running Lead Manager / BRLM The book running "
    "manager to the issue, i.e. Example Capital Private Limited, SEBI Registered Category I Merchant Banker. "
    "Registrar to the Issue / Registrar Registrar to the Issue being Example Registry Private Limited. Resident Indian"
)


def test_sme_cover_and_definitions_terms():
    got = _found("RHP", COVER + " " + DEFINITIONS)
    assert got["price_band_floor"] == ("90", "90") and got["price_band_cap"] == ("95", "95")
    assert got["lot_size_shares"] == ("1,000", "1000")  # the trading lot, not the two-lot minimum bid
    assert got["fresh_issue_shares"][1] == "1234000"
    assert got["fresh_issue_amount_cr"] == ("1,111.11", "11.1111")  # lakhs -> crore
    assert got["total_offer_shares"][1] == "1234000"
    assert got["pure_ofs_na_flag"][0] == "Fresh Issue"  # not pure OFS; the OFS cell "NA" means no shares for sale
    assert got["bid_open_date"][0] == "March 1, 2027" and got["bid_close_date"][0] == "March 3, 2027"
    assert got["ipo_segment"][0] == "SME"
    assert got["brlm_names"][0] == "Example Capital Private Limited"
    assert got["registrar_name"][0] == "Example Registry Private Limited"
    assert got["promoters_list"][0] == "ASHA RAO"


def test_sme_share_counts_and_programme():
    text = ("Equity Shares outstanding prior to the Issue 50,00,000 Equity shares having face value of ₹ 10.00/- each "
            "Equity Shares outstanding after the Issue 62,34,000 Equity shares having face value of ₹ 10.00/- each "
            "Finalization of Basis of Allotment with the Designated Stock Exchange On or before Thursday, March 4, 2027 "
            "Commencement of trading of the Equity Shares on the Stock Exchange On or before Monday March 8, 2027")
    got = _found("RHP", text)
    assert got["pre_post_issue_share_count"][1] == "5000000"
    assert got["post_issue_total_shares"][1] == "6234000"
    assert got["allotment_date"][0] == "March 4, 2027"
    assert got["listing_date"][0] == "March 8, 2027"


def test_ocr_corrigendum_reads_fresh_issue_shares():
    ocr = "INITIAL PIJBLIC ISSUE OF UP TO 12,34,000 EQUITY SHARES OF FACE VALUE OF t 10.00 EACH OF EXAMPLE LIMITED"
    assert _found("RHP_ADDENDUM", ocr)["fresh_issue_shares"][1] == "1234000"


def test_news_snapshot_terms():
    text = ("Price band ₹90 to ₹95 per share Lot size 1,000 shares Allotment date Mar 4, 2027 Listing date Mar 8, 2027 "
            "on BSE SME Overall subscription 3.50 times In terms of investor participation Retail Individual category "
            "subscribed 3.10 times, Non-Institutional Investors (NIIs) subscribed 2.00 times and Qualified "
            "Institutional Buyers (QIBs) booked 9.00 times subscription.")
    got = _found("PUBLIC_SNAPSHOT", text)
    assert got["price_band_cap"][1] == "95" and got["lot_size_shares"][1] == "1000"
    assert got["total_subscription_times"][1] == "3.50" and got["qib_subscription_times"][1] == "9.00"
    assert got["allotment_date"][0] == "Mar 4, 2027"


def test_numeric_and_short_month_period_headers():
    assert normalise_period("30-06-2026") == "3MFY27"
    assert normalise_period("31-03-2026") == "FY26"
    assert normalise_period("31.03.2025") == "FY25"
    assert normalise_period("Jun-26") == "3MFY27"
    assert normalise_period("Mar-24") == "FY24"
    assert normalise_period("As at March 31,2025") == "FY25"


def test_restated_annexure_with_numeric_dates_and_serial_captions():
    lines = [
        Line(y=90, cells=[Cell(40, 140, "(Rs. in Lakhs)")]),
        Line(y=100, cells=[Cell(40, 220, "Sr. PARTICULARS Annexure For the year ended on")]),
        Line(y=110, cells=[Cell(x - 50, x, d) for x, d in zip(X, ["30-06-2026", "31-03-2026", "31-03-2025", "31-03-2024"])]),
        _row(120, "1 Revenue From Operations P", ["100.00", "400.00", "300.00", "200.00"]),
        _row(130, "(a) Cost of Material Consumed R", ["50.00", "200.00", "150.00", "100.00"]),
        _row(140, "Profit After Tax", ["10.00", "40.00", "30.00", "20.00"]),
    ]
    got = {(v.field_name, v.period): v.raw_value for v in parse_financial_tables(lines, "(Rs. in Lakhs)")}
    assert got[("revenue_from_operations", "3MFY27")] == "100.00"
    assert got[("revenue_from_operations", "FY24")] == "200.00"
    assert got[("pat", "FY26")] == "40.00"


def test_unit_caption_lower_on_page_and_peer_footnote_basis():
    filler = "Narrative text about key performance indicators. " * 40
    peer = "All the financial information for listed industry peers is on a consolidated basis. "
    lines = [
        Line(y=95, cells=[Cell(40, 220, "Key Financial Performance")] +
             [Cell(x - 50, x, t) for x, t in zip(X, ["Period Ended", "Year Ended", "Year Ended", "Year Ended"])]),
        Line(y=103, cells=[Cell(x - 60, x, t) for x, t in zip(X, ["June 30, 2026", "March 31, 2026", "March 31, 2025", "March 31, 2024"])]),
        _row(112, "Revenue from operations", ["1,000.00", "4,000.00", "3,000.00", "2,000.00"]),
    ]
    page = peer + filler + "(₹ In lakhs apart from %)"
    got = parse_financial_tables(lines, page)
    rev = {v.period: v for v in got if v.field_name == "revenue_from_operations"}
    assert rev["FY26"].norm_dec == "40.0000"  # lakhs -> crore from the caption below the first 1,500 characters
    assert rev["FY26"].basis == "NOT_APPLICABLE"  # the peer footnote is not the issuer's basis


def test_dates_in_different_formats_do_not_conflict():
    assert _date_key("December 16, 2026") == _date_key("Dec 16, 2026") == _date_key("16-Dec-2026") == "DT:2026-12-16"

    def cand(raw, doc_type):
        return SimpleNamespace(raw_value=raw, norm_dec=None, norm_unit="DATE", field_name="listing_date", doc_type=doc_type)

    assert check_pair_conflict(cand("December 18, 2026", "RHP"), cand("Dec 18, 2026", "PUBLIC_SNAPSHOT"))[0] is False
    assert check_pair_conflict(cand("December 18, 2026", "RHP"), cand("Dec 21, 2026", "PUBLIC_SNAPSHOT"))[0] is True
