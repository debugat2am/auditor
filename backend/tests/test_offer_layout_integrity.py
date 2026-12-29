"""Subscription tables, offer size, cover wording and ratings: what is read, and what must stay empty or held. Invented figures only."""
from __future__ import annotations

from decimal import Decimal
from itertools import permutations

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.db.models import Deal, ExtractedField
from app.services.conflict_detector import SUGGESTION, CandidateObservation, settle_held
from app.services.evidence_service import traceability_audit
from app.services.filing_layouts import (
    Held,
    Squashed,
    _market_cap_count,
    _offer_size_at_cap,
    anchor_letter_terms,
    offer_document_terms,
    rating_terms,
    subscription_terms,
    times_agree,
)
from app.services.filing_terms import demand_schedule_terms
from tests.test_committee_metrics import Pack, _add, _correct
from tests.test_decision_integrity import _seed
from tests.test_finale_features import workspace  # noqa: F401
from tests.test_phase2_rhp_robustness import _make_isolated_client


def got(rows):
    return {name: (raw, norm) for name, raw, _quote, norm, *_ in rows}


# ------------------------------------------------------------------------------------------------ subscription
HEAD = "Category No.of shares offered/reserved No. of shares bid for No. of times of total meant for the category "
ROWS = ("Qualified Institutional Buyers(QIBs) 10,00,000 15,00,000 1.50 Non Institutional Investors(NIIs) 4,00,000 2,00,000 0.50 "
        "Retail Individual Investors(RIIs) 6,00,000 9,00,000 1.50 Total 20,00,000 26,00,000 1.30 ")
STAMP = "Updated as on 03-Dec-2031 17:00:00 hrs"
ALL = {"qib_subscription_times": "1.50", "nii_subscription_times": "0.50", "rii_subscription_times": "1.50", "total_subscription_times": "1.30"}


def times(text):
    return {k: raw for k, (raw, _n) in got(subscription_terms(text)).items() if k != "subscription_timestamp"}


def test_a_bid_table_is_known_by_its_headings():
    assert times(HEAD + ROWS + STAMP) == ALL
    assert got(subscription_terms(HEAD + ROWS + STAMP))["subscription_timestamp"][0].startswith("03-Dec-2031")


@pytest.mark.parametrize("text", [
    ROWS,                                                                                          # no headings at all
    "Category No. of shares bid for No. of shares offered/reserved No. of times of total " + ROWS,  # bid printed before offered
    "Category No. of shares offered/reserved No. of applications " + ROWS,
])
def test_without_the_headings_in_order_nothing_is_read(text):
    assert times(text) == {}


@pytest.mark.parametrize("offered, bid, printed, ok", [
    ("1000", "1004", "1.01", False), ("1000", "1004", "1.00", True), ("1000", "1006", "1.01", True), ("1000", "1006", "1.00", True),  # cut off
    ("1000", "1005", "1.01", True), ("1000", "996", "0.99", True), ("1000", "996", "1.00", True), ("1000", "996", "1.01", False),
    ("3", "10", "3", True), ("3", "10", "3.3", True), ("3", "10", "3.4", False), ("0", "10", "0.00", False), ("10", "0", "0.00", True)])
def test_the_multiple_must_agree_as_printed(offered, bid, printed, ok):
    assert times_agree(Decimal(offered), Decimal(bid), printed) is ok


def test_swapped_columns_and_unrelated_totals_are_refused():
    assert "qib_subscription_times" not in times(HEAD + "Qualified Institutional Buyers(QIBs) 15,00,000 10,00,000 1.50 Total 20,00,000 26,00,000 1.30")
    # An employee table's own total is smaller than the categories above it.
    assert times(HEAD + ROWS.replace("Total 20,00,000 26,00,000 1.30", "Total 50,000 1,00,000 2.00")) == {k: v for k, v in ALL.items() if k[:5] != "total"}
    assert times(HEAD + ROWS.replace("Total", "Total 50,000 1,00,000 2.00 Total")) == ALL


def test_total_cannot_be_less_than_its_separate_categories():
    """Reproduced by the reviewer: the three categories have 20,00,000 shares on offer and 26,00,000 bids."""
    without = {k: v for k, v in ALL.items() if k != "total_subscription_times"}
    for total in ("15,00,000 15,00,000 1.00", "15,00,000 26,00,000 1.73", "20,00,000 25,00,000 1.25"):
        assert times(HEAD + ROWS.replace("20,00,000 26,00,000 1.30", total) + STAMP) == without
    # A larger total holds a group that is not one of the three. A table with one category proves less, but not nothing.
    assert times(HEAD + ROWS.replace("20,00,000 26,00,000 1.30", "21,00,000 27,30,000 1.30"))["total_subscription_times"] == "1.30"
    one = "Qualified Institutional Buyers(QIBs) 10,00,000 15,00,000 1.50 Total "
    assert times(HEAD + one + "20,00,000 26,00,000 1.30")["total_subscription_times"] == "1.30"
    assert "total_subscription_times" not in times(HEAD + one + "9,00,000 18,00,000 2.00")
    # A sub-row of a category is not counted a second time.
    nested = ROWS.replace("Retail", "Non Institutional Investors(Bid amount of more than Ten Lakh Rupees) 3,00,000 1,50,000 0.50 Retail")
    assert times(HEAD + nested) == ALL


