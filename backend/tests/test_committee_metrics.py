"""Committee ratios on invented data. Expected answers were worked by hand from the inputs in each test."""

from __future__ import annotations

import io
from decimal import Decimal
from uuid import uuid4

import docx
import openpyxl
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.db.models import CalculatedMetric, Deal, ExtractedField
from app.schemas.phase3 import FieldOverrideCreate
from app.services.financial_engine import build_effective_field_map
from app.services.override_service import apply_field_override
from tests.test_decision_integrity import _seed, workspace  # noqa: F401

FY26 = {"period": "FY26", "acct_basis": "CONSOLIDATED"}
TABLE = "RESTATED_TABLE_GRID"


def _add(sessions, deal_id, name, value, unit, *, period="IPO_OFFER", acct_basis="NOT_APPLICABLE", status="EXTRACTED",
         method="SYNTHETIC_TEST_FIXTURE", domain="financials_kpis", page=7):
    with sessions() as db:
        doc_id = db.query(ExtractedField).filter_by(deal_id=deal_id).first().doc_id
        fid = f"fld-{uuid4().hex[:8]}"
        db.add(ExtractedField(
            field_id=fid, deal_id=deal_id, doc_id=doc_id, field_name=name, domain=domain, sot_domain="synthetic",
            raw_value=value, raw_unit=unit, norm_dec=None if unit == "TEXT" else value, norm_unit=unit, period=period,
            acct_basis=acct_basis, pdf_page_index=page, printed_page_label=str(page), verbatim_quote=f"{name} {value}",
            extraction_method=method, confidence=0.98, val_status=status))
        db.commit()
        return fid


def _set(sessions, deal_id, name, at="IPO_OFFER", **changes):
    with sessions() as db:
        f = db.query(ExtractedField).filter_by(deal_id=deal_id, field_name=name, period=at).one()
        for key, value in changes.items():
            setattr(f, key, value)
        db.commit()


def _metrics(client, deal_id):
    r = client.post(f"/api/cases/{deal_id}/evaluate", json={})
    assert r.status_code == 200, r.text
    return {m["metric_code"]: m for m in r.json()["metrics"]}


def _correct(client, deal_id, field_id, value, unit, **extra):
    r = client.post(f"/api/cases/{deal_id}/overrides", json={
        "field_id": field_id, "revised_value": value, "revised_unit": unit, "reason": "Checked against the page", **extra})
    assert r.status_code == 201, r.text
    return {m["metric_code"]: m for m in r.json()["metrics"]}


class Pack:
    """The files a reader downloads: recalculated workbook cells and the text of the note."""

    def __init__(self, client, deal_id):
        r = client.post(f"/api/cases/{deal_id}/exports/generate", json={})
        assert r.status_code == 200, r.text
        self.bundle = r.json()
        if not self.bundle["excel_parity"]["recalc_succeeded"]:
            pytest.skip("No office backend")
        files = {a["key"]: client.get(a["download_url"]).content for a in self.bundle["artifacts"]
                 if a["key"] in {"ipo_working_xlsx", "ic_note_docx"}}
        self.values = openpyxl.load_workbook(io.BytesIO(files["ipo_working_xlsx"]), data_only=True)
        self.formulas = openpyxl.load_workbook(io.BytesIO(files["ipo_working_xlsx"]))
        note = self.doc = docx.Document(io.BytesIO(files["ic_note_docx"]))
        self.paragraphs = "\n".join(p.text for p in note.paragraphs)
        self.tables = "\n".join(c.text for t in note.tables for row in t.rows for c in row.cells)
        self.note = {row.cells[0].text: row.cells[1].text for t in note.tables for row in t.rows if len(row.cells) > 1}
        parity = self.bundle["excel_parity"]
        assert parity["all_parity_passed"] and parity["formula_error_cells"] == [], [
            p for p in parity["parity_checks"] if not p["parity_ok"]]
        assert self.bundle["docx_pdf_sync"]["sync_passed"] and self.bundle["number_lock"]["number_lock_passed"]
        self.cells = {p["metric_code"]: p["excel_cell"] for p in parity["parity_checks"]}

    def cell(self, code):
        """The recalculated cell of a metric, which must hold a live guarded formula."""
        sheet, at = self.cells[code].split("!")
        formula = str(self.formulas[sheet][at].value)
        assert formula.startswith("=IF(") and "IFERROR" not in formula, formula
        return self.values[sheet][at].value


def close(value, expected):
    return abs(Decimal(str(value)) - Decimal(expected)) < Decimal("0.0000001")


# ---------------------------------------------------------------- price to book


def test_price_to_book_agrees_in_engine_workbook_and_note_and_follows_a_correction(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)  # band 95 to 100, net worth INR 150 Cr, 22 crore shares before the offer
    nav = _add(sessions, deal_id, "nav_per_share", "6.82", "INR", method=TABLE, **FY26)  # 150 / 22 = 6.818...
    with TestClient(app, headers=reviewer_headers) as client:
        m = _metrics(client, deal_id)
        assert close(m["price_to_book_floor"]["unrounded_dec_str"], "13.9296187683")  # 95 / 6.82
        assert close(m["price_to_book_cap"]["unrounded_dec_str"], "14.6627565982")    # 100 / 6.82
        assert m["price_to_book_cap"]["formula_variant"] == "PRINTED_NAV_RECONCILED"
        assert m["price_to_book_cap"]["input_lineage"]["nav_per_share"]["field_id"] == nav

        pack = Pack(client, deal_id)
        assert close(pack.cell("price_to_book_floor"), "13.9296187683") and close(pack.cell("price_to_book_cap"), "14.6627565982")
        assert pack.note["Price to book at floor"] == "13.93x" and pack.note["Price to book at cap"] == "14.66x"
        assert pack.note["NAV per share (FY26)"] == "INR 6.82" and "before offer proceeds" in pack.paragraphs

        m = _correct(client, deal_id, nav, "8", "INR")
        assert m["price_to_book_cap"]["unrounded_dec_str"] == "12.5"
        assert m["price_to_book_cap"]["formula_variant"] == "REVIEWER_NAV_DIFFERS"  # 8 against a worked-out 6.82
        pack = Pack(client, deal_id)
        assert pack.cell("price_to_book_floor") == 11.875 and pack.cell("price_to_book_cap") == 12.5
        assert pack.note["Price to book at cap"] == "12.50x" and "Set by a reviewer, but net worth divided by shares gives INR 6.82" in pack.paragraphs


