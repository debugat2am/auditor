"""A total offer count that leaves out the anchor shares, on invented figures."""

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.services.config_loader import get_field_catalog
from app.services.conflict_detector import CandidateObservation, reconcile_candidates
from tests.conftest import reviewer_headers  # noqa: F401
from tests.test_decision_integrity import _upload
from tests.test_exposure_source import _extracted
from tests.test_finale_features import workspace  # noqa: F401

EXCHANGE = "Issue Size – No. of Shares 600"


def _obs(name, value, quote="", doc="rhp", kind=None):
    return CandidateObservation(
        field_name=name, domain="offer_terms", sot_domain="x", is_mandatory=True, missing_severity="CRITICAL", doc_id=doc,
        doc_name=f"{doc}.pdf", doc_type=kind or ("RHP" if doc == "rhp" else "EXCHANGE_NSE_BSE"), source_tier=1, confidentiality="PUBLIC", page_id=f"{doc}-1",
        pdf_page_index=1, printed_page_label=None, section_ref=None, raw_value=value, raw_unit="SHARES", norm_dec=value, norm_unit="SHARES",
        period="IPO_OFFER", acct_basis="NOT_APPLICABLE", verbatim_quote=quote or f"{name} {value}", extraction_method="FILING_TERMS",
        confidence=0.95, confidence_basis="t", authority=0)


def _total(*obs):
    decisions, _ = reconcile_candidates(list(obs), get_field_catalog(), 0.8, Decimal("0.05"))
    d = next(d for d in decisions if d.selected.field_name == "total_offer_shares")
    return d.selected.raw_value, d.val_status, d.selected.review_reason


def test_an_exchange_count_without_the_anchor_shares_is_held_with_the_sum_to_check():
    value, status, why = _total(_obs("total_offer_shares", "600", EXCHANGE, "bse"), _obs("ofs_shares", "700"), _obs("anchor_total_shares", "400"),
                                _obs("fresh_issue_amount_cr", "3"), _obs("price_band_cap", "100000"))
    assert (value, status) == ("600", "NEEDS_REVIEW")
    assert "The offer for sale alone is 700 (rhp.pdf, PDF p.1)" in why and "the total with the anchor shares 400 (rhp.pdf, PDF p.1) is 1,000." in why and "is about 1,000." in why


def test_a_count_that_the_parts_or_another_source_confirm_is_used():
    total = _obs("total_offer_shares", "600", EXCHANGE, "bse")
    assert _total(total, _obs("ofs_shares", "200"), _obs("fresh_issue_shares", "400"), _obs("anchor_total_shares", "100"))[1] == "EXTRACTED"
    assert _total(_obs("total_offer_shares", "600", EXCHANGE, "bse"), _obs("total_offer_shares", "600"), _obs("anchor_total_shares", "100"))[1] == "EXTRACTED"


def test_without_an_anchor_book_only_a_contradiction_holds_the_count():
    assert _total(_obs("total_offer_shares", "600", EXCHANGE, "bse"), _obs("ofs_shares", "200"))[1] == "EXTRACTED"
    assert _total(_obs("total_offer_shares", "600"), _obs("ofs_shares", "700"))[1:] == (
        "NEEDS_REVIEW", "not the whole offer. The offer for sale alone is 700 (rhp.pdf, PDF p.1).")


def test_parts_that_do_not_add_up_hold_the_count_even_when_two_sources_repeat_it():
    parts = [_obs("fresh_issue_shares", "400"), _obs("ofs_shares", "200")]
    for others in ([], [_obs("total_offer_shares", "900")]):
        value, status, why = _total(_obs("total_offer_shares", "900", EXCHANGE, "bse"), *others, *parts)
        assert (value, status) == ("900", "NEEDS_REVIEW") and "add up to 600" in why
    assert "The fresh issue alone is 700" in _total(_obs("total_offer_shares", "600"), _obs("fresh_issue_shares", "700"))[2]
    assert "The anchor allotment alone is 700" in _total(_obs("total_offer_shares", "600"), _obs("anchor_total_shares", "700"))[2]


def test_anchor_letters_that_disagree_do_not_release_the_count():
    _, status, why = _total(_obs("total_offer_shares", "600", EXCHANGE, "bse"), _obs("anchor_total_shares", "400", doc="a"), _obs("anchor_total_shares", "401", doc="b"))
    assert status == "NEEDS_REVIEW" and "400 (a.pdf, PDF p.1) or 401 (b.pdf, PDF p.1)" in why


