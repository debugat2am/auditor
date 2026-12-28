"""One year of a consolidated statement can be printed standalone. Invented company and figures only."""
from __future__ import annotations

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.services.restated_table_parser import Cell, Line, parse_financial_tables, split_statement
from tests.test_committee_metrics import Pack, _add, _correct, _metrics
from tests.test_decision_integrity import _seed, workspace  # noqa: F401
from tests.test_phase2_rhp_robustness import _make_isolated_client, _upload_and_extract

X = (320, 385, 450, 515)
DATES = ("June 30, 2031", "March 31, 2031", "March 31, 2030", "March 31, 2029")
TITLE = "Restated Consolidated Statement of Profit and Loss"
ROWS = {"Revenue from operations": ("300.00", "1,440.00", "1,200.00", "1,000.00"), "Profit for the year": ("30.00", "144.00", "120.00", "100.00")}


def _page(pdf, title, *, headings=(), dates=DATES, rows=ROWS):
    page = pdf.new_page()

    def put(x, y, text):
        page.insert_text((x - pymupdf.get_text_length(text, fontsize=8) / 2, y), text, fontsize=8)

    page.insert_text((50, 60), title, fontsize=9)
    page.insert_text((50, 75), "(Rs. in million)", fontsize=8)
    for x, name in headings:
        put(x, 100, name)
    for x, date in zip(X, dates):
        put(x, 112, "For the three" if date.startswith("June") else "For the year")
        put(x, 122, "months ended" if date.startswith("June") else "ended")
        put(x, 134, date)
    for i, (label, values) in enumerate(rows.items()):
        page.insert_text((50, 160 + 14 * i), label, fontsize=8)
        for x, v in zip(X, values):
            put(x, 160 + 14 * i, v)


SPLIT = ((385, "Consolidated"), (515, "Standalone"))


def _summary(pdf, rows=ROWS, title="Summary of restated consolidated statement of profit and loss"):
    """The same figures in a summary whose heading a reader can parse, under the consolidated title only."""
    page = pdf.new_page()
    page.insert_text((50, 60), title, fontsize=9)
    page.insert_text((50, 75), "(Rs. in million)", fontsize=8)
    page.insert_text((50, 100), "Particulars", fontsize=8)
    for x, year in zip(X[1:], ("Fiscal 2031", "Fiscal 2030", "Fiscal 2029")):
        page.insert_text((x - 20, 100), year, fontsize=8)
    for i, (label, values) in enumerate(rows.items()):
        page.insert_text((50, 125 + 14 * i), label, fontsize=8)
        for x, v in zip(X[1:], values[1:]):
            page.insert_text((x - 20, 125 + 14 * i), v, fontsize=8)


OTHER = {k: (*v[:3], other) for (k, v), other in zip(ROWS.items(), ("1,010.00", "101.00"))}


def _filing(*kinds):
    pdf = pymupdf.open()
    for kind in kinds:
        if kind == "summary":
            _summary(pdf)
        elif kind == "statement":
            _page(pdf, TITLE, headings=SPLIT)
        elif kind == "separate":  # consolidated statements of their own, with another figure for the first year
            _summary(pdf, OTHER, TITLE)
        elif kind == "other summary":  # a summary that agrees with no statement
            _summary(pdf, OTHER)
    return pdf.tobytes()


def _rows(fields, name, period="FY29"):
    return [(f["acct_basis"], f["raw_value"]) for f in fields if f["field_name"] == name and f["period"] == period]


# ------------------------------------------------------------------------------------------------ the headings
@pytest.mark.parametrize("names", [("Consolidated", "Standalone"), ("Standalone", "Consolidated")])
def test_a_heading_covers_the_columns_it_is_centred_over(names):
    # The third year is as near to the second heading as to the first.
    lines = [Line(100, [Cell(x - 25, x + 25, n) for x, n in zip((383, 510), names)]),
             Line(112, [Cell(50, 90, "Particulars"), *(Cell(x - 22, x + 22, d) for x, d in zip((318, 380, 445, 510), ("Fiscal 2032", "Fiscal 2031", "Fiscal 2030", "Fiscal 2029")))]),
             Line(126, [Cell(50, 150, "Revenue from operations"), *(Cell(x - 16, x + 16, v) for x, v in zip((318, 380, 445, 510), ("4.00", "3.00", "2.00", "1.00")))])]
    got = {v.period: v.basis for v in parse_financial_tables(lines, "(₹ in million)") if v.field_name == "revenue_from_operations"}
    assert got == {"FY32": names[0].upper(), "FY31": names[0].upper(), "FY30": names[0].upper(), "FY29": names[1].upper()}


