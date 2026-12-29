"""Standard offer-document layouts, on invented companies and figures. No real filing is quoted here."""
from __future__ import annotations

import io
import re
from decimal import Decimal
from types import SimpleNamespace

import pymupdf
import pytest

from app.services.conflict_detector import CandidateObservation, reconcile_candidates
from app.services.document_classifier import classify_document
from app.services.extractor import _printed_unit, _valid_label_value, is_gaap_reconciliation, only_restated_basis
from app.services.filing_layouts import (
    TableState,
    anchor_letter_terms,
    contingent_total,
    issue_list_terms,
    offer_document_terms,
    price_ad_terms,
    rating_terms,
    subscription_terms,
    yearly_ratio_terms,
)
from app.services.ocr_grid import GRID_MARK, digits_missing, grid_block, issue_list_line, rebuild_rows, strip_grid
from app.services.ocr_provider import OCRProvider, OCRResult
from app.services.pdf_parser import DocumentParser


def got(items):
    return {(i[0], i[4]) if i[4] != "IPO_OFFER" else i[0]: i for i in items}


def box(x0, y0, x1, y1, text):
    return {"bbox": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], "text": text, "confidence": 0.95}


# ---------------------------------------------------------------------------------------------------- classification
COVER = ("RED HERRING PROSPECTUS Dated: May 2, 2031 Please read Section 32 of the Companies Act, 2013 100% Book Built Offer "
         "ALPHA PUMPS LIMITED CORPORATE IDENTITY NUMBER: U29100MH2001PLC123456 ")


@pytest.mark.parametrize("text, expected", [
    (COVER + "The price band will be announced later. Our policy on anchor investors, ratings by CRISIL and NSE listing.", "RHP"),
    ("CARE Ratings Rating Rationale May 1, 2031 Alpha Pumps Limited Long term rating CARE A; Stable assigned. "
     "Key rating drivers: limited currency exposure, comfortable headroom in covenants.", "RATING_RATIONALE"),
    ("Home Market Watch Issue Information Alpha Pumps Limited Bid Details CATEGORY OFFERED / RESERVED "
     "Qualified Institutional Buyers excluding anchor investors", "EXCHANGE_NSE_BSE"),
    ("To, Listing Department, BSE Limited. Sub: initial public offering of Alpha Pumps Limited. The committee has finalized allocation of "
     "1,00,000 Equity Shares to Anchor Investors at Anchor Investor Allocation Price of ₹ 90. See the red herring prospectus.", "ANCHOR_LETTER"),
    ("NOTFORRELEASE,PUBLICATIONORDISTRIBUTION ALPHAPUMPSLIMITED (TOBELISTEDONTHEMAINBOARDOFBSEANDNSE) PRICEBAND anchor investor "
     "red herring prospectus CORPORATE IDENTITY NUMBER book built offer", "PRICE_BAND_AD"),
])
def test_auto_type_follows_the_document_itself(text, expected):
    res = classify_document("file.pdf", sample_text=text)
    assert res.doc_type == expected
    assert res.confidentiality not in {"RESTRICTED_EXPOSURE", "INTERNAL_POLICY"}


@pytest.mark.parametrize("name, text", [
    ("note.pdf", "Capital market exposure as on 30 Apr. Alpha Pumps: CRISIL A/Stable assigned, bank loan facilities rated. Existing exposure 4 cr"),
    ("alpha_exposure.pdf", "CRISIL Rating Rationale Alpha Pumps Limited Long term rating CRISIL A/Stable assigned"),
    ("note.pdf", "Something short that mentions exposure only"),
])
def test_internal_files_stay_internal_even_when_they_quote_ratings(name, text):
    assert classify_document(name, sample_text=text).confidentiality == "RESTRICTED_EXPOSURE"


@pytest.mark.parametrize("heading", ["CONFIDENTIAL — INTERNAL TREASURY MEMO.", "Private & Confidential", "ALPHA BANK LIMITED Internal Credit Note",
                                     "INVESTMENT COMMITTEE MEMO", "Position list. Not for external circulation.",
                                     # The marking after a letterhead: same line, next line, spaced out, title case, bank labels.
                                     "Example Bank Ltd. - CONFIDENTIAL", "EXAMPLE BANK LIMITED\nCONFIDENTIAL\n", "Example Bank Limited Confidential\n",
                                     "Example Bank Ltd\n12 Long Street, Example Nagar, Pune 411001, Maharashtra, India\nTel: 020 1234 5678, website www.example.test\n"
                                     "Corporate Identity Number L65110MH2001PLC123456, a scheduled commercial bank\nTreasury Department, Third Floor\nPrivate & Confidential\n",
                                     "Example Bank\nC O N F I D E N T I A L\n", "EXAMPLEBANKLTDCONFIDENTIAL", "Example Bank | Classification: Internal\n",
                                     "Example Bank Ltd.\nInternal Treasury Memorandum\n"])
