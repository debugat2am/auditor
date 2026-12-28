"""A bank balance file that contradicts itself, has no usable date or names no sector must not decide a limit. Invented figures."""

from __future__ import annotations

import io

import openpyxl
import pytest

from app.services.exposure_source import iso_date
from app.services.exposure_template import exposure_records, key_of
from app.services.financial_engine import exposure_amount
from app.services.pdf_parser import _cell_text
from tests.conftest import reviewer_headers  # noqa: F401
from tests.test_decision_integrity import _rule, _upload
from tests.test_exposure_source import BASE, _choose, _extracted, _outputs, _verdicts
from tests.test_exposure_template import FIGURES, _load
from tests.test_finale_features import _bid, story, workspace  # noqa: F401

BALANCE_RULES = ("PC-05", "PC-06", "PC-08", "PC-10")
HEADER, ROW = BASE.strip().splitlines()[:2]


def _day(client, deal_id):
    return client.get(f"/api/cases/{deal_id}").json()["appraisal_as_of_date"][:10]


def _replace_with_book(client, deal_id, sheets):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    old = next(d for d in client.get(f"/api/cases/{deal_id}/documents").json() if d["file_name"] == "exposure_15oct_42cr.csv")
    r = client.post(f"/api/cases/{deal_id}/documents", files={"file": ("balances.xlsx", out.getvalue(), "application/octet-stream")},
                    data={"doc_type": "EXPOSURE_SUMMARY", "supersedes_doc_id": old["doc_id"], "version_dt": _day(client, deal_id)})
    assert r.status_code == 201, r.text
    return _extracted(client, deal_id)


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("two_sheets", [False, True])
def test_an_item_filled_in_twice_is_not_settled_by_its_place(story, order, two_sheets):  # noqa: F811
    client, _, deal_id, _, _ = story
    url = f"/api/cases/{deal_id}"
    rows = [[k, v] for k, v in {**FIGURES, "Balances as on (date)": _day(client, deal_id)}.items()]
    again = [["industry_allotment_cr", 60], ["Application  (INR Cr)", 120]]  # the internal key and the printed name are one item
    if two_sheets:
        pages = [("First", rows), ("Second", [*again, *(r for r in rows if r[0] in {"Balances as on (date)", "Sector or group"})])]
        sheets = dict(pages[::order])
    else:
        sheets = {"Exposure": [*rows, *again][::order]}
    _bid(client, deal_id, "5", price="220")
    summary = _replace_with_book(client, deal_id, sheets)
    assert _verdicts(summary, ("PC-06", "PC-08", "PC-10")) == dict.fromkeys(("PC-06", "PC-08", "PC-10"), "MANUAL_REVIEW")
    why = _rule(summary, "PC-06")["explanation"]
    assert "60" in why and "12" in why and "balances.xlsx" in why
    assert any("Industry balance" in b for b in summary["clearance_blockers"])
    ticket = client.get(f"{url}/binding-constraints").json()
    assert ticket["max_ticket_cr"] is None and "Industry balance" in ticket["notice"]
    refused = _choose(client, deal_id, summary, "balances.xlsx")  # one file cannot win against itself
    assert refused.status_code == 400 and "cannot govern" in refused.text


def test_a_self_contradicting_file_reaches_no_output(story):  # noqa: F811
    client, _, deal_id, _, _ = story
    _bid(client, deal_id, "5", price="220")
    rows = [[k, v] for k, v in {**FIGURES, "Balances as on (date)": _day(client, deal_id)}.items()]
    _replace_with_book(client, deal_id, {"Exposure": [*rows, ["Industry balance (INR Cr)", 60]]})
    text, sheet, bundle, limits = _outputs(client, deal_id)
    assert "UNRESOLVED. An exposure file gives more than one value for the same item. Industry balance (INR Cr): 12 and 60 (balances.xlsx)" in text
    assert "Correct the file and upload it as a replacement." in text
    assert "Group balance" not in text.split("UNRESOLVED.")[1].split("Correct the file")[0]  # withheld with it, but not contradictory
    assert limits["PC-06"][1:3] == ["Not available", "Not available"] and sheet["C7"].value is None
    if bundle["excel_parity"]["recalc_succeeded"]:
        assert bundle["excel_parity"]["all_parity_passed"]


