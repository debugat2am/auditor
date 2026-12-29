"""Decision summary at the top of the note, on invented cases. Each line must agree with the case's own records."""

from __future__ import annotations

from types import SimpleNamespace

import pymupdf
from fastapi.testclient import TestClient

import app.services.decision_summary as summary_module
from app.db.models import DocumentRecord, ExceptionRecord, ExtractedField
from app.schemas.export import ExportReviewStatus
from app.services.gap_reasons import Gap
from tests.test_committee_metrics import Pack, _add, _correct, _metrics
from tests.test_decision_integrity import _bid, _review, _review_body, _seed, workspace  # noqa: F401
from tests.test_finale_features import _file, story  # noqa: F401


def _summary(monkeypatch, *, reasons=(), pending=(), version=3, heading="DRAFT — AWAITING APPROVAL", metrics=(), tests=(), exceptions=(),
             overrides=(), change=None, missing=(), periods=None):
    monkeypatch.setattr(summary_module, "critical_gaps", lambda db, deal: [Gap((n,), "why", "source", "action") for n in missing])
    monkeypatch.setattr(summary_module, "correction_periods", lambda db, deal: periods or {})
    monkeypatch.setattr(summary_module, "changes_since_decision", lambda db, deal: change or {"since": None})
    review = ExportReviewStatus(heading=heading, reasons=list(reasons), evidence_revision="r1", scenario_version=version,
                                pending_files=list(pending))
    return dict(summary_module.decision_summary(None, None, review=review, metrics=metrics, tests=tests, exceptions=exceptions,
                                                overrides=overrides))


def _test(rule, status, stage="PRE_IC", provisional=False):
    return SimpleNamespace(rule_id=rule, status_4state=status, lifecycle_stage=stage, is_provisional_rule=provisional)


def _exc(category, severity="CRITICAL", status="OPEN", detail="detail"):
    return SimpleNamespace(category=category, severity=severity, resolution_status=status, trigger_detail=detail)


def test_a_clear_case_names_only_the_reviewer_and_the_committee(monkeypatch):
    ok = [SimpleNamespace(metric_code=c, exc_status="OK") for _name, codes in summary_module.RATIOS for c in codes]
    got = _summary(monkeypatch, metrics=ok, tests=[_test("PC-01", "PASS"), _test("PC-02", "CONDITIONAL"), _test("PC-07", "MANUAL_REVIEW", "POST_IC")])
    assert got["Ready"].splitlines() == [
        "1 of 3 policy checks pass: PC-01.", "Pass with conditions: PC-02.",
        "Committee ratios calculated: Price to book, P/E against peers, EV / EBITDA, Growth per year, Anchor concentration."]
    assert got["Held"] == "Nothing is held." and got["Changed"].startswith("No reviewer correction")
    assert got["Who acts next"].splitlines() == [
        "Reviewer: approve or reject bid v3.",
        "Investment Committee: record its decision in Section 10, after a reviewer has approved the bid."]
    approved = _summary(monkeypatch, metrics=ok, heading="APPROVED BY reviewer_test")
    assert approved["Who acts next"] == "Investment Committee: record its decision in Section 10."


def test_every_kind_of_hold_has_someone_to_act_on_it(monkeypatch):
    metrics = [SimpleNamespace(metric_code="price_to_book_floor", exc_status="OK"), SimpleNamespace(metric_code="ev_ebitda_cap", exc_status="MISSING_INPUT")]
    got = _summary(
        monkeypatch, reasons=["Policy breach (FAIL) on: PC-06."], pending=["new.csv"], version=None, metrics=metrics,
        tests=[_test("PC-06", "FAIL"), _test("PC-09", "MANUAL_REVIEW", provisional=True)],
        missing=["price_band_cap"],
        exceptions=[_exc("CONFLICTING_SOURCE_VALUES"), _exc("CONFLICTING_SOURCE_VALUES", status="RESOLVED"),
                    _exc("MISSING_MANDATORY_FIELD", "LOW"), _exc("MISSING_PAGES", "HIGH", detail="Possible missing pages in 'a.pdf'")])
    assert got["Held"].splitlines()[:3] == [
        "Blocks approval: Policy breach (FAIL) on: PC-06.", "1 value(s) differ between sources and are not used until a reviewer chooses.",
        "Possible missing pages in 'a.pdf'"]
    assert "which do not block approval. Calculated only in part: Price to book. Not calculated: P/E against peers, EV / EBITDA, Growth per year, Anchor concentration." in got["Held"]
    acts = got["Who acts next"]
    for line in ("Analyst: extract 1 pending file(s), then review what changed: new.csv.", "Analyst: create the bid.", "possible missing pages",
                 "choose the right value for 1 conflict(s)",
                 "supply Price band cap, with the source. Section 8 gives the reason for each gap. Acknowledging a gap records it and leaves approval blocked.",
                 "Reviewer: settle PC-09", "resolve the breach of PC-06", "Policy owner: confirm the policy clause for PC-09"):
        assert line in acts, line
    assert "approve or reject" not in acts and "None" not in "".join(got.values())