@pytest.mark.parametrize("nav,status,reason", [
    (None, "MISSING_INPUT", "NAV per share for FY26 not found"),
    ({"value": "6.82", "status": "NEEDS_REVIEW"}, "PROVISIONAL_INPUT", "low-confidence reading"),
    ({"value": "6.82", "period": "FY25"}, "NON_COMPARABLE_PERIOD", "found: FY25"),
    ({"value": "6.82", "period": "9MFY26"}, "NON_COMPARABLE_PERIOD", "found: 9MFY26"),
    ({"value": "6.82", "period": "IPO_OFFER"}, "NON_COMPARABLE_PERIOD", "found: no stated year"),
    ({"value": "6.82", "status": "CONFLICTING"}, "BLOCKED_CONFLICT", "sources disagree"),
    ({"value": "0"}, "UNSUPPORTED_NON_POSITIVE_BASE", "zero or negative"),
    ({"value": "-3.10"}, "UNSUPPORTED_NON_POSITIVE_BASE", "zero or negative"),
    ({"value": "6.82", "acct_basis": "STANDALONE"}, "NON_COMPARABLE_BASIS", "standalone but the statements are consolidated"),
    ({"value": "13.64", "method": TABLE}, "UNRECONCILED_INPUT", "does not agree"),  # twice the book value
    ({"value": "13.64", "method": "DETERMINISTIC_TEXT"}, "UNRECONCILED_INPUT", "divided by shares (INR 6.82)"),  # whichever reader found it
])
def test_price_to_book_is_held_with_a_reason(workspace, nav, status, reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    if nav:
        _add(sessions, deal_id, "nav_per_share", nav.pop("value"), "INR", **{**FY26, **nav})
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
    for code in ("price_to_book_floor", "price_to_book_cap"):
        assert m[code]["unrounded_dec_str"] is None and m[code]["exc_status"] == status
        assert m[code]["rounded_display_str"].startswith("N/A — ") and reason in m[code]["rounded_display_str"]


def test_a_reason_reaches_the_files_and_one_bad_price_does_not_hold_the_other(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions, cap_conflict=True)
    _add(sessions, deal_id, "nav_per_share", "5", "INR", **FY26)
    _set(sessions, deal_id, "pre_post_issue_share_count", val_status="CONFLICTING")
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
        assert m["price_to_book_floor"]["unrounded_dec_str"] == "19" and m["price_to_book_floor"]["formula_variant"] == "PRINTED_NAV_NOT_CROSS_CHECKED"
        assert m["price_to_book_cap"]["exc_status"] == "BLOCKED_CONFLICT"
        pack = Pack(client, deal_id)
        assert pack.cell("price_to_book_floor") == 19 and pack.cell("price_to_book_cap").startswith("N/A")
        assert "sources disagree" in pack.note["Price to book at cap"] and pack.note["Price to book at floor"] == "19.00x"
        assert "not cross-checked: share count before the offer: sources disagree" in pack.paragraphs
        states = [pack.values["02_Valuation_&_Peers"].cell(int(pack.cells[f"price_to_book_{end}"].split("!C")[1]), 5).value for end in ("floor", "cap")]
        assert states == ["CALCULATED", "HELD"]


def test_a_reviewer_may_keep_a_nav_that_fails_its_check_but_the_gap_stays_visible(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    nav = _add(sessions, deal_id, "nav_per_share", "13.64", "INR", method="DETERMINISTIC_TEXT", **FY26)
    with TestClient(app, headers=reviewer_headers) as client:
        assert _metrics(client, deal_id)["price_to_book_cap"]["exc_status"] == "UNRECONCILED_INPUT"
        m = _correct(client, deal_id, nav, "12.50", "INR")["price_to_book_cap"]
        assert m["unrounded_dec_str"] == "8" and m["formula_variant"] == "REVIEWER_NAV_DIFFERS"
        pack = Pack(client, deal_id)
        gap = "net worth divided by shares gives INR 6.82"
        assert gap in pack.paragraphs and any(gap in str(row[5]) for row in pack.values["02_Valuation_&_Peers"].iter_rows(values_only=True))


def test_new_ratios_change_no_verdict_and_open_no_exception(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    with TestClient(app) as client:
        verdicts = lambda: [(t["rule_id"], t["status_4state"], t["actual_val"]) for t in  # noqa: E731
                            client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()["compliance_tests"]]
        before, issues = verdicts(), client.get(f"/api/cases/{deal_id}/exceptions").json()
        _add(sessions, deal_id, "nav_per_share", "6.82", "INR", **FY26)
        assert verdicts() == before and client.get(f"/api/cases/{deal_id}/exceptions").json() == issues
    with sessions() as db:
        cells = [r.excel_cell for r in db.query(CalculatedMetric).filter_by(deal_id=deal_id) if r.excel_cell and "!" in r.excel_cell]
        assert len(cells) == len(set(cells))


# ---------------------------------------------------------------- peer median, premium or discount


def _peers(sessions, deal_id, *pes, names=None):
    """One named peer per P/E; None means no P/E was read. Returns the field ids of the P/Es."""
    ids = []
    for i, pe in enumerate(pes, 1):
        key, name = f"PEER_{i:04d}", (names or {}).get(i, f"Invented Peer {i} Limited")
        _add(sessions, deal_id, "peer_company_names", name, "TEXT", period=key, domain="valuation_peers")
        ids.append(None if pe is None else _add(sessions, deal_id, "peer_pe_ratio", pe, "RATIO", period=key, domain="valuation_peers"))
    return ids


def _eps(sessions, deal_id, basis="diluted", basic="8.00", diluted="7.50"):
    _add(sessions, deal_id, "eps_basic_or_diluted", basic, "INR", **FY26)
    _add(sessions, deal_id, "diluted_eps", diluted, "INR", **FY26)
    return _add(sessions, deal_id, "peer_pe_basis", basis, "TEXT", domain="valuation_peers") if basis else None


def test_peer_median_and_premium_agree_everywhere_and_follow_corrections(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    basis = _eps(sessions, deal_id)
    _, second, *_ = _peers(sessions, deal_id, "20", "30", "45", "-5", None)
    with TestClient(app, headers=reviewer_headers) as client:
        m = _metrics(client, deal_id)
        assert m["peer_median_pe"]["unrounded_dec_str"] == "30" and m["peer_median_pe"]["formula_variant"] == "MEDIAN_OF_3_POSITIVE_PE"
        assert close(m["pe_premium_cap_pct"]["unrounded_dec_str"], "-55.5555555556")    # 100 / 7.50 = 13.33 against 30
        assert close(m["pe_premium_floor_pct"]["unrounded_dec_str"], "-57.7777777778")  # 95 / 7.50 = 12.67 against 30
        pack = Pack(client, deal_id)
        assert pack.cell("peer_median_pe") == 30 and close(pack.cell("pe_premium_cap_pct"), "-55.5555555556")
        assert pack.note["Peer median P/E"] == "30.00x"
        assert pack.note["P/E premium (+) or discount (-) to peer median at cap"] == "-55.56%"
        for text in ("Peers used: Invented Peer 1 Limited, Invented Peer 2 Limited, Invented Peer 3 Limited", "Invented Peer 4 Limited (P/E is zero or negative)",
                     "Invented Peer 5 Limited (no P/E read from the filing)", "both use diluted EPS"):
            assert text in pack.paragraphs

        m = _correct(client, deal_id, second, "10", "RATIO")
        assert m["peer_median_pe"]["unrounded_dec_str"] == "20" and close(m["pe_premium_cap_pct"]["unrounded_dec_str"], "-33.3333333333")
        m = _correct(client, deal_id, basis, "Basic EPS", "TEXT")
        assert m["pe_premium_cap_pct"]["unrounded_dec_str"] == "-37.500"  # 100 / 8.00 = 12.50 against 20
        pack = Pack(client, deal_id)
        assert pack.cell("peer_median_pe") == 20 and pack.cell("pe_premium_cap_pct") == -37.5
        assert pack.note["P/E premium (+) or discount (-) to peer median at cap"] == "-37.50%" and "both use basic EPS" in pack.paragraphs


def test_an_even_number_of_peers_and_a_single_peer(workspace):  # noqa: F811
    app, sessions = workspace
    even, one = _seed(sessions)[0], _seed(sessions)[0]
    for deal_id, pes in ((even, ("40", "10", "25", "20")), (one, ("0", "18"))):
        _eps(sessions, deal_id)
        _peers(sessions, deal_id, *pes)
    with TestClient(app) as client:
        assert _metrics(client, even)["peer_median_pe"]["unrounded_dec_str"] == "22.5"  # between 20 and 25
        m = _metrics(client, one)
        assert m["peer_median_pe"]["unrounded_dec_str"] == "18" and m["peer_median_pe"]["formula_variant"] == "SINGLE_PEER"
        assert "single observation" in Pack(client, one).paragraphs


@pytest.mark.parametrize("pes,names,reason", [
    ((), None, "no peer company identified"),
    (("-4", None), None, "no peer has a positive P/E"),
    (("20", "30"), {2: "Invented Peer 1 Ltd"}, "listed twice with different P/Es"),
])
def test_no_usable_peer_set_means_no_median_and_no_premium(workspace, pes, names, reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _eps(sessions, deal_id)
    _peers(sessions, deal_id, *pes, names=names)
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
    for code in ("peer_median_pe", "pe_premium_floor_pct", "pe_premium_cap_pct"):
        assert m[code]["unrounded_dec_str"] is None and reason in m[code]["rounded_display_str"]


def test_an_unresolved_peer_stops_the_median_and_the_issuer_is_never_its_own_peer(workspace):  # noqa: F811
    app, sessions = workspace
    clash, own = _seed(sessions)[0], _seed(sessions)[0]
    for deal_id in (clash, own):
        _eps(sessions, deal_id)
        _peers(sessions, deal_id, "20", "30", "90", names={3: "INVENTED ISSUER LTD"})
    _add(sessions, own, "issuer_legal_name", "Invented Issuer Limited", "TEXT", domain="issuer_profile")
    _set(sessions, clash, "peer_pe_ratio", "PEER_0002", val_status="CONFLICTING")
    with TestClient(app) as client:
        m = _metrics(client, clash)["peer_median_pe"]
        assert m["exc_status"] == "BLOCKED_CONFLICT" and "Invented Peer 2 Limited: P/E: sources disagree" in m["rounded_display_str"]
        assert _metrics(client, own)["peer_median_pe"]["unrounded_dec_str"] == "25"  # 20 and 30, never the issuer's 90
        assert Pack(client, clash).cell("pe_premium_cap_pct").startswith("N/A")


@pytest.mark.parametrize("basis,eps,reason", [
    (None, {}, "no sentence was read that says whether the peer P/Es use basic or diluted EPS"),
    ("basic and diluted", {}, "no sentence was read"),
    ("diluted", {"diluted": "-1.20"}, "Issuer diluted EPS for FY26 is zero or negative"),
])
def test_the_premium_needs_one_eps_basis_on_both_sides(workspace, basis, eps, reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _eps(sessions, deal_id, basis, **eps)
    _peers(sessions, deal_id, "20", "30")
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
    assert m["peer_median_pe"]["unrounded_dec_str"] == "25"  # the median itself needs no issuer figure
    assert m["pe_premium_cap_pct"]["unrounded_dec_str"] is None and reason in m["pe_premium_cap_pct"]["rounded_display_str"]


def test_an_eps_line_that_does_not_say_basic_is_not_used_as_basic(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _eps(sessions, deal_id, "basic")
    _peers(sessions, deal_id, "20", "30")
    _set(sessions, deal_id, "eps_basic_or_diluted", "FY26", verbatim_quote="Earnings per share 8.00")
    with TestClient(app) as client:
        assert _metrics(client, deal_id)["pe_premium_cap_pct"]["exc_status"] == "UNCONFIRMED_BASIS"


@pytest.mark.parametrize("text,expected", [
    ("P/E ratio of the listed peers has been computed based on the closing market price on NSE as on May 2, 2031 divided by the Diluted EPS for the year.", "Diluted"),
    ("Alpha 20.1 Beta 22.4 (2) P/E of the listed peers is calculated as closing share price divided by basic earnings per share.", "basic"),
    ("Peers' P/E is computed as closing market price divided by basic EPS.", "basic"),
    ("For the listed industry peers, P/E is computed as closing price divided by diluted EPS.", "diluted"),
    # The sentence itself must be about the peers, and say what is done rather than what is not.
    ("Listed peers. (2) P/E is calculated as closing share price divided by basic earnings per share.", None),
    ("Peer comparison. Our company's P/E is calculated using market price divided by basic EPS.", None),
    ("Peer comparison. The P/E is not computed using closing price divided by basic EPS.", None),
    ("The P/E of the peers is not computed using closing price divided by basic EPS.", None),
    ("The P/E of the peers may be computed using closing price divided by basic EPS.", None),
    ("Compared with the listed peers, our P/E is computed using closing price divided by basic EPS.", None),
    ("The P/E of the peers and of our company is computed using closing price divided by basic EPS.", None),
    # Any word outside the plain vocabulary of such a note may limit it.
    ("Peer P/E is NOT calculated using closing price divided by basic EPS.", None),
    ("Peer P/E is calculated using closing price divided by basic EPS for some peers only.", None),
    ("Peer P/E is calculated using closing price divided by basic EPS, where available.", None),
    ("Peer P/E is calculated using closing price divided by basic EPS, excluding Alpha.", None),
    ("P/E of peers 1 and 3 is calculated using closing price divided by basic EPS.", None),
    ("Most listed peers P/E is calculated using closing price divided by basic EPS.", None),
    ("P/E of the peers is computed as closing price as on May 2, 2031 divided by basic EPS for the year ended March 31, 2031.", "basic"),
    ("Name of company P/E EPS (Basic) EPS (Diluted). P/E of the peers is computed as closing price divided by basic EPS.", "basic"),
    # Another sentence on the page that points the other way leaves the question open.
    ("Peer P/E is calculated using closing price divided by basic EPS. Other peers use diluted EPS.", None),
    ("Peer P/E is calculated using closing price divided by basic EPS. For the rest, diluted EPS is used.", None),
    ("Peer P/E is calculated using closing price divided by basic EPS. Two peers do not report basic EPS.", None),
    ("P/E of the peers uses closing price divided by basic EPS. P/E is computed as closing price divided by diluted EPS.", None),
    ("P/E of the peers is closing price divided by basic EPS. The P/E of the peers is not based on closing price and basic EPS.", None),
    ("P/E ratio based on basic EPS for FY 2031 at the Cap Price.", None),                        # the issuer's own multiple
    ("Name of company P/E Closing price as on May 2, 2031 EPS (Basic) EPS (Diluted) NAV", None),  # a heading
    ("Listed peers. P/E is computed as market price divided by basic and diluted EPS.", None),
    ("Listed peers. P/E calculated using closing price divided by basic EPS or diluted EPS depending on availability.", None),
    ("Listed peers. P/E computed using market price divided by basic EPS for our issuer only.", None),
    ("P/E is calculated as closing share price divided by basic EPS.", None),                      # nothing says these are peers
    ("Listed peers. P/E is computed on the closing market price. The Company reports diluted EPS.", None),      # two sentences
    # The price is divided by EPS, not the reverse.
    ("Peer P/E is calculated by dividing closing price by basic EPS.", "basic"),
    ("Peer P/E is based on closing price and diluted EPS.", "diluted"),
    ("Peer P/E is calculated by dividing basic EPS by closing price.", None),
    ("Peer P/E is calculated as basic EPS divided by closing price.", None),
    ("Peer P/E is calculated by dividing by closing price the basic EPS.", None),
    ("Peer P/E is calculated as closing price dividing basic EPS.", None),
    ("Peer P/E is calculated as closing price / basic EPS.", "basic"),
    ("Peer P/E is calculated by dividing the closing price by the respective diluted earnings per share (EPS).", "diluted"),
    ("Peer P/E based on closing price is calculated as basic EPS / closing price.", None),
    ("Peer P/E is calculated as closing price / market price / basic EPS.", None),
    ("Peer P/E is calculated using closing price and basic EPS and diluted EPS.", None),
    ("Peer P/E is calculated by dividing closing price by basic EPS and diluted EPS.", None),
    ("Peer P/E is calculated by dividing closing price by equity shares and basic EPS.", None),
    ("Peer P/E is calculated as closing price * basic EPS.", None),
    ("Peer P/E is calculated as closing price per basic EPS.", None),
    # Where the peers' earnings come from. It may name all peers, never some of them or the issuer.
    ("P/E figures for the peers are computed based on closing market price as on May 2, 2031, divided by Diluted EPS based on the financial results "
     "declared by the peers available on website of www.example.com for the Financial Year ending March 31, 2031.", "Diluted"),
    ("P/E figures for the peers are computed based on closing price divided by Diluted EPS as per the audited financial statements published by the respective peers.", "Diluted"),
    ("P/E figures for the peers are computed based on closing price divided by Diluted EPS based on the financial results declared by some of the peers.", None),
    ("P/E figures for the peers are computed based on closing price divided by Diluted EPS based on the financial results declared by our Company.", None),
    ("P/E figures for the peers are computed based on closing price divided by Diluted EPS based on the financial results declared by the peers, except Alpha.", None),
    ("P/E figures for the peers are computed based on Diluted EPS based on the financial results declared by the peers divided by closing price.", None),
    ("P/E figures for our Company are computed based on closing price divided by Diluted EPS based on the financial results declared by the peers.", None),
    ("P/E figures for the peers are computed based on closing price divided by Diluted EPS based on the financial results declared by the peers. "
     "P/E of the peers is computed as closing price divided by basic EPS.", None),
    # A basis in brackets is a heading only without a sentence around it.
    ("Peer P/E is calculated by dividing closing price by basic EPS. EPS (Diluted)", "basic"),
    ("Peer P/E is calculated by dividing closing price by basic EPS. Other peers use EPS (Diluted).", None),
    ("Peer P/E is calculated by dividing closing price by basic EPS. For the rest: EPS (Diluted).", None),
    ("Peer P/E is calculated by dividing closing price by basic EPS. Others use EPS (Diluted) and not EPS (Basic).", None),
])
def test_the_eps_basis_of_peer_multiples_is_read_only_from_a_clear_note(text, expected):
    from app.services.filing_terms import peer_pe_basis

    found = list(peer_pe_basis(text))
    assert [f[1] for f in found] == ([expected] if expected else [])
    assert all(f[2] in text for f in found)


def test_the_peer_note_is_extracted_with_its_page_and_a_silent_filing_leaves_a_row_to_correct(workspace, reviewer_headers):  # noqa: F811
    from tests.test_decision_integrity import _upload

    app, sessions = workspace
    note = "Notes to the peer table. P/E ratio of the listed peers has been computed based on the closing market price divided by the Diluted EPS."
    with TestClient(app, headers=reviewer_headers) as client:
        for text, expected in ((note, ("Diluted", "EXTRACTED", 1)), ("Invented filing without a peer note.", (None, "MISSING_NON_CRITICAL", None))):
            deal_id = client.post("/api/cases", json={"issuer_name": "Invented Issuer Limited", "segment": "MAINBOARD", "offer_type": "FRESH",
                                                      "appraisal_as_of_date": "2031-05-02", "is_synthetic_demo": True, "prepared_by": "tester"}).json()["deal_id"]
            _upload(client, deal_id, text, doc_type="RHP", name="rhp.txt")
            assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
            f = next(f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["field_name"] == "peer_pe_basis")
            assert (f["raw_value"], f["val_status"], f["pdf_page_index"]) == expected
        m = _correct(client, deal_id, f["field_id"], "Diluted", "TEXT")
        assert "no sentence was read" not in m["pe_premium_cap_pct"]["rounded_display_str"]  # the reviewer's answer settles the basis
        assert not [e for e in client.get(f"/api/cases/{deal_id}/exceptions").json() if "peer_pe_basis" in e["trigger_detail"]]


def _notes_pdf(*notes):
    pdf = pymupdf.open()
    for note in notes:
        pdf.new_page().insert_textbox((50, 50, 540, 700), note, fontsize=10)
    return pdf.tobytes()


EXPLICIT = "P/E ratio of the listed peers has been computed based on the closing market price divided by the {} EPS."


@pytest.mark.parametrize("order", [("Basic", "Diluted"), ("Diluted", "Basic")])
def test_two_notes_that_disagree_hold_the_premium_in_either_order_until_a_reviewer_decides(workspace, reviewer_headers, order):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _eps(sessions, deal_id, None)
    _peers(sessions, deal_id, "20", "30")
    with TestClient(app, headers=reviewer_headers) as client:
        r = client.post(f"/api/cases/{deal_id}/documents", files={"file": ("rhp.pdf", _notes_pdf(*(EXPLICIT.format(b) for b in order)), "application/pdf")},
                        data={"doc_type": "RHP"})
        assert r.status_code == 201, r.text
        assert client.post(f"/api/cases/{deal_id}/extract", json={"confidence_threshold": 0.0}).status_code == 200
        f = next(f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["field_name"] == "peer_pe_basis")
        assert f["val_status"] == "CONFLICTING"
        [raised] = [e for e in client.get(f"/api/cases/{deal_id}/exceptions").json() if "peer_pe_basis" in e["trigger_detail"]]
        assert sorted((c["raw_value"], c["pdf_page_index"]) for c in raised["conflict_candidates"]) == sorted((b, i) for i, b in enumerate(order, 1))
        # Extraction replaced the seeded figures, so they are put back for the calculation.
        _eps(sessions, deal_id, None)
        _peers(sessions, deal_id, "20", "30")
        for end, price in (("floor", "95"), ("cap", "100")):
            _add(sessions, deal_id, f"price_band_{end}", price, "INR")
        _add(sessions, deal_id, "revenue_from_operations", "500", "INR_CRORE", **FY26)
        m = _metrics(client, deal_id)
        assert m["peer_median_pe"]["unrounded_dec_str"] == "25"
        assert all(m[f"pe_premium_{end}_pct"]["exc_status"] == "BLOCKED_CONFLICT" and m[f"pe_premium_{end}_pct"]["unrounded_dec_str"] is None for end in ("floor", "cap"))
        pack = Pack(client, deal_id)
        assert pack.cell("peer_median_pe") == 25 and str(pack.cell("pe_premium_cap_pct")).startswith("N/A")
        assert "sources disagree on the EPS basis" in pack.note["P/E premium (+) or discount (-) to peer median at cap"]
        released = _correct(client, deal_id, f["field_id"], "Diluted", "TEXT")
        assert close(released["pe_premium_cap_pct"]["unrounded_dec_str"], "-46.6666666667")  # 100 / 7.50 = 13.33 against 25


def _basis_note(value, page, method="FILING_TERMS"):
    from app.services.conflict_detector import CandidateObservation

    return CandidateObservation("peer_pe_basis", "valuation_peers", "RHP", False, "NON-CRITICAL", "doc", "rhp.pdf", "RHP", 1, "PUBLIC_FILING", f"p{page}", page, None, None,
                                value, "TEXT", None, "TEXT", "IPO_OFFER", "NOT_APPLICABLE", f"note on {value} EPS", method, 1.0 if method == "FILING_TERMS" else 0.5, "")


@pytest.mark.parametrize("notes,status,value", [
    ([("basic", 1), ("Basic", 2)], "EXTRACTED", "basic"),
    ([("basic", 1), ("diluted", 2)], "CONFLICTING", "basic"),
    ([("basic", 1), ("basic", 2), ("diluted", 3)], "CONFLICTING", "basic"),
    ([("diluted", 1, "FILING_TERMS_SUGGESTION"), ("basic", 2)], "NEEDS_REVIEW", "basic"),
    ([("diluted", 1, "FILING_TERMS_SUGGESTION"), ("diluted", 2)], "EXTRACTED", "diluted"),
    ([("diluted", 1, "FILING_TERMS_SUGGESTION"), ("basic", 2, "FILING_TERMS_SUGGESTION")], "NEEDS_REVIEW", "diluted"),
    ([("diluted", 1, "FILING_TERMS_SUGGESTION"), ("basic", 2), ("diluted", 3)], "CONFLICTING", "basic"),
])
def test_the_order_in_which_the_notes_are_read_changes_nothing(notes, status, value):
    from itertools import permutations

    from app.services.config_loader import get_field_catalog
    from app.services.conflict_detector import reconcile_candidates

    for order in permutations(notes):
        decisions, _missing = reconcile_candidates([_basis_note(*n) for n in order], get_field_catalog(), 0.0, Decimal("0.05"))
        [d] = [d for d in decisions if d.selected and d.selected.field_name == "peer_pe_basis"]
        assert (d.val_status, d.selected.raw_value.lower()) == (status, value), order


HEADING = "Name of company Type P/E EPS (Basic) EPS (Diluted) NAV. "


@pytest.mark.parametrize("text,expected", [
    (HEADING + "Notes: (ii) P/E ratio has been computed based on the closing market price divided by the Diluted EPS.", "Diluted"),
    (HEADING + "Notes: i. P/E is computed as closing price divided by Diluted EPS. ii. RoNW is profit divided by net worth.", "Diluted"),
    (HEADING + "Notes: i. P/E is computed as closing price divided by Diluted EPS ii. RoNW is profit divided by net worth.", None),
    ("The figures are given below: EPS (Basic) EPS (Diluted). P/E is computed as closing price divided by basic EPS.", "basic"),
    (HEADING + "P/E is computed as closing price divided by basic EPS. Others use diluted EPS.", None),
    (HEADING + "P/E is computed as closing price divided by basic EPS. Others use EPS (Diluted).", None),
    (HEADING + "P/E is computed as closing price divided by basic EPS. P/E is computed as closing price divided by diluted EPS.", None),
    (HEADING + "P/E is computed as basic EPS divided by closing price.", None),
    (HEADING + "P/E of our company is computed as closing price divided by basic EPS.", None),
    (HEADING + "P/E is computed as closing price divided by basic EPS, where available.", None),
    (HEADING, None),
])
def test_a_note_that_does_not_name_the_peers_can_only_be_suggested(text, expected):
    from app.services.filing_terms import peer_pe_basis, suggested_peer_pe_basis

    assert [f[1] for f in suggested_peer_pe_basis(text)] == ([expected] if expected else [])
    assert not list(peer_pe_basis(text))


@pytest.mark.parametrize("threshold", [None, 0.0])
def test_a_suggested_basis_is_shown_with_its_page_and_waits_for_the_reviewer(workspace, reviewer_headers, threshold):  # noqa: F811
    from tests.test_decision_integrity import _upload

    app, sessions = workspace
    table = ("Comparison of accounting ratios with listed industry peers Name Type Closing price as on May 2, 2031 P/E EPS (Basic) (Rs) EPS (Diluted) (Rs) "
             "RoNW (%) NAV (Rs per share) Invented Peer Limited Consolidated 100 10 200.00 20.00 10.10 9.90 12.5 80.00 ")
    note = "(ii) P/E ratio has been computed based on the closing market price divided by the Diluted EPS."
    with TestClient(app, headers=reviewer_headers) as client:
        for text, raw in ((table + note, "Diluted"), ("No table here. " + note, None)):
            deal_id = client.post("/api/cases", json={"issuer_name": "Invented Issuer Limited", "segment": "MAINBOARD", "offer_type": "FRESH",
                                                      "appraisal_as_of_date": "2031-05-02", "is_synthetic_demo": True, "prepared_by": "tester"}).json()["deal_id"]
            _upload(client, deal_id, text, doc_type="RHP", name="rhp.txt")
            assert client.post(f"/api/cases/{deal_id}/extract", json={} if threshold is None else {"confidence_threshold": threshold}).status_code == 200
            f = next(f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["field_name"] == "peer_pe_basis")
            assert f["raw_value"] == raw
            if raw is None:
                continue
            assert (f["val_status"], f["pdf_page_index"]) == ("NEEDS_REVIEW", 1)
            raised = [e for e in client.get(f"/api/cases/{deal_id}/exceptions").json() if "peer_pe_basis" in e["trigger_detail"]]
            assert len(raised) == 1 and "until a reviewer confirms it" in raised[0]["trigger_detail"] and raised[0]["severity"] == "MEDIUM"
            m = _metrics(client, deal_id)
            assert m["peer_median_pe"]["unrounded_dec_str"] is not None  # the median needs no basis
            held = m["pe_premium_cap_pct"]
            assert held["exc_status"] == "PROVISIONAL_INPUT" and "suggests that the peer P/Es use diluted EPS (rhp.txt" in held["rounded_display_str"]
            assert _correct(client, deal_id, f["field_id"], "Diluted", "TEXT")["pe_premium_cap_pct"]["exc_status"] != "PROVISIONAL_INPUT"


# ---------------------------------------------------------------- enterprise value and EV / EBITDA


def _ev(sessions, deal_id, **changes):
    """Debt 40, cash 65, EBITDA 50 for FY26. Post-issue cap from the seed: 25 crore shares at 95 to 100 = INR 2,375 to 2,500 Cr."""
    ids = {}
    for name, value in (("total_debt", "40"), ("cash_and_equivalents", "65"), ("ebitda", "50")):
        spec = {"value": value, **FY26, **(changes.get(name) or {})}
        if name in changes and changes[name] is None:
            continue
        ids[name] = _add(sessions, deal_id, name, spec.pop("value"), "INR_CRORE", **spec)
    return ids


EV_CODES = ("enterprise_value_floor_cr", "enterprise_value_cap_cr", "ev_ebitda_floor", "ev_ebitda_cap")


def test_enterprise_value_agrees_everywhere_and_follows_corrections(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    ids = _ev(sessions, deal_id)
    with TestClient(app, headers=reviewer_headers) as client:
        m = _metrics(client, deal_id)
        assert [Decimal(m[c]["unrounded_dec_str"]) for c in EV_CODES] == [Decimal(x) for x in ("2350", "2475", "47", "49.5")]
        assert {"total_debt", "cash_and_equivalents", "ebitda", "price_band_cap", "post_issue_total_shares"} <= set(m["ev_ebitda_cap"]["input_lineage"])
        pack = Pack(client, deal_id)
        assert [pack.cell(c) for c in EV_CODES] == [2350, 2475, 47, 49.5]
        assert pack.note["Enterprise value at cap"] == "INR 2475.00 Cr" and pack.note["EV / EBITDA at cap"] == "49.50x"
        assert "full year FY26" in pack.paragraphs and "No adjustment is made for offer proceeds" in pack.paragraphs

        _correct(client, deal_id, ids["cash_and_equivalents"], "150", "INR_MILLION")  # 15 crore
        m = _correct(client, deal_id, ids["ebitda"], "40", "INR_CRORE")
        assert Decimal(m["ev_ebitda_cap"]["unrounded_dec_str"]) == Decimal("63.125")  # (2500 + 40 - 15) / 40
        pack = Pack(client, deal_id)
        assert pack.cell("enterprise_value_cap_cr") == 2525 and pack.cell("ev_ebitda_cap") == 63.125
        assert pack.note["EV / EBITDA at cap"] == "63.13x"


@pytest.mark.parametrize("changes,ev_reason,multiple_reason", [
    ({"total_debt": None}, "Total debt for FY26 not found", "Total debt for FY26 not found"),
    ({"cash_and_equivalents": {"period": "FY25"}}, "Cash for FY26 not found", "Cash for FY26 not found"),
    ({"cash_and_equivalents": {"status": "CONFLICTING"}}, "sources disagree", "sources disagree"),
    ({"total_debt": {"value": "-1"}}, "is negative", "is negative"),
    ({"cash_and_equivalents": {"acct_basis": "STANDALONE"}}, "mix consolidated and standalone", "mix consolidated and standalone"),
    ({"ebitda": {"acct_basis": "STANDALONE"}}, None, "mix consolidated and standalone"),
    ({"ebitda": {"period": "9MFY26"}}, None, "EBITDA for FY26 not found"),
    ({"ebitda": {"value": "-12"}}, None, "zero or negative"),
    ({"cash_and_equivalents": {"value": "9000"}}, None, "enterprise value is zero or negative"),
])
def test_enterprise_value_and_the_multiple_are_held_separately(workspace, changes, ev_reason, multiple_reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _ev(sessions, deal_id, **changes)
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
    if ev_reason:
        assert m["enterprise_value_cap_cr"]["unrounded_dec_str"] is None and ev_reason in m["enterprise_value_cap_cr"]["rounded_display_str"]
    else:
        assert m["enterprise_value_cap_cr"]["exc_status"] == "OK"
    assert m["ev_ebitda_cap"]["unrounded_dec_str"] is None and multiple_reason in m["ev_ebitda_cap"]["rounded_display_str"]


def test_a_stated_nil_balance_counts_and_a_held_multiple_reaches_the_files(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _ev(sessions, deal_id, total_debt={"value": "0"}, ebitda={"acct_basis": "STANDALONE"})
    with TestClient(app) as client:
        assert Decimal(_metrics(client, deal_id)["enterprise_value_cap_cr"]["unrounded_dec_str"]) == 2435
        pack = Pack(client, deal_id)
    assert pack.cell("enterprise_value_cap_cr") == 2435
    assert "mix consolidated and standalone" in pack.cell("ev_ebitda_cap") and "mix consolidated and standalone" in pack.note["EV / EBITDA at cap"]


# ---------------------------------------------------------------- growth over three full years


def test_growth_agrees_everywhere_and_follows_a_correction(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, ids = _seed(sessions)  # revenue 150, 200, 250 and PAT 15, 22, 30
    for year, value in (("FY24", "20"), ("FY25", "30"), ("FY26", "45")):
        _add(sessions, deal_id, "ebitda", value, "INR_CRORE", period=year, acct_basis="CONSOLIDATED")
    _add(sessions, deal_id, "revenue_from_operations", "190", "INR_CRORE", period="9MFY27", acct_basis="CONSOLIDATED")
    with TestClient(app, headers=reviewer_headers) as client:
        m = _metrics(client, deal_id)
        assert m["ebitda_cagr_pct"]["unrounded_dec_str"] == "50.0"                    # 45 / 20 = 2.25, square root 1.5
        assert close(m["pat_cagr_pct"]["unrounded_dec_str"], "41.4213562373")         # 30 / 15 = 2
        assert close(m["revenue_cagr_pct"]["unrounded_dec_str"], "29.0994448736")     # 250 / 150; the part year plays no role
        assert m["pat_cagr_pct"]["period"] == "FY24_TO_FY26"
        before = {c: x["excel_cell"] for c, x in m.items()}
        pack = Pack(client, deal_id)
        assert close(pack.cell("ebitda_cagr_pct"), "50") and close(pack.cell("revenue_cagr_pct"), "29.0994448736")
        assert all(before[c] == pack.cells[c] for c in ("ebitda_cagr_pct", "price_to_book_cap"))  # the screen names the right cell before any export
        assert pack.note["EBITDA growth per year, FY24 to FY26 (CAGR)"] == "50.00%"

        m = _correct(client, deal_id, ids["pat:FY26"], "60", "INR_CRORE")
        assert Decimal(m["pat_cagr_pct"]["unrounded_dec_str"]) == 100
        pack = Pack(client, deal_id)
        assert close(pack.cell("pat_cagr_pct"), "100") and pack.note["PAT growth per year, FY24 to FY26 (CAGR)"] == "100.00%"


@pytest.mark.parametrize("series,reason", [
    ([("FY24", "-5", "CONSOLIDATED"), ("FY25", "10", "CONSOLIDATED"), ("FY26", "20", "CONSOLIDATED")], "PAT for FY24 is zero or negative"),
    ([("FY24", "5", "CONSOLIDATED"), ("FY25", "-1", "CONSOLIDATED"), ("FY26", "20", "CONSOLIDATED")], "PAT for FY25 is zero or negative"),
    ([("FY25", "10", "CONSOLIDATED"), ("FY26", "20", "CONSOLIDATED")], "PAT for FY24 not found"),
    ([("FY24", "5", "CONSOLIDATED"), ("FY25", "10", "CONSOLIDATED"), ("9MFY26", "20", "CONSOLIDATED")], "PAT for FY26 not found"),
    ([("FY24", "5", "STANDALONE"), ("FY25", "10", "CONSOLIDATED"), ("FY26", "20", "CONSOLIDATED")], "the years mix consolidated and standalone"),
    ([("FY24", "5", "NOT_APPLICABLE"), ("FY25", "10", "NOT_APPLICABLE"), ("FY26", "20", "NOT_APPLICABLE")], "do not say whether"),
])
def test_growth_is_held_across_a_loss_a_gap_or_a_change_of_basis(workspace, series, reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions, pat_series=series)
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
    assert m["pat_cagr_pct"]["unrounded_dec_str"] is None and reason in m["pat_cagr_pct"]["rounded_display_str"]
    assert m["revenue_cagr_pct"]["exc_status"] == "OK"


def test_a_held_growth_rate_reaches_the_files_beside_reconciliation_rows(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions, pat_series=[("FY24", "-5", "CONSOLIDATED"), ("FY25", "10", "CONSOLIDATED"), ("FY26", "30", "CONSOLIDATED")])
    _add(sessions, deal_id, "nav_per_share", "6.82", "INR", method=TABLE, **FY26)  # adds a reconciliation row above the growth block
    with TestClient(app) as client:
        pack = Pack(client, deal_id)
    assert "zero or negative" in pack.cell("pat_cagr_pct") and "zero or negative" in pack.note["PAT growth per year, FY24 to FY26 (CAGR)"]
    assert close(pack.cell("self_reconcile_nav_fy26"), "6.8181818182") and close(pack.cell("revenue_cagr_pct"), "29.0994448736")


# ---------------------------------------------------------------- anchor concentration


def _anchors(sessions, deal_id, rows, total):
    """Investor rows as (name, shares). Returns the field ids of the share counts."""
    ids = []
    for i, (name, shares) in enumerate(rows, 1):
        key = f"ALLOCATION_{i:04d}"
        _add(sessions, deal_id, "anchor_investor_names", name, "TEXT", period=key, domain="anchor_book")
        ids.append(shares and _add(sessions, deal_id, "anchor_per_investor_shares", shares, "SHARES", period=key, domain="anchor_book"))
    if total:
        _add(sessions, deal_id, "anchor_total_shares", total, "SHARES", domain="anchor_book")
    return ids


TWELVE = [(f"Invented Fund {chr(64 + n)}", str(n * 1000)) for n in range(1, 13)]  # 1,000 to 12,000 shares, 78,000 in all


def test_anchor_concentration_agrees_everywhere_and_follows_a_correction(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    ids = _anchors(sessions, deal_id, TWELVE, "78000")
    with TestClient(app, headers=reviewer_headers) as client:
        m = _metrics(client, deal_id)
        assert close(m["anchor_top_five_pct"]["unrounded_dec_str"], "64.1025641026")  # 12+11+10+9+8 = 50 of 78
        assert close(m["anchor_top_ten_pct"]["unrounded_dec_str"], "96.1538461538")   # all but 1 and 2: 75 of 78
        pack = Pack(client, deal_id)
        assert close(pack.cell("anchor_top_five_pct"), "64.1025641026") and close(pack.cell("anchor_top_ten_pct"), "96.1538461538")
        assert pack.note["Share of the five largest anchor investors"] == "64.10%" and pack.note["Invented Fund L"] == "12,000"
        assert "Invented Fund B" not in pack.note and "domestic institutions is not calculated" in pack.paragraphs
        ws = pack.values["06_Anchor_&_Exposure"]
        shares = {r[0]: r[5] for r in ws.iter_rows(min_row=40, values_only=True) if r[1] == "SHARES"}
        assert close(shares["Invented Fund L"], "15.3846153846") and close(shares["Invented Fund A"], "1.2820512821")

        m = _correct(client, deal_id, ids[0], "2000", "SHARES")  # the rows now exceed the printed total
        assert m["anchor_top_five_pct"]["exc_status"] == "INCOMPLETE_BOOK" and "79,000 shares, not the printed total of 78,000" in m["anchor_top_five_pct"]["rounded_display_str"]
        pack = Pack(client, deal_id)
        assert "79,000" in pack.cell("anchor_top_five_pct") and "79,000" in pack.note["Share of the five largest anchor investors"]
        assert "Invented Fund L" not in pack.note


def test_repeated_names_are_one_investor_and_a_short_book_says_so(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    rows = [("Invented Fund A Ltd", "100"), ("Invented Fund B", "300"), ("Invented Fund A Limited", "250"), ("Invented Fund C", "50"),
            ("Invented Fund D", "100"), ("Invented Fund E", "100"), ("Invented Fund F", "100")]
    _anchors(sessions, deal_id, rows, "1000")
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
        assert Decimal(m["anchor_top_five_pct"]["unrounded_dec_str"]) == 95  # A 350, B 300, D, E and F 100 each
        assert Decimal(m["anchor_top_ten_pct"]["unrounded_dec_str"]) == 100 and m["anchor_top_ten_pct"]["formula_variant"] == "WHOLE_BOOK_OF_6"
        pack = Pack(client, deal_id)
    assert pack.cell("anchor_top_five_pct") == 95 and pack.note["Invented Fund A Ltd"] == "350"
    assert "fewer than ten investors (6)" in pack.paragraphs


@pytest.mark.parametrize("rows,total,reason", [
    ([], None, "no investor allocation was read"),
    (TWELVE, None, "Total anchor shares not found"),
    (TWELVE[:-1], "78000", "add up to 66,000 shares"),
    ([("Invented Fund A", "100"), ("Invented Fund B", None)], "200", "Shares of Invented Fund B not found"),
])
def test_concentration_is_held_until_the_book_is_complete(workspace, rows, total, reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _anchors(sessions, deal_id, rows, total)
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
    for code in ("anchor_top_five_pct", "anchor_top_ten_pct"):
        assert m[code]["unrounded_dec_str"] is None and reason in m[code]["rounded_display_str"]


def test_an_offer_without_an_anchor_book_says_not_applicable(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _add(sessions, deal_id, "anchor_total_shares", None, "SHARES", domain="anchor_book", status="NOT_APPLICABLE")
    with TestClient(app) as client:
        assert "no anchor book applies" in _metrics(client, deal_id)["anchor_top_ten_pct"]["rounded_display_str"]
        assert "no anchor book applies" in Pack(client, deal_id).cell("anchor_top_ten_pct")


# ---------------------------------------------------------------- checks shared by every ratio (cases from an independent review)


@pytest.mark.parametrize("changes,status", [
    ({"raw_value": "40 to 50", "norm_dec": None}, "UNPARSEABLE_INPUT"),
    ({"norm_unit": "INR_CRORE"}, "UNIT_MISMATCH"),
    ({"doc_id": None}, "UNCITED_INPUT"),
    ({"pdf_page_index": None}, "UNCITED_INPUT"),
    ({"verbatim_quote": None}, "UNCITED_INPUT"),
])
def test_an_input_without_one_number_a_unit_or_a_citation_is_held(workspace, changes, status):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _add(sessions, deal_id, "nav_per_share", "40", "INR", **FY26)
    _set(sessions, deal_id, "nav_per_share", "FY26", **changes)
    with TestClient(app) as client:
        assert _metrics(client, deal_id)["price_to_book_cap"]["exc_status"] == status


def test_two_figures_for_one_year_are_a_conflict_and_equal_ones_are_not(workspace):  # noqa: F811
    app, sessions = workspace
    for second, status in (("12", "BLOCKED_CONFLICT"), ("6.82", "OK")):
        deal_id, _ = _seed(sessions)
        _add(sessions, deal_id, "nav_per_share", "6.82", "INR", **FY26)
        _add(sessions, deal_id, "nav_per_share", second, "INR", period="FY2026", acct_basis="CONSOLIDATED")
        with TestClient(app) as client:
            assert _metrics(client, deal_id)["price_to_book_cap"]["exc_status"] == status


@pytest.mark.parametrize("field,changes,reason", [
    ("price_band_floor", {"norm_dec": "130", "raw_value": "130"}, "the floor price is above the cap price"),
    ("price_band_cap", {"val_status": "NEEDS_REVIEW"}, "Cap price is a low-confidence reading"),
    ("post_issue_total_shares", {"val_status": "NEEDS_REVIEW"}, "Post-issue share count is a low-confidence reading"),
])
def test_an_unsettled_price_or_share_count_is_held_in_the_workbook_too(workspace, field, changes, reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _add(sessions, deal_id, "nav_per_share", "5", "INR", **FY26)
    _ev(sessions, deal_id)
    _set(sessions, deal_id, field, **changes)
    codes = ["enterprise_value_cap_cr", "ev_ebitda_cap"] + (["price_to_book_cap"] if field.startswith("price") else [])
    with TestClient(app) as client:
        m = _metrics(client, deal_id)
        pack = Pack(client, deal_id)
    for code in codes:
        assert reason in m[code]["rounded_display_str"] and reason in pack.cell(code)


# ---------------------------------------------------------------- second outside review


@pytest.mark.parametrize("alias_first", [True, False])
def test_the_long_and_short_spelling_of_a_year_are_one_year_everywhere(workspace, alias_first):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _add(sessions, deal_id, "nav_per_share", "6.82", "INR", **FY26)
    _ev(sessions, deal_id)
    with TestClient(app) as client:
        plain = _metrics(client, deal_id)
        for name in ("total_debt", "ebitda", "nav_per_share", "revenue_from_operations", "pat", "net_worth"):
            _set(sessions, deal_id, name, "FY26", period="FY2026")
        m = _metrics(client, deal_id)
        for code in ("price_to_book_cap", *EV_CODES, "revenue_cagr_pct", "pat_cagr_pct"):
            assert m[code]["exc_status"] == "OK" and m[code]["unrounded_dec_str"] == plain[code]["unrounded_dec_str"], code
        pack = Pack(client, deal_id)  # Pack itself requires every cell to match the engine
        assert pack.cell("enterprise_value_cap_cr") == 2475 and close(pack.cell("price_to_book_cap"), "14.6627565982")
        assert pack.note["EV / EBITDA at cap"] == "49.50x"

    other, _ = _seed(sessions)
    for period, value in (("FY2026", "40"), ("FY26", "41"))[::1 if alias_first else -1]:
        _add(sessions, other, "total_debt", value, "INR_CRORE", period=period, acct_basis="CONSOLIDATED")
    _add(sessions, other, "cash_and_equivalents", "65", "INR_CRORE", **FY26)
    with TestClient(app) as client:
        assert _metrics(client, other)["enterprise_value_cap_cr"]["exc_status"] == "BLOCKED_CONFLICT"


@pytest.mark.parametrize("status,held", [("CONFLICTING", "BLOCKED_CONFLICT"), ("NEEDS_REVIEW", "PROVISIONAL_INPUT")])
def test_a_peer_whose_name_is_open_stops_the_median(workspace, status, held):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _peers(sessions, deal_id, "10", "30")
    _set(sessions, deal_id, "peer_company_names", "PEER_0002", val_status=status)
    with TestClient(app) as client:
        median = _metrics(client, deal_id)["peer_median_pe"]
        assert median["exc_status"] == held and "name is not settled" in median["rounded_display_str"]
        assert Pack(client, deal_id).cell("peer_median_pe").startswith("N/A")


def test_only_the_plain_words_basic_or_diluted_settle_the_peer_basis(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    basis = _eps(sessions, deal_id, "basic")
    _peers(sessions, deal_id, "20", "30")
    with TestClient(app, headers=reviewer_headers) as client:
        for gap in ({"doc_id": None}, {"pdf_page_index": None}, {"verbatim_quote": None}):
            with sessions() as db:
                was = {k: getattr(db.get(ExtractedField, basis), k) for k in gap}
            _set(sessions, deal_id, "peer_pe_basis", **gap)
            assert _metrics(client, deal_id)["pe_premium_cap_pct"]["exc_status"] == "UNCITED_INPUT", gap
            _set(sessions, deal_id, "peer_pe_basis", **was)
        ok = _metrics(client, deal_id)["pe_premium_cap_pct"]
        assert ok["exc_status"] == "OK" and ok["input_lineage"]["peer_pe_basis"]["field_id"] == basis
        for answer, status in (("not basic", "UNCONFIRMED_BASIS"), ("basic or diluted", "UNCONFIRMED_BASIS"), ("Basic EPS", "OK")):
            assert _correct(client, deal_id, basis, answer, "TEXT")["pe_premium_cap_pct"]["exc_status"] == status, answer


def test_a_balance_with_no_stated_basis_is_held_until_a_reviewer_sets_it(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    ids = _ev(sessions, deal_id, cash_and_equivalents={"acct_basis": "NOT_APPLICABLE"})
    with TestClient(app, headers=reviewer_headers) as client:
        m = _metrics(client, deal_id)["enterprise_value_cap_cr"]
        assert m["exc_status"] == "NON_COMPARABLE_BASIS" and "does not say whether cash is standalone or consolidated" in m["rounded_display_str"]
        # A new amount says nothing about the basis, so the hold stays in the engine, the workbook and the note.
        m = _correct(client, deal_id, ids["cash_and_equivalents"], "60", "INR_CRORE")
        assert m["enterprise_value_cap_cr"]["exc_status"] == m["ev_ebitda_cap"]["exc_status"] == "NON_COMPARABLE_BASIS"
        pack = Pack(client, deal_id)
        assert "standalone or consolidated" in pack.cell("enterprise_value_cap_cr") and "standalone or consolidated" in pack.note["Enterprise value at cap"]
        # Stated on another basis, it still cannot be combined. Stated on the same one, it can.
        m = _correct(client, deal_id, ids["cash_and_equivalents"], "60", "INR_CRORE", acct_basis="STANDALONE")
        assert "mix consolidated and standalone" in m["enterprise_value_cap_cr"]["rounded_display_str"]
        m = _correct(client, deal_id, ids["cash_and_equivalents"], "60", "INR_CRORE", acct_basis="CONSOLIDATED")
        assert Decimal(m["enterprise_value_cap_cr"]["unrounded_dec_str"]) == 2480
        m = _correct(client, deal_id, ids["cash_and_equivalents"], "65", "INR_CRORE")  # the stated basis stays in force
        assert Decimal(m["enterprise_value_cap_cr"]["unrounded_dec_str"]) == 2475
        pack = Pack(client, deal_id)
        assert pack.cell("enterprise_value_cap_cr") == 2475 and "consolidated basis" in pack.tables
        assert "consolidated basis stated by reviewer_test" in pack.tables
        ledger = [str(row[2]) for row in pack.values["08_Lineage_&_Sources"].iter_rows(values_only=True) if row[0] == "cash_and_equivalents"]
        assert ledger == ["FY26 / NOT_APPLICABLE (CONSOLIDATED stated by reviewer_test)"]
        field = next(f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["field_name"] == "cash_and_equivalents")
        assert (field["acct_basis"], field["override_basis"]) == ("NOT_APPLICABLE", "CONSOLIDATED")  # the extracted row is untouched
        m = _correct(client, deal_id, ids["cash_and_equivalents"], "65", "INR_CRORE", acct_basis="NOT_STATED")  # withdrawn again
        assert m["enterprise_value_cap_cr"]["exc_status"] == "NON_COMPARABLE_BASIS"
        m = _correct(client, deal_id, ids["cash_and_equivalents"], "64", "INR_CRORE")
        assert m["enterprise_value_cap_cr"]["exc_status"] == "NON_COMPARABLE_BASIS"  # and it does not come back by itself


def test_a_carried_basis_keeps_the_name_of_the_reviewer_who_stated_it(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    cash = _ev(sessions, deal_id, cash_and_equivalents={"acct_basis": "NOT_APPLICABLE"})["cash_and_equivalents"]
    with sessions() as db:
        deal = db.get(Deal, deal_id)
        for who, value, basis in (("first", "65", "CONSOLIDATED"), ("second", "60", None), ("third", "61", "CONSOLIDATED"), ("fourth", "61", "STANDALONE")):
            apply_field_override(db, deal, FieldOverrideCreate(field_id=cash, revised_value=value, revised_unit="INR_CRORE", acct_basis=basis,
                                                               reason="Checked against the page", reviewer_id=who))
            [ev] = [v for v in build_effective_field_map(db, deal_id)[1]["cash_and_equivalents"] if v.field_id == cash]
            stated_by = "fourth" if who == "fourth" else "first"
            assert f"Override by {who} " in ev.source_desc and ev.source_desc.endswith(f"basis stated by {stated_by}")


@pytest.mark.parametrize("year,status", [("FY26", "BLOCKED_CONFLICT"), ("FY25", "OK")])
def test_a_disputed_year_end_share_count_holds_price_to_book_for_that_year_only(workspace, year, status):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _add(sessions, deal_id, "nav_per_share", "7.50", "INR", **FY26)
    for y, count in (("FY25", "180000000"), ("FY26", "200000000")):  # 150 crore / 20 crore shares = 7.50
        _add(sessions, deal_id, "period_end_shares", count, "SHARES", period=y, acct_basis="NOT_APPLICABLE", status="CONFLICTING" if y == year else "EXTRACTED")
    _set(sessions, deal_id, "pre_post_issue_share_count", val_status="CONFLICTING")  # a disputed stand-in does not matter beside a year-end count
    with TestClient(app) as client:
        m = _metrics(client, deal_id)["price_to_book_cap"]
    assert m["exc_status"] == status and (status == "OK" or "share count at the end of FY26: sources disagree" in m["rounded_display_str"])


def test_a_basis_printed_in_the_source_cannot_be_changed_by_an_override(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    ids = _ev(sessions, deal_id)
    price = _add(sessions, deal_id, "nii_subscription_times", "2", "RATIO", domain="subscription_market")
    with TestClient(app, headers=reviewer_headers) as client:
        for field_id, unit, reason in ((ids["total_debt"], "INR_CRORE", "consolidated basis"), (price, "RATIO", "no accounting basis")):
            r = client.post(f"/api/cases/{deal_id}/overrides", json={"field_id": field_id, "revised_value": "40", "revised_unit": unit,
                                                                     "reason": "Checked against the page", "acct_basis": "STANDALONE"})
            assert r.status_code == 400 and reason in r.text


def test_growth_is_held_until_the_basis_of_a_corrected_year_is_stated(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, ids = _seed(sessions, pat_series=[("FY24", "15", "CONSOLIDATED"), ("FY25", "22", "CONSOLIDATED"), ("FY26", "30", "NOT_APPLICABLE")])
    with TestClient(app, headers=reviewer_headers) as client:
        m = _correct(client, deal_id, ids["pat:FY26"], "60", "INR_CRORE")["pat_cagr_pct"]
        assert m["exc_status"] == "NON_COMPARABLE_BASIS" and "whether FY26 is standalone or consolidated" in m["rounded_display_str"]
        m = _correct(client, deal_id, ids["pat:FY26"], "60", "INR_CRORE", acct_basis="CONSOLIDATED")["pat_cagr_pct"]
        assert Decimal(m["unrounded_dec_str"]) == 100


@pytest.mark.parametrize("changes,status,reason", [
    ({"raw_value": "0", "norm_dec": "0"}, "UNRECONCILED_INPUT", "net worth for FY26 is zero or negative"),
    ({"raw_value": "-80", "norm_dec": "-80"}, "UNRECONCILED_INPUT", "net worth for FY26 is zero or negative"),
    ({"val_status": "CONFLICTING"}, "BLOCKED_CONFLICT", "net worth for FY26: sources disagree"),
])
def test_a_net_worth_that_speaks_against_the_nav_holds_both_ratios(workspace, reviewer_headers, changes, status, reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    nav = _add(sessions, deal_id, "nav_per_share", "6.82", "INR", method=TABLE, **FY26)
    _set(sessions, deal_id, "net_worth", "FY26", **changes)
    with TestClient(app, headers=reviewer_headers) as client:
        m = _metrics(client, deal_id)
        for code in ("price_to_book_floor", "price_to_book_cap"):
            assert m[code]["exc_status"] == status and m[code]["unrounded_dec_str"] is None and reason in m[code]["rounded_display_str"]
        if status == "BLOCKED_CONFLICT":
            return
        pack = Pack(client, deal_id)
        assert reason in pack.cell("price_to_book_cap") and reason in pack.note["Price to book at cap"] and "Price to book" in pack.note["Held"]
        m = _correct(client, deal_id, nav, "6.82", "INR")["price_to_book_cap"]
        assert m["exc_status"] == "OK" and m["formula_variant"] == "REVIEWER_NAV_DIFFERS"
        assert f"Set by a reviewer, but {reason}" in Pack(client, deal_id).paragraphs


def test_a_nav_with_nothing_to_check_it_against_is_used_and_labelled(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _add(sessions, deal_id, "nav_per_share", "5", "INR", **FY26)
    _set(sessions, deal_id, "net_worth", "FY26", acct_basis="STANDALONE")
    _set(sessions, deal_id, "net_worth", "FY26", raw_value=None, norm_dec=None, val_status="MISSING_CRITICAL")
    with TestClient(app) as client:
        assert _metrics(client, deal_id)["price_to_book_cap"]["formula_variant"] == "PRINTED_NAV_NOT_CROSS_CHECKED"


@pytest.mark.parametrize("field,changes,reason", [
    ("anchor_investor_names", {"raw_value": None}, "name was not read"),
    ("anchor_investor_names", {"val_status": "NEEDS_REVIEW"}, "low-confidence reading"),
    ("anchor_per_investor_shares", {"val_status": "NEEDS_REVIEW"}, "low-confidence reading"),
    ("anchor_per_investor_shares", {"raw_value": "12000.5", "norm_dec": "12000.5"}, "not a whole number"),
    ("anchor_per_investor_shares", {"period": "ALLOCATION_0099"}, "do not pair up"),
])
def test_a_matching_total_does_not_excuse_one_unreliable_investor_row(workspace, field, changes, reason):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _anchors(sessions, deal_id, TWELVE, "78000")
    _set(sessions, deal_id, field, "ALLOCATION_0012", **changes)
    with TestClient(app) as client:
        m = _metrics(client, deal_id)["anchor_top_five_pct"]
    assert m["unrounded_dec_str"] is None and reason in m["rounded_display_str"], m["rounded_display_str"]


def test_a_private_and_a_public_company_of_one_name_stay_two_investors(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _anchors(sessions, deal_id, [("Beta Capital Private Limited", "50"), ("Beta Capital Limited", "30"), ("BETA CAPITAL LTD.", "20")], "100")
    with TestClient(app) as client:
        pack = Pack(client, deal_id)
    assert pack.note["Beta Capital Private Limited"] == "50" and pack.note["Beta Capital Limited"] == "50"
    assert "fewer than five investors (2)" in pack.paragraphs


def test_a_basis_taken_from_the_whole_document_is_labelled_in_the_ledger_with_its_page(workspace):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    _ev(sessions, deal_id)
    how = "Basis: this table does not repeat it; every restated statement in the document is consolidated (first at PDF p.41)."
    _set(sessions, deal_id, "cash_and_equivalents", "FY26", confidence_basis=f"Printed table row. {how}")
    with TestClient(app) as client:
        assert _metrics(client, deal_id)["enterprise_value_cap_cr"]["exc_status"] == "OK"
        rows = Pack(client, deal_id).values["08_Lineage_&_Sources"].iter_rows(values_only=True)
    assert [row[8] for row in rows if row[0] == "cash_and_equivalents"] == [how]
