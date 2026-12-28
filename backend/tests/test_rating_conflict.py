"""Documents that print different ratings must stop PC-01 from passing. Synthetic documents only."""
from __future__ import annotations

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.services.policy_engine import _parse_rating_grade
from app.services.rating_text import rating_disagreement, rating_grades
from tests.test_phase2_rhp_robustness import _make_isolated_client

LONG = "Issuer Long Term Rating: "


def _pdf(text):
    doc = pymupdf.open()
    doc.new_page().insert_htmlbox((60, 60, 500, 120), text)  # insert_text cannot print U+2212
    return doc.tobytes()


@pytest.mark.parametrize("first, second, disputed, verdict", [
    ("IND BB+/Stable", "IND BBB-/Stable", "credit_rating_grade", "MANUAL_REVIEW"),
    ("IND BBB-/Stable", "IND BB+/Stable", "credit_rating_grade", "MANUAL_REVIEW"),
    ("IND BBB/Stable", "IND BBB+/Stable", "credit_rating_grade", "MANUAL_REVIEW"),
    ("IND BBB-/Stable", "IND bb+/Stable", "credit_rating_grade", "MANUAL_REVIEW"),
    ("IND BB+/Stable", "IND BBB\u2212/Stable", "credit_rating_grade", "MANUAL_REVIEW"),
    ("IND BBB-/Stable", "IND BBB-/Negative", "credit_rating_agency_outlook", "MANUAL_REVIEW"),
    ("IND BBB-/Stable", "IND BBB\u2212/Stable", None, "PASS"),
    ("IND bbb-/Stable", "IND BBB-/Stable", None, "PASS"),
    ("IND bb+/Stable", "IND BB+/Stable", None, "FAIL"),
])
def test_disputed_ratings_hold_the_rating_rule(tmp_path, monkeypatch, reviewer_headers, first, second, disputed, verdict):
    app, _eng, _sf = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            deal_id = client.post("/api/cases", json=dict(
                issuer_name="Synthetic Rating Test Ltd (DEMO)", segment="MAINBOARD", offer_type="MIXED",
                appraisal_as_of_date="2026-10-15", prepared_by="analyst_test", is_synthetic_demo=True)).json()["deal_id"]
            for n, rating in enumerate((first, second)):
                up = client.post(f"/api/cases/{deal_id}/documents", files={"file": (f"rating_{n}.pdf", _pdf(LONG + rating), "application/pdf")},
                                 data={"doc_type": "RATING_RATIONALE", "confidentiality": "PUBLIC_FILING", "is_synthetic_doc": "true"})
                assert up.status_code == 201, up.text
            assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
            fields = client.get(f"/api/cases/{deal_id}/fields").json()["fields"]
            rule = next(t for t in client.get(f"/api/cases/{deal_id}/phase3").json()["compliance_tests"] if t["rule_id"] == "PC-01")
    finally:
        app.dependency_overrides.clear()
    state = {f["field_name"]: f for f in fields if f["field_name"].startswith("credit_rating")}
    if disputed:
        assert state[disputed]["val_status"] == "CONFLICTING"
    else:
        # Agreement must come from reading both documents, not from missing one.
        grade = state["credit_rating_grade"]
        assert {r["doc_name"] for r in [grade, *grade["corroborating_sources"]]} == {"rating_0.pdf", "rating_1.pdf"}
        assert "CONFLICTING" not in {f["val_status"] for f in state.values()}
        assert state["credit_rating_grade"]["raw_value"] in {first.split("/")[0], second.split("/")[0]}  # as printed
    assert rule["status_4state"] == verdict, rule["explanation"]


@pytest.mark.parametrize("text, grades", [
    ("a stable outlook was assigned", set()), ("A long-term rating of IND bbb+", {"BBB+"}), ("IND a/Stable", {"A"}),
    ("IND A - Stable", {"A"}), ("IND A\u2212/Stable", {"A-"}), ("CRISIL BBB-/Stable/CRISIL A3", {"BBB-", "A3"}), ("a facility", set()),
])
def test_only_rating_tokens_are_read_as_grades(text, grades):
    assert rating_grades(text) == grades


def test_what_counts_as_a_disagreement():
    assert rating_disagreement("CRISIL BBB-/Stable/CRISIL A3", "CRISIL BBB-/Stable") is None
    assert rating_disagreement("IND BBB- (upgraded from IND BB+)", "IND BBB-") == "grade"
    assert rating_disagreement("CRISIL A1+", "CRISIL A1") == "grade"
    assert rating_disagreement("India Ratings, Stable", "IND A/Stable") is None
    assert _parse_rating_grade("IND bb+/Stable")[0] == "BB+" and _parse_rating_grade("a stable outlook")[0] is None