def test_two_update_times_are_two_snapshots():
    other = STAMP.replace("17:00:00", "12:00:00")
    assert not list(subscription_terms(HEAD + ROWS + STAMP + " " + other))
    assert times(HEAD + ROWS + STAMP + " " + STAMP) == ALL
    page = "Demand Schedule Last updated on 03 Dec 2031 | 05:00:00 PM " + ROWS.replace("s(", "s (")
    assert got(demand_schedule_terms(page))["total_subscription_times"][0] == "1.30"
    assert not list(demand_schedule_terms(page + "Last updated on 02 Dec 2031 | 05:00:00 PM"))


# ------------------------------------------------------------------------------------------------ offer size
CAP = Decimal(100)
FRESH, SALE, TOTAL = "Fresh Issue 2,105,263 200.00 2,000,000 200.00", "Offer For Sale 1,000,000 95.00 1,000,000 100.00", "Total Offer Size 3,105,263 295.00 3,000,000 300.00"
# 100,000 employee shares at 10 rupees less: one million rupees below shares x price.
LESS = (FRESH.replace("2,000,000 200.00", "2,000,000 199.00"), SALE, TOTAL.replace("3,000,000 300.00", "3,000,000 299.00"))
MCAP = "Post-Offer Market Capitalization 12,105,263 1,150.00 12,000,000 1,200.00"


def size(*rows):
    return {name: (raw, norm, isinstance(raw, Held)) for name, raw, _q, norm, *_ in _offer_size_at_cap(Squashed(" ".join(rows)), CAP)}


def counts(*rows):
    return {k: (norm, held) for k, (_r, norm, held) in size(*rows).items() if k.endswith("_shares")}


def test_all_three_counts_are_read():
    assert counts(FRESH, SALE, TOTAL) == {"fresh_issue_shares": ("2000000", False), "ofs_shares": ("1000000", False), "total_offer_shares": ("3000000", False)}


@pytest.mark.parametrize("mark", ["*", "^", "#", "*#"])
def test_a_footnote_mark_after_a_count_does_not_break_the_row(mark):
    assert len(counts(FRESH.replace("2,000,000 ", f"2,000,000{mark} "), SALE, TOTAL)) == 3


@pytest.mark.parametrize("rows", [
    (FRESH, SALE, TOTAL.replace("3,000,000", "3,000,010")),                                     # the counts do not add up
    (FRESH, SALE, TOTAL.replace("300.00", "290.00")),                                           # the money does not add up
    (FRESH, SALE), (FRESH, TOTAL),                                                              # a part is missing, never taken as zero
    (FRESH, "Offer For Sale [●] [●] [●] [●]", TOTAL),
    (FRESH.replace("2,000,000 200.00", "2,000,000 190.00"), SALE, TOTAL.replace("300.00", "290.00")),  # far more than a discount
    (FRESH.replace("2,000,000 200.00", "2,000,000 201.00"), SALE, TOTAL.replace("300.00", "301.00")),  # more money than shares x price
])
def test_rows_that_do_not_reconcile_give_no_fresh_or_total_count(rows):
    assert not {"fresh_issue_shares", "total_offer_shares"} & set(counts(*rows))


def test_an_unexplained_difference_holds_only_its_own_counts():
    assert counts(*LESS) == {"fresh_issue_shares": ("2000000", True), "ofs_shares": ("1000000", False), "total_offer_shares": ("3000000", True)}


def test_the_market_cap_row_is_kept_for_review_and_never_firm():
    for text in (MCAP, MCAP.replace("Capitalization", "Capitalization of our Company"), MCAP.replace("Capitalization", "Capitalisation of the Company")):
        assert "post_issue_total_shares" not in size(text)
        (row,) = _market_cap_count(Squashed(text), CAP)
        assert row[0] == "post_issue_total_shares" and isinstance(row[1], Held) and row[3] == "12000000"
    assert not list(_market_cap_count(Squashed(MCAP.replace("1,200.00", "1,300.00")), CAP))