def test_another_file_can_still_govern_over_one_that_contradicts_itself(story):  # noqa: F811
    client, _, deal_id, _, _ = story
    _bid(client, deal_id, "5", price="220")
    _upload(client, deal_id, "\n".join([HEADER, ROW, ROW.replace("42.00", "60.00")]) + "\n", "EXPOSURE_SUMMARY", "twice.csv")
    held = _extracted(client, deal_id)
    assert _verdicts(held, ("PC-06",)) == {"PC-06": "MANUAL_REVIEW"}
    assert _choose(client, deal_id, held, "twice.csv").status_code == 400
    settled = _choose(client, deal_id, held, "exposure_15oct_42cr.csv")
    assert settled.status_code == 200 and _verdicts(settled.json(), ("PC-06",)) == {"PC-06": "PASS"}


@pytest.mark.parametrize("change,reason", [
    ({"Balances as on (date)": None}, "does not give a readable date"),
    ({"Balances as on (date)": "end of September"}, "does not give a readable date"),
    ({"Balances as on (date)": "2026-10-15 to 2030-12-31"}, "does not give a readable date"),
    ({"Balances as on (date)": "N/A"}, "does not give a readable date"),
    ({"Balances as on (date)": "2039-10-02"}, "after the appraisal date"),
    ({"Sector or group": None}, "does not name the sector or group"),
    ({"Sector or group": "N/A"}, "does not name the sector or group"),
    ({"Sector or group": 0}, "does not name the sector or group"),
])
def test_balances_without_a_usable_date_or_sector_decide_nothing(story, change, reason):  # noqa: F811
    client, _, deal_id, _, _ = story
    figures = {**FIGURES, "Balances as on (date)": _day(client, deal_id), **change}
    _load(client, deal_id, {k: v for k, v in figures.items() if v is not None})
    summary = _bid(client, deal_id, "5", price="220")
    by_sector = "Sector or group" in change
    affected = ("PC-06",) if by_sector else BALANCE_RULES
    assert _verdicts(summary, affected) == dict.fromkeys(affected, "MANUAL_REVIEW")
    assert all(reason in _rule(summary, r)["explanation"] for r in affected)
    metrics = {m["metric_code"] for m in summary["metrics"]}
    assert "scenario_post_deal_group_exposure_cr" not in metrics and ("scenario_bank_holding_pct" in metrics) == by_sector
    ticket = client.get(f"/api/cases/{deal_id}/binding-constraints").json()
    assert ticket["max_ticket_cr"] is None and reason in ticket["notice"]


def test_equal_values_written_differently_are_one_value():
    table = [["Balances as on (date)", "30-09-2026"], ["Industry balance (INR Cr)", "1,200.0"], ["industry_allotment_cr", "1200"], ["as_of_date", "2026-09-30 00:00:00"]]
    assert exposure_records([table], "Industry balance (INR Cr): 1200.00\nA sentence: with a colon") == [
        {"as_of_date": ["30-09-2026"], "industry_allotment_cr": ["1,200.0"]}]
    wide = [["as_of_date", "industry_allotment_cr"], ["2026-09-30", "12"], ["2026-09-30", "60"]]
    assert [r["industry_allotment_cr"] for r in exposure_records([wide], "")] == [["12"], ["60"]]


@pytest.mark.parametrize("text,value", [("4,9", None), ("49,", None), ("1,23", None), ("12,3456", None), ("1,234", "1234"), ("12,34,567.5", "1234567.5"),
                                        ("1,234,567", "1234567"), ("4.9", "4.9"), ("0", "0"), ("12%", None), ("-5", None)])
def test_a_balance_needs_commas_in_their_usual_places(text, value):
    assert (None if (got := exposure_amount(text)) is None else str(got)) == value


@pytest.mark.parametrize("name", ["a_copy.csv", "z_copy.csv"])
def test_an_undated_copy_of_the_same_balances_does_not_block_the_dated_file(story, name):  # noqa: F811
    client, _, deal_id, _, _ = story
    _bid(client, deal_id, "5", price="220")
    _upload(client, deal_id, BASE.replace("2026-10-15", ""), "EXPOSURE_SUMMARY", name)
    assert _verdicts(_extracted(client, deal_id), ("PC-06",)) == {"PC-06": "PASS"}


def test_a_file_with_two_dates_names_both(story):  # noqa: F811
    client, _, deal_id, _, _ = story
    day = _day(client, deal_id)
    _bid(client, deal_id, "5", price="220")
    rows = [[k, v] for k, v in {**FIGURES, "Balances as on (date)": day}.items()]
    summary = _replace_with_book(client, deal_id, {"Exposure": [*rows, ["as_of_date", "2026-09-30"]]})
    assert _verdicts(summary, BALANCE_RULES) == dict.fromkeys(BALANCE_RULES, "MANUAL_REVIEW")
    assert f"Balances as on (date): {day} and 2026-09-30 (balances.xlsx)" in _rule(summary, "PC-06")["explanation"]