@pytest.mark.parametrize("quoted", ["Appendix: Cumulative bid details.", "Appendix: " + COVER,
                                    "Appendix: CRISIL Rating Rationale. Long term rating assigned, bank loan facilities."])
def test_a_document_headed_internal_stays_local_whatever_it_quotes(heading, quoted):
    res = classify_document("file.pdf", sample_text=f"{heading} Portfolio positions by counterparty. {quoted}")
    assert res.confidentiality == "RESTRICTED_EXPOSURE"


@pytest.mark.parametrize("text, expected", [
    (COVER + "Confidentiality: we rely on confidential information, internal memos and internal credit notes of our clients. " * 3, "RHP"),
    ("CARE Ratings Rating Rationale Alpha Pumps Limited Long term rating CARE A; Stable assigned. Confidentiality of client data is a key risk. "
     "The analysis used " + "public accounts " * 15 + "and internal notes of the company.", "RATING_RATIONALE"),
    ("Confidentiality\nThis page holds no confidential information and is non-confidential.\nHome Market Watch Issue Information Alpha Pumps Limited Bid Details", "EXCHANGE_NSE_BSE"),
    ("Confidentiality notice for website users. Home Market Watch Issue Information Alpha Pumps Limited Bid Details", "EXCHANGE_NSE_BSE"),
])
def test_public_documents_may_discuss_confidentiality(text, expected):
    res = classify_document("file.pdf", sample_text=text)
    assert (res.doc_type, res.confidentiality in {"RESTRICTED_EXPOSURE", "INTERNAL_POLICY"}) == (expected, False)


# ---------------------------------------------------------------------------------------------------- missing digits
LOST = "Qualified Institutional Buyers\n,,\n, ,\n.\nMutual Funds\n,,\n, ,\nUpdated as on -Dec- :: hrs"


@pytest.mark.parametrize("text, lost", [
    (LOST, True),
    ("ISSUE START DATE\n-\nDEC-\n-\nDEC-\nRs.\nto\nRs.\n- DEC- - DEC-", True),
    ("\ufffd,\ufffd\ufffd,\ufffd\ufffd\ufffd \ufffd.\ufffd\ufffd \ufffd,\ufffd", True),
    ("About us\nCareers\nMedia\nContact us\nPrivacy policy", False),                 # few digits is not lost digits
    ("Name: ______\nDate: ____\nAmount in words, if any\n(signature)", False),        # blank form
    ("Price band ₹[●] to ₹[●]. Offer opens on [●]. Up to [●] Equity Shares, [●], [●]", False),  # placeholders
    ("Bids received\n0\n0\n0.00\nNil\n-\n-", False),                                  # zero demand
    ("Revenue 1,234.50\nCost 1,100.25\nProfit 134.25\nNote, see below.", False),
])
def test_missing_digits_need_positive_evidence(text, lost):
    assert digits_missing(text) is lost


class FakeOCR(OCRProvider):
    name = "fake"

    def __init__(self, available=True):
        self.available, self.calls = available, 0

    def is_available(self):
        return self.available

    def extract_text(self, image_bytes):
        self.calls += 1
        return OCRResult(text="Total 2,00,000 1,00,000 0.50", confidence=0.9, lines=[box(0, 0, 50, 10, "Total")])


def pdf(*pages):
    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_text((40, 60), text, fontsize=9)
    return doc.tobytes()


def test_only_the_page_that_lost_its_digits_is_read_again_and_both_readings_stay():
    healthy = "This page has ordinary text, 1,234 shares and nothing missing at all in it."
    ocr = FakeOCR()
    pages = DocumentParser(ocr_provider=ocr).parse_bytes("a.pdf", pdf(healthy, LOST))
    assert ocr.calls == 1 and [p.ocr_used for p in pages] == [False, True] and pages[1].digits_missing
    assert "Mutual Funds" in pages[1].combined_text and "0.50" in pages[1].combined_text


