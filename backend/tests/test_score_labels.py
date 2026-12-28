"""The scorer must not flatter the tool: every way to gain an unearned point has a test."""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("score_labels", BACKEND / "scripts" / "score_labels.py")
sl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sl)
TEMPLATE = BACKEND.parent / "benchmarks" / "blind_labels_template.csv"


def _labels(tmp_path, *present):
    with open(TEMPLATE, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        head, rows = reader.fieldnames, list(reader)
    by = {}
    for r in present:
        by.setdefault(r["field"], []).append(r)
    out = []
    for r in rows:
        for p in by.get(r["field"], [{"availability": "ABSENT", "quote_or_exclusion_reason": "Not in the test filing"}]):
            out.append({**r, "availability": "PRESENT", "source_file": "rhp.pdf", "page_or_section": "PDF p.3", **p})
    path = tmp_path / "labels.csv"
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, head)
        w.writeheader()
        w.writerows(out)
    return path


def _pred(field, raw, norm=None, period="IPO_OFFER", status="EXTRACTED", page=3, **kw):
    return {"field_name": field, "raw_value": raw, "norm_dec": norm, "period": period, "val_status": status,
            "pdf_page_index": page, "acct_basis": "NOT_APPLICABLE", "doc_name": "rhp.pdf",
            "norm_unit": {"INR_MILLION_OR_CRORE": "INR_CRORE"}.get(sl.SPEC[field].unit, sl.SPEC[field].unit), **kw}


def _score(tmp_path, labels, preds, rulings=None):
    return sl.score(sl.load_labels(_labels(tmp_path, *labels)), preds, rulings)


def test_template_lists_exactly_the_mandatory_catalog():
    with open(TEMPLATE, encoding="utf-8-sig", newline="") as fh:
        names = [r["field"] for r in csv.DictReader(fh)]
    assert len(names) == len(set(names)) == 72 and set(names) == sl.MANDATORY


def test_units_periods_and_pages(tmp_path):
    pat = {"field": "pat", "printed_unit": "₹ million"}
    labels = [{**pat, "expected_value": "300.0", "period": "FY2025"}, {**pat, "expected_value": "420", "period": "Fy26"},
              {"field": "price_band_cap", "expected_value": "₹225", "printed_unit": "INR"}]
    good = [_pred("pat", "300", "30", "FY25"), _pred("pat", "420", "42.0", "FY26"), _pred("price_band_cap", "225", "225", page=9)]
    r = _score(tmp_path, labels, good)
    assert (r["eligible"], r["correct"], r["page_matches"], r["page_checked"]) == (2, 2, 2, 3)
    # One missing year makes the whole field wrong, and an unscaled million is wrong by a factor of ten.
    assert _score(tmp_path, labels, good[1:])["correct"] == 1
    assert _score(tmp_path, labels, [_pred("pat", "300", "300", "FY25"), *good[1:]])["correct"] == 1


def test_no_credit_for_conflicts_gaps_or_invented_values(tmp_path):
    labels = [{"field": "price_band_cap", "expected_value": "225", "printed_unit": "INR"},
              {"field": "lot_size_shares", "expected_value": "65", "printed_unit": "shares"}]
    r = _score(tmp_path, labels, [_pred("price_band_cap", "225", "225", status="CONFLICTING"), _pred("anchor_issue_price", "225", "225")])
    assert (r["eligible"], r["correct"]) == (2, 0)
    assert r["held_conflict"] == ["price_band_cap"] and r["missing"] == ["lot_size_shares"] and r["unsupported"] == ["anchor_issue_price"]


