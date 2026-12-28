"""Phase 3 tests: Decimal financial math, 4-state policy gates, scenarios, and overrides."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.database import get_db
from app.db.init_db import init_db
from app.db.models import (
    AuditEvent,
    Deal,
    DocumentRecord,
    ExceptionRecord,
    ExposureSnapshot,
    ExtractionRun,
    ExtractedField,
    FieldOverride,
    PolicyRule,
)
from app.main import create_app
from app.services.financial_engine import compute_and_store_financial_metrics
from app.services.policy_engine import evaluate_policy_compliance


def _make_isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "phase3_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(eng, "connect")
    def _set_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.close()

    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=eng, future=True)
    init_db(target_engine=eng, session_factory=session_factory)
    monkeypatch.setattr(settings, "STORAGE_ROOT", storage_dir)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setattr("app.main.init_db", lambda: None)

    app = create_app()

    def _override_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    return app, eng, session_factory


def _seed_deal_and_fields(
    db,
    *,
    issuer_name: str = "Synthetic Worked Example Ltd",
    as_of_date: str = "2026-10-15",
    eps: str = "8.50",
    pat_series: list[tuple[str, str, str]] | None = None,
    rev_series: list[tuple[str, str, str]] | None = None,
    post_shares: str = "250000000",     # 25 Cr shares
    offer_shares: str = "40000000",     # 4 Cr shares (16% float)
    fresh_shares: str = "30000000",
    ofs_shares: str = "10000000",
    pre_shares: str = "220000000",
    floor_price: str = "95",
    cap_price: str = "100",
    rating: str = "BBB+ (Stable)",
    existing_exp_cr: str = "42.00",
    existing_shares: str = "0",
    exp_date: str = "2026-10-15",
    cap_conflict: bool = False,
) -> tuple[Deal, dict[str, ExtractedField]]:
    deal = Deal(
        deal_id=f"deal-{uuid4().hex[:8]}",
        issuer_name=issuer_name,
        segment="MAINBOARD",
        offer_type="MIXED",
        appraisal_as_of_date=as_of_date,
        is_synthetic_demo=True,
        prepared_by="analyst_test",
    )
    db.add(deal)
    db.flush()

    doc = DocumentRecord(
        doc_id=f"doc-{uuid4().hex[:8]}",
        deal_id=deal.deal_id,
        file_name="synthetic_worked_rhp.pdf",
        doc_type="RHP",
        source_tier=1,
        version_dt=as_of_date,
        source_owner="synthetic_fixture",
        confidentiality="PUBLIC_FILING",
        sha256=uuid4().hex * 2,
        is_active=True,
        is_synthetic_doc=True,
        page_count=1,
        file_path="synthetic/worked_rhp.pdf",
    )
    db.add(doc)
    db.flush()

    fields_map: dict[str, ExtractedField] = {}

    def add_f(name: str, dom: str, val: str, unit: str, period: str = "IPO_OFFER", basis: str = "NOT_APPLICABLE", status: str = "EXTRACTED"):
        fid = f"fld-{uuid4().hex[:8]}"
        f = ExtractedField(
            field_id=fid,
            deal_id=deal.deal_id,
            doc_id=doc.doc_id,
            field_name=name,
            domain=dom,
            sot_domain="issuer_business_financials_ofs_objects",
            raw_value=val,
            raw_unit=unit,
            norm_dec=val if unit in {"INR", "INR_CRORE", "SHARES", "PERCENT", "RATIO"} else None,
            norm_unit=unit,
            period=period,
            acct_basis=basis,
            pdf_page_index=1,
            printed_page_label="1",
            verbatim_quote=f"{name}: {val} {unit}",
            extraction_method="SYNTHETIC_TEST_FIXTURE",
            confidence=0.98,
            val_status=status,
        )
        db.add(f)
        fields_map[f"{name}:{period}"] = f
        return f

    add_f("post_issue_total_shares", "valuation_peers", post_shares, "SHARES")
    add_f("total_offer_shares", "offer_structure", offer_shares, "SHARES")
    add_f("fresh_issue_shares", "offer_structure", fresh_shares, "SHARES")
    add_f("ofs_shares", "offer_structure", ofs_shares, "SHARES")
    add_f("pre_post_issue_share_count", "financials_kpis", pre_shares, "SHARES")
    add_f("price_band_floor", "offer_structure", floor_price, "INR")
    cap_f = add_f(
        "price_band_cap",
        "offer_structure",
        cap_price,
        "INR",
        status="CONFLICTING" if cap_conflict else "EXTRACTED",
    )
    if cap_conflict:
        db.add(
            ExceptionRecord(
                exception_id=f"exc-{uuid4().hex[:8]}",
                deal_id=deal.deal_id,
                category="CONFLICTING_SOURCE_VALUES",
                severity="CRITICAL",
                linked_entity_type="FIELD",
                linked_entity_id=cap_f.field_id,
                conflict_candidates_json='[{"doc_type":"EXCHANGE_NSE_BSE","raw_value":"105"},{"doc_type":"PRICE_BAND_AD","raw_value":"100"}]',
                trigger_detail="price_band_cap diverges across docs",
                resolution_status="OPEN",
            )
        )
    add_f("lot_size_shares", "offer_structure", "50", "SHARES")
    add_f("eps_basic_or_diluted", "financials_kpis", eps, "INR")
    add_f("rating_scope", "risks_governance", "Issuer long term", "TEXT")
    add_f("credit_rating_grade", "risks_governance", rating, "TEXT")
    add_f("roe_ronw_pct", "financials_kpis", "20.00", "PERCENT")

    for period, val, basis in pat_series or [
        ("FY24", "15.00", "CONSOLIDATED"),
        ("FY25", "22.00", "CONSOLIDATED"),
        ("FY26", "30.00", "CONSOLIDATED"),
    ]:
        add_f("pat", "financials_kpis", val, "INR_CRORE", period=period, basis=basis)

    for period, val, basis in rev_series or [
        ("FY24", "150.00", "CONSOLIDATED"),
        ("FY25", "200.00", "CONSOLIDATED"),
        ("FY26", "250.00", "CONSOLIDATED"),
    ]:
        add_f("revenue_from_operations", "financials_kpis", val, "INR_CRORE", period=period, basis=basis)

    add_f("net_worth", "financials_kpis", "150.00", "INR_CRORE", period="FY26", basis="CONSOLIDATED")

    db.add(
        ExposureSnapshot(
            snapshot_id=f"exp-{uuid4().hex[:8]}",
            deal_id=deal.deal_id,
            as_of_date=exp_date,
            sector_group_tag="SYNTHETIC_GROUP",
            policy_inputs_json=json.dumps({
                "eligible_float_shares": offer_shares, "industry_allotment_cr": existing_exp_cr,
                "group_allotment_cr": existing_exp_cr, "subscription_segment": "MAINBOARD",
                "previous_audited_net_worth_cr": "100", "application_cr": "15",
                "outstanding_subscriptions_cr": "0",
            }),
            existing_shares=existing_shares,
            existing_exposure_cr=existing_exp_cr,
            issuer_limit_cr="20.00",
            annual_limit_cr="100.00",
            overall_limit_cr="500.00",
        )
    )
    # The seeded values stand for a completed extraction of the seeded document.
    db.add(ExtractionRun(run_id=f"run-{uuid4().hex[:8]}", deal_id=deal.deal_id, model_name="synthetic-seed",
                         prompt_hash="seed", doc_ids_json=json.dumps([doc.doc_id])))
    db.commit()
    return deal, fields_map


def test_decimal_precision_div0_negative_eps_and_cross_basis_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)

    # Guarantee zero LLM adapter invocations during Phase 3 math/policy execution
    def _forbid_llm(*_a, **_kw):
        raise AssertionError("LLM must NEVER be invoked for Phase 3 calculations or policy evaluation!")

    monkeypatch.setattr("app.services.llm_adapter.get_llm_adapter", _forbid_llm)

    try:
        with session_factory() as db:
            # Case A: Clean Decimal calculations + Self-Reconciliation
            deal_ok, _ = _seed_deal_and_fields(db)
            metrics_ok = compute_and_store_financial_metrics(db, deal_ok)
            by_code = {m.metric_code: m for m in metrics_ok}

            assert by_code["post_issue_mcap_cap_cr"].unrounded_dec_str == "2500"
            assert by_code["post_issue_mcap_cap_cr"].rounded_display_str == "2500.00"
            assert by_code["issue_size_cap_cr"].rounded_display_str == "400.00"
            assert by_code["implied_pe_cap"].rounded_display_str == "11.76"  # 100 / 8.50 = 11.7647...
            assert by_code["self_reconcile_offer_shares_delta"].unrounded_dec_str == "0"
            assert by_code["self_reconcile_post_shares_delta"].unrounded_dec_str == "0"
            assert by_code["reconciled_ronw_pct"].rounded_display_str == "20.00"  # 30 / 150 = 20%
            assert by_code["revenue_yoy_growth_fy26_pct"].rounded_display_str == "25.00"

            # Case B: Negative EPS + Cross-basis revenue + Stub period guard
            deal_guards, _ = _seed_deal_and_fields(
                db,
                eps="-4.25",
                rev_series=[
                    ("FY25", "200.00", "STANDALONE"),
                    ("FY26", "250.00", "CONSOLIDATED"),
                    ("9MFY26", "190.00", "CONSOLIDATED"),
                ],
            )
            metrics_g = compute_and_store_financial_metrics(db, deal_guards)
            g_map = {m.metric_code: m for m in metrics_g}

            assert g_map["implied_pe_cap"].exc_status == "UNSUPPORTED_NON_POSITIVE_BASE"
            assert g_map["implied_pe_cap"].unrounded_dec_str is None
            assert "zero or negative" in (g_map["implied_pe_cap"].rounded_display_str or "")

            assert g_map["revenue_yoy_growth_fy26_pct"].exc_status == "NON_COMPARABLE_PERIOD"
            assert g_map["revenue_yoy_growth_fy26_pct"].unrounded_dec_str is None

            assert g_map["stub_annualised_revenue_guard_9mfy26"].stub_flag is True
            assert g_map["stub_annualised_revenue_guard_9mfy26"].exc_status == "STUB_ANNUALISATION_BLOCKED"
    finally:
        eng.dispose()


def test_policy_gates_4states_boundaries_and_provisional_strict_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers,
) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            with session_factory() as db:
                # Seed the submitted Phase 3 proposal Worked Example: MCap = 25 Cr * 100 = 2,500 Cr (>= 2,000 PASS);
                # Group Cap: existing 42 Cr + bid 10 Cr = 52 Cr (> 50 FAIL);
                # Floor below 2000 (75 * 25 Cr = 1875) & Cap above 2000 (100 * 25 Cr = 2500) -> CONDITIONAL on PC-02!
                deal, _ = _seed_deal_and_fields(
                    db,
                    floor_price="75",
                    cap_price="100",
                    rating="BBB- (Negative Watch)",
                    existing_exp_cr="42.00",
                    pat_series=[
                        ("FY24", "12.00", "CONSOLIDATED"),
                        ("FY25", "-5.00", "CONSOLIDATED"),  # Loss triggers PC-03 FAIL!
                        ("FY26", "30.00", "CONSOLIDATED"),
                    ],
                )
                deal_id = deal.deal_id

            # Scenario v1: ₹10 Cr bid at ₹100 -> 1,000,000 shares (0.40% holding < 1%), total group exposure 52 Cr > 50 Cr!
            sc_v1 = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR",
                    "lots_or_shares": "10.00",
                    "assumed_price_inr": "100",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_test",
                },
            )
            assert sc_v1.status_code == 201
            p3 = sc_v1.json()
            assert p3["overall_clearance_status"] == "BLOCKED_POLICY_FAIL"
            by_rule = {t["rule_id"]: t for t in p3["compliance_tests"]}

            assert by_rule["PC-01"]["status_4state"] == "CONDITIONAL"   # BBB- Watch
            assert by_rule["PC-02"]["status_4state"] == "CONDITIONAL"   # Floor < 2000 <= Cap
            assert by_rule["PC-03"]["status_4state"] == "FAIL"          # Loss in FY25
            assert by_rule["PC-04"]["status_4state"] == "PASS"          # 16% >= 10%
            assert by_rule["PC-05"]["status_4state"] == "PASS"          # 0.40% < 1%
            assert "strictly <" in by_rule["PC-05"]["explanation"]
            assert by_rule["PC-06"]["status_4state"] == "FAIL"          # 42 + 10 = 52 > 50 (HR -2.00 Cr)
            assert "-2.00" in (by_rule["PC-06"]["headroom"] or "")
            assert by_rule["PC-07"]["status_4state"] == "CONDITIONAL"  # Verified post-listing rule
            assert by_rule["PC-08"]["status_4state"] == "FAIL"       # Subscription 15 > 10% of 100

            # Verified rules remain effective under strict verification.
            strict_resp = client.post(
                f"/api/cases/{deal_id}/evaluate",
                json={"strict_clause_verification": True},
            )
            assert strict_resp.status_code == 200
            s_rules = {t["rule_id"]: t for t in strict_resp.json()["compliance_tests"]}
            assert s_rules["PC-04"]["status_4state"] == "PASS"
            assert s_rules["PC-05"]["status_4state"] == "PASS"

            # Updating the PC-07 reference keeps the post-listing condition.
            vr = client.patch(
                f"/api/config/policy-rules/PC-07/verify?deal_id={deal_id}",
                json={
                    "verified": True,
                    "clause_ref": "Clause 9.2 (Post-Listing Stop Loss)",
                    "reviewer_id": "reviewer_test",
                    "reason": "Verified 5% closing stop-loss trigger with DCM desk.",
                },
            )
            assert vr.status_code == 200
            re_eval = client.post(f"/api/cases/{deal_id}/evaluate", json={}).json()
            re_rules = {t["rule_id"]: t for t in re_eval["compliance_tests"]}
            assert re_rules["PC-07"]["status_4state"] == "CONDITIONAL"
            assert re_rules["PC-07"]["is_provisional_rule"] is False

            # Boundary Check on PC-05 exact 1.0000% (strictly < 1% must FAIL at 1.00%!)
            sc_1pct = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "SHARES",
                    "lots_or_shares": "2500000",   # 2,500,000 / 250,000,000 = 1.00% exact!
                    "assumed_price_inr": "100",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_test",
                },
            )
            assert sc_1pct.status_code == 201
            b_rules = {t["rule_id"]: t for t in sc_1pct.json()["compliance_tests"]}
            assert b_rules["PC-05"]["status_4state"] == "FAIL"
    finally:
        eng.dispose()


def test_scenario_forking_preserves_approved_and_overrides_preserve_citations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reviewer_headers,
) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app, headers=reviewer_headers) as client:
            with session_factory() as db:
                deal, f_map = _seed_deal_and_fields(
                    db,
                    floor_price="95",
                    cap_price="100",
                    existing_exp_cr="42.00",
                    cap_conflict=True,  # Conflicts block IC approval and MCap until overridden!
                )
                deal_id = deal.deal_id
                cap_field_id = f_map["price_band_cap:IPO_OFFER"].field_id

                # Mark all policy rules verified so we can test full clean APPROVAL & FORK workflow
                for r in db.query(PolicyRule).all():
                    r.verified = True
                    r.clause_ref = f"Verified-{r.rule_id}"
                db.commit()

            # Step 1: Create v1 scenario (₹6 Cr <= ₹50 Cr group cap, headroom +₹2 Cr) & adjust issuer limit cleanly in DB for pass
            with session_factory() as db:
                snap = db.query(ExposureSnapshot).filter(ExposureSnapshot.deal_id == deal_id).first()
                assert snap is not None
                snap.issuer_limit_cr = "60.00"
                db.commit()

            sc1 = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR",
                    "lots_or_shares": "6.00",
                    "assumed_price_inr": "100",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_test",
                    "notes": "Scenario v1 within all limits",
                },
            ).json()
            v1_id = sc1["active_scenario"]["scenario_id"]

            # Attempt approval while price_band_cap has unresolved CONFLICT -> MUST BLOCK (HTTP 409)!
            blk = client.post(
                f"/api/cases/{deal_id}/scenarios/{v1_id}/approve",
                json={
                    "reviewer_id": "reviewer_test",
                    "role": "REVIEWER",
                    "reason": "Attempt approval with open conflict",
                    "acknowledge_provisional_rules": False,
                },
            )
            assert blk.status_code == 409
            assert blk.json()["detail"]["error"] == "APPROVAL_BLOCKED"

            # Step 2: Apply Reviewer Override on `price_band_cap` (`100` -> `102`) with mandatory rationale
            ov_resp = client.post(
                f"/api/cases/{deal_id}/overrides",
                json={
                    "field_id": cap_field_id,
                    "revised_value": "102",
                    "revised_unit": "INR",
                    "selected_src": "EXCHANGE_NSE_BSE:cap_notice.pdf (p.1)",
                    "reason": "Confirmed cap price Rs. 102 after inspecting NSE notice crop.",
                    "reviewer_id": "untrusted_name",
                    "reviewer_role": "AUDITOR",
                },
            )
            assert ov_resp.status_code == 201
            p3_after_ov = ov_resp.json()
            assert len(p3_after_ov["overrides"]) == 1
            ov = p3_after_ov["overrides"][0]
            assert ov["original_value"] == "100"
            assert ov["revised_value"] == "102"
            assert ov["user_id"] == "reviewer_test"
            assert ov["reviewer_role"] == "REVIEWER"

            # Verify original `ExtractedField` citation and raw_value remain preserved untouched!
            with session_factory() as db:
                orig_f = db.get(ExtractedField, cap_field_id)
                assert orig_f is not None
                assert orig_f.raw_value == "100"
                assert orig_f.verbatim_quote == "price_band_cap: 100 INR"
                assert orig_f.pdf_page_index == 1
                assert orig_f.val_status == "OVERRIDDEN"

                exc = db.query(ExceptionRecord).filter(ExceptionRecord.linked_entity_id == cap_field_id).first()
                assert exc is not None
                assert exc.resolution_status == "RESOLVED"

            # Step 3: Approve Scenario v1 now that conflict is resolved
            app_resp = client.post(
                f"/api/cases/{deal_id}/scenarios/{v1_id}/approve",
                json={
                    "reviewer_id": "reviewer_test",
                    "role": "REVIEWER",
                    "reason": "All conflicts resolved and limits PASS.",
                    "acknowledge_provisional_rules": False,
                },
            )
            assert app_resp.status_code == 409
            assert "PC-09" in str(app_resp.json()["detail"]["blockers"])
            # Model an approval from an older pack to exercise the immutable fork path.
            from app.db.models import InvestmentScenario
            with session_factory() as db:
                prior = db.get(InvestmentScenario, v1_id)
                prior.status = "APPROVED"
                prior.approved_by = "reviewer_test"
                db.commit()

            # Step 4: Fork Scenario v2 AFTER v1 approval (`₹12 Cr` bid -> breaches ₹50 Cr group cap: 42 + 12 = 54)
            fork_resp = client.post(
                f"/api/cases/{deal_id}/scenarios",
                json={
                    "input_mode": "ALLOTMENT_CR",
                    "lots_or_shares": "12.00",
                    "assumed_price_inr": "100",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                    "author": "analyst_test",
                    "notes": "Post-approval increase to Rs. 12 Cr",
                },
            )
            assert fork_resp.status_code == 201
            fork_data = fork_resp.json()
            assert fork_data["active_scenario"]["scenario_ver"] == 2
            assert fork_data["active_scenario"]["status"] == "AWAITING_ASSESSMENT"
            assert fork_data["active_scenario"]["parent_scenario_id"] == v1_id

            # Verify v1 remained APPROVED and untouched in scenario history!
            v1_row = next(s for s in fork_data["scenarios"] if s["scenario_id"] == v1_id)
            assert v1_row["status"] == "APPROVED"
            assert v1_row["proposed_allotment_cr"] == "6.0000"
            assert v1_row["approved_by"] == "reviewer_test"

            # Verify v2 triggered FAIL on PC-06 (`42 + 12 = 54 > 50`)
            r_v2 = {t["rule_id"]: t for t in fork_data["compliance_tests"]}
            assert r_v2["PC-06"]["status_4state"] == "FAIL"

            # Step 5: Verify full immutable audit trail entries exist
            audit_rows = client.get(f"/api/cases/{deal_id}/audit-events").json()
            action_types = {a["action_type"] for a in audit_rows}
            assert {"FIELD_OVERRIDDEN", "SCENARIO_CREATED", "SCENARIO_FORKED_FROM_APPROVED"}.issubset(action_types)
    finally:
        eng.dispose()


def test_proposal_ticket_revision_and_verified_stop_loss(tmp_path, monkeypatch):
    from app.services.config_loader import get_policy_rules_yaml

    app, eng, sessions = _make_isolated_env(tmp_path, monkeypatch)
    rule = next(r for r in get_policy_rules_yaml()["rules"] if r["rule_id"] == "PC-07")
    monkeypatch.setitem(rule, "stop_loss_pct", "8")
    try:
        with TestClient(app) as client:
            with sessions() as db:
                deal, _ = _seed_deal_and_fields(
                    db, floor_price="80", cap_price="100", post_shares="250000000", existing_exp_cr="42"
                )
                base = f"/api/cases/{deal.deal_id}"
                db.get(PolicyRule, "PC-07").verified = True
                db.commit()

            def bid(ticket, current):
                response = client.post(base + "/scenarios", json={
                    "input_mode": "ALLOTMENT_CR", "lots_or_shares": ticket,
                    "assumed_price_inr": "100", "current_price_inr": current,
                    "post_cutoff_mvmt": "CONFIRMED_ZERO",
                })
                assert response.status_code == 201
                return {r["rule_id"]: r for r in response.json()["compliance_tests"]}

            first = bid("10", "93")
            assert len(first) == 10
            assert first["PC-06"]["status_4state"] == "FAIL"
            assert "-2.00" in first["PC-06"]["headroom"]
            assert first["PC-07"]["status_4state"] == "CONDITIONAL"
            assert first["PC-08"]["status_4state"] == "FAIL"
            assert first["PC-09"]["status_4state"] == "MANUAL_REVIEW"
            assert first["PC-10"]["status_4state"] == "PASS"
            second = bid("6", "92")
            assert second["PC-06"]["status_4state"] == "PASS"
            assert second["PC-07"]["status_4state"] == "FAIL"
            assert client.post(base + "/evaluate", json={}).status_code == 200
            with sessions() as db:
                breach = db.query(ExceptionRecord).filter_by(category="POLICY_BREACH_OR_AMBIGUITY").one()
                assert breach.linked_entity_id == "PC-07"
                assert breach.severity == "CRITICAL"
                assert second["PC-07"]["scenario_id"] in (breach.conflict_candidates_json or "")
    finally:
        eng.dispose()


def _post_scenario(client, deal_id: str, allot_cr: str, price: str = "100"):
    resp = client.post(
        f"/api/cases/{deal_id}/scenarios",
        json={
            "input_mode": "ALLOTMENT_CR",
            "lots_or_shares": allot_cr,
            "assumed_price_inr": price,
            "post_cutoff_mvmt": "CONFIRMED_ZERO",
            "author": "analyst_test",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_proposal_worked_example_scenario_fork_and_floor_conditional(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Proposal Section 7 synthetic worked example (hypothetical numbers only; not Tonbo / AU Bank).

    Band Rs 80-100, 25 Cr post-issue shares, Rs 42 Cr existing group exposure.
    v1 @ Rs 10 Cr: PC-02 PASS, PC-06 FAIL (headroom -2 Cr).
    v2 @ Rs 6 Cr: PC-06 PASS (+2 Cr headroom); v1 stays intact in history.
    A Rs 75 floor makes PC-02 CONDITIONAL.
    """
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal, _ = _seed_deal_and_fields(
                    db, floor_price="80", cap_price="100", existing_exp_cr="42.00",
                )
                deal_id = deal.deal_id
                deal75, _ = _seed_deal_and_fields(
                    db, floor_price="75", cap_price="100", existing_exp_cr="42.00",
                )
                deal75_id = deal75.deal_id

            v1 = _post_scenario(client, deal_id, "10.00")
            r1 = {t["rule_id"]: t for t in v1["compliance_tests"]}
            assert r1["PC-02"]["status_4state"] == "PASS"       # 25 Cr x 80 = 2,000 Cr >= 2,000
            assert r1["PC-06"]["status_4state"] == "FAIL"       # 42 + 10 = 52 > 50
            assert "-2.00" in (r1["PC-06"]["headroom"] or "")
            v1_id = v1["active_scenario"]["scenario_id"]

            v2 = _post_scenario(client, deal_id, "6.00")
            r2 = {t["rule_id"]: t for t in v2["compliance_tests"]}
            assert r2["PC-06"]["status_4state"] == "PASS"       # 42 + 6 = 48 <= 50
            assert "+2.00" in (r2["PC-06"]["headroom"] or "") or "2.00" in (r2["PC-06"]["headroom"] or "")
            assert not (r2["PC-06"]["headroom"] or "").startswith("INR -")

            with session_factory() as db:
                from app.db.models import InvestmentScenario

                scs = db.query(InvestmentScenario).filter(InvestmentScenario.deal_id == deal_id).all()
                by_id = {s.scenario_id: s for s in scs}
                assert v1_id in by_id, "v1 must stay intact in scenario history"
                assert by_id[v1_id].proposed_allotment_cr in {"10", "10.0", "10.00", "10.0000"}
                assert by_id[v1_id].scenario_ver == 1
                assert len(scs) == 2

            low = _post_scenario(client, deal75_id, "6.00")
            rl = {t["rule_id"]: t for t in low["compliance_tests"]}
            assert rl["PC-02"]["status_4state"] == "CONDITIONAL"   # floor 75 x 25 = 1,875 < 2,000 <= cap 2,500
    finally:
        eng.dispose()