def test_a_correction_shows_in_the_note_and_moves_its_ratio_from_held_to_ready(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    nav = _add(sessions, deal_id, "nav_per_share", "0", "INR", method="RESTATED_TABLE_GRID", period="FY26", acct_basis="CONSOLIDATED")
    with TestClient(app, headers=reviewer_headers) as client:
        assert _metrics(client, deal_id)["price_to_book_cap"]["exc_status"] != "OK"
        before = Pack(client, deal_id).note
        assert "Price to book" in before["Held"] and "Price to book" not in before["Ready"]
        _correct(client, deal_id, nav, "6.82", "INR")
        after = Pack(client, deal_id).note
        assert "Price to book" in after["Ready"] and "Price to book" not in after["Held"]
        assert "NAV per share, FY26: INR 0 to INR 6.82, by " in after["Changed"]


def test_new_evidence_after_a_decision_is_named_on_the_first_page_and_then_clears(story):  # noqa: F811
    client, sessions, deal_id, policy, usage = story
    bid = _bid(client, deal_id, "5", price="220")
    assert _review(client, deal_id, _review_body(client, deal_id, bid, policy, usage)).status_code == 201
    _file(client, deal_id, "annual_usage_v2.txt", "EXPOSURE_SUMMARY")
    pack = Pack(client, deal_id)
    [moved] = [line for line in pack.note["Changed"].splitlines() if line.endswith("moved from Pass to Manual review.")]
    assert "annual_usage_v2.txt" in pack.note["Changed"] and "PC-09" in moved
    assert pack.note["Who acts next"].startswith("Analyst: extract 1 pending file(s), then review what changed: annual_usage_v2.txt")
    assert pack.note["File not yet extracted (1 of 1)"] == "annual_usage_v2.txt"
    assert all(reason in pack.note["Held"] for reason in pack.bundle["review_status"]["reasons"])
    assert pack.doc.tables[1].rows[0].cells[0].text == "Decision summary"

    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
    note = Pack(client, deal_id).note
    assert "Analyst: extract" not in note["Who acts next"]
    with sessions() as db:
        n = db.query(ExceptionRecord).filter_by(deal_id=deal_id, category="CONFLICTING_SOURCE_VALUES", resolution_status="OPEN").count()
    assert (f"{n} conflict(s)" in note["Who acts next"]) == bool(n)


def test_a_missing_critical_figure_keeps_its_action_after_it_is_acknowledged(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    with sessions() as db:
        cap = db.query(ExtractedField).filter_by(deal_id=deal_id, field_name="price_band_cap").one()
        cap.raw_value = cap.norm_dec = None
        cap.val_status, cap.is_mandatory = "MISSING_CRITICAL", True
        db.add(ExceptionRecord(exception_id="exc-cap", deal_id=deal_id, category="MISSING_MANDATORY_FIELD", severity="CRITICAL",
                               linked_entity_type="FIELD", linked_entity_id=cap.field_id, trigger_detail="Missing cap"))
        db.commit()
    line = "Reviewer: supply Price band cap, with the source. Section 8 gives the reason for each gap. Acknowledging a gap records it and leaves approval blocked."
    with TestClient(app, headers=reviewer_headers) as client:
        assert line in Pack(client, deal_id).note["Who acts next"]
        r = client.post(f"/api/cases/{deal_id}/exceptions/exc-cap/resolve", json={"resolution_status": "ACKNOWLEDGED", "reason": "Not published yet"})
        assert r.status_code == 200, r.text
        pack = Pack(client, deal_id)
        assert line in pack.note["Who acts next"] and "Blocks approval: Mandatory data missing" in pack.note["Held"]
        assert "Critical figures still missing, which block approval even when acknowledged:" in pack.paragraphs and "No figure with a checked page" in pack.note["Price band cap"]


def test_many_corrections_and_long_file_names_leave_the_action_on_the_first_page(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, ids = _seed(sessions)
    years = [_add(sessions, deal_id, "ebitda", str(100 + y), "INR_CRORE", period=f"FY{y}", acct_basis="CONSOLIDATED") for y in range(15, 27)]
    names = [f"Appendix_{i:02}_" + "Invented-annual-restated-statements-and-attachments-" * 4 + ".pdf" for i in range(10)]
    with TestClient(app, headers=reviewer_headers) as client:
        for i, field_id in enumerate(years):
            _correct(client, deal_id, field_id, str(200 + i), "INR_CRORE")
        with sessions() as db:
            for i, name in enumerate(names):
                db.add(DocumentRecord(doc_id=f"new{i}", deal_id=deal_id, file_name=name, doc_type="RHP_ADDENDUM", source_owner="Invented",
                                      confidentiality="PUBLIC_FILING", sha256=f"{i:064d}", file_path="none.pdf", is_synthetic_doc=True, page_count=1))
            db.commit()
        pack = Pack(client, deal_id)
        pdf = next(a for a in pack.bundle["artifacts"] if a["key"] == "ic_note_pdf")
        with pymupdf.open(stream=client.get(pdf["download_url"]).content) as rendered:
            pages = [" ".join(p.get_text().split()) for p in rendered]
    for text in ("Decision summary", "Held", "Who acts next", "10 file(s) not yet extracted, listed from page 2", "Analyst: extract 10 pending file(s)",
                 "Investment Committee: record its decision", "EBITDA, FY26", "and 8 more (all are listed in Section 8)"):
        assert text in pages[0], text
    assert "Table of Contents" in pages[1] or "TABLE OF CONTENTS" in pages[1]  # no blank page after a full first page
    assert names[0][:60] not in pages[0] and names[0].replace("-", "")[:60] in pages[1].replace("-", "").replace(" ", "")
    assert [pack.note[f"File not yet extracted ({i} of 10)"] for i in range(1, 11)] == names
    assert all(f"EBITDA, FY{y}" in pack.note for y in range(15, 27))  # Section 8 names the year of every correction
