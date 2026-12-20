"""[Proposal module M7] Configurable 4-State Investment Policy & Exposure Compliance Engine (M7).

Follows AUreka UC2 AUditor Phase 3 Final Design Proposal (Section 7 Table 7.1):
- Strict 4-state outputs: PASS | FAIL | CONDITIONAL | MANUAL_REVIEW
- Zero LLM usage for any threshold test or exposure calculation.
- Unverified policy clauses remain explicitly tagged as PROVISIONAL.
- Pre-IC rules (PC-01..PC-06, PC-08..PC-10) remain isolated from Stage B Post-Listing (PC-07).
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, localcontext
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    ComplianceTest,
    Deal,
    ExceptionRecord,
    ExposureSnapshot,
    ExtractedField,
    FieldOverride,
    PolicyRule,
)
from app.services.display_labels import field_label, label as code_label
from app.services.config_loader import get_policy_rules_yaml, stop_loss_factor
from app.services.financial_engine import (
    ONE_CRORE,
    _pick_latest_fy_series,
    exposure_amount, concentration_base, exposure_movement,
    build_effective_field_map,
    format_decimal_display,
    parse_decimal_safe,
)

# Standard credit rating ordinal rank (lower is stronger)
_RATING_ORDER = [
    "AAA",
    "AA+",
    "AA",
    "AA-",
    "A+",
    "A",
    "A-",
    "BBB+",
    "BBB",
    "BBB-",
    "BB+",
    "BB",
    "BB-",
    "B+",
    "B",
    "B-",
    "C",
    "D",
]
_RATING_RANK = {r: idx for idx, r in enumerate(_RATING_ORDER)}


def _parse_rating_grade(text: str | None) -> tuple[str | None, int | None, bool]:
    """Extract normalized S&P/CRISIL/ICRA long-term grade token, ordinal rank, and watch/neg flag."""
    if not text:
        return None, None, False
    up = text.upper()
    m = re.search(r"(?<![A-Z0-9+-])(AAA|AA[+-]?|BBB[+-]?|BB[+-]?|A[+-]?|B[+-]?|C|D)(?![A-Z0-9+-])", up)
    if not m:
        return None, None, False
    grade = m.group(1)
    rank = _RATING_RANK.get(grade)
    watch_or_neg = any(k in up for k in ("WATCH", "NEGATIVE", "NEG", "CWN", "RWN"))
    return grade, rank, watch_or_neg


def _pick_usable(by_name: dict[str, list[Any]], fname: str):
    cands = by_name.get(fname, [])
    for c in cands:
        if c.val_status == "OVERRIDDEN":
            return c
    for c in cands:
        if c.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}:
            return c
    return cands[0] if cands else None


def policy_clause_summary(tests: list[ComplianceTest]) -> str:
    """Summarize the evaluated clause pack, independently of deal verdicts."""
    if not tests:
        return "Policy clause verification unavailable"
    pending = sum(t.is_provisional_rule for t in tests)
    return (f"{len(tests) - pending}/{len(tests)} policy clauses verified"
            f" · {pending} pending manual review")


def _clause_label(rule: PolicyRule) -> str:
    if rule.verified:
        return f"{rule.clause_ref} [VERIFIED]"
    return f"{rule.clause_ref} [PROVISIONAL — UNVERIFIED POLICY CLAUSE]"


def evaluate_policy_compliance(
    db: Session,
    deal: Deal,
    scenario: Any | None = None,
    *,
    strict_clause_verification: bool | None = None,
) -> list[ComplianceTest]:
    """Deterministically evaluate PC-01..PC-10 against active fields, exposure, and scenario.

    `strict_clause_verification=None` (every caller except an explicit override) uses the case's stored
    `policy_strict_mode`, so re-runs, exports, approvals and reassessments evaluate the same way.
    """
    if strict_clause_verification is None:
        strict_clause_verification = bool(getattr(deal, "policy_strict_mode", False))
    _by_key, by_name = build_effective_field_map(db, deal.deal_id)
    rules = list(db.execute(select(PolicyRule).where(PolicyRule.rule_id != "PC-08_10").order_by(PolicyRule.rule_id.asc())).scalars().all())
    yaml_pack = get_policy_rules_yaml()
    yaml_by_id = {r["rule_id"]: r for r in (yaml_pack.get("rules") or [])}

    exp_snap = (
        db.execute(
            select(ExposureSnapshot)
            .where(ExposureSnapshot.deal_id == deal.deal_id)
            .order_by(ExposureSnapshot.as_of_date.desc())
        )
        .scalars()
        .first()
    )

    inputs = json.loads(exp_snap.policy_inputs_json or "{}") if exp_snap else {}
    sme = deal.segment.upper() == "SME"
    sme_pack = yaml_pack["sme"]

    def amount(key):
        return exposure_amount(inputs.get(key))

    prop_shares = parse_decimal_safe(scenario.proposed_shares_calc) if scenario else None
    prop_cr = parse_decimal_safe(scenario.proposed_allotment_cr) if scenario else None
    sc_price = parse_decimal_safe(scenario.assumed_price_inr) if scenario else None
    mvmt_status = scenario.post_cutoff_mvmt if scenario else "UNKNOWN"
    mvmt_cr = exposure_movement(scenario)

    def _finalize_status(quant_status: str, rule: PolicyRule, notes: str) -> tuple[str, bool, str]:
        """Apply strict verification gating if requested; never downgrade FAIL or MANUAL_REVIEW."""
        if quant_status == "FAIL":
            return "FAIL", True, notes
        if quant_status == "MANUAL_REVIEW":
            return "MANUAL_REVIEW", True, notes
        if strict_clause_verification and not rule.verified:
            return (
                "MANUAL_REVIEW",
                True,
                f"[Held in MANUAL_REVIEW: strict_clause_verification=True while policy clause is unverified] {notes}",
            )
        if not rule.verified:
            return quant_status, True, f"[Provisional unverified rule — blocks IC clearance] {notes}"
        return quant_status, False, notes

    out_rows: list[ComplianceTest] = []
    pending_breach_exceptions: list[tuple[str, str, dict[str, Any]]] = []

    for rule in rules:
        yr = yaml_by_id.get(rule.rule_id, {})
        rid = rule.rule_id
        stage = rule.lifecycle_stage
        clause_lbl = _clause_label(rule)
        if sme and rid in sme_pack["rules"]:
            yr = {**yr, **sme_pack["rules"][rid]}
            clause_lbl = sme_pack["clause_ref"] + (" [VERIFIED]" if rule.verified else " [UNVERIFIED]")
        lineage: dict[str, Any] = {"segment": deal.segment}
        threshold_str = rule.uc2_verbatim_rule
        actual_val: str | None = None
        headroom: str | None = None
        status_4state = "MANUAL_REVIEW"
        auto_blocked = True
        explanation = ""
        breach_exception_detail: str | None = None

        # ---------------- PC-01: Credit Rating >= BBB- (Stable) ----------------
        if sme and rid in {"PC-01", "PC-02", "PC-06"}:
            threshold_str = "No corresponding SME threshold established"
            clause_lbl = sme_pack["clause_ref"]
            explanation = "Requires SME review. Do not apply the mainboard threshold."
        elif rid == "PC-01":
            grade_ev = _pick_usable(by_name, "credit_rating_grade")
            outlook_ev = _pick_usable(by_name, "credit_rating_agency_outlook")
            combined_txt = " ".join(
                x for x in [grade_ev.value_text if grade_ev else "", outlook_ev.value_text if outlook_ev else ""] if x
            )
            if grade_ev:
                lineage["credit_rating_grade"] = grade_ev.lineage_dict()
            if outlook_ev:
                lineage["credit_rating_agency_outlook"] = outlook_ev.lineage_dict()

            scope = _pick_usable(by_name, "rating_scope")
            scope_text = scope.value_text if scope and scope.is_usable_text else ""
            if scope:
                lineage["rating_scope"] = scope.lineage_dict()
            threshold_str = "Issuer long-term >= BBB- (Stable)"
            if not grade_ev or not grade_ev.is_usable_text or (outlook_ev and outlook_ev.val_status == "CONFLICTING"):
                status_4state = "MANUAL_REVIEW"
                explanation = "Credit rating missing or conflicting in active documents."
            elif re.search(r"bank debt|facilit|bank loan", scope_text + " " + combined_txt, re.I):
                actual_val = combined_txt
                explanation = "Facility-only rating. Obtain an issuer long-term rating."
            elif not re.search(r"\bissuer\b", scope_text + " " + combined_txt, re.I):
                explanation = "Issuer scope is not established by the rating evidence."
            else:
                parsed_grade, rank, is_watch = _parse_rating_grade(combined_txt)
                actual_val = combined_txt[:80]
                bbb_minus_rank = _RATING_RANK["BBB-"]
                if rank is None or parsed_grade is None:
                    status_4state = "MANUAL_REVIEW"
                    explanation = f"Could not map '{combined_txt}' to verified standard credit scale."
                elif rank > bbb_minus_rank:
                    status_4state = "FAIL"
                    headroom = f"-{rank - bbb_minus_rank} notch(es) below BBB-"
                    explanation = f"Rating {parsed_grade} falls below minimum threshold BBB-."
                elif is_watch:
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "CONDITIONAL",
                        rule,
                        f"Rating {parsed_grade} meets >= BBB- floor but carries Watch/Negative outlook.",
                    )
                    headroom = f"+{bbb_minus_rank - rank} notch(es) (Watch/Negative)"
                elif not re.search(r"\bstable\b", combined_txt, re.I):
                    explanation = "Stable outlook not established."
                else:
                    headroom = f"+{bbb_minus_rank - rank} notch(es) above BBB-"
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "PASS",
                        rule,
                        f"Rating {parsed_grade} meets minimum BBB- threshold without negative watch.",
                    )

        # ---------------- PC-02: Post-Issue Market Cap >= INR 2,000 Cr ----------------
        elif rid == "PC-02":
            post_sh = _pick_usable(by_name, "post_issue_total_shares")
            floor_px = _pick_usable(by_name, "price_band_floor")
            cap_px = _pick_usable(by_name, "price_band_cap")
            min_mcap = Decimal(str(yr.get("threshold_inr_crore", "2000.00")))
            threshold_str = f">= INR {min_mcap} Cr"
            if post_sh:
                lineage["post_issue_total_shares"] = post_sh.lineage_dict()
            if floor_px:
                lineage["price_band_floor"] = floor_px.lineage_dict()
            if cap_px:
                lineage["price_band_cap"] = cap_px.lineage_dict()

            # Do not substitute a scenario price for missing or disputed band evidence.
            has_shares = post_sh is not None and post_sh.is_usable_numeric and post_sh.dec_val and post_sh.dec_val > 0
            floor_ok = floor_px is not None and floor_px.is_usable_numeric and floor_px.dec_val and floor_px.dec_val > 0
            cap_ok = cap_px is not None and cap_px.is_usable_numeric and cap_px.dec_val and cap_px.dec_val > 0

            if not has_shares or not (cap_ok and floor_ok) or floor_px.dec_val > cap_px.dec_val:
                status_4state = "MANUAL_REVIEW"
                explanation = "Missing, non-positive, or unresolved conflicting share count / issue price."
            else:
                assert post_sh is not None and post_sh.dec_val is not None
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    fl_v = floor_px.dec_val
                    cp_v = cap_px.dec_val
                    assert fl_v is not None and cp_v is not None
                    mcap_floor = (post_sh.dec_val * fl_v) / ONE_CRORE
                    mcap_cap = (post_sh.dec_val * cp_v) / ONE_CRORE

                actual_val = (
                    f"{format_decimal_display(mcap_floor, 'INR_CRORE')}–"
                    f"{format_decimal_display(mcap_cap, 'INR_CRORE')} Cr"
                )
                if mcap_cap < min_mcap:
                    hr = mcap_cap - min_mcap
                    headroom = f"{format_decimal_display(hr, 'INR_CRORE')} Cr"
                    status_4state = "FAIL"
                    explanation = f"Post-issue MCap at cap ({format_decimal_display(mcap_cap, 'INR_CRORE')} Cr) < {min_mcap} Cr."
                elif mcap_floor < min_mcap <= mcap_cap:
                    hr_cap = mcap_cap - min_mcap
                    headroom = f"+{format_decimal_display(hr_cap, 'INR_CRORE')} Cr at cap (floor below)"
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "CONDITIONAL",
                        rule,
                        f"Floor MCap ({format_decimal_display(mcap_floor, 'INR_CRORE')} Cr) < {min_mcap} Cr while Cap MCap passes; valid only at eligible price levels.",
                    )
                else:
                    hr_min = mcap_floor - min_mcap
                    headroom = f"+{format_decimal_display(hr_min, 'INR_CRORE')} Cr"
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "PASS",
                        rule,
                        f"Post-issue MCap ({actual_val}) >= {min_mcap} Cr across full price band.",
                    )

        # ---------------- PC-03: Profitable in Preceding 3 Consecutive FYs ----------------
        elif rid == "PC-03":
            years = yr["required_consecutive_years"]
            if not sme and str(inputs.get("tech_led", "")).lower() in {"true", "yes"}:
                years = yr["tech_led_years"]
            threshold_str = f"{years} consecutive profitable FYs"
            series = _pick_latest_fy_series(by_name, "pat")[-years:]
            lineage["pat_series"] = [v.lineage_dict() for v in series]
            lineage["exposure_snapshot"] = exp_snap.snapshot_id if exp_snap else None
            actual_val = " · ".join(_fy_amount_label(p) for p in series)
            dates = [int(v.period[2:]) for v in series]
            if (len(series) < years or dates[-1] - dates[0] != years - 1
                    or not all(v.is_usable_numeric for v in series)
                    or len({v.acct_basis for v in series}) != 1):
                explanation = "Missing, conflicting, nonconsecutive or mixed-basis PAT periods."
            elif any(v.dec_val <= 0 for v in series):
                if not sme and not inputs.get("tech_led") and all(v.dec_val > 0 for v in series[-yr["tech_led_years"]:]):
                    explanation = "Confirm technology-led eligibility for the two-year exception."
                else:
                    status_4state = "FAIL"
                    explanation = "Non-positive PAT in required financial years."
            elif sme and amount("track_record_years") is None:
                explanation = "Confirm SME track record separately from profitability."
            elif sme and amount("track_record_years") < sme_pack["track_record_years"]:
                status_4state = "FAIL"
                explanation = "Insufficient SME track record."
            else:
                status_4state, auto_blocked, explanation = _finalize_status(
                    "PASS", rule, f"Positive PAT across {years} comparable fiscal years."
                )

        # ---------------- PC-04: Post-Issue Free Float >= 10% ----------------
        elif rid == "PC-04":
            post = _pick_usable(by_name, "post_issue_total_shares")
            eligible = amount("eligible_float_shares")
            minimum = Decimal(yr["threshold_pct"])
            threshold_str = f">= {minimum}% eligible float"
            lineage["exposure_snapshot"] = exp_snap.snapshot_id if exp_snap else None
            if post:
                lineage["post_issue_total_shares"] = post.lineage_dict()
            if not post or not post.is_usable_numeric or post.dec_val <= 0 or eligible is None or eligible > post.dec_val:
                explanation = "Require eligible float after exclusions and post-issue shares. Offer size is only a proxy."
            else:
                pct = eligible * 100 / post.dec_val
                actual_val = f"{pct:.2f}%"
                headroom = f"{pct - minimum:.2f}%"
                status_4state, auto_blocked, explanation = _finalize_status(
                    "PASS" if pct >= minimum else "FAIL", rule, "Eligible float after exclusions."
                )

        # ---------------- PC-05: Bank Holding Strictly < 1% ----------------
        elif rid == "PC-05":
            post_sh = _pick_usable(by_name, "post_issue_total_shares")
            max_pct = Decimal(str(yr.get("threshold_pct", "1.00")))
            threshold_str = f"< {max_pct}%"
            if post_sh:
                lineage["post_issue_total_shares"] = post_sh.lineage_dict()
            lineage["scenario"] = scenario.scenario_id if scenario else None
            lineage["existing_shares"] = exp_snap.existing_shares if exp_snap else None

            if (
                scenario is None
                or prop_shares is None
                or not (post_sh and post_sh.is_usable_numeric and post_sh.dec_val and post_sh.dec_val > 0)
                or exp_snap is None or not re.fullmatch(r"[0-9]+", (exp_snap.existing_shares or "").replace(",", "").strip())
            ):
                status_4state = "MANUAL_REVIEW"
                explanation = (
                    "Missing active bid scenario, post_issue_total_shares, or existing_shares count."
                )
            else:
                ex_sh = parse_decimal_safe(exp_snap.existing_shares)
                assert ex_sh is not None and post_sh.dec_val is not None
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    hold_pct = ((ex_sh + prop_shares) / post_sh.dec_val) * Decimal("100")
                actual_val = f"{format_decimal_display(hold_pct, 'PERCENT')}%"
                hr_pct = max_pct - hold_pct
                headroom = f"{format_decimal_display(hr_pct, 'PERCENT')}%"
                if exp_snap.as_of_date[:10] != deal.appraisal_as_of_date[:10] and mvmt_status != "CONFIRMED_ZERO":
                    explanation = "Confirm current share holdings before evaluating the ownership cap."
                elif hold_pct >= max_pct:
                    status_4state = "FAIL"
                    explanation = (
                        f"Proposed holding ({actual_val}) violates strictly < {max_pct}% cap "
                        f"({ex_sh} existing + {prop_shares} bid shares / {post_sh.dec_val} total)."
                    )
                else:
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "PASS",
                        rule,
                        f"Holding ({actual_val}) is strictly < {max_pct}%.",
                    )

        # ---------------- PC-06: Industry / Group Cap <= INR 50 Cr ----------------
        elif rid == "PC-06":
            cap_cr = Decimal(str(yr.get("threshold_inr_crore", "50.00")))
            threshold_str = f"<= INR {cap_cr} Cr"
            lineage["exposure_snapshot"] = exp_snap.snapshot_id if exp_snap else None
            lineage["scenario"] = scenario.scenario_id if scenario else None
            industry, group = amount("industry_allotment_cr"), amount("group_allotment_cr")
            ex_cr = concentration_base(exp_snap)
            if scenario is None or prop_cr is None or exp_snap is None or ex_cr is None or mvmt_cr is None:
                status_4state = "MANUAL_REVIEW"
                explanation = "Require scenario, exposure balances and confirmed post-cutoff movement."
            else:
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    post_exp = ex_cr + prop_cr + mvmt_cr
                actual_val = f"INR {format_decimal_display(post_exp, 'INR_CRORE')} Cr"
                hr = cap_cr - post_exp
                headroom = f"INR {format_decimal_display(hr, 'INR_CRORE')} Cr"
                if post_exp > cap_cr:
                    status_4state = "FAIL"
                    explanation = (
                        f"Post-deal group exposure ({actual_val} = {ex_cr} existing + {prop_cr} proposed + {mvmt_cr} mvmt) "
                        f"exceeds INR {cap_cr} Cr cap."
                    )
                elif None in (industry, group):
                    explanation = "Confirm both industry and group allotments before clearing concentration."
                else:
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "PASS",
                        rule,
                        f"Post-deal industry/group exposure ({actual_val}) <= INR {cap_cr} Cr (headroom {headroom}).",
                    )

        # ---------------- PC-07: Post-Listing Stop-Loss [STAGE B] ----------------
        elif rid == "PC-07":
            stop_pct = Decimal(str(yr.get("stop_loss_pct", "5.00")))
            factor = stop_loss_factor()
            threshold_str = f"{stop_pct}% below acquisition price (Post-Listing Stage B)"
            lineage["scenario_assumed_price"] = str(sc_price) if sc_price is not None else None
            lineage["scenario"] = scenario.scenario_id if scenario else None
            lineage["stop_loss_pct"] = str(stop_pct)
            obs_price = parse_decimal_safe(getattr(scenario, "observed_price_inr", None)) if scenario else None
            lineage["observed_price_inr"] = str(obs_price) if obs_price is not None else None
            trigger = sc_price * factor if sc_price is not None else None
            if trigger is not None:
                actual_val = f"Trigger INR {format_decimal_display(trigger, 'INR')} (at bid INR {format_decimal_display(sc_price, 'INR')})"
            else:
                actual_val = "Pending acquisition / bid price"

            if not rule.verified:
                status_4state = "MANUAL_REVIEW"
                auto_blocked = True
                explanation = (
                    "Post-listing rule held for manual review while the policy trigger mode and owner remain unverified."
                )
            elif sc_price is None:
                status_4state = "MANUAL_REVIEW"
                auto_blocked = True
                explanation = "Acquisition / assumed bid price missing for stop-loss calculation."
            elif obs_price is not None and trigger is not None and obs_price <= trigger:
                status_4state = "FAIL"
                auto_blocked = True
                actual_val = f"Observed INR {format_decimal_display(obs_price, 'INR')} <= trigger INR {format_decimal_display(trigger, 'INR')}"
                explanation = (
                    f"Stop-loss breach: observed price INR {obs_price} is at or below the {stop_pct}% stop-loss "
                    f"trigger INR {trigger} (acquisition INR {sc_price}). Linked exception raised."
                )
                breach_exception_detail = explanation
            else:
                status_4state = "CONDITIONAL"
                auto_blocked = False
                explanation = (
                    f"Pre-IC gate satisfied conditionally: Post-Listing desk must monitor stop-loss trigger at {actual_val}."
                )

        # ---------------- PC-08 / PC-09 / PC-10: Issuer, Annual & Overall Exposure Limits ----------------
        elif rid == "PC-09":
            clause_lbl = "Annual envelope unavailable [MANUAL REVIEW]"
            explanation = "Annual envelope unavailable. Manual review required even if a snapshot contains a limit."
        elif rid in {"PC-08", "PC-10"}:
            pct = Decimal(yr["threshold_pct"])
            threshold_str = f"<= {pct}% of previous audited net worth"
            lineage["exposure_snapshot"] = exp_snap.snapshot_id if exp_snap else None
            net = amount(yr["basis"])
            application = amount("application_cr")
            outstanding = amount("outstanding_subscriptions_cr") if rid == "PC-10" else Decimal(0)
            if not net or not application or outstanding is None:
                explanation = "Require audited net worth, subscription amount and applicable outstanding book. Allotment is not subscription."
            elif inputs.get("subscription_segment", "").upper() != deal.segment.upper():
                explanation = "Confirm subscription book segment."
            elif exp_snap.as_of_date[:10] != deal.appraisal_as_of_date[:10]:
                explanation = "Obtain current subscription balances for the appraisal date."
            else:
                used = application + outstanding
                remaining = net * pct / 100 - used
                actual_val = f"INR {used:.2f} Cr"
                headroom = f"INR {remaining:.2f} Cr"
                status_4state, auto_blocked, explanation = _finalize_status(
                    "FAIL" if remaining < 0 else "PASS", rule, "Subscription against prior audited net worth."
                )

        if breach_exception_detail:
            pending_breach_exceptions.append((rid, breach_exception_detail, dict(lineage)))

        out_rows.append(
            ComplianceTest(
                test_id=f"cmp-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                rule_id=rid,
                scenario_id=scenario.scenario_id if scenario else None,
                lifecycle_stage=stage,
                policy_clause=clause_lbl,
                is_provisional_rule=not rule.verified or rid == "PC-09" or (sme and rid in {"PC-01", "PC-02", "PC-06"}),
                threshold=threshold_str,
                actual_val=actual_val,
                headroom=headroom,
                status_4state=status_4state,
                auto_blocked_flag=auto_blocked,
                explanation=explanation,
                inputs_lineage_json=json.dumps(lineage, ensure_ascii=False),
            )
        )

    db.execute(delete(ComplianceTest).where(ComplianceTest.deal_id == deal.deal_id))
    for row in out_rows:
        db.add(row)

    # Linked policy-breach exceptions (idempotent: refresh OPEN breach rows for evaluated rules).
    breach_rule_ids = {"PC-07"}
    db.execute(
        delete(ExceptionRecord).where(
            ExceptionRecord.deal_id == deal.deal_id,
            ExceptionRecord.category == "POLICY_BREACH_OR_AMBIGUITY",
            ExceptionRecord.linked_entity_type == "POLICY_RULE",
            ExceptionRecord.linked_entity_id.in_(breach_rule_ids),
            ExceptionRecord.resolution_status == "OPEN",
        )
    )
    for rid_b, detail_b, lineage_b in pending_breach_exceptions:
        db.add(
            ExceptionRecord(
                exception_id=f"exc-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                category="POLICY_BREACH_OR_AMBIGUITY",
                severity="CRITICAL",
                linked_entity_type="POLICY_RULE",
                linked_entity_id=rid_b,
                conflict_candidates_json=json.dumps(lineage_b, ensure_ascii=False, default=str),
                trigger_detail=detail_b,
                resolution_status="OPEN",
            )
        )
    db.flush()
    return out_rows


def _fy_amount_label(ev) -> str:
    """'FY24: INR 68.54 Cr' — same unit and 2-dp rounding as every other rupee figure."""
    if ev.dec_val is None:
        return f"{ev.period}: [DATA UNAVAILABLE]"
    if ev.unit == "INR_CRORE":
        return f"{ev.period}: INR {format_decimal_display(ev.dec_val, 'INR_CRORE')} Cr"
    return f"{ev.period}: {format_decimal_display(ev.dec_val, ev.unit)} {ev.unit}"


def missing_critical_mandatory_fields(db: Session, deal_id: str) -> list[ExtractedField]:
    """Critical mandatory fields with no extracted value and no reviewer-supplied value (DERIVED excluded)."""
    rows = db.execute(
        select(ExtractedField).where(
            ExtractedField.deal_id == deal_id,
            ExtractedField.is_mandatory.is_(True),
            ExtractedField.val_status == "MISSING_CRITICAL",
        )
    ).scalars().all()
    if not rows:
        return []
    overridden = set(
        db.execute(
            select(FieldOverride.field_id).where(
                FieldOverride.deal_id == deal_id, FieldOverride.field_id.in_([r.field_id for r in rows])
            )
        ).scalars()
    )
    return [r for r in rows if r.field_id not in overridden]


def compute_clearance_summary(
    db: Session,
    deal_id: str,
    compliance_tests: list[ComplianceTest],
) -> tuple[str, list[str]]:
    """Aggregate overall IC approval clearance & explicit blocking reasons."""
    blockers: list[str] = []
    if not compliance_tests:
        # Fail closed: a case with no evaluated policy checks (e.g. no documents yet) is never "ready".
        return "NOT_EVALUATED", ["Policy checks have not been evaluated for this case yet."]

    open_crit = (
        db.execute(
            select(ExceptionRecord).where(
                ExceptionRecord.deal_id == deal_id,
                ExceptionRecord.resolution_status == "OPEN",
                ExceptionRecord.severity == "CRITICAL",
            )
        )
        .scalars()
        .all()
    )
    if open_crit:
        blockers.append(
            f"{len(open_crit)} open CRITICAL exception(s) (missing mandatory fields or unresolved source conflicts)."
        )

    # Missing mandatory data stays a blocker even after a reviewer acknowledges the exception:
    # an acknowledgement discloses the gap, it does not supply the fact.
    missing = missing_critical_mandatory_fields(db, deal_id)
    if missing:
        accepted = {
            e.linked_entity_id
            for e in db.execute(
                select(ExceptionRecord).where(
                    ExceptionRecord.deal_id == deal_id,
                    ExceptionRecord.category == "MISSING_MANDATORY_FIELD",
                    ExceptionRecord.resolution_status != "OPEN",
                )
            ).scalars()
        }
        names = sorted({f.field_name for f in missing})
        shown = ", ".join(field_label(n) for n in names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
        n_accepted = len({f.field_id for f in missing} & accepted)
        blockers.append(
            f"Mandatory data missing for {len(names)} critical field(s): {shown}"
            + (f" ({n_accepted} accepted by a reviewer as disclosed gaps)." if n_accepted else ".")
        )

    fails = [t.rule_id for t in compliance_tests if t.status_4state == "FAIL"]
    if fails:
        blockers.append(f"Policy breach (FAIL) on: {', '.join(fails)}.")

    manual_pre = [
        t.rule_id
        for t in compliance_tests
        if t.status_4state == "MANUAL_REVIEW" and t.lifecycle_stage == "PRE_IC"
    ]
    if manual_pre:
        blockers.append(f"Pre-IC checks awaiting manual review: {', '.join(manual_pre)}.")

    unverified = [t.rule_id for t in compliance_tests if t.is_provisional_rule]
    if unverified:
        blockers.append(
            f"Provisional unverified policy clauses pending sign-off ({len(unverified)} rule{'' if len(unverified) == 1 else 's'})."
        )

    if fails:
        return "BLOCKED_POLICY_FAIL", blockers
    if open_crit or missing or manual_pre:
        return "BLOCKED_EXCEPTIONS_OR_MANUAL_REVIEW", blockers
    if unverified:
        return "BLOCKED_PROVISIONAL_CLAUSES", blockers

    if any(t.status_4state == "CONDITIONAL" for t in compliance_tests):
        return "READY_WITH_CONDITIONS", blockers
    return "READY_FOR_IC_APPROVAL", blockers
