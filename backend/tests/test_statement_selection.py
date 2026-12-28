"""Which printed figure the case uses. Layouts mirror real filings; every value and name is synthetic."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.config_loader import get_field_catalog
from app.services.conflict_detector import CandidateObservation, reconcile_candidates
from app.services.restated_table_parser import Cell, Line, is_primary_statement, map_label, parse_amount, parse_financial_tables

UNIT = "(₹ in million)"


def _row(y, label, vals, x=(310, 379, 449, 518)):
    return Line(y=y, cells=[Cell(77, 185, label)] + [Cell(e - 28, e, v) for e, v in zip(x, vals)])


def _read(lines, name, text=UNIT):
    return {p.period: p.raw_value for p in parse_financial_tables(lines, text) if p.field_name == name}


def _obs(name, value, period="FY26", basis="NOT_APPLICABLE", authority=1, page=1, unit="INR_CRORE", method="RESTATED_TABLE_GEOMETRY"):
    return CandidateObservation(
        field_name=name, domain="financials_kpis", sot_domain="x", is_mandatory=True, missing_severity="CRITICAL", doc_id="d1",
        doc_name="synthetic.pdf", doc_type="RHP", source_tier=1, confidentiality="PUBLIC", page_id=f"p{page}", pdf_page_index=page,
        printed_page_label=None, section_ref=None, raw_value=value, raw_unit=unit, norm_dec=value, norm_unit=unit, period=period,
        acct_basis=basis, verbatim_quote=f"{name} {value}", extraction_method=method, confidence=0.95, confidence_basis="t", authority=authority)


def _decide(*obs):
    decisions, _ = reconcile_candidates(list(obs), get_field_catalog(), 0.8, Decimal("0.05"))
    return {(d.selected.period, d.selected.acct_basis): (d.selected.raw_value, d.val_status) for d in decisions}


def test_left_aligned_years_over_right_aligned_figures_do_not_shift_a_column():
    lines = [Line(543, [Cell(77, 120, "Particulars"), Cell(196, 309, "Three months ended June 30,"), Cell(320, 343, "Fiscal")]),
             Line(554, [Cell(196, 214, "2026"), Cell(320, 339, "2026"), Cell(390, 408, "2025"), Cell(459, 477, "2024")]),
             _row(596, "Net cash flow from operating", ["(11.00)", "(22.00)", "(33.00)", "44.00"])]
    assert _read(lines, "operating_cash_flow") == {"3MFY27": "(11.00)", "FY26": "(22.00)", "FY25": "(33.00)", "FY24": "44.00"}


@pytest.mark.parametrize("top", [
    [Cell(e - 20, e - 9, "As at") for e in (310, 379, 449, 518)],
    [Cell(77, 120, "Particulars"), Cell(395, 410, "As at")],
], ids=["one_per_column", "one_for_the_table"])
def test_fused_dates_under_as_at_head_their_own_columns(top):
    lines = [Line(100, top),
             Line(107, [Cell(258, 379, "September 30, 2026 September 30, 2025"), Cell(405, 449, "March 31, 2026"), Cell(474, 518, "March 31, 2025")]),
             _row(125, "Total Equity", ["400.00", "300.00", "200.00", "100.00"])]
    assert _read(lines, "net_worth") == {"6MFY27": "400.00", "6MFY26": "300.00", "FY26": "200.00", "FY25": "100.00"}


def _ebitda(value, quote, **kw):
    c = _obs("ebitda", value, basis="CONSOLIDATED", **kw)
    c.verbatim_quote = quote
    return c


def test_ebitda_with_and_without_other_income_are_two_measures_not_a_conflict():
    kept, other = _ebitda("60.00", "EBITDA (excluding other income) 60.00"), _ebitda("75.00", "EBITDA (6) 75.00", page=2)
    assert _decide(other, kept) == {("FY26", "CONSOLIDATED"): ("60.00", "EXTRACTED")}
    assert 'also prints "EBITDA (6)" as 75.00 (PDF p.2)' in kept.confidence_basis


def test_only_a_plain_ebitda_on_the_same_basis_is_set_aside():
    for label in ("Adjusted EBITDA", "EBITDA before exceptional items", "EBITDA (adjusted)", "Operating EBITDA"):
        kept, other = _ebitda("60.00", "EBITDA (excluding other income) 60.00"), _ebitda("75.00", f"{label} 75.00", page=2)
        assert [status for _, status in _decide(other, kept).values()] == ["CONFLICTING"], label
        assert "also prints" not in kept.confidence_basis
    for label in ("EBITDA including other income", "EBITDA (₹ in crore)", "EBITDA*"):
        kept, other = _ebitda("60.00", "EBITDA (excluding other income) 60.00"), _ebitda("(75.00)", f"{label} (75.00)", page=2)
        other.norm_dec = "-75.00"
        assert _decide(other, kept) == {("FY26", "CONSOLIDATED"): ("60.00", "EXTRACTED")}, label
    kept, other = _ebitda("60.00", "EBITDA excluding other income 60.00"), _ebitda("75.00", "Adjusted EBITDA (J) = (G) + (H) 75.00", page=2)
    other.authority = 2  # ranked below by its label, so it is named and not used
    assert _decide(other, kept) == {("FY26", "CONSOLIDATED"): ("60.00", "EXTRACTED")}
    assert 'also prints "Adjusted EBITDA" as 75.00 (PDF p.2), which is not used' in kept.confidence_basis
    kept, other = _ebitda("60.00", "EBITDA (excluding other income) 60.00"), _ebitda("75.00", "EBITDA 75.00", page=2)
    other.acct_basis = "STANDALONE"
    assert _decide(other, kept) == {("FY26", "CONSOLIDATED"): ("60.00", "EXTRACTED"), ("FY26", "STANDALONE"): ("75.00", "EXTRACTED")}


@pytest.mark.parametrize("raw,value", [("(67.05%", None), ("67.05%)", None), ("(67.05)%", "-67.05"), ("(67.05%)", "-67.05"), ("−67.05%", "-67.05"), ("67.05%", "67.05")])
def test_a_lost_bracket_gives_no_value_and_keeps_the_columns(raw, value):
    lines = _annual(100, _row(112, "Return on net worth (%)", [raw, "(4.00)%", "5.86%"]))
    got = {p.period: p.norm_dec for p in parse_financial_tables(lines, "") if p.field_name == "roe_ronw_pct"}
    assert got == {**({"FY26": value} if value else {}), "FY25": "-4.00", "FY24": "5.86"}


def test_two_plain_ebitda_figures_stay_a_conflict():
    (_raw, status), = _decide(_ebitda("60.00", "EBITDA 60.00"), _ebitda("75.00", "EBITDA (6) 75.00", page=2)).values()
    assert status == "CONFLICTING"


def test_a_share_beside_an_amount_is_not_an_amount():
    lines = _annual(100, _row(112, "Revenue from operations", ["900.00", "100.00%", "700.00"]))
    assert _read(lines, "revenue_from_operations") == {"FY26": "900.00", "FY24": "700.00"}


def test_a_label_that_runs_on_below_its_figures_is_joined():
    lines = _annual(100, _row(112, "Net Cash generated from", ["11.00", "(22.00)", "33.00"]), Line(123, [Cell(77, 200, "Operating Activities (A)")]),
                    _row(140, "Net Cash generated from", ["1.00", "2.00", "3.00"]), Line(151, [Cell(77, 200, "Investing Activities (B)")]))
    assert _read(lines, "operating_cash_flow") == {"FY26": "11.00", "FY25": "(22.00)", "FY24": "33.00"}
    text = "Rupees in crore"
    quotes = {p.quote for p in parse_financial_tables(lines, text) if p.field_name == "operating_cash_flow"}
    assert quotes == {"Net Cash generated from Operating Activities (A) 11.00 (22.00) 33.00"}


@pytest.mark.parametrize("label", [
    "Net cash flow (used in) / generated from operating activities (A)", "Net cash (used in)/ Generated from operating activities",
    "Net Cash generated from Operating Activities (A)", "Net cash inflow/(outflow) from operating activities", "Net cash flows from operating activities"])
def test_operating_cash_flow_is_read_under_its_usual_labels(label):
    assert map_label(label) == ("operating_cash_flow", "amount")


@pytest.mark.parametrize("label", ["Net cash used in operating activities", "Net cash from investing activities",
                                   "Net cash flow from operating activities as a % of revenue"])
def test_a_label_without_a_sure_sign_or_meaning_is_no_operating_cash_flow(label):
    assert map_label(label) is None


def test_a_negative_percentage_keeps_its_sign_wherever_the_sign_for_percent_stands():
    assert [str(parse_amount(t)) for t in ("(67.05%)", "(4.00)%", "(4.00 %)", "-4.00%", "4.00%")] == ["-67.05", "-4.00", "-4.00", "-4.00", "4.00"]
    lines = _annual(100, _row(112, "Return on net worth (%)", ["(67.05%)", "(4.00)%", "5.86%"]))
    values = [(p.period, p.norm_dec) for p in parse_financial_tables(lines, "") if p.field_name == "roe_ronw_pct"]
    assert values == [("FY26", "-67.05"), ("FY25", "-4.00"), ("FY24", "5.86")]


def _annual(y, *rows):
    return [Line(y, [Cell(77, 120, "Particulars")] + [Cell(e - 50, e, f"Fiscal {n}") for e, n in zip((310, 379, 449), (2026, 2025, 2024))]), *rows]


def test_subsidiary_tables_are_not_the_issuers_figures():
    own = _annual(100, _row(112, "Revenue from operations", ["900.00", "800.00", "700.00"]))
    note = [Line(140, [Cell(77, 400, "Summarised financial information for non-controlling interests")])]
    sub = _annual(160, _row(172, "Revenue from operations", ["90.00", "8.00", "7.00"]))
    assert _read(own + note + sub, "revenue_from_operations") == {"FY26": "900.00", "FY25": "800.00", "FY24": "700.00"}
    profile = UNIT + "\nthe shareholding pattern of Example Subsidiary is as follows:"
    assert _read(sub, "revenue_from_operations", profile) == {}
    assert _read(sub, "revenue_from_operations", UNIT + "\nthe shareholding pattern of our Company is as follows:")


def test_primary_statement_page_is_recognised():
    assert is_primary_statement("Annexure II - Restated Consolidated Summary Statement of Profit and Loss\nParticulars")
    assert not is_primary_statement("Notes to the Restated Consolidated Summary Statements\nRevenue from operations")


def test_restated_statement_outranks_other_tables():
    assert _decide(_obs("revenue_from_operations", "156.4", basis="CONSOLIDATED", page=401),
                   _obs("revenue_from_operations", "1293.8", basis="CONSOLIDATED", authority=0, page=363)) == {
        ("FY26", "CONSOLIDATED"): ("1293.8", "EXTRACTED")}


def test_unsettled_difference_inside_one_document_is_held():
    held = _decide(_obs("revenue_from_operations", "156.4", basis="CONSOLIDATED"), _obs("revenue_from_operations", "1293.8", page=94))
    assert {status for _, status in held.values()} == {"CONFLICTING"}
    rounding = _decide(_obs("revenue_from_operations", "1293.8"), _obs("revenue_from_operations", "1293.77", page=94))
    assert {status for _, status in rounding.values()} == {"EXTRACTED"}


def test_plain_ebitda_is_preferred_to_adjusted_and_fraction_is_the_same_percentage():
    assert _decide(_obs("ebitda", "-37.1", authority=2), _obs("ebitda", "-63.3")) == {("FY26", "NOT_APPLICABLE"): ("-63.3", "EXTRACTED")}
    assert _decide(_obs("roe_ronw_pct", "0.45", unit="PERCENT"), _obs("roe_ronw_pct", "45.08", unit="PERCENT", page=2)) == {
        ("FY26", "NOT_APPLICABLE"): ("45.08", "EXTRACTED")}
    apart = _decide(_obs("roe_ronw_pct", "0.45", unit="PERCENT"), _obs("roe_ronw_pct", "38.00", unit="PERCENT", page=2))
    assert {status for _, status in apart.values()} == {"CONFLICTING"}


def test_net_worth_line_replaces_total_equity_only_where_they_differ():
    assert _decide(_obs("net_worth", "264.7", basis="CONSOLIDATED"), _obs("net_worth", "271.5", authority=0, page=441)) == {
        ("FY26", "NOT_APPLICABLE"): ("271.5", "EXTRACTED")}
    assert _decide(_obs("net_worth", "264.7", basis="CONSOLIDATED"), _obs("net_worth", "264.7", authority=0, page=441)) == {
        ("FY26", "CONSOLIDATED"): ("264.7", "EXTRACTED")}
    assert _decide(_obs("net_worth", "264.7", basis="CONSOLIDATED")) == {("FY26", "CONSOLIDATED"): ("264.7", "EXTRACTED")}


def test_undated_table_repeat_is_dropped_only_when_the_figure_is_dated():
    stray = _obs("pat", "2.6", period="IPO_OFFER", method="PDFPLUMBER_TABLE")
    assert set(_decide(stray, _obs("pat", "-148.9"))) == {("FY26", "NOT_APPLICABLE")}
    assert set(_decide(stray)) == {("IPO_OFFER", "NOT_APPLICABLE")}


def _scoped(caption, y=80):
    return [Line(y, [Cell(77, 400, caption)]), *_annual(y + 20, _row(y + 32, "Revenue from operations", ["90.00", "80.00", "70.00"]))]


@pytest.mark.parametrize("caption,kept", [
    ("Consolidated results of the Company and its subsidiaries", True),
    ("Restated financial information of our Company, excluding subsidiaries", True),
    ("Sub-division of equity shares and results of the Company", True),
    ("Financial performance of our joint venture", False),
    ("Proforma statement of profit and loss", False),
    ("Division-wise results: Kitchen division", False),
    ("Key financial information of our Group Companies", False),
    ("Financial information of our Promoter, Delta Holdings Limited", False),
    ("Comparison with listed industry peers", False),
    ("Carve-out financial statements of the Target Company", False),
    ("Our Company, our Promoters, members of the Promoter Group and the Selling Shareholders", True),
    ("Shareholding of our Promoters and results of the Company", True),
    ("Summary financial information", True),
])
def test_group_wording_is_the_issuer_and_named_scopes_are_not(caption, kept):
    assert bool(_read(_scoped(caption), "revenue_from_operations")) is kept


def test_a_mixed_page_keeps_only_the_issuers_table():
    page = [Line(40, [Cell(77, 400, "Notes to the Restated Consolidated Financial Statements")]),
            *_scoped("Results of Delta Ltd, our wholly owned subsidiary"),
            Line(130, [Cell(77, 400, "Restated Consolidated Statement of Profit and Loss")]),
            *_annual(150, _row(162, "Revenue from operations", ["900.00", "800.00", "700.00"]))]
    parsed = [p for p in parse_financial_tables(page, UNIT) if p.field_name == "revenue_from_operations"]
    assert {p.period: p.raw_value for p in parsed} == {"FY26": "900.00", "FY25": "800.00", "FY24": "700.00"}
    assert all(p.primary and not p.scope_note for p in parsed)


@pytest.mark.parametrize("second", ["33 Revenue disclosures", "Consolidated statement of profit and loss"])
def test_an_unclear_owner_is_kept_for_review(second):
    page = [*_scoped("Segment information"), Line(130, [Cell(77, 400, second)]),
            *_annual(150, _row(162, "Revenue from operations", ["900.00", "800.00", "700.00"]))]
    parsed = [p for p in parse_financial_tables(page, UNIT) if p.field_name == "revenue_from_operations"]
    assert [p.raw_value for p in parsed] == ["900.00", "800.00", "700.00"] and all(p.scope_note and not p.primary for p in parsed)


def test_prose_that_introduces_a_subsidiary_table_leaves_it_for_review():
    prose = "The table below sets out the revenue of our wholly owned subsidiary Delta Ltd for the last three financial years, based on its audited accounts."
    parsed = parse_financial_tables(_scoped(prose), UNIT)
    assert parsed and all(p.scope_note for p in parsed)


@pytest.mark.parametrize("first,second", [("0.004", "-0.004"), ("-0.004", "0.004"), ("0.004", "0")])
def test_a_disputed_sign_cannot_pass_profitability(first, second):
    status = _decide(_obs("pat", first, basis="CONSOLIDATED"), _obs("pat", second, basis="CONSOLIDATED", page=2))
    assert status[("FY26", "CONSOLIDATED")][1] == "CONFLICTING"
    same_side = _decide(_obs("pat", "0.004", basis="CONSOLIDATED"), _obs("pat", "0.006", basis="CONSOLIDATED", page=2))
    assert same_side[("FY26", "CONSOLIDATED")][1] == "EXTRACTED"


def test_ronw_on_average_net_worth_is_explained_only_when_it_reproduces_the_print():
    from app.services.financial_engine import EffectiveValue, reconcile_basis_for_offer_price

    def ev(name, value, period, basis="CONSOLIDATED"):
        return EffectiveValue("f", name, value, Decimal(value), "x", period, basis, "EXTRACTED", "s", method="RESTATED_TABLE_GEOMETRY")

    def run(printed, opening_basis="CONSOLIDATED"):
        return reconcile_basis_for_offer_price({
            "pat": [ev("pat", "9", "FY25")], "net_worth": [ev("net_worth", "10", "FY24", opening_basis), ev("net_worth", "30", "FY25")],
            "roe_ronw_pct": [ev("roe_ronw_pct", printed, "FY25")]})[0]

    average = run("45.00")
    assert average["exc_status"] == "DIFFERENT_DENOMINATOR" and average["unrounded_dec_str"].startswith("30")
    assert "closing net worth" in average["rounded_display_str"] and "average net worth" in average["rounded_display_str"]
    assert run("41.00")["exc_status"] == run("45.00", "STANDALONE")["exc_status"] == "SELF_RECONCILE_MISMATCH"
    assert run("30.00")["exc_status"] == "OK"