def candidate(name, value, raw=None, doc="ad", page=1, quote=""):
    held = raw if isinstance(raw, Held) else None
    return CandidateObservation(
        field_name=name, domain="offer_terms", sot_domain="offer", is_mandatory=True, missing_severity="CRITICAL", doc_id=doc, doc_name=f"{doc}.pdf",
        doc_type="PRICE_BAND_AD", source_tier=2, confidentiality="PUBLIC", page_id=f"{doc}-{page}", pdf_page_index=page, printed_page_label=None,
        section_ref=None, raw_value=str(raw or value), raw_unit="SHARES", norm_dec=str(value), norm_unit="SHARES", period="IPO_OFFER",
        acct_basis="NOT_APPLICABLE", verbatim_quote=quote or f"{value} Equity Shares outstanding prior to the Offer", extraction_method=SUGGESTION if held else "FILING_TERMS",
        confidence=0.5 if held else 0.95, confidence_basis="", review_reason=held.why if held else "", held=held)


def ad(*rows):
    sq = Squashed(" ".join(rows))
    return [candidate(name, norm, raw) for name, raw, _q, norm, *_ in (*_offer_size_at_cap(sq, CAP), *_market_cap_count(sq, CAP))]


def settled(candidates, name):
    (c,) = [c for c in settle_held(candidates) if c.field_name == name]
    return c


def test_a_printed_discount_must_explain_the_whole_difference():
    discount, reserved = candidate("employee_discount_per_share", 10, doc="exchange"), candidate("employee_reserved_shares", 100_000, doc="exchange")
    c = settled([*ad(*LESS), discount, reserved], "total_offer_shares")
    assert c.held is None and c.review_reason == "" and c.extraction_method == "FILING_TERMS" and "exchange.pdf" in c.confidence_basis
    assert {s["doc_id"] for s in c.corroborating} == {"exchange"}
    # The reservation can be printed as an amount instead: nine million rupees at 90 rupees a share.
    amount = "Employee Reservation Portion of Equity Shares aggregating up to ₹9.00 million"
    assert settled([*ad(*LESS, amount), discount], "fresh_issue_shares").held is None
    for others in ([], [discount], [reserved], [candidate("employee_discount_per_share", 5), reserved], [discount, candidate("employee_reserved_shares", 60_000)],
                   [discount, candidate("employee_discount_per_share", 12, doc="other"), reserved]):
        assert settled([*ad(*LESS), *others], "total_offer_shares").held is not None


def test_only_an_exact_opening_count_plus_the_fresh_issue_releases_the_post_offer_count():
    rows = ad(FRESH, SALE, TOTAL, MCAP)
    opening = candidate("pre_post_issue_share_count", 10_000_000, doc="rhp")
    c = settled([*rows, opening], "post_issue_total_shares")
    assert c.held is None and "opening count" in c.confidence_basis and {s["doc_id"] for s in c.corroborating} == {"rhp", "ad"}
    for others in ([], [candidate("pre_post_issue_share_count", 9_990_000, doc="rhp")],
                   [candidate("pre_post_issue_share_count", 9_000_000, doc="rhp")],      # only right if the sale were added again
                   [opening, candidate("pre_post_issue_share_count", 9_000_000, doc="other")]):
        assert settled([*ad(FRESH, SALE, TOTAL, MCAP), *others], "post_issue_total_shares").held is not None
    # The opening count must be stated for the offer, and without shares that may still be converted or issued.
    for quote in ("10,000,000 Equity Shares as on March 31, 2031", "10,000,000 Equity Shares outstanding prior to the Offer, upon conversion of the CCPS",
                  "10,000,000 Equity Shares outstanding prior to the Offer on a fully diluted basis"):
        unclear = candidate("pre_post_issue_share_count", 10_000_000, doc="rhp", quote=quote)
        assert settled([*ad(FRESH, SALE, TOTAL, MCAP), unclear], "post_issue_total_shares").held is not None
    # A fresh issue that is itself held proves nothing.
    assert settled([*ad(*LESS, MCAP), opening], "post_issue_total_shares").held is not None


def test_equal_openings_with_different_bases_do_not_depend_on_order():
    """Reproduced by the reviewer: the same evidence released the count in one order and held it in the other."""
    from itertools import permutations
    name, quote = "pre_post_issue_share_count", "10,000,000 Equity Shares outstanding prior to the Offer"
    clean, again = candidate(name, 10_000_000, doc="rhp", quote=quote), candidate(name, 10_000_000, doc="rhp", page=5, quote=quote)
    converted = candidate(name, 10_000_000, doc="annex", quote=quote + " upon conversion of the CCPS")
    historic = candidate(name, 10_000_000, doc="rhp", page=9, quote="10,000,000 Equity Shares as at March 31, 2031")
    for openings, released in (((clean, converted), False), ((clean, again), True), ((clean, historic), True), ((historic,), False), ((clean, again, converted), False)):
        for order in permutations(openings):
            c = settled([*ad(FRESH, SALE, TOTAL, MCAP), *order], "post_issue_total_shares")
            assert (c.held is None) is released
            assert not released or "PDF p.1)" in c.confidence_basis  # the same source is named in every order
    # An undisputed stated count needs no opening count.
    stated = candidate("post_issue_total_shares", 12_000_000, doc="rhp", page=9)
    assert settled([*ad(MCAP), converted, stated], "post_issue_total_shares") is stated