@pytest.mark.parametrize("ocr, allow", [(FakeOCR(available=False), True), (FakeOCR(), False)])
def test_without_ocr_the_gap_is_reported_not_filled(ocr, allow):
    page = DocumentParser(ocr_provider=ocr).parse_bytes("a.pdf", pdf(LOST), allow_ocr=allow)[0]
    assert page.digits_missing and not page.ocr_used and ocr.calls == 0


# ---------------------------------------------------------------------------------------------------- rows from OCR boxes
def bottom_aligned():
    """Wrapped names whose figures stand beside the last line."""
    rows = [box(100, 0, 700, 40, "Name of Anchor Investor"), box(1000, 0, 1290, 40, "No. of Equity Shares"), box(1900, 0, 2300, 40, "Total Amount")]
    y = 160
    for i, (names, sh, pct, amt) in enumerate([(["ALPHA MUTUAL FUND-", "ALPHA CAP FUND"], "4,00,000", "40.00%", "3,60,00,000"),
                                                (["BETA FUND"], "3,00,000", "30.00%", "2,70,00,000"),
                                                (["GAMMA TRUSTEE CO LTD", "AC GAMMA MF", "GAMMA IPO FUND"], "3,00,000", "30.00%", "2,70,00,000")], 1):
        for n in names:
            rows.append(box(220, y, 700, y + 44, n))
            y += 56
        last = y - 56
        rows += [box(150, last + 4, 180, last + 44, str(i)), box(1100, last + 6, 1290, last + 48, sh), box(1560, last + 6, 1700, last + 48, pct),
                 box(2060, last + 8, 2320, last + 50, amt)]
    return rows


def test_wrapped_names_join_their_own_figures():
    (table,) = rebuild_rows(bottom_aligned())
    assert table[0][0] == GRID_MARK
    assert [r[:3] for r in table[1:]] == [["1", "ALPHA MUTUAL FUND- ALPHA CAP FUND", "4,00,000"], ["2", "BETA FUND", "3,00,000"],
                                          ["3", "GAMMA TRUSTEE CO LTD AC GAMMA MF GAMMA IPO FUND", "3,00,000"]]


def test_centred_labels_and_blank_columns():
    lines = [box(300, 0, 500, 40, "CATEGORY")]
    for i, (names, cells) in enumerate([(["Qualified Institutional Buyers(QIBs)"], ["10,00,000", "15,00,000", "1.50"]),
                                        (["Banks and", "Insurance"], [None, "5,00,000", None]),
                                        (["Non Institutional Investors"], ["4,00,000", "2,00,000", "0.50"]),
                                        (["Total"], ["14,00,000", "17,00,000", "1.21"])]):
        y = 200 + i * 160
        for k, n in enumerate(names):
            lines.append(box(370, y + (k * 56 - 28 if len(names) == 2 else 0), 900, y + 44 + (k * 56 - 28 if len(names) == 2 else 0), n))
        for x1, c in zip((1650, 1940, 2280), cells):
            if c:
                lines.append(box(x1 - 180 if "," in c else x1 - 80, y, x1, y + 44, c))
    (table,) = rebuild_rows(lines)
    assert table[2] == ["", "Banks and Insurance", "", "5,00,000", ""]
    found = got(subscription_terms("SUBSCRIBED OFFERED/RESERVED\n" + grid_block([table])))
    assert {k: v[1] for k, v in found.items()} == {"qib_subscription_times": "1.50", "nii_subscription_times": "0.50", "total_subscription_times": "1.21"}


def test_ambiguous_label_geometry_gives_no_table():
    lines = [ln for ln in bottom_aligned() if ln["text"] != "BETA FUND"] + [box(220, 700, 700, 744, "STRAY LINE")]
    assert rebuild_rows(lines) == []


def grid_of(label_y, figure_y):
    return rebuild_rows([box(100, y, 150, y + 10, f"NAME{chr(65 + i)}") for i, y in enumerate(label_y)]
                        + [box(400, y, 450, y + 10, f"{i + 1},000") for i, y in enumerate(figure_y)])


