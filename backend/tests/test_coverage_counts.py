"""What counts as a populated field. A suggestion, a disputed value and a usable value are three different things."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.services.config_loader import get_field_catalog
from app.services.extractor import build_coverage_summary
from tests.test_committee_metrics import _add, _correct
from tests.test_decision_integrity import _seed, workspace  # noqa: F401


def _row(name, status, value="1"):
    return SimpleNamespace(field_name=name, val_status=status, raw_value=value, doc_id="d", pdf_page_index=1, verbatim_quote="q")


def _summary(*rows):
    return build_coverage_summary(stored_fields=list(rows), stored_exceptions=[], catalog_raw={})


def test_each_field_is_counted_in_one_group_and_rows_have_their_own_total():
    got = _summary(
        _row("pat", "EXTRACTED"), _row("pat", "CONFLICTING"),                          # an earlier year is usable, the latest is not
        _row("ebitda", "NEEDS_REVIEW"), _row("ebitda", "CONFLICTING"),
        _row("peer_pe_basis", "NEEDS_REVIEW"), _row("net_worth", "OVERRIDDEN"),
        _row("deployment_schedule", "NOT_APPLICABLE", None), _row("lot_size_shares", "MISSING_CRITICAL", None), _row("debt_to_equity", "DERIVED", None))
    want = {"populated_catalog_fields": 2, "partly_held_fields": 1, "disputed_only_fields": 1, "provisional_only_fields": 1, "not_applicable_fields": 1,
            "value_rows": 6, "usable_value_rows": 2, "missing_critical_count": 1, "cited_populated_fields": 2}
    assert {k: got[k] for k in want} == want
    assert got["applicable_catalog_fields"] == len(get_field_catalog()) - 1
    assert got["populated_pct"] == round(2 / got["applicable_catalog_fields"] * 100, 1)


def test_a_quote_counts_only_for_the_usable_row_it_belongs_to():
    keys = ("usable_value_rows", "cited_value_rows", "populated_catalog_fields", "cited_populated_fields", "cited_pct")

    def bare(name, status="EXTRACTED"):
        row = _row(name, status)
        row.verbatim_quote = None
        return row

    def got(*rows):
        return tuple(_summary(*rows)[k] for k in keys)

    for held in ("NEEDS_REVIEW", "CONFLICTING"):
        assert got(bare("pat"), _row("pat", held)) == (1, 0, 1, 0, 0.0)  # the quote of the held year does not help the usable year
        assert got(_row("pat", "EXTRACTED"), bare("pat", held)) == (1, 1, 1, 1, 100.0)
        assert got(_row("pat", held)) == (0, 0, 0, 0, None)  # nothing usable, so there is no percentage
    assert got(_row("pat", "EXTRACTED"), bare("pat"), _row("ebitda", "OVERRIDDEN")) == (3, 2, 2, 1, 66.7)
    assert got() == (0, 0, 0, 0, None)


def test_confirming_a_suggestion_moves_it_once(workspace, reviewer_headers):  # noqa: F811
    app, sessions = workspace
    deal_id, _ = _seed(sessions)
    basis = _add(sessions, deal_id, "peer_pe_basis", "Diluted", "TEXT", domain="valuation_peers", status="NEEDS_REVIEW")
    keys = ("populated_catalog_fields", "provisional_only_fields", "usable_value_rows", "value_rows")
    with TestClient(app, headers=reviewer_headers) as client:
        def counts():
            c = client.get(f"/api/cases/{deal_id}/fields").json()["coverage"]
            return [c[k] for k in keys]

        populated, waiting, usable, rows = counts()
        assert waiting == 1
        for _ in range(2):  # a second correction of the same field changes nothing
            _correct(client, deal_id, basis, "Diluted", "TEXT")
            assert counts() == [populated + 1, 0, usable + 1, rows]
