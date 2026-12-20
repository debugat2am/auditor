"""Synthetic regression cases independent of any organizer filing."""
import json
from decimal import Decimal
from types import SimpleNamespace

from app.db.models import ExposureSnapshot, PolicyRule
from app.services.financial_engine import compute_and_store_financial_metrics, fiscal_window, _pick_single
from app.services.filing_terms import terms
from app.services.policy_engine import evaluate_policy_compliance
from app.services.restated_table_parser import normalise_period, map_label
from tests.test_phase3_engine import _make_isolated_env, _seed_deal_and_fields


def test_exchange_notice_and_mixed_offer():
    notice = """Company Name Example Industries Ltd
    Issue size Initial Public Offer comprising of Offer for Sale of up to 2,35,000 Equity Shares
    (including Employee Reservation Portion of up to 800 Equity Shares)
    Face Value Rs. 3 Price Range Rs. 42.50 to Rs. 54.20 per Equity Share
    Issue Period 10-Apr-2028 to 14-Apr-2028"""
    values = {key: (raw, norm) for key, raw, _, norm in terms("EXCHANGE_NSE_BSE", notice)}
    assert values["issuer_legal_name"][0] == "Example Industries Ltd"
    assert values["price_band_cap"][1] == "54.20"
    assert values["price_band_floor"][1] == "42.50"
    assert values["bid_close_date"][0] == "14-Apr-2028"
    assert values["employee_reserved_shares"][1] == "800"
    assert values["total_offer_shares"][1] == "235000"
    mixed = notice.replace("(including", "and a Fresh Issue of 40 Equity Shares (including")
    assert "total_offer_shares" not in {t[0] for t in terms("EXCHANGE_NSE_BSE", mixed)}


def test_period_window_and_share_denominators():
    assert normalise_period("31-Mar-28") == "FY28"
    assert normalise_period("30-Jun-28") == "3MFY29"
    assert map_label("Number of equity shares used for calculation of basic earnings per share")[0] == "basic_eps_shares"
    assert map_label("Average shareholders’ funds")[0] == "average_equity"
    def row(period):
        return SimpleNamespace(period=period, val_status="EXTRACTED", acct_basis="CONSOLIDATED")
    rows = {"pat": [row("FY27"), row("FY29"), row("3MFY30")]}
    assert fiscal_window(rows) == ["FY27", "FY28", "FY29"]
    assert _pick_single(rows, "pat", "FY28") is None
    assert _pick_single({"eps_basic_or_diluted": rows["pat"]}, "eps_basic_or_diluted").period == "FY29"


def test_segment_subscription_and_evidence_gates(tmp_path, monkeypatch):
    _, engine, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with sessions() as db:
            deal, fields = _seed_deal_and_fields(db, pat_series=[
                ("FY27", "2", "CONSOLIDATED"), ("FY28", "3", "CONSOLIDATED")])
            snap = db.query(ExposureSnapshot).one()
            db.get(PolicyRule, "PC-09").verified = True
            fields["rating_scope:IPO_OFFER"].raw_value = "Bank facilities"
            def evaluate(**kwargs):
                snap.policy_inputs_json = json.dumps(kwargs)
                db.flush()
                return {r.rule_id: r for r in evaluate_policy_compliance(db, deal)}
            rules = evaluate()
            assert "Facility-only" in rules["PC-01"].explanation
            for key in ("PC-03", "PC-04", "PC-05", "PC-08", "PC-09", "PC-10"):
                assert rules[key].status_4state == "MANUAL_REVIEW"
            assert evaluate(tech_led="true")["PC-03"].status_4state == "PASS"
            deal.segment = "SME"
            data = dict(previous_audited_net_worth_cr="1000", subscription_segment="SME",
                        application_cr="15", outstanding_subscriptions_cr="0",
                        eligible_float_shares="50000000", track_record_years="2")
            rules = evaluate(**data)
            for key in ("PC-03", "PC-04", "PC-08", "PC-10"):
                assert rules[key].status_4state == "PASS"
            assert rules["PC-09"].status_4state == "MANUAL_REVIEW"
            assert rules["PC-02"].status_4state == "MANUAL_REVIEW"
            data.update(outstanding_subscriptions_cr="", eligible_float_shares="49999999")
            rules = evaluate(**data)
            assert rules["PC-10"].status_4state == "MANUAL_REVIEW"
            assert rules["PC-04"].status_4state == "FAIL"
            data.update(application_cr="15.01", outstanding_subscriptions_cr="1")
            assert evaluate(**data)["PC-08"].status_4state == "FAIL"
    finally:
        engine.dispose()


def test_financials_never_pair_latest_pat_with_an_older_denominator(tmp_path, monkeypatch):
    _, engine, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with sessions() as db:
            deal, fields = _seed_deal_and_fields(db)
            fields["net_worth:FY26"].period = "FY25"
            db.flush()
            metrics = {m.metric_code: m for m in compute_and_store_financial_metrics(db, deal)}
            assert metrics["reconciled_ronw_pct"].unrounded_dec_str is None
            assert Decimal(metrics["pat_margin_latest_pct"].unrounded_dec_str) == 12
    finally:
        engine.dispose()


def test_missing_balances_and_percentage_cells_do_not_become_rupees():
    from app.services.financial_engine import exposure_amount, concentration_base, exposure_movement
    for raw in (None, "", " ", "—", "4.1%", "N/A"):
        assert exposure_amount(raw) is None
    assert exposure_amount("0") == 0
    snap = SimpleNamespace(policy_inputs_json='{"group_allotment_cr":"0"}', existing_exposure_cr="")
    assert concentration_base(snap) is None
    assert exposure_movement(SimpleNamespace(post_cutoff_mvmt="UNKNOWN")) is None
    assert exposure_movement(SimpleNamespace(post_cutoff_mvmt="CONFIRMED_ZERO")) == 0


def test_fiscal_header_spanning_annual_columns_with_separate_stub():
    from app.services.restated_table_parser import Cell, Line, parse_financial_tables
    def line(y, *values):
        return Line(y, [Cell(idx * 80, idx * 80 + 55, value) for idx, value in enumerate(values) if value])
    lines = [
        line(10, "Particulars", "Three months ended", "", "Fiscal"),
        line(20, "", "June 30,"),
        line(30, "", "2028", "2028", "2027", "2026"),
        line(40, "Revenue from operations", "7", "80", "71", "50"),
    ]
    result = parse_financial_tables(lines, "INR in million", ("INR_MILLION", Decimal("0.1")))
    assert {v.period: Decimal(v.norm_dec) for v in result} == {
        "3MFY29": Decimal("0.7"), "FY28": 8, "FY27": Decimal("7.1"), "FY26": 5,
    }