@pytest.mark.parametrize("label_y, figure_y", [
    ((100, 110, 120, 130, 140), (100, 120, 140)),   # figures beside the middle or beside the last line: both fit
    ((100, 110, 120, 130, 160), (100, 120, 140, 160)),  # the same, with one name missed by the OCR
])
def test_a_line_that_fits_two_rows_gives_no_table(label_y, figure_y):
    assert grid_of(label_y, figure_y) == []


@pytest.mark.parametrize("label_y, figure_y, names", [
    ((100, 120, 140), (100, 120, 140), ["NAMEA", "NAMEB", "NAMEC"]),
    ((100, 110, 140, 150, 180, 190), (105, 145, 185), ["NAMEA NAMEB", "NAMEC NAMED", "NAMEE NAMEF"]),
    ((100, 110, 120, 150, 180), (120, 150, 180), ["NAMEA NAMEB NAMEC", "NAMED", "NAMEE"]),
])
def test_clear_geometry_still_gives_rows(label_y, figure_y, names):
    (table,) = grid_of(label_y, figure_y)
    assert [r[1] for r in table[1:]] == names


def test_grid_lines_are_kept_from_label_readers():
    assert strip_grid(f"a\n{GRID_MARK} Total | 1\nb") == "a\nb"


def issue_row(**change):
    b = {"sym": box(1186, 0, 1348, 40, "SYMBOL"), "start": box(1457, 0, 1582, 40, "START"), "range": box(1875, 0, 2015, 40, "RANGE"),
         "list": box(2094, 0, 2242, 40, "LISTING"), "lo": box(1877, 100, 2004, 144, "Rs.95"), "to": box(1875, 150, 1927, 194, "to"), "hi": box(1875, 200, 2006, 244, "Rs.100"),
         "d1": box(1484, 120, 1560, 164, "3-"), "d2": box(1715, 120, 1794, 164, "7-"), "d3": box(2131, 120, 2205, 164, "12-"),
         "m12": box(1424, 180, 1852, 224, "MAY-2031MAY-2031"), "m3": box(2073, 180, 2267, 224, "MAY-2031")}
    b.update(change)
    return [v for v in b.values() if v]


def test_wrapped_issue_list_row():
    line = issue_list_line(issue_row())
    found = {k: v[1] for k, v in got(issue_list_terms(line)).items()}
    assert found == {"bid_open_date": "3-MAY-2031", "bid_close_date": "7-MAY-2031", "listing_date": "12-MAY-2031", "price_band_floor": "95", "price_band_cap": "100"}
    assert issue_list_line(issue_row(m3=None)) is None              # a date without its month
    assert issue_list_line(issue_row(x=box(1877, 700, 2004, 744, "Rs.40"))) is None  # two issues on the page
    assert issue_list_line(issue_row(range=None)) is None           # headings not seen


# ---------------------------------------------------------------------------------------------------- advertisement and letter
AD = ("PRICEBAND:95TO100PEREQUITYSHAREOFFACEVALUEOF5EACH. INMULTIPLESOF150EQUITYSHARESTHEREAFTER. (TOBELISTEDONTHEMAINBOARDOFBSEANDNSE) "
      "FreshIssue 2,105,263 200.00 2,000.000 200.00 Offer For Sale 1,000,000 95.00 1,000,000 100.00 "
      "TotalOffer Size 3,105,263 295.00 3,000,000 300.00 Post-Offer Market Capitalization 12,105,263 1.150.00 12,000,000 1.200.00 "
      "BID/OFFEROPENSONMONDAY,MAY3,2031 BID/OFFERCLOSESONFRIDAY,MAY7,2031")


def test_price_advertisement_without_spaces():
    f = got(price_ad_terms(AD))
    assert {k: (v[1], v[3]) for k, v in f.items()} == {
        "price_band_floor": ("95", "95"), "price_band_cap": ("100", "100"), "lot_size_shares": ("150", "150"), "ipo_segment": ("MAINBOARD", None),
        "bid_open_date": ("MAY 3, 2031", None), "bid_close_date": ("MAY 7, 2031", None), "ofs_amount_cr": ("100.00", "10.000"), "ofs_shares": ("1,000,000", "1000000"),
        "fresh_issue_shares": ("2,000.000", "2000000"), "total_offer_shares": ("3,000,000", "3000000"), "post_issue_total_shares": ("12,000,000", "12000000")}


