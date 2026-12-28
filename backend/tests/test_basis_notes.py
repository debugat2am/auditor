"""A source note under a table can state the basis of its figures. Invented company and figures only."""
from __future__ import annotations

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.services.restated_table_parser import Cell, Line, parse_financial_tables
from tests.test_column_basis import SPLIT, TITLE, _page
from tests.test_phase2_rhp_robustness import _make_isolated_client, _upload_and_extract

X = (300, 380, 460)
YEARS = ("Fiscal 2031", "Fiscal 2030", "Fiscal 2029")
NOTE = "Financials of our Company are taken from Restated Consolidated Financial Statements."
OTHER_NOTE = NOTE.replace("Consolidated", "Standalone")


def _table(y=100, values=("220.00", "180.00", "150.00"), label="EBITDA"):
    return [Line(y, [Cell(50, 110, "Particulars"), *(Cell(x - 45, x, t) for x, t in zip(X, YEARS))]),
            Line(y + 14, [Cell(50, 90, label), *(Cell(x - 30, x, t) for x, t in zip(X, values))])]


def _bases(*notes, table=None, first=128, gap=10):
    lines = [*(table or _table()), *(Line(first + gap * i, [Cell(50, 500, n)]) for i, n in enumerate(notes))]
    found = parse_financial_tables(lines, "(Rs. in million)")
    return {v.basis for v in found if v.field_name == "ebitda" and v.raw_value == "220.00"}


@pytest.mark.parametrize("notes, basis", [
    (("Source:", NOTE), "CONSOLIDATED"),
    (("* Not annualised.", f"Source: {OTHER_NOTE}"), "STANDALONE"),
    (("The above information has been derived from the Restated Consolidated Financial Information.",), "CONSOLIDATED"),
    (("Financials of our Company are taken from", "Restated Consolidated Financial Statements."), "CONSOLIDATED"),
    ((NOTE, "1. Revenue means revenue as it appears in the Restated Consolidated Financial Statements."), "CONSOLIDATED"),
    # Not a statement about where this table's figures come from, or not one basis.
    ((NOTE, OTHER_NOTE), "NOT_APPLICABLE"),
    ((NOTE, "The first year is standalone."), "NOT_APPLICABLE"),
    (("Financials of the listed peers are taken from Restated Consolidated Financial Statements.",), "NOT_APPLICABLE"),
    (("Financials of our Company are not taken from Restated Consolidated Financial Statements.",), "NOT_APPLICABLE"),
    (("Financials of our Company are partly taken from Restated Consolidated Financial Statements.",), "NOT_APPLICABLE"),
    ((NOTE.replace(".", ", except for the first year."),), "NOT_APPLICABLE"),
    (("1. Revenue means revenue as it appears in the Restated Consolidated Financial Statements.",), "NOT_APPLICABLE"),
    # A limit counts wherever the line breaks, and in a sentence of its own.
    ((NOTE[:-1] + ", except for EBITDA.",), "NOT_APPLICABLE"),
    ((NOTE[:-1] + ",", "except for EBITDA."), "NOT_APPLICABLE"),
    ((NOTE[:-1], "except for EBITDA."), "NOT_APPLICABLE"),
    ((NOTE[:-1] + ", except", "for EBITDA."), "NOT_APPLICABLE"),
    (("Financials of our Company are taken from", "Restated Consolidated Financial Statements,", "other than EBITDA."), "NOT_APPLICABLE"),
    (("Except for EBITDA, the", "financials of our Company are taken from Restated Consolidated Financial Statements."), "NOT_APPLICABLE"),
    ((NOTE, "Except for EBITDA, which uses management accounts."), "NOT_APPLICABLE"),
    ((NOTE + " Except for EBITDA, which uses other accounts.",), "NOT_APPLICABLE"),
    ((NOTE, "1. EBITDA is taken from management accounts."), "NOT_APPLICABLE"),
    # Unrelated notes and ordinary wrapping change nothing.
    ((NOTE, "2. EBITDA is profit before exceptional items and tax plus finance cost and depreciation,", "excluding other income."), "CONSOLIDATED"),
    ((NOTE[:-1], "Notes:", "1. EBITDA is profit before tax plus finance cost."), "CONSOLIDATED"),
    (("Financials of our Company are taken", "from Restated Consolidated", "Financial Statements."), "CONSOLIDATED"),
    ((), "NOT_APPLICABLE"),
])
def test_a_source_note_gives_the_basis_only_when_it_is_plain(notes, basis):
    assert _bases(*notes) == {basis}


