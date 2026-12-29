"""The empty sheet for the bank balances, filled with invented figures, and the limits that follow from it."""

from __future__ import annotations

import io

import openpyxl
import pytest

from app.services.exposure_source import LABELS
from app.services.exposure_template import _ROWS, key_of
from tests.conftest import reviewer_headers  # noqa: F401
from tests.test_decision_integrity import _rule
from tests.test_finale_features import _bid, story, workspace  # noqa: F401

FIGURES = {"Audited net worth (INR Cr)": 1000, "Application (INR Cr)": 20, "Outstanding subscriptions (INR Cr)": 10, "Subscription segment": "MAINBOARD",
           "Industry balance (INR Cr)": 12, "Group balance (INR Cr)": 0, "Existing shares": 0, "Sector or group": "Invented group"}


def _load(client, deal_id, figures, formats=None):
    """Fill the template and upload it as the page does: type AUTO, and the appraisal date already in "Document date"."""
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/exposure-template").content))
    left = dict(figures)
    for row in book.active.iter_rows(min_row=2):
        if row[0].value in left:
            row[1].value = left.pop(row[0].value)
            row[1].number_format = (formats or {}).get(row[0].value, "General")
    assert not left
    out = io.BytesIO()
    book.save(out)
    old = [d for d in client.get(f"/api/cases/{deal_id}/documents").json() if d["file_name"] == "exposure_15oct_42cr.csv"]
    r = client.post(f"/api/cases/{deal_id}/documents", files={"file": ("exposure_template.xlsx", out.getvalue(), "application/octet-stream")},
                    data={"doc_type": "AUTO", "supersedes_doc_id": old[0]["doc_id"],
                          "version_dt": client.get(f"/api/cases/{deal_id}").json()["appraisal_as_of_date"][:10]})
    assert r.status_code == 201, r.text
    assert (r.json()["document"]["doc_type"], r.json()["document"]["confidentiality"]) == ("EXPOSURE_SUMMARY", "RESTRICTED_EXPOSURE")
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200


def test_the_template_is_empty_and_its_words_are_understood():
    assert {key for key, *_ in _ROWS} - {"as_of_date", "sector_group_tag"} <= set(LABELS)
    assert key_of(" Audited  Net Worth (INR Cr)") == key_of("previous_audited_net_worth_cr") == "previous_audited_net_worth_cr"
    assert key_of("Balances as on (date)") == "as_of_date"


@pytest.mark.parametrize("day_first", [True, False])
def test_a_filled_template_lets_the_limits_be_calculated(story, day_first):  # noqa: F811
    client, _, deal_id, _, _ = story
    year, month, day = client.get(f"/api/cases/{deal_id}").json()["appraisal_as_of_date"][:10].split("-")
    _load(client, deal_id, {**FIGURES, "Balances as on (date)": f"{day}-{month}-{year}" if day_first else f"{year}-{month}-{day}"})
    summary = _bid(client, deal_id, "5", price="220")
    assert [_rule(summary, r)["status_4state"] for r in ("PC-06", "PC-08", "PC-10")] == ["PASS"] * 3
    assert _rule(summary, "PC-08")["headroom"] == "INR 80.00 Cr" and _rule(summary, "PC-10")["headroom"] == "INR 120.00 Cr"


def test_an_empty_template_gives_no_balance_and_says_so(story):  # noqa: F811
    client, _, deal_id, _, _ = story
    _load(client, deal_id, {})
    summary = _bid(client, deal_id, "5", price="220")
    assert [_rule(summary, r)["status_4state"] for r in ("PC-06", "PC-08", "PC-10")] == ["MANUAL_REVIEW"] * 3
    exceptions = client.get(f"/api/cases/{deal_id}/exceptions").json()
    assert any("No bank balance could be used from this file" in str(e) for e in (exceptions if isinstance(exceptions, list) else exceptions["exceptions"]))


def test_balances_of_another_day_name_both_dates(story):  # noqa: F811
    client, _, deal_id, _, _ = story
    _load(client, deal_id, {**FIGURES, "Balances as on (date)": "30-09-2020"})
    why = _rule(_bid(client, deal_id, "5", price="220"), "PC-08")["explanation"]
    assert "as on 2020-09-30; the appraisal date is" in why