@pytest.mark.parametrize("old, new, gone", [
    ("TO100PER", "TO3100PER", "price_band_cap"),                 # rupee sign read as a digit
    ("3,000,000 300.00", "3,000,000 290.00", "total_offer_shares"),  # shares x price no longer gives the amount
    ("1,000,000 100.00 Total", "1,000,00 100.00 Total", "fresh_issue_shares"),  # a lost digit breaks the sum
    ("PRICEBAND:95TO100", "PRICEBANDTOBEANNOUNCED", "price_band_floor"),
])
def test_price_advertisement_rejects_misread_rows(old, new, gone):
    assert old in AD and gone not in got(price_ad_terms(AD.replace(old, new)))


def test_anchor_letter_without_spaces():
    text = ("havefinalized allocationof10,00,000EquityShares,toAnchorInvestors atAnchorInvestorAllocation Priceof90perEquityShare(including "
            f"premium). 5,00,000EquityShares(i.e.,50.00%of thetotalallocationtoAnchorInvestors)wereallocatedto2domesticmutualfunds,whichhaveappliedthroughatotalof3schemes. {GRID_MARK} Total | 10,00,000 | 100.00 | 9,00,00,000")
    f = got(anchor_letter_terms(text))
    assert (f["anchor_total_shares"][3], f["anchor_issue_price"][3], f["anchor_scheme_count"][3], Decimal(f["anchor_amount_inr"][3])) == ("1000000", "90", "3", Decimal(9))
    assert not got(anchor_letter_terms("Total | 5,00,000 | 50.00 | 4,50,00,000"))  # a mutual-fund sub-total


@pytest.mark.parametrize("text", [
    "The Total 1,000 2,000 2.00 rose.",                                                              # no bid table
    "Demand Schedule Total 1,00,000 50,000 0.75",                                                     # not bid / offered
    "Demand Schedule Total 0 0 0.00",
    "Demand Schedule Non Institutional Investors(Bid amount of more than Ten Lakh Rupees) 1,000 2,000 2.00",  # a sub-row
])
def test_subscription_false_triggers(text):
    assert not list(subscription_terms(text))


def test_zero_demand_is_a_real_zero():
    assert got(subscription_terms("Demand Schedule Total 1,00,000 0 0.00"))["total_subscription_times"][3] == "0.00"


def test_rating_release_takes_the_new_rating():
    f = got(rating_terms("Agency has upgraded bank loan facilities from ‘IND BBB/Negative’ to ‘IND A-’/Stable"))
    assert f["credit_rating_grade"][1] == "IND A-" and "Stable" in f["credit_rating_agency_outlook"][1]
    assert not got(rating_terms("Sectors rated A or higher remain stable; the outlook is Positive"))


# ---------------------------------------------------------------------------------------------------- prospectus
def test_offer_document_sentences():
    text = COVER + ("The face value of the Equity Shares is ₹5 each. TYPE OF OFFER FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE ELIGIBILITY "
                    "Fresh Issue and Offer for Sale Up to [●] Equity Shares of face value of ₹5 each aggregating up to ₹ 200.00 million Up to 1,000,000 Equity Shares")
    f = got(offer_document_terms(text, 1))
    assert (f["issuer_legal_name"][1], f["cin_number"][1], f["face_value_per_share"][3], f["ofs_shares"][3], Decimal(f["fresh_issue_amount_cr"][3])) == (
        "ALPHA PUMPS LIMITED", "U29100MH2001PLC123456", "5", "1000000", Decimal(20))
    assert "fresh_issue_shares" not in f  # "[●]" is not a number
    text = ("The book running lead managers to the Offer, namely, One Capital Limited (formerly One Capital Private Limited) and Two Advisors Limited "
            "Broker Centres Centres notified. “Registrar to the Offer” or “Registrar” Three Intime Private Limited Resident Indian "
            "Promoters of our Company namely, A. Rao and B. Sen. For details, see page 3. The amount for general corporate purposes and unidentified "
            "acquisitions shall not exceed 35% of the Gross Proceeds, of which general corporate purposes shall not exceed 25% of the Gross Proceeds.")
    f = got(offer_document_terms(text, 9))
    assert f["brlm_names"][1] == "One Capital Limited (formerly One Capital Private Limited) and Two Advisors Limited"
    assert f["registrar_name"][1] == "Three Intime Private Limited" and f["promoters_list"][1] == "A. Rao and B. Sen"
    assert f["general_corporate_purpose_pct"][1] == "not exceed 25% of the Gross Proceeds" and f["general_corporate_purpose_pct"][3] == "25"