def test_exposure_limits_split_into_pc08_pc09_pc10(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                assert db.get(PolicyRule, "PC-08_10") is None
                for rid in ("PC-08", "PC-09", "PC-10"):
                    assert db.get(PolicyRule, rid) is not None
                deal, _ = _seed_deal_and_fields(db, existing_exp_cr="10.00")  # limits: issuer 20, annual 100, overall 500
                deal_id = deal.deal_id
            # Subscription 15 exceeds single limit 10 and equals aggregate limit 15
            out = _post_scenario(client, deal_id, "15.00")
            rules = {t["rule_id"]: t for t in out["compliance_tests"]}
            assert "PC-08_10" not in rules
            assert rules["PC-08"]["status_4state"] == "FAIL"
            assert "-5.00" in rules["PC-08"]["headroom"]
            assert rules["PC-09"]["status_4state"] == "MANUAL_REVIEW"
            assert rules["PC-10"]["status_4state"] == "PASS"
    finally:
        eng.dispose()


def test_pc07_stop_loss_breach_fails_and_creates_linked_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, eng, session_factory = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with session_factory() as db:
                deal, _ = _seed_deal_and_fields(db)
                deal_id = deal.deal_id
                rule = db.get(PolicyRule, "PC-07")
                rule.verified = True
                rule.clause_ref = "Verified-PC-07"
                db.commit()

            def _sc(observed: str | None):
                payload = {
                    "input_mode": "SHARES", "lots_or_shares": "100000", "assumed_price_inr": "100",
                    "post_cutoff_mvmt": "CONFIRMED_ZERO", "author": "analyst_test",
                }
                if observed:
                    payload["observed_price_inr"] = observed
                r = client.post(f"/api/cases/{deal_id}/scenarios", json=payload)
                assert r.status_code == 201, r.text
                return {t["rule_id"]: t for t in r.json()["compliance_tests"]}

            assert _sc("96")["PC-07"]["status_4state"] == "CONDITIONAL"    # above 95 trigger
            breach = _sc("95")["PC-07"]                                    # exactly at trigger -> FAIL
            assert breach["status_4state"] == "FAIL"
            with session_factory() as db:
                excs = db.query(ExceptionRecord).filter(
                    ExceptionRecord.deal_id == deal_id,
                    ExceptionRecord.linked_entity_id == "PC-07",
                ).all()
                assert len(excs) == 1 and excs[0].severity == "CRITICAL" and excs[0].resolution_status == "OPEN"
            _sc("90")  # re-evaluation must not duplicate the open exception
            with session_factory() as db:
                assert db.query(ExceptionRecord).filter(
                    ExceptionRecord.deal_id == deal_id, ExceptionRecord.linked_entity_id == "PC-07"
                ).count() == 1
    finally:
        eng.dispose()


def test_bid_quantities_and_review_authority(tmp_path, monkeypatch, reviewer_headers):
    app, eng, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with sessions() as db:
            deal, _ = _seed_deal_and_fields(db)
            base = f"/api/cases/{deal.deal_id}"
        with TestClient(app) as client:
            for method, path in [
                ("POST", base + "/comments"), ("POST", base + "/overrides"),
                ("POST", base + "/exceptions/missing/resolve"), ("POST", base + "/scenarios/missing/approve"),
                ("PATCH", "/api/config/policy-rules/PC-01/verify"),
            ]:
                assert client.request(method, path, json={}).status_code == 401
            body = {"target_id": "case", "comment_text": "Confirmed quote", "user_id": "someone_else"}
            assert client.post(base + "/comments", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
            result = client.post(base + "/comments", json=body, headers=reviewer_headers)
            assert result.status_code == 201 and result.json()["user_id"] == "reviewer_test"
            for mode, value in [("SHARES", "1.5"), ("LOTS", "0.5"), ("ALLOTMENT_CR", "0.000019")]:
                response = client.post(base + "/scenarios", json={
                    "input_mode": mode, "lots_or_shares": value, "assumed_price_inr": "200",
                })
                assert response.status_code == 400
            result = client.post(base + "/scenarios", json={
                "input_mode": "ALLOTMENT_CR", "lots_or_shares": "0.00002", "assumed_price_inr": "200",
            })
            assert result.status_code == 201
            active = result.json()["active_scenario"]
            assert active["scenario_ver"] == 1 and active["proposed_shares_calc"] == "1"
            assert active["proposed_allotment_cr"] == "0.00002"
            monkeypatch.setattr(settings, "REVIEWER_TOKEN_HASHES", {})
            assert client.post(base + "/comments", json=body, headers=reviewer_headers).status_code == 503
    finally:
        eng.dispose()


def test_exposure_change_must_be_explicit_and_audited(tmp_path, monkeypatch):
    app, eng, sessions = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with sessions() as db:
            deal, _ = _seed_deal_and_fields(db, existing_exp_cr="42")
            url = f"/api/cases/{deal.deal_id}/scenarios"
        with TestClient(app) as client:
            bid = {"input_mode": "ALLOTMENT_CR", "lots_or_shares": "6", "assumed_price_inr": "100"}
            for invalid in ("3%", "1 to 5", "1,2", "3.1.2", "", None):
                response = client.post(url, json={**bid, "post_cutoff_mvmt": "QUANTIFIED",
                                                  "post_cutoff_mvmt_cr": invalid})
                assert response.status_code == 422, invalid
            first = client.post(url, json=bid).json()
            assert first["active_scenario"]["scenario_ver"] == 1
            assert next(t for t in first["compliance_tests"] if t["rule_id"] == "PC-06")["status_4state"] == "MANUAL_REVIEW"
            for amount, expected in [("+3", "FAIL"), ("-1.25", "PASS")]:
                result = client.post(url, json={**bid, "post_cutoff_mvmt": "QUANTIFIED",
                                                "post_cutoff_mvmt_cr": amount}).json()
                assert next(t for t in result["compliance_tests"] if t["rule_id"] == "PC-06")["status_4state"] == expected
            with sessions() as db:
                event = db.query(AuditEvent).filter_by(action_type="SCENARIO_CREATED", version_tag="v3.0").one()
                assert json.loads(event.before_json)["prev_status"] == "ACTIVE"
                assert json.loads(event.after_json)["post_cutoff_mvmt_cr"] == "-1.25"
    finally:
        eng.dispose()