INDUSTRY, OPEN = "Industry balance (INR Cr)", "Outstanding subscriptions (INR Cr)"


@pytest.mark.parametrize("value,number_format,shown", [(0.6, "0%", "60%"), (5, '0.00" lakh"', "5 lakh"), (12000000, "#,##0,,", "12000000 (shown divided by 1,000,000)")])
def test_a_cell_in_another_unit_is_named_and_not_used(story, value, number_format, shown):  # noqa: F811
    client, _, deal_id, _, _ = story
    # The older total beside it must not stand in for the balance that cannot be read.
    _load(client, deal_id, {**FIGURES, "Balances as on (date)": _day(client, deal_id), INDUSTRY: value, OPEN: value}, {INDUSTRY: number_format, OPEN: number_format})
    summary = _bid(client, deal_id, "5", price="220")
    assert _verdicts(summary, ("PC-05", "PC-06", "PC-08", "PC-10")) == {"PC-05": "PASS", "PC-06": "MANUAL_REVIEW", "PC-08": "PASS", "PC-10": "MANUAL_REVIEW"}
    assert f'{INDUSTRY} is given as "{shown}". A plain number is needed' in _rule(summary, "PC-06")["explanation"]
    assert f'{OPEN} is given as "{shown}"' in _rule(summary, "PC-10")["explanation"]
    assert "scenario_post_deal_group_exposure_cr" not in {m["metric_code"] for m in summary["metrics"]}
    ticket = client.get(f"/api/cases/{deal_id}/binding-constraints").json()
    assert ticket["max_ticket_cr"] is None and shown in ticket["notice"]


@pytest.mark.parametrize("value", ["60%", "Nil", "-", "#REF!", "12 lakh"])
def test_an_older_total_does_not_stand_in_for_an_unreadable_balance(story, value):  # noqa: F811
    client, _, deal_id, _, _ = story
    rows = [[k, v] for k, v in {**FIGURES, "Balances as on (date)": _day(client, deal_id), INDUSTRY: value, "Existing exposure (INR Cr)": 12}.items()]
    _bid(client, deal_id, "5", price="220")
    summary = _replace_with_book(client, deal_id, {"Exposure": rows})
    assert _verdicts(summary, ("PC-06",)) == {"PC-06": "MANUAL_REVIEW"}
    assert f'is given as "{value}"' in _rule(summary, "PC-06")["explanation"]


def test_an_older_balance_date_is_flagged_although_the_form_gives_the_appraisal_date(story):  # noqa: F811
    client, _, deal_id, _, _ = story
    _load(client, deal_id, {**FIGURES, "Balances as on (date)": "30-09-2020"})
    found = client.get(f"/api/cases/{deal_id}/exceptions").json()
    assert "dated 2020-09-30 precedes" in str(found)


@pytest.mark.parametrize("value,number_format,text", [
    (0.6, "General", "0.6"), (0.6, "0.00", "0.6"), (0.605, "0%", "60.5%"), (0.07, "0.00%", "7%"), (60, '0"%"', "60 %"), (True, "0%", "True"), ("60%", "@", "60%"),
    (1234567, "#,##0", "1234567"), (1234567, "[>=10000000]##\\,##\\,##\\,##0;[>=100000]##\\,##\\,##0;##,##0", "1234567"), (1, '0.00" Cr shares"', "1 Cr shares"), (1, "0.00 Cr", "1 Cr"),
    (5, '_ [$\u20b9-4009]\\ * #,##0.00_ ;_ [$\u20b9-4009]\\ * \\-#,##0.00_ ;_ [$\u20b9-4009]\\ * "-"??_ ;_ @_ ', "5 \u20b9"), (5, '"Rs. "0.00" Cr"', "5 Rs. Cr"), (5, "\u20b9 0.00", "5 \u20b9"),
    (0, '0;-0;"Nil"', "0 Nil"), (5, '0;-0;"Nil"', "5"), (5, "[$$-409]#,##0.00", "5 $"), (5, "$#,##0.00", "5 $"), (5, '[>=100]0" Cr";0" lakh"', "5 Cr lakh"),
    (5000, "#,##0,", "5000 (shown divided by 1,000)"), (5000, "0.0,", "5000 (shown divided by 1,000)"), (5, "[Red]0.00E+00", "5"), (None, "0%", ""),
])
def test_a_workbook_cell_is_read_with_the_unit_that_it_shows(value, number_format, text):
    assert _cell_text(value, number_format) == text


