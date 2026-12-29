"""Why a critical figure is missing, on invented cases. The reason follows the case and never clears the gap."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.test_committee_metrics import Pack, _correct
from tests.test_decision_integrity import _upload, workspace  # noqa: F401


def _case(client, as_of="2031-05-02"):
    return client.post("/api/cases", json={"issuer_name": "Invented Issuer Limited", "segment": "MAINBOARD", "offer_type": "FRESH",
                                           "appraisal_as_of_date": as_of, "is_synthetic_demo": True, "prepared_by": "tester"}).json()["deal_id"]


def _extract(client, deal_id, *files):
    for text, doc_type, name in files:
        _upload(client, deal_id, text, doc_type=doc_type, name=name)
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200


def _details(client, deal_id):
    names = {f["field_id"]: f["field_name"] for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"]}
    return {names[e["linked_entity_id"]]: e for e in client.get(f"/api/cases/{deal_id}/exceptions").json()
            if e["category"] == "MISSING_MANDATORY_FIELD" and e["severity"] == "CRITICAL"}


def _field(client, deal_id, name):
    return next(f for f in client.get(f"/api/cases/{deal_id}/fields").json()["fields"] if f["field_name"] == name)


RHP = ("Invented prospectus without the ratio.", "RHP", "rhp.txt")


def test_the_reason_reaches_every_output_and_follows_a_corrected_closing_date(workspace, reviewer_headers):  # noqa: F811
    app, _sessions = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        deal_id = _case(client)
        _extract(client, deal_id, RHP)
        closing = _field(client, deal_id, "bid_close_date")["field_id"]
        total = _details(client, deal_id)["total_subscription_times"]["trigger_detail"]
        assert "This case has no exchange file" in total and "No single valid closing date is settled" in total

        _correct(client, deal_id, closing, "2031-05-06", "DATE")
        shown = _details(client, deal_id)
        for name in ("total_subscription_times", "qib_subscription_times", "nii_subscription_times", "rii_subscription_times"):
            assert "Bidding is scheduled to close on 2031-05-06" in shown[name]["trigger_detail"], name
            assert shown[name]["severity"] == "CRITICAL" and shown[name]["resolution_status"] == "OPEN"
        pack = Pack(client, deal_id)
        [why] = [v for k, v in pack.note.items() if k.startswith("Total subscription times, ")]
        assert "scheduled to close on 2031-05-06" in why and "after the appraisal date 2031-05-02" in why
        acts = pack.note["Who acts next"]
        assert "after bidding closes on 2031-05-06, upload the exchange's final figures" in acts and "Until then 4 critical figure(s) are missing" in acts
        cells = [str(r[4]) for r in pack.values["09_Exceptions"].iter_rows(min_row=6, values_only=True)]
        assert sum("Bidding is scheduled to close" in c for c in cells) == 4
        assert any("missing" in r.lower() for r in pack.bundle["review_status"]["reasons"])  # the approval rule is untouched

        # Bidding is over on the appraisal date, so the figures should exist.
        _correct(client, deal_id, closing, "2031-05-01", "DATE")
        after = _details(client, deal_id)["total_subscription_times"]["trigger_detail"]
        assert "Bidding" not in after and "This case has no exchange file" in after


@pytest.mark.parametrize("closes,expected", [
    ("Saturday, May 3, 2031", "scheduled to close on 2031-05-03"),
    ("03/05/2031", "scheduled to close on 2031-05-03"),
    ("May 2, 2031", "Bidding closes on the appraisal date, 2031-05-02"),
    ("1 May 2031", None),                          # over, so nothing about the date
    ("to be announced", "No single valid closing date"),
    ("31 June 2031", "No single valid closing date"),
    ("2031-06-31", "No single valid closing date"),
    ("2031-06-01 or 2031-05-01", "No single valid closing date"),
    ("June 1, 2031 (extended from May 1, 2031)", "No single valid closing date"),
])
def test_only_one_real_calendar_date_explains_a_gap(workspace, reviewer_headers, closes, expected):  # noqa: F811
    app, sessions = workspace
    from app.db.models import ExtractedField

    with TestClient(app, headers=reviewer_headers) as client:
        deal_id = _case(client)
        _extract(client, deal_id, RHP)
        with sessions() as db:
            row = db.get(ExtractedField, _field(client, deal_id, "bid_close_date")["field_id"])
            row.raw_value, row.val_status = closes, "EXTRACTED"
            db.commit()
        detail = _details(client, deal_id)["total_subscription_times"]["trigger_detail"]
    assert expected in detail if expected else "closing date" not in detail and "Bidding" not in detail


@pytest.mark.parametrize("files,expected", [
    ([("Invented exchange page. Issue Period.", "EXCHANGE_NSE_BSE", "nse.txt")], "No demand schedule was found in the exchange files of this case (1 readable page(s) searched)"),
    ([("Demand Schedule. Category Offered Bid Times. smudged", "EXCHANGE_NSE_BSE", "nse.txt")],
     "mentioned in nse.txt p.1, but no row was read there for: QIB subscription times, NII subscription times, RII subscription times, Total subscription times."),
    # The total was read. Only the missing rows are named, and nothing says that a check failed.
    ([("Demand Schedule Total 100 200 2.00", "EXCHANGE_NSE_BSE", "nse.txt")],
     "no row was read there for: QIB subscription times, NII subscription times, RII subscription times. Read or supplied: Total subscription times."),
])
def test_an_absent_schedule_and_rows_that_were_not_read_are_told_apart(workspace, files, expected):  # noqa: F811
    app, _sessions = workspace
    with TestClient(app) as client:
        deal_id = _case(client)
        _extract(client, deal_id, RHP, *files)
        assert expected.replace("QIB subscription times, NII subscription times, RII subscription times, Total subscription times",
                                "Total subscription times, QIB subscription times, NII subscription times, RII subscription times") in \
            _details(client, deal_id)["qib_subscription_times"]["trigger_detail"]


def test_a_ratio_that_is_never_printed_and_one_that_was_not_read_are_told_apart(workspace, reviewer_headers):  # noqa: F811
    app, _sessions = workspace
    with TestClient(app, headers=reviewer_headers) as client:
        for text, expected in (("Invented prospectus.", "No mention of EV / EBITDA was found in the prospectus (1 readable page(s) searched)"),
                               ("Peers: EV / Adjusted EBITDA 18x.", "rhp.txt p.1 mentions a multiple of adjusted EBITDA, which is a different measure"),
                               ("The peers trade on EV/EBITDA.", "mentioned in rhp.txt p.1, but no peer figure was read there"),
                               ("Enterprise Value to EBITDA.", "mentioned in rhp.txt p.1")):
            deal_id = _case(client)
            _extract(client, deal_id, (text, "RHP", "rhp.txt"))
            detail = _details(client, deal_id)["peer_ev_ebitda"]["trigger_detail"]
            assert expected in detail and "issuer's own EV / EBITDA does not replace it" in detail
        # The reason ends when a reviewer supplies the figure.
        _correct(client, deal_id, _field(client, deal_id, "peer_ev_ebitda")["field_id"], "14.2", "RATIO")
        left = _details(client, deal_id).get("peer_ev_ebitda")
        assert left is None or "Why:" not in left["trigger_detail"]
        # Any other gap names the chapter that should have it.
        other = _details(client, deal_id)["registered_office"]["trigger_detail"]
        assert "Why: No figure with a checked page" in other and "Source needed:" in other


def test_a_page_without_text_is_not_counted_as_silent(workspace):  # noqa: F811
    app, sessions = workspace
    from app.config import settings
    from app.db.models import DocumentPage

    with TestClient(app) as client:
        deal_id = _case(client)
        _extract(client, deal_id, RHP)
        with sessions() as db:
            page = db.query(DocumentPage).one()
            (settings.STORAGE_ROOT / page.text_uri).write_text(" ")
        assert "0 readable page(s) searched; 1 page(s) without readable text were not searched" in _details(client, deal_id)["peer_ev_ebitda"]["trigger_detail"]