def test_different_wording_is_wrong_until_a_person_rules(tmp_path):
    labels = [{"field": "statutory_regulatory_flags", "expected_value": "Two pending tax demands"}]
    preds = [_pred("statutory_regulatory_flags", "Pending tax demands: 2")]
    r = _score(tmp_path, labels, preds)
    assert (r["correct"], r["correct_after_ruling"], r["to_adjudicate"]) == (0, 0, ["statutory_regulatory_flags"])
    r = _score(tmp_path, labels, preds, {("statutory_regulatory_flags", "IPO_OFFER"): "CORRECT"})
    assert (r["correct"], r["correct_after_ruling"]) == (0, 1)


def test_labels_freeze_once_and_cannot_change_afterwards(tmp_path, capsys):
    path = _labels(tmp_path, {"field": "price_band_cap", "expected_value": "225", "printed_unit": "INR"})
    preds = tmp_path / "p.json"
    preds.write_text(json.dumps({"fields": [_pred("price_band_cap", "225", "225")]}))
    args = ["score", str(path), "--predictions", str(preds)]
    assert sl.main(args) == 2  # not frozen
    assert sl.main(["freeze", str(path)]) == 0 and sl.main(["freeze", str(path)]) == 2
    assert sl.main([*args, "--manual-min", "200", "--assisted-min", "60"]) == 0
    text = capsys.readouterr().out
    assert "1 / 1 = 100.0%" in text and "70.0% saved" in text and "NOT SUPPORTED" in text
    path.write_text(path.read_text().replace("225", "230"))
    assert sl.main(args) == 2


def test_an_unfinished_sheet_cannot_be_frozen(tmp_path):
    with pytest.raises(sl.LabelError, match="needs an availability"):
        sl.load_labels(TEMPLATE)
    with pytest.raises(sl.LabelError, match="crore, million or lakh"):
        sl.load_labels(_labels(tmp_path, {"field": "pat", "expected_value": "42", "period": "FY26"}))


PAT = {"field": "pat", "printed_unit": "lakh", "expected_value": "100", "period": "FY25"}


@pytest.mark.parametrize("pred", [
    _pred("pat", "-100", None, "FY25"),                          # the sign is only in the printed text
    _pred("pat", "100", None, "FY25"),                           # never normalised
    _pred("pat", "1", "1", "FY25", norm_unit="INR_LAKH"),        # right digits, wrong unit
    _pred("pat", "100", "100", "FY25"),                          # not scaled
])
def test_a_number_counts_only_through_its_normalised_value_and_unit(tmp_path, pred):
    r = _score(tmp_path, [PAT], [pred])
    assert r["correct"] == 0 and r["to_adjudicate"] == []
    with pytest.raises(sl.LabelError, match="Only wording"):
        _score(tmp_path, [PAT], [pred], {("pat", "FY25"): "CORRECT"})


def test_a_labelled_basis_must_be_stated_by_the_prediction(tmp_path):
    label = [{**PAT, "basis": "Consolidated"}]
    r = _score(tmp_path, label, [_pred("pat", "1", "1", "FY25")])
    assert r["correct"] == 0 and "basis NOT_APPLICABLE" in r["wrong"][0]["found"][0]
    assert _score(tmp_path, label, [_pred("pat", "1", "1", "FY25", acct_basis="CONSOLIDATED")])["correct"] == 1


def test_values_for_excluded_or_unlabelled_periods_are_listed(tmp_path):
    labels = [PAT, {**PAT, "period": "FY26", "availability": "ABSENT", "quote_or_exclusion_reason": "Not printed"}]
    r = _score(tmp_path, labels, [_pred("pat", "1", "1", p) for p in ("FY25", "FY26", "FY24")])
    assert (r["eligible"], r["correct"], r["unsupported"], r["unlabelled"]) == (1, 1, ["pat FY26"], ["pat FY24"])


def test_the_same_page_of_another_file_is_not_the_cited_source(tmp_path):
    r = _score(tmp_path, [PAT], [_pred("pat", "1", "1", "FY25", doc_name="addendum.pdf")])
    assert (r["correct"], r["page_matches"], r["page_checked"]) == (1, 0, 1)