def test_yearly_ratios_skip_interim_average_and_placeholder_rows():
    text = ("Restated Consolidated Financial Information Basic EPS (in ₹) Diluted EPS (in ₹) Weight March 31, 2031 (3.40) (3.40) 3 March 31, 2030 3.47 3.40 2 "
            "Weighted Average 3.19 3.19 Three months ended June 30, 2031* 1.46 1.46 RoNW (%) Weight March 31, 2031 16.61 3 March 31, 2030 9.70% 2 Weighted Average 14.0 "
            "Net Asset Value per Equity Share (₹) As on June 30, 2031 23.97 As on March 31, 2031* 22.55 After the Offer At the Floor Price [●]")
    f = {(i[0], i[4]): (i[3], i[5]) for i in yearly_ratio_terms(text)}
    assert f[("eps_basic_or_diluted", "FY31")] == ("-3.40", "CONSOLIDATED") and f[("diluted_eps", "FY30")][0] == "3.40"
    assert f[("roe_ronw_pct", "FY30")][0] == "9.70" and f[("nav_per_share", "FY31")][0] == "22.55"
    assert {p for _, p in f} == {"FY31", "FY30"}


def test_peers_follow_their_headings_over_a_page_break():
    head = ["Name of the Company", "Consolidated/ Standalone", "Face", "P/E", "EPS (Basic)", "RoNW (%)", "NAV (₹ per share)"]
    state = TableState(issuer="ALPHA PUMPS LIMITED")
    p1 = [[head, ["", "", "value", "", "", "", ""], ["Alpha Pumps Limited*", "Consolidated", "5^", "N.A.", "3.40", "16.61%", "22.55"]]]
    p2 = [[["Beta Pumps Limited", "Consolidated", "1", "62.30", "14.64", "15.04%", "104.95"], ["Gamma Flow Limited", "Standalone", "2", "N.A.", "-1.00", "(4.00)%", "9.95"],
           ["Average of Listed Peers", "46.05"]]]
    items = [*state.scan("", p1, 10), *state.scan("closing market price of the equity shares, as on May 1, 2031, on NSE", p2, 11), *state.scan("", p1 + p2, 40)]
    f = got(items)
    assert [v[1] for k, v in f.items() if k[0] == "peer_company_names"] == ["Beta Pumps Limited", "Gamma Flow Limited"]
    assert f[("peer_pe_ratio", "PEER_0001")][3] == "62.30"
    assert (f[("peer_pe_ratio", "PEER_0002")][1], f[("peer_pe_ratio", "PEER_0002")][3]) == ("N.A.", None)  # as printed, never a number
    assert f[("peer_ronw_pct", "PEER_0002")][3] == "-4.00" and f["peer_snapshot_timestamp"][1] == "May 1, 2031"


def test_objects_keep_numbered_items_and_skip_parts_and_undecided_amounts():
    table = [["S. No.", "Particulars", "Total estimated amount (in ₹ million)"], ["1.", "New plant at Pune", "600.00"], ["", "Of which:", ""], ["a.", "Building", "200.00"],
             ["2.", "Repayment of borrowings", "293.50"], ["3.", "General corporate purposes(1)", "[●]"], ["Total", "[●]"]]
    state = TableState()
    f = got([*state.scan("Utilization of Net Proceeds", [table], 20), *state.scan("Utilization of Net Proceeds", [table], 21)])
    assert [v[1] for k, v in f.items() if k[0] == "object_line_items"] == ["New plant at Pune", "Repayment of borrowings", "General corporate purposes"]
    assert [Decimal(v[3]) for k, v in f.items() if k[0] == "object_amounts_inr"] == [Decimal(60), Decimal("29.35")]
    assert not list(TableState().scan("Our customers", [table], 5))


def test_contingent_total_must_add_up():
    text = "SUMMARY OF CONTINGENT LIABILITIES as at June 30, 2031 (in ₹ million)"
    table = [["Particulars", "Amount"], ["Guarantees", "30.00"], ["Tax demands", "3.50"], ["Service tax", "-"], ["Total", "33.50"]]
    assert Decimal(got(contingent_total(text, [table]))["contingent_liabilities_cr"][3]) == Decimal("3.35")
    table[1][1] = "31.00"
    assert not list(contingent_total(text, [table]))