@pytest.mark.parametrize("text,day", [
    ("2026-09-30", "2026-09-30"), ("30/09/2026", "2026-09-30"), ("30.09.2026", "2026-09-30"), ("30 September 2026", "2026-09-30"), ("Sep 30, 2026", "2026-09-30"),
    ("2026-09-30 00:00:00", "2026-09-30"), ("2026-09-30T17:45:10.5Z", "2026-09-30"), ("30-09-2026 17:45", "2026-09-30"), ("2026-09-30T17:45:10+05:30", "2026-09-30"),
    ("2026-09-30 to 2030-12-31", None), ("2026-09-30 / 2026-10-15", None), ("30-09-2026 provisional", None), ("2026-09-301", None), ("46295", None), ("2026-02-30", None), (None, None),
])
def test_a_date_is_read_only_when_the_whole_entry_is_one_date(text, day):
    assert iso_date(text) == day


def test_words_for_not_known_are_an_empty_cell_but_nil_is_no_amount():
    for word in ("N/A", "n.a.", "NA", "not available", "TBD", "?", "unknown", "To be confirmed"):
        assert exposure_records([[["Sector or group", word], [INDUSTRY, word], ["Balances as on (date)", word], ["Application (INR Cr)", 5]]], "") == [{"application_cr": ["5"]}]
    assert exposure_records([[["Sector or group", "Nil"], ["Technology-led", "-"], [INDUSTRY, "Nil"]]], "") == [{"industry_allotment_cr": ["Nil"]}]
    assert exposure_records([[["Sector or group", "Nagarjuna group"]]], "") == [{"sector_group_tag": ["Nagarjuna group"]}]


@pytest.mark.parametrize("item,entry,read", [
    ("Industry balance (INR Cr)", "5 Rs. Cr", "5"), ("Industry balance (INR Cr)", "5 \u20b9", "5"), ("Industry balance (INR Cr)", "INR 1,200.50 crore", "1,200.50"),
    ("Industry balance (INR Cr)", "5 lakh", "5 lakh"), ("Industry balance (INR Cr)", "5 shares", "5 shares"), ("Industry balance (INR Cr)", "5 $ Cr", "5 $ Cr"),
    ("Existing shares", "10,000 shares", "10,000"), ("Existing shares", "1 Cr shares", "1 Cr shares"), ("Existing shares", "1 Cr", "1 Cr"),
    ("Existing shares", "1 \u20b9", "1 \u20b9"), ("Eligible float shares", "2 Cr shares", "2 Cr shares"), ("Track record (years)", "3 years", "3"),
    ("Industry balance (INR Cr)", "5 Cr 6 Cr", "5 Cr 6 Cr"), ("Industry balance (INR Cr)", "(5) Cr", "(5) Cr"),
])
def test_only_the_unit_that_a_row_asks_for_is_taken_away(item, entry, read):
    assert exposure_records([[[item, entry], ["Subscription segment", "SME"]]], "")[0][key_of(item)] == [read]


@pytest.mark.parametrize("value,number_format,verdict", [
    (1, '0.00" Cr"', "MANUAL_REVIEW"), (1, '0.00" Cr shares"', "MANUAL_REVIEW"), (1, '0" lakh"', "MANUAL_REVIEW"), (1, '0" shares"', "PASS"), (10_000_000, "#,##0", "FAIL")])
def test_a_holding_shown_in_crore_is_not_a_single_share(story, value, number_format, verdict):  # noqa: F811
    client, _, deal_id, _, _ = story
    _load(client, deal_id, {**FIGURES, "Balances as on (date)": _day(client, deal_id), "Existing shares": value}, {"Existing shares": number_format, INDUSTRY: '"Rs. "0.00" Cr"'})
    summary = _bid(client, deal_id, "5", price="220")
    assert _verdicts(summary, ("PC-05", "PC-06")) == {"PC-05": verdict, "PC-06": "PASS"}  # rupees in crore are what the other row asks for
    ticket = client.get(f"/api/cases/{deal_id}/binding-constraints").json()
    assert (ticket["max_ticket_cr"] is None) == (verdict == "MANUAL_REVIEW")