def _split(headings, title=TITLE, dates=DATES):
    pdf = pymupdf.open()
    _page(pdf, title, headings=headings, dates=dates)
    from app.services.restated_table_parser import lines_from_pdf_page
    return split_statement(lines_from_pdf_page(pdf[0]), pdf[0].get_text())


def test_the_basis_over_each_period_of_a_statement_is_read_with_its_row():
    found = _split(SPLIT)
    assert found.bases == {"3MFY32": "CONSOLIDATED", "FY31": "CONSOLIDATED", "FY30": "CONSOLIDATED", "FY29": "STANDALONE"}
    printed, norm, row = found.figures["pat", "FY29"]
    assert (printed, norm) == ("100.00", "10.0000") and row.startswith("Profit for the year")


@pytest.mark.parametrize("headings, title, dates", [
    (((385, "Consolidated"),), TITLE, DATES),                                              # one basis for the table
    (SPLIT, "Comparison of our results", DATES),                                          # not a restated statement
    (((350, "Consolidated"), (482, "Standalone")), TITLE, ("March 31, 2031", "March 31, 2030") * 2),  # each year on both bases
])
def test_no_basis_per_year_is_taken_without_clear_headings(headings, title, dates):
    found = _split(headings, title, dates)
    assert found is None or found.bases == {}


