"""Whose figure is it, for which year, on which basis, and is it an amount? Invented companies and figures only."""
from __future__ import annotations

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.services.restated_table_parser import Cell, Line, map_label, parse_financial_tables
from tests.test_phase2_rhp_robustness import _make_isolated_client, _upload_and_extract

UNIT = "(₹ in million)"
X = (260, 320, 380, 440, 500, 560)
YEARS = ("Fiscal 2026", "Fiscal 2025", "Fiscal 2024")
OWN, PEER = ("900.00", "800.00", "700.00"), ("90.00", "80.00", "70.00")


def line(y, label, texts, xs=X):
    return Line(y, ([Cell(40, 200, label)] if label else []) + [Cell(x - 45, x, t) for x, t in zip(xs, texts) if t])


def read(lines, name="revenue_from_operations", issuer="Alpha Pumps Limited"):
    return {(v.period, v.basis): v.raw_value for v in parse_financial_tables(lines, UNIT, issuer=issuer) if v.field_name == name}


def over(*names, at=(300, 480)):
    return Line(100, [Cell(x - 45, x + 45, n) for x, n in zip(at, names)])


def side_by_side(*names, values=OWN + PEER):
    """Two companies with the same three years."""
    return [*([over(*names)] if names else []), line(112, "Particulars", YEARS + YEARS), line(126, "Revenue from operations", values)]


# ------------------------------------------------------------------------------------------------ owner of the columns
@pytest.mark.parametrize("names, values", [
    (("Our Company", "Beta Tools Limited"), OWN + PEER), (("Beta Tools Limited", "Our Company"), PEER + OWN),
    (("Beta Tools Limited", "Alpha Pumps Limited"), PEER + OWN), (("Beta Tools Limited", "Alpha Pumps Private Limited"), PEER + OWN)])
def test_only_the_issuers_columns_are_read_whatever_their_order(names, values):
    assert set(read(side_by_side(*names, values=values)).values()) == set(OWN)


@pytest.mark.parametrize("names", [("Beta Tools Limited", "Gamma Gears Limited"), ("Company A", "Company B"), ()])
def test_repeated_years_without_the_issuers_heading_are_not_read(names):
    assert read(side_by_side(*names)) == {}


def test_a_peer_alone_is_not_the_issuer():
    table = [over("Beta Tools Limited", at=(320,)), line(112, "Particulars", YEARS), line(126, "Revenue from operations", PEER)]
    assert read(table) == {}
    assert set(read([over("Alpha Pumps Limited", at=(320,)), *table[1:]]).values()) == set(PEER)
    assert set(read(table[1:]).values()) == set(PEER)  # the ordinary table, without a company heading
    unsure = [v for v in parse_financial_tables(table, UNIT) if v.field_name == "revenue_from_operations"]
    assert unsure and all(v.scope_note for v in unsure)  # the issuer's name is not known yet


def test_one_year_for_the_issuer_and_another_for_a_peer():
    table = [over("Our Company", "Beta Tools Limited", at=(238, 298)), line(112, "Particulars", YEARS[:2]), line(126, "Revenue from operations", ("900.00", "80.00"))]
    assert set(read(table).values()) == {"900.00"}


def test_three_companies_side_by_side():
    table = [over("Beta Tools Limited", "Our Company", "Gamma Gears Limited", at=(268, 388, 508)), line(112, "Particulars", ("FY 2026", "FY 2025") * 3),
             line(126, "Revenue from operations", ("1.00", "2.00", "900.00", "800.00", "5.00", "6.00"))]
    assert set(read(table).values()) == {"900.00", "800.00"}


def test_the_same_year_on_two_bases_is_kept_apart():
    got = read(side_by_side("Consolidated", "Standalone"))
    assert got[("FY26", "CONSOLIDATED")] == "900.00" and got[("FY26", "STANDALONE")] == "90.00" and len(got) == 6


# ------------------------------------------------------------------------------------------------ basis of each column
@pytest.mark.parametrize("bases", [("Consolidated", "Standalone", "Standalone"), ("Standalone", "Consolidated", "Consolidated")])
def test_each_period_keeps_its_own_basis(bases):
    lines = [Line(80, [Cell(40, 260, "Restated Statement of Profit and Loss")]), line(90, "", bases), line(100, "", ("As at",) * 3),
             line(110, "Particulars", ("September 30, 2026", "March 31, 2026", "March 31, 2025")), line(126, "Revenue from operations", OWN)]
    assert read(lines) == dict(zip(zip(("6MFY27", "FY26", "FY25"), (b.upper() for b in bases)), OWN))


def test_one_basis_for_the_whole_table_is_unchanged():
    lines = [Line(80, [Cell(40, 300, "Restated Consolidated Statement of Profit and Loss")]), line(112, "Particulars", YEARS), line(126, "Revenue from operations", OWN)]
    assert {b for _p, b in read(lines)} == {"CONSOLIDATED"}