@pytest.mark.parametrize("doc", ["aaa", "zzz"])
@pytest.mark.parametrize("clean_quote, clean_count", [("9,000,000 shares outstanding before the offer", 9_000_000), ("10,000,000 shares outstanding", 10_000_000)])
def test_an_unconfirmed_opening_count_never_proves_the_total(doc, clean_quote, clean_count):
    name = "pre_post_issue_share_count"
    for reverse in (False, True):
        clean, maybe = candidate(name, clean_count, doc="clean", quote=clean_quote), candidate(name, 10_000_000, doc=doc, quote="10,000,000 shares outstanding before the offer")
        maybe.review_reason, maybe.extraction_method = "unconfirmed", SUGGESTION
        rows = [clean, maybe]
        assert settled([*ad(FRESH, SALE, TOTAL, MCAP), *(rows[::-1] if reverse else rows)], "post_issue_total_shares").held is not None


def test_a_stated_count_is_used_and_the_held_one_only_supports_it():
    stated = candidate("post_issue_total_shares", 12_000_000, doc="rhp", page=9)
    c = settled([*ad(MCAP), stated], "post_issue_total_shares")
    assert c is stated and [s["doc_id"] for s in c.corroborating] == ["ad"]
    differs = [*ad(MCAP), candidate("post_issue_total_shares", 12_500_000, doc="rhp")]
    assert len([c for c in settle_held(differs) if c.field_name == "post_issue_total_shares"]) == 2  # both remain, for the conflict check


RULES = ("PC-02", "PC-04", "PC-05")


