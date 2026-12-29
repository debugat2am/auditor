"""Regression checks on invented exhibits only."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services import table_reader
from app.services.deployment import deployment
from tests.test_decision_integrity import workspace, _upload  # noqa: F401
from tests.test_gap_reasons import _case, _extract, _field, RHP
from tests.test_shared_reading import ruled  # noqa: F401

CAPTION = "Schedule of deployment (INR in million)\n"
GRID = """Object | Total | Fiscal 2031 | Fiscal 2032
New plant | 900 | 600 | 300
Repayment of loans | 100 | 100 | [●]
Total | 1000 | 700 | 300
"""


@pytest.mark.parametrize("text", [
    GRID + CAPTION,
    CAPTION + GRID.replace("100 | 100 |", "100 | 500 |"),
    CAPTION + GRID.replace("700 | 300", "700 | 400"),
    CAPTION + GRID.replace("700 | 300", "600 | 400"),
    CAPTION + GRID.replace("900 |", "9,00 |"),
    CAPTION + GRID.replace("Fiscal 2032", "FY 2030-31"),
    CAPTION + GRID.replace("Total | 1000", "Sub-total | 1000"),
])
def test_do_not_publish_a_misassigned_or_impossible_schedule(text):
    assert not deployment({1: text}).items


def test_partly_redacted_but_consistent_schedule():
    assert len(deployment({1: CAPTION + GRID}).items) == 4


@pytest.mark.parametrize("failure", ["timeout", "missing_page", "bad_file"])
def test_readers_are_reaped_and_the_copy_is_deleted(ruled, monkeypatch, failure):
    children = []
    original = table_reader.subprocess.Popen

    def watch(cmd, **kwargs):
        child = original(cmd, **kwargs)
        children.append((child, Path(cmd[-3]).parent))
        return child

    monkeypatch.setattr(table_reader, "LONG_FILE", 2)
    monkeypatch.setattr(table_reader, "spare_workers", lambda gb_each: 2)
    monkeypatch.setattr(table_reader.subprocess, "Popen", watch)
    if failure == "timeout":
        monkeypatch.setattr(table_reader, "_TIMEOUT", 0)
    if failure == "bad_file":
        from pdfplumber.utils.exceptions import PdfminerException
        with pytest.raises(PdfminerException):
            table_reader.tables_by_page(b"%PDF-1.5\nbroken", 7)
    else:
        assert table_reader.tables_by_page(ruled, 9 if failure == "missing_page" else 7) == table_reader.read_tables(ruled)
    assert len(children) == 2
    assert all(child.returncode is not None and not folder.exists() for child, folder in children)


def test_news_does_not_clear_critical_fields(workspace, reviewer_headers):
    app, _ = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        case = _case(client)
        _extract(client, case, RHP, ("The price band is ₹90 to ₹95 per share. The lot size is 1,200 shares.", "PUBLIC_SNAPSHOT", "press.txt"))
        lot = _field(client, case, "lot_size_shares")
        assert lot["val_status"] == "NEEDS_REVIEW"
        def held():
            reasons = client.get(f"/api/cases/{case}/phase3").json()["clearance_blockers"]
            return " ".join(r for r in reasons if "Unconfirmed critical" in r).lower()
        assert "lot size" in held()
        result = client.post(f"/api/cases/{case}/overrides", json={
            "field_id": lot["field_id"], "revised_value": "1200", "revised_unit": "SHARES",
            "selected_src": "PRICE_BAND_AD", "reason": "Confirmed against the revised ad on page one."})
        assert result.is_success, result.text
        assert "lot size" not in held() and "price" in held()


def test_only_compare_same_task_on_the_same_files(workspace, reviewer_headers):
    app, _ = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        case = _case(client)
        _extract(client, case, RHP)
        url = f"/api/cases/{case}/effort-ledger"
        def record(mode, scope, minutes):
            return client.post(url + "/baseline", json={"minutes": minutes, "method": "STOPWATCH_TIMED",
                                "mode": mode, "scope": scope}).json()["time_saved"]
        record("MANUAL", "Full draft", 60)
        assert not record("TOOL_ASSISTED", "extraction alone", 2)["available"]
        assert record("TOOL_ASSISTED", "FULL  Draft", 90)["pct_saved"] == "-50.0"
        _upload(client, case, "Additional information", doc_type="RHP", name="extra.txt")
        ledger = client.get(url).json()
        assert not ledger["time_saved"]["available"]
        assert not record("TOOL_ASSISTED", "Full draft", 5)["available"]
        assert ledger["automated"]["reading"]["documents"] == 2
        assert ledger["automated"]["reading"]["pages"] == 2
        assert ledger["automated"]["reports"]["seconds"] is None


@pytest.mark.parametrize("grade", ["A", "BB+"])
def test_a_news_story_alone_cannot_decide_the_issuer_rating(workspace, reviewer_headers, grade):
    app, _ = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        case = _case(client)
        _extract(client, case, RHP, (f"Credit Rating: Issuer CARE {grade} (Stable)", "PUBLIC_SNAPSHOT", "press.txt"))
        assert _field(client, case, "credit_rating_grade")["val_status"] == "NEEDS_REVIEW"
        decision = client.get(f"/api/cases/{case}/phase3").json()
        rule = next(rule for rule in decision["compliance_tests"] if rule["rule_id"] == "PC-01")
        assert rule["status_4state"] == "MANUAL_REVIEW"
        assert "agency report" in rule["explanation"]
        assert any("Unconfirmed critical" in b and "rating" in b.lower() for b in decision["clearance_blockers"])