@pytest.mark.parametrize("first,second", [(500, 510), (510, 500)])
@pytest.mark.parametrize("disputed", ["fresh_issue_shares", "ofs_shares"])
def test_a_part_in_dispute_still_contradicts_a_total_that_no_sum_supports(first, second, disputed):
    other = {"fresh_issue_shares": "ofs_shares", "ofs_shares": "fresh_issue_shares"}[disputed]
    parts = [_obs(disputed, str(first)), _obs(disputed, str(second), doc="other"), _obs(other, "200")]
    _, status, why = _total(_obs("total_offer_shares", "600", EXCHANGE, "bse"), _obs("total_offer_shares", "600"), *parts)
    assert status == "NEEDS_REVIEW" and "500 (" in why and " or 510 (" in why and "add up to 700 or 710." in why


def test_a_total_that_one_reading_of_a_part_supports_is_used_unless_anchor_shares_may_be_missing():
    parts = [_obs("fresh_issue_shares", "400"), _obs("fresh_issue_shares", "410", doc="other"), _obs("ofs_shares", "200")]
    total = lambda: _obs("total_offer_shares", "600", EXCHANGE, "bse")  # noqa: E731
    assert _total(total(), *parts)[1] == "EXTRACTED"
    assert _total(total(), *parts, _obs("anchor_total_shares", "100"))[1] == "NEEDS_REVIEW"


def test_an_impossible_total_reaches_no_calculation(workspace, reviewer_headers):  # noqa: F811
    with TestClient(workspace[0], headers=reviewer_headers) as client:
        deal_id = client.post("/api/cases", json={
            "issuer_name": "Invented Lamps Ltd", "segment": "MAINBOARD", "offer_type": "MIXED", "appraisal_as_of_date": "2031-05-02",
            "prepared_by": "analyst_test", "is_synthetic_demo": True}).json()["deal_id"]
        _upload(client, deal_id, "Total Offer Shares: 6,000,000\nFresh Issue Shares: 5,000,000\nOFS Shares: 2,000,000\n"
                                 "Post Issue Total Shares: 40,000,000\nCap Price: 100\nFloor Price: 90\n", "RHP", "rhp.txt")
        _upload(client, deal_id, "Fresh Issue Shares: 5,100,000\n", "RHP_ADDENDUM", "addendum.txt")
        released = {m["metric_code"] for m in _extracted(client, deal_id)["metrics"] if m["unrounded_dec_str"] is not None}
        fields = {f["field_name"]: f["val_status"] for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["raw_value"]}
    assert (fields["total_offer_shares"], fields["fresh_issue_shares"]) == ("NEEDS_REVIEW", "CONFLICTING")
    assert not released & {"issue_size_cap_cr", "issue_size_floor_cr", "post_issue_free_float_pct"}


def _offer(total, *splits):
    """An exchange total beside documents that each state (kind, fresh, sold); None where a document is silent."""
    parts = [_obs(name, str(n), doc=f"d{i}", kind=kind) for i, (kind, fresh, sold) in enumerate(splits)
             for name, n in (("fresh_issue_shares", fresh), ("ofs_shares", sold)) if n]
    results = {_total(_obs("total_offer_shares", str(total), EXCHANGE, "bse"), *order)[1:] for order in (parts, parts[::-1])}
    assert len(results) == 1  # the order of the documents decides nothing
    return results.pop()


@pytest.mark.parametrize("total,splits,status,reason", [
    (600, [("RHP", 500, 200), ("RHP_ADDENDUM", 400, 100)], "NEEDS_REVIEW", "add up to 500."),  # 500 + 100 would mix two offers
    (500, [("RHP", 500, 200), ("RHP_ADDENDUM", 400, 100)], "EXTRACTED", ""),
    (700, [("RHP", 500, 200), ("RHP_ADDENDUM", 400, 100)], "NEEDS_REVIEW", "add up to 500."),  # the offer before the addendum
    (700, [("RHP", 500, 200), ("RHP_ADDENDUM", 400, None)], "NEEDS_REVIEW", "add up to 600."),
    (600, [("RHP", 500, 200), ("RHP_ADDENDUM", 400, None)], "EXTRACTED", ""),
    (600, [("RHP", 500, 200), ("RHP_ADDENDUM", 400, 200)], "EXTRACTED", ""),
    (500, [("RHP", 700, 200), ("RHP_ADDENDUM", 400, 100)], "EXTRACTED", ""),  # a count that was replaced does not contradict
    (600, [("RHP", 500, 200), ("PRICE_BAND_AD", 400, 100)], "NEEDS_REVIEW", "add up to 500 or 700 within one document."),
    (700, [("RHP", 500, 200), ("PRICE_BAND_AD", 400, 100)], "EXTRACTED", ""),
    (600, [("RHP", 500, None), ("PRICE_BAND_AD", None, 100), ("RHP", 400, None), ("PRICE_BAND_AD", None, 200)], "NEEDS_REVIEW", "Both of its parts are in dispute"),
])
def test_counts_of_two_different_offers_are_not_added_up(total, splits, status, reason):
    got, why = _offer(total, *splits)
    assert got == status and reason in (why or "")