def test_a_column_between_two_basis_headings_has_no_stated_basis():
    lines = [Line(100, [Cell(215, 260, "Consolidated"), Cell(335, 380, "Standalone")]), line(112, "Particulars", YEARS), line(126, "Revenue from operations", OWN)]
    assert read(lines) == {("FY26", "CONSOLIDATED"): "900.00", ("FY25", "NOT_APPLICABLE"): "800.00", ("FY24", "STANDALONE"): "700.00"}


# ------------------------------------------------------------------------------------------------ end of a table
def test_dates_do_not_reach_into_the_next_table():
    lines = [line(112, "Particulars", YEARS), line(126, "Total equity", OWN),
             line(150, "", ("Share premium", "Retained earnings", "Total")), line(164, "Profit for the year", ("1.00", "55.00", "56.00"))]
    assert read(lines, "pat") == {} and len(read(lines, "net_worth")) == 3


def test_a_line_of_text_inside_a_table_does_not_end_it():
    lines = [line(112, "Particulars", YEARS), line(126, "Other income", OWN), Line(138, [Cell(40, 90, "Expenses")]),
             line(150, "Finance cost", ("Nil", "Nil", "Nil")), line(164, "Profit for the year", PEER)]
    assert set(read(lines, "pat").values()) == set(PEER)


# ------------------------------------------------------------------------------------------------ labels
@pytest.mark.parametrize("label", ["Total debt / equity", "Total Debt to Equity (times)", "Total borrowings to EBITDA", "Total debt / shareholders funds (in Rs.)", "Total debt / EBITDA", "Total debt to net worth",
                                   "Revenue from operations – Growth (%)", "EBITDA margin", "Net worth per share", "Total borrowings as a percentage of total assets"])
def test_ratios_are_never_amounts(label):
    assert (map_label(label) or ("", ""))[1] != "amount"


@pytest.mark.parametrize("label, name", [
    ("Total borrowings", "total_debt"), ("Total borrowings ((C) = (A) + (B))", "total_debt"), ("V. Profit/(Loss) for the period/year (III-IV)", "pat"),
    ("(ii) Revenue from operations", "revenue_from_operations"), ("Total equity attributable to equity holders of the company", "net_worth"),
    ("Revenue from operations as per restated financials", "revenue_from_operations"), ("Profit for the period/ year", "pat")])
def test_amounts_keep_their_field(label, name):
    assert map_label(label) == (name, "amount")


def test_profit_before_tax_is_not_the_profit():
    assert map_label("III. Profit/(Loss) before tax (I-II)") is None


# ------------------------------------------------------------------------------------------------ stored fields
def _stored(tmp_path, monkeypatch, headers, draw):
    doc = pymupdf.open()
    cover = doc.new_page()
    for n, t in enumerate(("RED HERRING PROSPECTUS", "100% Book Built Offer", "ALPHA PUMPS LIMITED", "CORPORATE IDENTITY NUMBER: U29100MH2001PLC123456")):
        cover.insert_text((60, 60 + 16 * n), t, fontsize=9)
    page = doc.new_page()
    draw(lambda x, y, t: page.insert_text((x, y), t, fontsize=7))
    app, _engine, _factory = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=headers) as client:
            _deal, body = _upload_and_extract(client, doc.tobytes())
            return [f for f in body["fields"] if f["raw_value"]]
    finally:
        app.dependency_overrides.clear()


COLS = (210, 265, 320, 385, 440, 495)


def _comparison(names, rows):
    def draw(put):
        put(50, 60, "Comparison of key performance indicators (Rs. in million)")
        for x, name in zip((255, 430), names):
            put(x, 80, name)
        for x, text in zip((50, *COLS), ("Particulars", *YEARS, *YEARS)):
            put(x, 94, text)
        for n, (label, values) in enumerate(rows):
            for x, text in zip((50, *COLS), (label, *values)):
                put(x, 110 + 14 * n, text)
    return draw


@pytest.mark.parametrize("names, own_first", [(("Our Company", "Beta Tools Limited"), True), (("Beta Tools Limited", "Our Company"), False)])
def test_no_peer_figure_is_stored_for_the_issuer(tmp_path, monkeypatch, reviewer_headers, names, own_first):
    def order(own, peer):
        return own + peer if own_first else peer + own
    rows = [("Revenue from operations", order(OWN, PEER)), ("Profit after tax", order(("9.10", "8.10", "7.10"), ("99.10", "98.10", "97.10"))),
            ("Total debt / equity (times)", order(("0.31", "0.32", "0.33"), ("0.41", "0.42", "0.43")))]
    fields = _stored(tmp_path, monkeypatch, reviewer_headers, _comparison(names, rows))
    values = {f["raw_value"] for f in fields}
    assert not {*PEER, "99.10", "98.10", "97.10", "0.41", "0.42", "0.43"} & values
    assert {"900.00", "9.10"} <= values and not [f for f in fields if f["field_name"] == "total_debt"]
    # Nor as evidence beside the issuer's own value.
    assert not {*PEER, "99.10"} & {s["raw_value"] for f in fields for s in f["corroborating_sources"]}