def test_a_held_count_reaches_no_policy_check_or_workbook_formula(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    with sessions() as db:
        db.query(ExtractedField).filter_by(deal_id=deal_id, field_name="post_issue_total_shares").delete()
        db.commit()
    fid = _add(sessions, deal_id, "post_issue_total_shares", "250000000", "SHARES", status="NEEDS_REVIEW", method=SUGGESTION)

    def tests(client):
        return {t["rule_id"]: t for t in client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()["compliance_tests"]}

    with TestClient(app, headers=reviewer_headers) as client:
        before = tests(client)
        assert {before[r]["status_4state"] for r in RULES} == {"MANUAL_REVIEW"} and "held until a reviewer" in before["PC-02"]["explanation"]
        pack = Pack(client, deal_id)
        assert pack.values["02_Valuation_&_Peers"]["C6"].value in (None, "")
        assert not isinstance(pack.values["02_Valuation_&_Peers"]["C11"].value, (int, float))
        shown = [row for table in pack.doc.tables for row in table.rows if row.cells[0].text == "Post-Issue Total Shares"]
        assert shown and all("UNCONFIRMED" in row.cells[1].text for row in shown) and "25,00,00,000" not in pack.note["Post-Issue Total Shares"]
        _correct(client, deal_id, fid, "250000000", "SHARES")
        assert tests(client)["PC-02"]["status_4state"] in {"PASS", "FAIL", "CONDITIONAL"}
        assert Pack(client, deal_id).values["02_Valuation_&_Peers"]["C6"].value == 250_000_000


# ------------------------------------------------------------------------------------------------ cover, letter, ratings
COVER = "RED HERRING PROSPECTUS Dated: May 2, 2031 ALPHA PUMPS LIMITED CORPORATE IDENTITY NUMBER: U29100MH2001PLC123456 "
TABLE = ("TYPE FRESH ISSUE SIZE OFFER FOR SALE SIZE TOTAL OFFER SIZE ELIGIBILITY Fresh Issue and Offer for Sale "
         "Up to [●] Equity Shares of face value of ₹5 each aggregating up to ₹ 200.00 million Up to 1,000,000 Equity Shares of face value of ₹5 each")


def cover(text):
    return {k: raw for k, (raw, _n) in got(offer_document_terms(text, 1)).items()}


def test_cover_wording_variants():
    for text in (COVER, COVER.replace("IDENTITY", "IDENTIFICATION"), COVER.replace("CORPORATE IDENTITY NUMBER", "Corporate Identification Number")):
        assert cover(text) == {"issuer_legal_name": "ALPHA PUMPS LIMITED", "cin_number": "U29100MH2001PLC123456"}
    assert cover(COVER.replace("CORPORATE IDENTITY NUMBER", "TAX IDENTIFICATION NUMBER")) == {}
    assert cover(COVER.replace("U29100MH2001PLC123456", "29100MH2001")) == {}


@pytest.mark.parametrize("change", [
    {}, {"FRESH ISSUE SIZE": "FRESH ISSUE SIZE*", "TOTAL OFFER SIZE": "TOTAL OFFER SIZE ^#"}, {"Up to ": ""}, {"1,000,000": "1,000,000^"}])
def test_the_cover_table_survives_marks_and_missing_words(change):
    text = TABLE
    for old, new in change.items():
        text = text.replace(old, new)
    assert cover(text) == {"issue_mode": "Fresh Issue and Offer for Sale", "ofs_shares": "1,000,000", "fresh_issue_amount_cr": "200.00"}


def test_an_undecided_sale_count_is_not_a_number():
    found = got(offer_document_terms(TABLE.replace("Up to 1,000,000", "[●]"), 1))
    assert set(found) == {"issue_mode", "fresh_issue_amount_cr"} and Decimal(found["fresh_issue_amount_cr"][1]) == 20
    assert cover(TABLE.replace("FRESH ISSUE SIZE ", "")) == {}  # not the cover table


def test_the_letters_total_row_in_capitals():
    row = "TOTAL | 10,00,000 | 100.00 | 9,00,00,000"
    assert got(anchor_letter_terms(row))["anchor_total_shares"][1] == "1000000"
    assert not got(anchor_letter_terms(row.replace("100.00", "50.00"))) and not got(anchor_letter_terms("SUBTOTAL OF | 10,00,000 | 100.00 | 9,00,00,000"))


def rated(text):
    out = {}
    for name, raw, quote, *_ in rating_terms(text):
        out.setdefault(name, []).append((raw, quote, isinstance(raw, Held)))
    return out


@pytest.mark.parametrize("text, grade, outlook, scope", [
    ("Long-term Bank Facilities 500.00 CARE AA-; Stable Revised from CARE A+; Positive", "CARE AA-", "CARE; Stable", "Bank Facilities"),
    ("Bank loan facilities rated [ICRA]A+ (Stable)", "[ICRA]A+", "ICRA; Stable", "Bank loan facilities"),
    ("Agency has upgraded bank loan facilities from ‘IND BBB/Negative’ to ‘IND A-’/Stable", "IND A-", "IND; Stable", "bank loan facilities"),
    ("Previous rating: CARE BBB/Negative Current rating: CARE A/Stable on bank loan facilities", "CARE A", "CARE; Stable", "bank loan facilities"),
    ("Bank facilities CARE A/Stable\nRating History\nCARE BBB/Negative 2029", "CARE A", "CARE; Stable", "Bank facilities"),
    ("Bank facilities CARE A/Stable. Debentures CARE BBB/Stable; Withdrawn", "CARE A", "CARE; Stable", "Bank facilities"),
    ("Bank facilities 10.00 Non-convertible debentures 20.00 CARE A/Stable", "CARE A", "CARE; Stable", None),  # another scope is nearer
    ("Bank facilities: CARE A/Stable. Term loan: CARE A/Stable", "CARE A", "CARE; Stable", "Bank facilities"),
    ("Bank facilities CARE BBB+/Stable. It buys from Beta Tools Limited (rated CARE A/Stable) and Gamma Gears Ltd (rated CARE AA/Stable)", "CARE BBB+",
     "CARE; Stable", "Bank facilities"),
    ("Issuer Long Term Rating: XYZ bbb-/Stable", "XYZ bbb-", "XYZ; Stable", "Issuer Long Term Rating"),
])
def test_grade_outlook_and_scope_come_from_the_current_rating(text, grade, outlook, scope):
    f = rated(text)
    assert {k: [row[0] for row in rows] for k, rows in f.items()} == {
        "credit_rating_grade": [grade], "credit_rating_agency_outlook": [outlook], **({"rating_scope": [scope]} if scope else {})}
    assert not f["credit_rating_grade"][0][2] and grade in f["credit_rating_agency_outlook"][0][1]  # the whole rating is quoted


@pytest.mark.parametrize("copy", ["CARE BB + /Stable", "CARE BB +/ STABLE", "CARE A1+", "CARE Limited", "CARE BB+ (Reaffirmed)", "CARE BB+/CARE A2"])
def test_a_loosely_spaced_copy_of_the_line_is_not_a_second_rating(copy):
    f = rated(f"Issuer Long Term Rating: CARE BB+/Stable\nIssuer Long Term Rating: {copy}")
    assert [row[0] for row in f["credit_rating_grade"]] == ["CARE BB+"]


HISTORY_TABLE = ("Rating History\nInstrument Type\nCurrent Rating/Outlook\nHistorical Rating/Outlook\n4 June 2030\n2 July 2029\nBank loan facilities\n"
                 "CARE A/ Stable\nCARE BBB+/ Negative\nCARE BBB/ Stable")


@pytest.mark.parametrize("line, outlook", [
    ("Issuer Rating: BBB-/Stable", "Stable"), ("Issuer Rating: AA/Stable", "Stable"), ("Issuer Rating: BB+/Stable", "Stable"), ("Issuer Rating: AAA/Stable", "Stable"),
    ("Issuer Rating: D/Negative", "Negative"), ("Issuer Rating: [ICRA]AA-/Stable", "ICRA; Stable"), ("Issuer Rating: ICRA AA-/Stable", "ICRA; Stable"),
    ("Issuer Rating: CARE BBB-/Stable", "CARE; Stable"), ("Issuer Rating: Crisil A/Stable", "Crisil; Stable"),
])
def test_a_bare_grade_never_gives_an_agency(line, outlook):
    rows = {r[0]: r[1] for r in rating_terms(line)}
    assert rows["credit_rating_agency_outlook"] == outlook
    assert rows["credit_rating_grade"] == line.split(": ")[1].split("/")[0]


def test_a_column_title_in_a_history_table_does_not_start_a_current_section():
    assert all(held for _raw, _quote, held in rated(HISTORY_TABLE)["credit_rating_grade"])
    after = rated(HISTORY_TABLE + "\nIssuer Long Term Rating: CARE BB+/Stable")  # a labelled line still counts
    assert [row[0] for row in after["credit_rating_grade"]] == ["CARE BB+"]
    section = rated("Rating History\nCARE A/Stable\nCurrent Ratings\nBank facilities CARE BB+/Stable")
    assert [row[0] for row in section["credit_rating_grade"]] == ["CARE BB+"] and not section["credit_rating_grade"][0][2]


def test_an_earlier_rating_alone_is_held():
    f = rated("Rating History\nIssuer Long Term Rating: CARE A/Stable")
    assert all(rows[0][2] for rows in rated("Its supplier Beta Tools Limited (rated CARE A/Stable) is well known").values())
    assert f["credit_rating_grade"][0][2] and f["credit_rating_agency_outlook"][0][2] and "rating_scope" not in f
    # A sentence about the history is not a heading, so the rating after it still counts.
    assert not rated("The rating history is annexed to this release and forms part of it.\nBank facilities CARE A/Stable")["credit_rating_grade"][0][2]


def _rating_case(client, pages, name="rating.pdf"):
    deal_id = client.post("/api/cases", json=dict(
        issuer_name="Synthetic Rating Test Ltd (DEMO)", segment="MAINBOARD", offer_type="MIXED",
        appraisal_as_of_date="2031-05-02", prepared_by="analyst_test", is_synthetic_demo=True)).json()["deal_id"]
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        for n, row in enumerate(text.split("\n")):
            page.insert_text((60, 60 + 20 * n), row)
    up = client.post(f"/api/cases/{deal_id}/documents", files={"file": (name, doc.tobytes(), "application/pdf")},
                     data={"doc_type": "RATING_RATIONALE", "confidentiality": "PUBLIC_FILING", "is_synthetic_doc": "true"})
    assert up.status_code == 201, up.text
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
    fields = {f["field_name"]: f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["raw_value"]}
    return deal_id, fields


def _pc01(client, deal_id):
    return next(t for t in client.get(f"/api/cases/{deal_id}/phase3").json()["compliance_tests"] if t["rule_id"] == "PC-01")["status_4state"]


def issuer(grade, outlook="Stable", agency="CARE"):
    return f"Issuer Long Term Rating: {agency} {grade}/{outlook}"


@pytest.mark.parametrize("first, second, verdict", [
    (issuer("BBB-"), issuer("BB+"), "MANUAL_REVIEW"), (issuer("A"), issuer("BB+"), "MANUAL_REVIEW"), (issuer("AA"), issuer("A"), "MANUAL_REVIEW"),
    (issuer("A"), issuer("A"), "PASS"), (issuer("BB+"), issuer("BB+"), "FAIL"),
    (issuer("A"), issuer("A", "Negative"), "MANUAL_REVIEW"), (issuer("A"), issuer("A", agency="CRISIL"), "MANUAL_REVIEW"),
    (issuer("A"), "Long-term Bank Facilities CARE A/Stable", "MANUAL_REVIEW"), (issuer("A"), "Long-term Bank Facilities CARE BBB/Stable", "MANUAL_REVIEW"),
    (issuer("A"), "Issuer Long Term Rating: CARE BB+", "MANUAL_REVIEW"),                   # no outlook printed
    (issuer("A"), issuer("A") + "\n" + issuer("BB+"), "MANUAL_REVIEW"),                    # agrees with the first rating of the other page only
    # Reported by the reviewer: other capitals, brackets, a loose sign, and a current section after a history.
    (issuer("A"), "Issuer Rating: CARE BB+ / NEGATIVE", "MANUAL_REVIEW"), (issuer("A"), "Issuer Long Term Rating: CARE A (NEGATIVE)", "MANUAL_REVIEW"),
    (issuer("A"), "Issuer Long Term Rating: CARE BB +/Stable", "MANUAL_REVIEW"),
    (issuer("A"), "Rating History\nPrevious rating: CARE A/Stable\nCurrent Ratings\nIssuer Long Term Rating: CARE BB+/Stable", "MANUAL_REVIEW"),
    (issuer("A"), "ISSUER LONG TERM RATING: Care BB+; stable", "MANUAL_REVIEW"), (issuer("A"), "Bank facilities CARE BB+ with a Negative outlook", "MANUAL_REVIEW"),
    (issuer("A"), "Issuer Long Term Rating: BB+/Stable", "MANUAL_REVIEW"), (issuer("A"), "Issuer Long Term Rating: A/Negative", "MANUAL_REVIEW"),
    (issuer("BBB-"), "Issuer Rating: BBB-/Stable", "PASS"),                                # the same grade, one page without the agency
    (issuer("A"), "Issuer Long Term Rating: CARE A (RWN)", "MANUAL_REVIEW"),               # not understood
    (issuer("A"), "Issuer Long Term Rating: CARE A (Rating Watch with Negative Implications)", "MANUAL_REVIEW"),
    (issuer("A"), "Issuer Long Term Rating: CARE A (Reaffirmed)", "PASS"), (issuer("A"), "ISSUER RATING: CARE A / STABLE", "PASS"),
    (issuer("A"), "Short Term Rating: CARE A1+\nThe CARE A category denotes adequate safety.", "PASS"),
    (issuer("A"), "CARE BB+/Stable (05-Jan-2029)", "MANUAL_REVIEW"),                       # nothing says that it is an earlier one
    (issuer("A"), "Rating History\n" + issuer("BB+"), "PASS"), (issuer("A"), "Previous rating: CARE BB+/Stable", "PASS"),
])
def test_the_order_of_ratings_never_decides_the_rating_rule(tmp_path, monkeypatch, reviewer_headers, first, second, verdict):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    history = "History" in second
    layouts = [[first, second], [second, first]] + ([] if history else [[f"{first}\n{second}"], [f"{second}\n{first}"]])
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            assert {_pc01(client, _rating_case(client, pages)[0]) for pages in layouts} == {verdict}
    finally:
        app.dependency_overrides.clear()


def _label(rating):
    return f"Issuer Long Term Rating: {rating}"


@pytest.mark.parametrize("ratings, verdict, shown", [
    (("BBB-/Stable", "CARE BBB-/Stable", "CRISIL BBB-/Stable"), "MANUAL_REVIEW", None),    # reported by the reviewer
    (("BBB-/Stable", "CARE BBB-/Stable", "CRISIL BBB-"), "MANUAL_REVIEW", None),           # the second agency prints no outlook
    (("BBB-/Stable", "CARE BBB-/Stable", "BBB-/Negative"), "MANUAL_REVIEW", None),
    (("BBB-/Stable", "CARE BBB-/Stable"), "PASS", ("CARE BBB-", "CARE; Stable")),
    (("BBB-/Stable", "BBB-/Stable"), "PASS", ("BBB-", "Stable")),
])
def test_an_unnamed_agency_hides_nothing_in_any_order(tmp_path, monkeypatch, reviewer_headers, ratings, verdict, shown):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    orders = sorted(set(permutations(map(_label, ratings))))
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            for order in orders:
                for pages in (list(order), ["\n".join(order)]):
                    deal_id, fields = _rating_case(client, pages)
                    assert _pc01(client, deal_id) == verdict, pages
                    if shown:
                        named = [fields[n] for n in ("credit_rating_grade", "credit_rating_agency_outlook")]
                        assert tuple(f["raw_value"] for f in named) == shown, pages
                        assert len(pages) == 1 or {f["pdf_page_index"] for f in named} == {next(i for i, t in enumerate(pages, 1) if shown[0] in t)}
    finally:
        app.dependency_overrides.clear()


def test_the_agency_of_an_earlier_rating_does_not_count(tmp_path, monkeypatch, reviewer_headers):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    pages = [_label("BBB-/Stable"), _label("CARE BBB-/Stable"), "Previous rating: CRISIL BBB-/Stable"]
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            assert {_pc01(client, _rating_case(client, list(order))[0]) for order in permutations(pages)} == {"PASS"}
    finally:
        app.dependency_overrides.clear()


def test_two_agencies_reach_the_exports_with_their_pages(tmp_path, monkeypatch, reviewer_headers):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, fields = _rating_case(client, [_label("BBB-/Stable"), _label("CARE BBB-/Stable"), _label("CRISIL BBB-/Stable")])
            exceptions = client.get(f"/api/cases/{deal_id}/exceptions").json()
            pack = Pack(client, deal_id)
    finally:
        app.dependency_overrides.clear()
    assert fields["credit_rating_agency_outlook"]["val_status"] == "CONFLICTING"
    details = " ".join(e["trigger_detail"] for e in (exceptions if isinstance(exceptions, list) else exceptions["exceptions"]))
    assert "CARE; Stable (PDF p.2) vs CRISIL; Stable (PDF p.3)" in details
    assert "CONFLICT" in pack.note["Credit Rating Grade"] and "CRISIL; Stable (PDF p.3)" in pack.tables
    policy = [str(c.value) for row in pack.values["07_Policy_Compliance"].iter_rows() for c in row if row[0].value == "PC-01" or "PC-01" in str(row[1].value)]
    assert policy and not any(v in {"PASS", "FAIL", "Pass", "Fail"} for v in policy)


@pytest.mark.parametrize("other, shown", [(issuer("BB+"), "CARE BB+"), ("Issuer Rating: CARE BB+ / NEGATIVE", "CARE BB+")])
def test_a_rating_conflict_keeps_both_pages_and_reaches_the_exports(tmp_path, monkeypatch, reviewer_headers, other, shown):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, fields = _rating_case(client, [issuer("BBB-"), other])
            exceptions = client.get(f"/api/cases/{deal_id}/exceptions").json()
            pack = Pack(client, deal_id)
            assert _pc01(client, deal_id) == "MANUAL_REVIEW"
    finally:
        app.dependency_overrides.clear()
    assert fields["credit_rating_grade"]["val_status"] == "CONFLICTING"
    why, *_ = [e["trigger_detail"] for e in (exceptions if isinstance(exceptions, list) else exceptions["exceptions"])
              if "different current ratings" in e["trigger_detail"] and e["trigger_detail"].startswith("credit_rating_grade")]
    assert "CARE BBB- (PDF p.1)" in why and f"{shown} (PDF p.2)" in why
    assert "CONFLICT" in pack.note["Credit Rating Grade"] and f"{shown} (PDF p.2)" in pack.tables
    policy = [str(c.value) for row in pack.values["07_Policy_Compliance"].iter_rows() for c in row if row[0].value == "PC-01" or "PC-01" in str(row[1].value)]
    assert not any(v in {"PASS", "FAIL", "Pass", "Fail"} for v in policy)


@pytest.mark.parametrize("text, scope, verdict", [
    ("Issuer Long Term Rating: CARE A/Stable", "Issuer Long Term Rating", "PASS"),
    ("Long-term Bank Facilities 500.00 CARE A/Stable", "Bank Facilities", "MANUAL_REVIEW"),            # a facility is not an issuer rating
    ("Rating History\n" + "Issuer Long Term Rating: CARE A/Stable", None, "MANUAL_REVIEW")])
def test_the_rating_rule_before_and_after_export(tmp_path, monkeypatch, reviewer_headers, text, scope, verdict):
    app, _eng, sessions = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, fields = _rating_case(client, [text])
            before = _pc01(client, deal_id)
            pack = Pack(client, deal_id)
            after = _pc01(client, deal_id)
            with sessions() as db:  # the stored value is checked against the stored page again
                audit = traceability_audit(db, db.get(Deal, deal_id))
    finally:
        app.dependency_overrides.clear()
    assert before == after == verdict
    checked = [row["status"] for row in audit["value_rows"] if row["field"].startswith("credit_rating")]
    assert "PASS" in checked and "FAIL" not in checked
    if scope is None:
        assert fields["credit_rating_grade"]["val_status"] == "NEEDS_REVIEW"
        assert "UNCONFIRMED" in pack.note["Credit Rating Grade"]
        return
    assert fields["credit_rating_grade"]["raw_value"] == "CARE A" and fields["rating_scope"]["raw_value"] == scope
    assert fields["credit_rating_agency_outlook"]["raw_value"] == "CARE; Stable" and "CARE A/Stable" in fields["credit_rating_agency_outlook"]["verbatim_quote"]
    assert pack.note["Credit Rating Grade"] == "CARE A" and pack.note["Rating Agency & Outlook"] == "CARE; Stable"