# ---------------------------------------------------------------------------------------------------- basis, units, guards
def test_basis_comes_from_the_document_only_when_there_is_one():
    page = SimpleNamespace(pdf_page_index=7)
    text = ("Annexure I - Restated Consolidated Summary Statement of Assets and Liabilities\nAnnexure II Restated Consolidated Statement of Profit and Loss\n"
            "RESTATED CONSOLIDATED STATEMENT OF CASH FLOWS\n")
    assert only_restated_basis([(page, text)]) == ("CONSOLIDATED", 7)
    assert only_restated_basis([(page, re.sub("consolidated", "Stand-alone", text, flags=re.I))]) == ("STANDALONE", 7)
    for other in ("Restated Standalone Financial Information", "Restated Stand-alone Financial Statements", "restated stand alone\nstatement",
                  "the Standalone Restated Financial Statements", "Restated Unconsolidated Balance Sheet"):
        assert only_restated_basis([(page, text), (page, other)]) is None, other
    # References in running text, or one statement titled many times, are not a set of statements.
    assert only_restated_basis([(page, "See Restated Consolidated Financial Statements. " * 40)]) is None
    assert only_restated_basis([(page, "Restated Consolidated Statement of Profit and Loss\n" * 40)]) is None
    assert only_restated_basis([(page, "Restated Consolidated Balance Sheet\nRestated Consolidated Statement of Assets and Liabilities\n"
                                       "Restated Consolidated Cash Flows\n")]) is None


def cand(value, doc, **kw):
    base = dict(field_name="ebitda", domain="financials_kpis", sot_domain="x", is_mandatory=True, missing_severity="CRITICAL", doc_id=doc, doc_name=doc, doc_type="RHP",
                source_tier=1, confidentiality="PUBLIC_FILING", page_id="p", pdf_page_index=1, printed_page_label=None, section_ref=None, raw_value=value, raw_unit="INR_CRORE",
                norm_dec=value, norm_unit="INR_CRORE", period="FY31", acct_basis="NOT_APPLICABLE", verbatim_quote=value, extraction_method="RESTATED_TABLE_GEOMETRY",
                confidence=0.9, confidence_basis="")
    return CandidateObservation(**{**base, **kw})


def test_an_inferred_basis_does_not_hide_a_conflict_with_another_document():
    decisions, _ = reconcile_candidates([cand("50", "rhp", acct_basis="CONSOLIDATED", basis_inferred=True), cand("40", "rating", doc_type="RATING_RATIONALE", source_tier=2)],
                                        [], 0.5, Decimal("0.05"))
    assert [d.val_status for d in decisions] == ["CONFLICTING"]


def test_printed_unit_and_label_guards():
    assert (_printed_unit("2,500.00", "250.000", "INR_CRORE"), _printed_unit("462.17", "4.6217", "INR_CRORE"), _printed_unit("5", "5", "INR_CRORE")) == ("INR_MILLION", "INR_LAKH", "INR_CRORE")
    c = lambda **k: SimpleNamespace(**{**dict(domain="offer_terms", period="IPO_OFFER", doc_type="RHP", extraction_method="PDFPLUMBER_TABLE", norm_unit="TEXT", verbatim_quote=""), **k})  # noqa: E731
    assert not _valid_label_value(c(field_name="lot_size_shares", raw_value="2", norm_unit="SHARES", verbatim_quote="Bid Lot | [●] Equity Shares of face value of ₹2 each"))
    assert not _valid_label_value(c(field_name="credit_rating_agency_outlook", raw_value="Instrument | Credit Ratings | Date"))
    assert _valid_label_value(c(field_name="credit_rating_agency_outlook", raw_value="Stable"))
    assert not _valid_label_value(c(field_name="promoters_list", raw_value="A. Rao, one of our Promoters, is a director of Beta"))
    assert not _valid_label_value(c(field_name="registered_office", raw_value="For administrative convenience"))


def test_first_time_adoption_columns_are_not_years():
    assert is_gaap_reconciliation("Reconciliation between previous GAAP and Ind AS Previous GAAP* Adjustments Ind AS")
    assert not is_gaap_reconciliation("Restated Consolidated Balance Sheet As at March 31, 2031 Total equity 1,000.00")