class _Case:
    """A case as the API reports it, with a second extraction that repairs the first run's miss."""

    def __init__(self, ts="2099-01-01T00:00:00+00:00"):
        self.runs, self.ts = [], ts
        self.extract(None)

    def extract(self, price):
        self.runs.append({"action_type": "EXTRACTION_RUN_COMPLETED", "ts": self.ts, "source_ref": f"run-{len(self.runs) + 1} (1 docs)"})
        self.fields = [{**_pred("price_band_cap", price, price, status="EXTRACTED" if price else "MISSING_CRITICAL"), "run_id": f"run-{len(self.runs)}"}]

    def get(self, url):
        if url.endswith("/audit-events"):
            return self.runs
        if url.endswith("/health"):
            return {"code_revision": sl.git_revision()}
        return {"fields": self.fields} if url.endswith("/fields") else [{"doc_id": "d1", "file_name": "rhp.pdf", "sha256": "ab"}]


def test_a_second_run_cannot_improve_the_saved_first_run(tmp_path, monkeypatch, capsys):
    labels = _labels(tmp_path, {"field": "price_band_cap", "expected_value": "225", "printed_unit": "INR"})
    case, saved = _Case(), tmp_path / "first.json"
    monkeypatch.setattr(sl, "_get", case.get)
    monkeypatch.setattr(sl, "git_revision", lambda: "abc1234")
    grab = ["capture", str(labels), "--case", "deal-1", "--out"]
    assert sl.main([*grab, str(saved)]) == 2  # labels are not frozen yet
    assert sl.main(["freeze", str(labels)]) == 0
    assert sl.main([*grab, str(saved)]) == 0
    first = saved.read_bytes()

    case.extract("225")
    assert sl.main([*grab, str(saved)]) == 2 and saved.read_bytes() == first
    assert sl.main([*grab, str(tmp_path / "again.json")]) == 2 and not (tmp_path / "again.json").exists()
    capsys.readouterr()
    assert sl.main(["score", str(labels), "--predictions", str(saved)]) == 0
    text = capsys.readouterr().out
    assert "First-run claim: supported. Run run-1" in text and "0 / 1 = 0.0%" in text
    # Scoring the repaired result is possible, but never as a first run.
    later = tmp_path / "later.json"
    later.write_text(json.dumps({"fields": case.fields}))
    sl.main(["score", str(labels), "--predictions", str(later)])
    assert "NOT SUPPORTED" in capsys.readouterr().out


@pytest.mark.parametrize("change,reason", [
    (lambda d: d["fields"][0].update(raw_value="225", norm_dec="225"), "edited"),
    (lambda d: None, "code was not frozen"),
])
def test_an_edited_run_or_moving_code_cannot_support_the_claim(tmp_path, monkeypatch, capsys, change, reason):
    labels = _labels(tmp_path, {"field": "price_band_cap", "expected_value": "225", "printed_unit": "INR"})
    monkeypatch.setattr(sl, "_get", _Case().get)
    revisions = iter(["abc", "def", "def", "def"] if "code" in reason else ["abc"] * 4)
    monkeypatch.setattr(sl, "git_revision", lambda: next(revisions))
    saved = tmp_path / "first.json"
    sl.main(["freeze", str(labels)])
    sl.main(["capture", str(labels), "--case", "deal-1", "--out", str(saved)])
    data = json.loads(saved.read_text())
    change(data)
    saved.write_text(json.dumps(data))
    sl.main(["score", str(labels), "--predictions", str(saved)])
    text = capsys.readouterr().out
    assert "NOT SUPPORTED" in text and reason in text