# ------------------------------------------------------------------------------------------------ extraction to files
@pytest.mark.parametrize("order", [("summary", "statement"), ("statement", "summary")])
def test_a_summary_does_not_turn_a_standalone_year_into_a_consolidated_one(tmp_path, monkeypatch, reviewer_headers, order):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, body = _upload_and_extract(client, _filing(*order))
            fields = body["fields"]
            for name, value in (("revenue_from_operations", "1,000.00"), ("pat", "100.00")):
                assert _rows(fields, name) == [("STANDALONE", value)]
                assert {b for b, _v in _rows(fields, name, "FY31") + _rows(fields, name, "FY30")} == {"CONSOLIDATED"}
            f = next(f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["field_name"] == "pat" and f["period"] == "FY29")
            pages = {f["pdf_page_index"], *(s["pdf_page_index"] for s in f["corroborating_sources"])}
            assert pages == {1, 2} and 'under the heading "Standalone"' in f["confidence_basis"]

            m = _metrics(client, deal_id)
            for code in ("revenue_cagr_pct", "pat_cagr_pct"):
                assert m[code]["unrounded_dec_str"] is None and "mix consolidated and standalone" in m[code]["rounded_display_str"]
            assert all(m[code]["exc_status"] == "OK" for code in m if "margin" in code and "pat" in code)
            # Neither the source basis nor the amount can be used to make the years comparable.
            assert client.post(f"/api/cases/{deal_id}/overrides", json={"field_id": f["field_id"], "revised_value": "100.00", "revised_unit": "INR_MILLION",
                               "reason": "Checked", "acct_basis": "CONSOLIDATED"}).status_code >= 400
            m = _correct(client, deal_id, f["field_id"], "101.00", "INR_MILLION")
            assert m["pat_cagr_pct"]["unrounded_dec_str"] is None
            pack = Pack(client, deal_id)
            for code, label in (("revenue_cagr_pct", "Revenue"), ("pat_cagr_pct", "PAT")):
                assert "mix consolidated and standalone" in pack.cell(code)
                assert "mix consolidated and standalone" in pack.note[f"{label} growth per year, FY29 to FY31 (CAGR)"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("order", [("summary", "statement", "separate"), ("separate", "statement", "summary")])
def test_a_separate_consolidated_statement_keeps_its_own_series(tmp_path, monkeypatch, reviewer_headers, order):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, body = _upload_and_extract(client, _filing(*order))
            assert sorted(_rows(body["fields"], "pat")) == [("CONSOLIDATED", "101.00"), ("STANDALONE", "100.00")]
            assert _metrics(client, deal_id)["pat_cagr_pct"]["exc_status"] == "OK"
    finally:
        app.dependency_overrides.clear()


def test_a_summary_that_differs_from_the_standalone_column_waits_for_a_reviewer(tmp_path, monkeypatch, reviewer_headers):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id, body = _upload_and_extract(client, _filing("other summary", "statement"))
            [f] = [f for f in body["fields"] if f["field_name"] == "pat" and f["period"] == "FY29"]
            assert (f["acct_basis"], f["raw_value"], f["val_status"]) == ("STANDALONE", "101.00", "NEEDS_REVIEW")
            assert _metrics(client, deal_id)["pat_cagr_pct"]["unrounded_dec_str"] is None
    finally:
        app.dependency_overrides.clear()


def _case(client, *files):
    """Several documents of one invented case, in the order given, read together."""
    deal_id = client.post("/api/cases", json={"issuer_name": "Alpha Pumps Limited", "segment": "MAINBOARD", "offer_type": "FRESH", "prepared_by": "tester",
                                              "appraisal_as_of_date": "2031-10-01", "is_synthetic_demo": True}).json()["deal_id"]
    for kind, pdf in files:
        r = client.post(f"/api/cases/{deal_id}/documents", files={"file": (f"file_{kind.lower()}.pdf", pdf.tobytes(), "application/pdf")},
                        data={"doc_type": kind, "confidentiality": "PUBLIC_FILING", "is_synthetic_doc": "true"})
        assert r.status_code == 201, r.text
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
    return deal_id, client.get(f"/api/cases/{deal_id}/fields").json()["fields"]


def _rule(client, deal_id):
    r = client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()
    return next(p for p in r["compliance_tests"] if p["rule_id"] == "PC-03"), {m["metric_code"]: m for m in r["metrics"]}


def _filed(first_profit):
    rows = {"Revenue from operations": ("310.00", "1,782.00", "1,241.00", "822.00"), "Profit for the year": ("66.00", "190.00", "141.00", first_profit)}
    pdf = pymupdf.open()
    _summary(pdf, rows)
    _page(pdf, TITLE, headings=SPLIT, rows=rows)
    return pdf


def _report(*, latest=("", ""), title="Summary of consolidated financial information of our Company"):
    pdf = pymupdf.open()
    _summary(pdf, {"Revenue from operations": ("", latest[0], "1,241.00", "912.00"), "Profit for the year": ("", latest[1], "141.00", "45.00")}, title=title)
    return pdf


@pytest.mark.parametrize("kind", ["RATING_RATIONALE", "RHP_ADDENDUM"])
@pytest.mark.parametrize("first_profit", ["(85.00)", "85.00"])
@pytest.mark.parametrize("filing_first", [True, False])
def test_one_consolidated_year_in_another_document_is_kept_but_proves_no_series(tmp_path, monkeypatch, reviewer_headers, kind, first_profit, filing_first):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            files = [("RHP", _filed(first_profit)), (kind, _report())]
            deal_id, fields = _case(client, *(files if filing_first else files[::-1]))
            assert sorted(_rows(fields, "pat")) == [("CONSOLIDATED", "45.00"), ("STANDALONE", first_profit)]
            rule, m = _rule(client, deal_id)
            assert rule["status_4state"] == "MANUAL_REVIEW"
            assert "consolidated figure for FY29 comes only from" in rule["explanation"] and kind.lower() in rule["explanation"]
            for code in ("pat_cagr_pct", "revenue_cagr_pct"):
                assert m[code]["unrounded_dec_str"] is None and "comes only from" in m[code]["rounded_display_str"]
            # The amount can be corrected, but that says nothing about the series.
            other = next(f for f in fields if f["field_name"] == "pat" and f["raw_value"] == "45.00")
            assert _correct(client, deal_id, other["field_id"], "46.00", "INR_MILLION")["pat_cagr_pct"]["unrounded_dec_str"] is None
            assert _rule(client, deal_id)[0]["status_4state"] == "MANUAL_REVIEW"
            if kind == "RATING_RATIONALE" and filing_first:
                pack = Pack(client, deal_id)
                for code, label in (("revenue_cagr_pct", "Revenue"), ("pat_cagr_pct", "PAT")):
                    assert "comes only from" in pack.cell(code) and "comes only from" in pack.note[f"{label} growth per year, FY29 to FY31 (CAGR)"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("kind, report, proved", [
    ("RATING_RATIONALE", {"latest": ("1,782.00", "190.00")}, True),   # every later year too, with the prospectus's amounts
    ("RATING_RATIONALE", {"latest": ("1,782.00", "191.00")}, False),  # the latest profit differs
    ("RHP_ADDENDUM", {"title": TITLE}, True),                         # a restated statement in an offer document
])
@pytest.mark.parametrize("filing_first", [True, False])
def test_a_second_document_can_prove_a_comparable_series(tmp_path, monkeypatch, reviewer_headers, kind, report, proved, filing_first):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            files = [("RHP", _filed("(85.00)")), (kind, _report(**report))]
            deal_id, _fields = _case(client, *(files if filing_first else files[::-1]))
            rule, m = _rule(client, deal_id)
            assert (rule["status_4state"] == "PASS", m["pat_cagr_pct"]["exc_status"] == "OK") == (proved, proved)
            assert proved or "45.00" not in (rule["actual_val"] or "")
    finally:
        app.dependency_overrides.clear()


# ------------------------------------------------------------------------------------------------ choosing a year's figure
def _tagged(sessions, first_year, others=()):
    deal_id, _ = _seed(sessions, pat_series=[("FY25", "120", "CONSOLIDATED"), ("FY26", "144", "CONSOLIDATED")])
    ids = {b: _add(sessions, deal_id, "pat", v, "INR_CRORE", period="FY24", acct_basis=b) for b, v in first_year}
    for period, value in others:
        _add(sessions, deal_id, "pat", value, "INR_CRORE", period=period, acct_basis="STANDALONE")
    return deal_id, ids


@pytest.mark.parametrize("order", [("CONSOLIDATED", "STANDALONE"), ("STANDALONE", "CONSOLIDATED")])
def test_one_amount_under_both_labels_does_not_count_as_consolidated(workspace, reviewer_headers, order):  # noqa: F811
    app, sessions = workspace
    deal_id, ids = _tagged(sessions, [(b, "100") for b in order])
    with TestClient(app, headers=reviewer_headers) as client:
        r = client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()
        m = {x["metric_code"]: x for x in r["metrics"]}
        assert "mix consolidated and standalone" in m["pat_cagr_pct"]["rounded_display_str"]
        assert m["revenue_cagr_pct"]["exc_status"] == "OK"
        rule = next(p for p in r["compliance_tests"] if p["rule_id"] == "PC-03")
        assert rule["status_4state"] == "MANUAL_REVIEW" and "mixed-basis" in rule["explanation"]
        for basis in order:  # typing another amount does not make it a series of its own
            assert _correct(client, deal_id, ids[basis], "101", "INR_CRORE")["pat_cagr_pct"]["unrounded_dec_str"] is None
        assert "mix consolidated and standalone" in Pack(client, deal_id).cell("pat_cagr_pct")


@pytest.mark.parametrize("others, held", [
    ([("FY25", "120"), ("FY26", "144")], False),  # empty subsidiaries: both bases agree in every year
    ([("FY25", "110"), ("FY26", "130")], True),   # they differ later, so the equal first year is a copy
])
def test_a_full_second_series_decides_whether_an_equal_year_is_a_copy(workspace, others, held):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _tagged(sessions, [("CONSOLIDATED", "100"), ("STANDALONE", "100")], others)
    with TestClient(app) as client:
        assert (_metrics(client, deal_id)["pat_cagr_pct"]["unrounded_dec_str"] is None) is held