def test_the_note_must_belong_to_the_table():
    assert _bases(NOTE, first=200) == {"NOT_APPLICABLE"}  # further down the page
    second = _table(150, ("9.00", "8.00", "7.00"), "Other expenses")
    assert _bases(NOTE, table=[*_table(), *second], first=176) == {"NOT_APPLICABLE"}  # under the next table
    undated = [Line(128, [Cell(50, 110, "Name"), Cell(200, 260, "Role"), Cell(300, 380, "Since when"), Cell(400, 460, "Remarks")])]
    assert _bases(NOTE, table=[*_table(), *undated], first=140) == {"NOT_APPLICABLE"}


def _kpi_page(pdf, notes, filler=True):
    page = pdf.new_page()
    # A real page has other text first. The basis must come from the note, not from any word near the top of the page.
    if filler:
        page.insert_textbox((50, 600, 560, 780), "Invented wording about the plant, its workers and its orders. " * 25, fontsize=7)
    page.insert_text((50, 60), "Key performance indicators", fontsize=9)
    page.insert_text((50, 75), "(Rs. in million)", fontsize=8)
    for y, label, values in ((100, "Particulars", YEARS), (114, "EBITDA", ("220.00", "180.00", "150.00"))):
        page.insert_text((50, y), label, fontsize=8)
        for x, v in zip(X, values):
            page.insert_text((x - 40, y), v, fontsize=8)
    for i, n in enumerate(notes):
        page.insert_text((50, 128 + 10 * i), n, fontsize=8)


def test_the_figure_carries_the_note_repeats_are_folded_and_a_standalone_year_stays_standalone(tmp_path, monkeypatch, reviewer_headers):
    pdf = pymupdf.open()
    _kpi_page(pdf, ())                 # the same table without the note
    _kpi_page(pdf, ("Source:", NOTE))
    _page(pdf, TITLE, headings=SPLIT)  # the first year of the statement is standalone
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, _body = _upload_and_extract(client, pdf.tobytes())
            rows = {f["period"]: f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["field_name"] == "ebitda"}
    finally:
        app.dependency_overrides.clear()
    assert {p: f["acct_basis"] for p, f in rows.items()} == {"FY31": "CONSOLIDATED", "FY30": "CONSOLIDATED", "FY29": "STANDALONE"}
    assert rows["FY31"]["pdf_page_index"] == 2 and NOTE in rows["FY31"]["confidence_basis"]
    assert [s["pdf_page_index"] for s in rows["FY31"]["corroborating_sources"]] == [1]
    assert 'under the heading "Standalone"' in rows["FY29"]["confidence_basis"]


@pytest.mark.parametrize("notes", [(NOTE[:-1] + ", except for EBITDA.",), (NOTE[:-1] + ",", "except for EBITDA.")])
@pytest.mark.parametrize("filler", [True, False])
def test_a_limited_note_gives_no_basis_from_a_filing_however_it_is_wrapped(tmp_path, monkeypatch, reviewer_headers, notes, filler):
    pdf = pymupdf.open()
    _kpi_page(pdf, notes, filler)  # without other text, the note itself stands near the top of the page
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            _deal_id, body = _upload_and_extract(client, pdf.tobytes())
    finally:
        app.dependency_overrides.clear()
    assert {f["acct_basis"] for f in body["fields"] if f["field_name"] == "ebitda" and f["raw_value"]} == {"NOT_APPLICABLE"}
