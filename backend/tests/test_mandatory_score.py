from types import SimpleNamespace

import pytest

from app.services import mandatory_score as scoring
from app.services.mandatory_score import FieldReview, score_mandatory


@pytest.fixture
def review(monkeypatch):
    monkeypatch.setattr(scoring, "get_field_catalog", lambda: [
        SimpleNamespace(name=name, mandatory=True) for name in ("sales", "bids")])
    return {"sales": FieldReview("MATCH", "Statement p.2"),
            "bids": FieldReview("ABSENT", "Snapshot predates bidding")}


def row(name):
    return SimpleNamespace(field_name=name, doc_id="doc", pdf_page_index=2, verbatim_quote="Sales 12",
                           raw_value="12", norm_dec="12", val_status="EXTRACTED")


def test_missing_predictions_never_exclude_themselves(review):
    result = score_mandatory([], review)
    assert result["eligible"] == 1 and result["misses"] == ["sales"]
    assert result["accuracy_pct"] == 0
    result = score_mandatory([row("sales"), row("bids")], review)
    assert result["correct"] == 1 and result["unsupported"] == ["bids"]


def test_series_requires_all_citations_and_review(review):
    bad = row("sales")
    bad.pdf_page_index = None
    assert score_mandatory([row("sales"), bad], review)["correct"] == 0
    review["sales"] = FieldReview("MISMATCH", "Incorrect year")
    assert score_mandatory([row("sales")], review)["correct"] == 0
    with pytest.raises(ValueError):
        score_mandatory([], {})
    review["sales"] = FieldReview("ABSENT", "")
    with pytest.raises(ValueError):
        score_mandatory([], review)