def test_a_peer_figure_is_not_stored_when_the_issuers_is_absent(tmp_path, monkeypatch, reviewer_headers):
    fields = _stored(tmp_path, monkeypatch, reviewer_headers,
                     _comparison(("Beta Tools Limited", "Gamma Gears Limited"), [("Revenue from operations", PEER + ("1.10", "1.20", "1.30"))]))
    assert not [f for f in fields if f["field_name"] == "revenue_from_operations"]


def test_a_real_difference_in_borrowings_stays_held(tmp_path, monkeypatch, reviewer_headers):
    def draw(put):
        for y, values in ((60, OWN), (200, ("901.00", "800.00", "500.00"))):
            put(50, y, "Our indebtedness (Rs. in million)")
            for x, t in zip((50, *COLS), ("Particulars", *YEARS)):
                put(x, y + 16, t)
            for x, t in zip((50, *COLS), ("Total borrowings", *values)):
                put(x, y + 30, t)
    fields = _stored(tmp_path, monkeypatch, reviewer_headers, draw)
    debt = {f["period"]: f["val_status"] for f in fields if f["field_name"] == "total_debt"}
    assert debt["FY24"] == "CONFLICTING" and debt["FY25"] == "EXTRACTED"


@pytest.mark.parametrize("cells, several", [
    (["", "5.86%", "(128.20%)", "(67.05%)"], True), (["₹ million", "90.00", "9,770.00"], True), (["13", "31.55"], True), (["%", "6.05", "NA", "NA"], True),
    (["₹ million", "90.00"], False), (["₹", "(90.00)", ""], False), (["90.00 (FY 2026)"], False)])
def test_a_row_of_figures_without_headings_has_no_single_value(cells, several):
    from app.services.extractor import _several_figures
    assert _several_figures(cells) is several


@pytest.mark.parametrize("peer_first", [True, False])
def test_a_ruled_comparison_by_company_stores_nothing_for_the_issuer(tmp_path, monkeypatch, reviewer_headers, peer_first):
    """One column per company, no year in the heading row, printed with ruled lines."""
    names, revenue, roce = ("Beta Tools Limited", "Our Company", "Gamma Gears Limited"), ("90.00", "900.00", "9,770.00"), ("6.05", "15.10", "9.05")
    pick = (0, 1, 2) if peer_first else (1, 0, 2)

    def draw(put):
        page = put.__closure__[0].cell_contents
        rows = [("KPI", "Unit", *names), ("Revenue from operations", "Rs. million", *revenue), ("Return on Capital Employed (RoCE)", "%", *roce)]
        for n, row in enumerate(rows):
            for k, text in enumerate((row[0], row[1], *(row[2 + i] for i in pick))):
                box = pymupdf.Rect(40 + 105 * k, 80 + 20 * n, 145 + 105 * k, 100 + 20 * n)
                page.draw_rect(box)
                page.insert_text((box.x0 + 3, box.y1 - 6), text, fontsize=6)
    fields = _stored(tmp_path, monkeypatch, reviewer_headers, draw)
    assert not [f for f in fields if f["field_name"] in {"revenue_from_operations", "roce_pct"}]


def test_the_pre_offer_column_of_a_capitalisation_statement_is_kept(tmp_path, monkeypatch, reviewer_headers):
    def draw(put):
        page = put.__closure__[0].cell_contents
        for n, row in enumerate((("Particulars", "Pre-Issue", "Post-Issue"), ("Total borrowings (Rs. in million)", "450.00", "0.00"),
                                 ("Total debt / shareholders funds", "1.17", "0.00"))):
            for k, text in enumerate(row):
                box = pymupdf.Rect(40 + 160 * k, 80 + 20 * n, 200 + 160 * k, 100 + 20 * n)
                page.draw_rect(box)
                page.insert_text((box.x0 + 3, box.y1 - 6), text, fontsize=7)
    assert {f["raw_value"] for f in _stored(tmp_path, monkeypatch, reviewer_headers, draw) if f["field_name"] == "total_debt"} == {"450.00"}


def test_a_growth_line_and_its_note_number_are_not_revenue(tmp_path, monkeypatch, reviewer_headers):
    def draw(put):
        put(50, 60, "Key performance indicators (Rs. in million)")
        put(50, 80, "Revenue from operations - Growth (%) (2) (%)")
    assert not [f for f in _stored(tmp_path, monkeypatch, reviewer_headers, draw) if f["field_name"] == "revenue_from_operations"]