def test_an_extraction_before_the_freeze_is_not_blind(tmp_path, monkeypatch, capsys):
    labels = _labels(tmp_path, {"field": "price_band_cap", "expected_value": "225", "printed_unit": "INR"})
    monkeypatch.setattr(sl, "_get", _Case(ts="2020-01-01T00:00:00+00:00").get)
    monkeypatch.setattr(sl, "git_revision", lambda: "abc")
    saved = tmp_path / "first.json"
    sl.main(["freeze", str(labels)])
    sl.main(["capture", str(labels), "--case", "deal-1", "--out", str(saved)])
    sl.main(["score", str(labels), "--predictions", str(saved)])
    assert "before the labels were frozen" in capsys.readouterr().out


@pytest.mark.parametrize("scorer,server,expected", [
    ("abc", "abc", "First-run claim: supported"),
    ("new", "abc", "First-run claim: RESCORED with code new"),
    ("abc-dirty", "abc", "First-run claim: RESCORED"),
    ("abc", "old", "NOT SUPPORTED, because the code was not frozen (abc then old)"),
])
def test_scorer_and_server_must_be_the_frozen_code(tmp_path, monkeypatch, capsys, scorer, server, expected):
    labels = _labels(tmp_path, {"field": "price_band_cap", "expected_value": "225", "printed_unit": "INR"})
    case = _Case()
    monkeypatch.setattr(sl, "_get", lambda url: {"code_revision": server} if url.endswith("/health") else case.get(url))
    monkeypatch.setattr(sl, "git_revision", lambda: "abc")
    saved, out = tmp_path / "first.json", tmp_path / "score.md"
    sl.main(["freeze", str(labels)])
    sl.main(["capture", str(labels), "--case", "deal-1", "--out", str(saved)])
    monkeypatch.setattr(sl, "git_revision", lambda: scorer)
    assert sl.main(["score", str(labels), "--predictions", str(saved), "--out", str(out)]) == 0
    assert expected in out.read_text()
    first = out.read_bytes()
    assert sl.main(["score", str(labels), "--predictions", str(saved), "--out", str(out)]) == 2 and out.read_bytes() == first


def test_an_uncommitted_application_file_is_not_a_clean_revision(monkeypatch):
    from app.services import code_version
    replies = {"describe": "abc1234", "status": "?? backend/app/new.py"}
    monkeypatch.setattr(code_version.subprocess, "run", lambda cmd, **_: type("R", (), {"stdout": replies[cmd[1]]})())
    assert code_version.code_revision() == "abc1234-dirty"
    replies["status"] = ""
    assert code_version.code_revision() == "abc1234"


@pytest.mark.parametrize("field, label, found, correct, ruled", [
    ("credit_rating_grade", "BBB-", "BBB+", 0, 0),
    ("credit_rating_grade", "BBB\u2212", "BBB", 0, 0),
    ("credit_rating_grade", "IND BBB+", "IND BBB-", 0, 0),
    ("credit_rating_grade", "IND A", "Rated", 0, 0),
    ("credit_rating_grade", "BBB\u2212", "BBB-", 1, 1),
    ("credit_rating_grade", "IND A - Stable", "IND A/Stable", 1, 1),
    ("credit_rating_grade", "IND A-/Stable", "IND A/Stable", 0, 0),
    ("credit_rating_grade", "IND A+", "A+", 0, 1),
    ("credit_rating_grade", "CRISIL A1+", "CRISIL A1", 0, 0),
    ("credit_rating_agency_outlook", "CRISIL BBB-/Stable", "CRISIL BBB+/Stable", 0, 0),
    ("credit_rating_agency_outlook", "India Ratings, Stable", "IND A/Stable", 0, 1),
])
def test_a_rating_notch_is_never_a_wording_difference(tmp_path, field, label, found, correct, ruled):
    r = _score(tmp_path, [{"field": field, "expected_value": label}], [_pred(field, found)], {(field, "IPO_OFFER"): "CORRECT"})
    assert (r["correct"], r["correct_after_ruling"]) == (correct, ruled)
    pending = _score(tmp_path, [{"field": field, "expected_value": label}], [_pred(field, found)])["to_adjudicate"]
    assert pending == ([field] if ruled and not correct else [])
