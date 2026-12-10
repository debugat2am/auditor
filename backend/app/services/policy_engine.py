"""Configurable 4-State Investment Policy & Exposure Compliance Engine (M7).

Follows AUreka UC2 TraceNote Phase 3 Final Design Proposal (Section 7 Table 7.1):
- Strict 4-state outputs: PASS | FAIL | CONDITIONAL | MANUAL_REVIEW
- Zero LLM usage for any threshold test or exposure calculation.
- Unverified policy clauses remain explicitly tagged as PROVISIONAL.
- Pre-IC rules (PC-01..PC-06, PC-08_10) remain isolated from Stage B Post-Listing (PC-07).
"""

from __future__ import annotations

import json
import re
from datetime import date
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
    PolicyRule,
)
from app.services.config_loader import get_policy_rules_yaml
from app.services.financial_engine import (
    ONE_CRORE,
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
        if c.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}:
            return c
    return cands[0] if cands else None


def _pick_fy_series(by_name: dict[str, list[Any]], fname: str) -> list[Any]:
    items: list[tuple[int, Any]] = []
    for c in by_name.get(fname, []):
        if c.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}:
            continue
        m = re.fullmatch(r"FY(\d{2,4})", c.period.upper())
        if m:
            yr = int(m.group(1))
            if yr < 100:
                yr += 2000
            items.append((yr, c))
    items.sort(key=lambda x: x[0])
    return [x[1] for x in items]


def _clause_label(rule: PolicyRule) -> str:
    if rule.verified:
        return f"{rule.clause_ref} [VERIFIED]"
    return f"{rule.clause_ref} [PROVISIONAL — UNVERIFIED POLICY CLAUSE]"


def evaluate_policy_compliance(
    db: Session,
    deal: Deal,
    scenario: Any | None = None,
    *,
    strict_clause_verification: bool = False,
) -> list[ComplianceTest]:
    """Deterministically evaluate PC-01..PC-10 against active fields, exposure, and scenario."""
    _by_key, by_name = build_effective_field_map(db, deal.deal_id)
    rules = list(db.execute(select(PolicyRule).order_by(PolicyRule.rule_id.asc())).scalars().all())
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

    # Check if exposure snapshot precedes deal appraisal_as_of_date
    exp_date_gap_days: int | None = None
    if exp_snap and exp_snap.as_of_date:
        try:
            d_deal = date.fromisoformat(deal.appraisal_as_of_date[:10])
            d_exp = date.fromisoformat(exp_snap.as_of_date[:10])
            if d_exp < d_deal:
                exp_date_gap_days = (d_deal - d_exp).days
        except ValueError:
            pass

    prop_shares = parse_decimal_safe(scenario.proposed_shares_calc) if scenario else None
    prop_cr = parse_decimal_safe(scenario.proposed_allotment_cr) if scenario else None
    sc_price = parse_decimal_safe(scenario.assumed_price_inr) if scenario else None
    mvmt_status = scenario.post_cutoff_mvmt if scenario else "UNKNOWN"
    mvmt_cr = (
        parse_decimal_safe(scenario.post_cutoff_mvmt_cr) or Decimal("0")
        if scenario and mvmt_status == "QUANTIFIED"
        else Decimal("0")
    )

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

    for rule in rules:
        yr = yaml_by_id.get(rule.rule_id, {})
        rid = rule.rule_id
        stage = rule.lifecycle_stage
        clause_lbl = _clause_label(rule)
        lineage: dict[str, Any] = {}
        threshold_str = rule.uc2_verbatim_rule
        actual_val: str | None = None
        headroom: str | None = None
        status_4state = "MANUAL_REVIEW"
        auto_blocked = True
        explanation = ""

        # ---------------- PC-01: Credit Rating >= BBB- (Stable) ----------------
        if rid == "PC-01":
            grade_ev = _pick_usable(by_name, "credit_rating_grade")
            outlook_ev = _pick_usable(by_name, "credit_rating_agency_outlook")
            combined_txt = " ".join(
                x for x in [grade_ev.value_text if grade_ev else "", outlook_ev.value_text if outlook_ev else ""] if x
            )
            if grade_ev:
                lineage["credit_rating_grade"] = grade_ev.lineage_dict()
            if outlook_ev:
                lineage["credit_rating_agency_outlook"] = outlook_ev.lineage_dict()

            threshold_str = ">= BBB- (Stable)"
            if not grade_ev or not grade_ev.is_usable_text:
                status_4state = "MANUAL_REVIEW"
                explanation = "Credit rating missing or conflicting in active documents."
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

            # Allow scenario assumed_price fallback ONLY if neither price band nor conflict blocks it
            has_shares = post_sh is not None and post_sh.is_usable_numeric and post_sh.dec_val and post_sh.dec_val > 0
            floor_ok = floor_px is not None and floor_px.is_usable_numeric and floor_px.dec_val and floor_px.dec_val > 0
            cap_ok = cap_px is not None and cap_px.is_usable_numeric and cap_px.dec_val and cap_px.dec_val > 0

            if not has_shares or not (cap_ok or floor_ok or (sc_price and sc_price > 0)):
                status_4state = "MANUAL_REVIEW"
                explanation = "Missing, non-positive, or unresolved conflicting share count / issue price."
            else:
                assert post_sh is not None and post_sh.dec_val is not None
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    fl_v = floor_px.dec_val if floor_ok and floor_px and floor_px.dec_val else sc_price
                    cp_v = cap_px.dec_val if cap_ok and cap_px and cap_px.dec_val else (sc_price or fl_v)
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
            pat_series = _pick_fy_series(by_name, "pat")
            threshold_str = "3 consecutive comparable FYs > 0 (PAT)"
            lineage["pat_series"] = [p.lineage_dict() for p in pat_series]

            usable = [p for p in pat_series if p.is_usable_numeric]
            if len(usable) < 3:
                status_4state = "MANUAL_REVIEW"
                actual_val = f"{len(usable)} comparable FYs found"
                explanation = "Fewer than 3 usable full-FY PAT periods extracted/resolved."
            else:
                last3 = usable[-3:]
                bases = {p.acct_basis for p in last3 if p.acct_basis != "NOT_APPLICABLE"}
                if len(bases) > 1:
                    status_4state = "MANUAL_REVIEW"
                    actual_val = ", ".join(f"{p.period}:{p.acct_basis}" for p in last3)
                    explanation = f"Accounting basis shift across 3-FY series ({bases}); cannot mix Standalone & Consolidated."
                else:
                    vals = [p.dec_val for p in last3 if p.dec_val is not None]
                    actual_val = ", ".join(f"{p.period}={format_decimal_display(p.dec_val, 'INR_CRORE')}" for p in last3 if p.dec_val is not None)
                    min_pat = min(vals)
                    headroom = f"{format_decimal_display(min_pat, 'INR_CRORE')} Cr (min FY)"
                    if any(v <= Decimal("0") for v in vals):
                        status_4state = "FAIL"
                        explanation = f"Loss or zero PAT recorded in preceding 3 comparable FYs ({actual_val})."
                    else:
                        status_4state, auto_blocked, explanation = _finalize_status(
                            "PASS",
                            rule,
                            f"Profitable in all 3 comparable FYs ({actual_val}).",
                        )

        # ---------------- PC-04: Post-Issue Free Float >= 10% ----------------
        elif rid == "PC-04":
            total_off = _pick_usable(by_name, "total_offer_shares")
            post_sh = _pick_usable(by_name, "post_issue_total_shares")
            min_pct = Decimal(str(yr.get("threshold_pct", "10.00")))
            threshold_str = f">= {min_pct}%"
            if total_off:
                lineage["total_offer_shares"] = total_off.lineage_dict()
            if post_sh:
                lineage["post_issue_total_shares"] = post_sh.lineage_dict()

            if not (total_off and total_off.is_usable_numeric and post_sh and post_sh.is_usable_numeric and post_sh.dec_val and post_sh.dec_val > 0):
                status_4state = "MANUAL_REVIEW"
                explanation = "Missing or conflicting total_offer_shares / post_issue_total_shares."
            else:
                assert total_off.dec_val is not None and post_sh.dec_val is not None
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    ff_pct = (total_off.dec_val / post_sh.dec_val) * Decimal("100")
                actual_val = f"{format_decimal_display(ff_pct, 'PERCENT')}%"
                hr_pct = ff_pct - min_pct
                headroom = f"{'+' if hr_pct >= 0 else ''}{format_decimal_display(hr_pct, 'PERCENT')}%"
                if ff_pct < min_pct:
                    status_4state = "FAIL"
                    explanation = f"Offer-share float ({actual_val}) is strictly below {min_pct}% floor."
                else:
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "PASS",
                        rule,
                        f"Post-issue offer float proxy ({actual_val}) >= {min_pct}% (lock-in exclusion basis subject to Day-1 policy verification).",
                    )

        # ---------------- PC-05: Bank Holding Strictly < 1% [PROPOSED LOGIC] ----------------
        elif rid == "PC-05":
            post_sh = _pick_usable(by_name, "post_issue_total_shares")
            max_pct = Decimal(str(yr.get("threshold_pct", "1.00")))
            threshold_str = f"< {max_pct}% [Proposed Pending Verification]"
            if post_sh:
                lineage["post_issue_total_shares"] = post_sh.lineage_dict()
            lineage["scenario"] = scenario.scenario_id if scenario else None
            lineage["existing_shares"] = exp_snap.existing_shares if exp_snap else None

            # Unit 3B anti-silent-zero: a MISSING ExposureSnapshot (exp_snap is None) must force
            # MANUAL_REVIEW and must NEVER be treated as zero existing holding. An explicitly recorded
            # existing_shares (including "0") from a present snapshot is valid and evaluates normally.
            exp_shares_dec = parse_decimal_safe(exp_snap.existing_shares) if exp_snap else None
            if (
                scenario is None
                or prop_shares is None
                or not (post_sh and post_sh.is_usable_numeric and post_sh.dec_val and post_sh.dec_val > 0)
                or exp_snap is None
                or exp_shares_dec is None
            ):
                status_4state = "MANUAL_REVIEW"
                if exp_snap is None:
                    actual_val = "[DATA UNAVAILABLE — MISSING_INPUT]"
                    explanation = (
                        "[PROPOSED LOGIC PENDING POLICY VERIFICATION] Mandatory internal Exposure Snapshot absent; "
                        "bank holding cannot be computed and must NOT be assumed to be zero."
                    )
                else:
                    explanation = (
                        "[PROPOSED LOGIC PENDING POLICY VERIFICATION] Missing active bid scenario, post_issue_total_shares, or existing_shares count."
                    )
            else:
                ex_sh = exp_shares_dec  # present & parseable; explicit "0" is a legitimate value
                assert ex_sh is not None and post_sh.dec_val is not None
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    hold_pct = ((ex_sh + prop_shares) / post_sh.dec_val) * Decimal("100")
                actual_val = f"{format_decimal_display(hold_pct, 'PERCENT')}%"
                hr_pct = max_pct - hold_pct
                headroom = f"{format_decimal_display(hr_pct, 'PERCENT')}%"
                if hold_pct >= max_pct:
                    status_4state = "FAIL"
                    explanation = (
                        f"[PROPOSED LOGIC] Proposed holding ({actual_val}) violates strictly < {max_pct}% cap "
                        f"({ex_sh} existing + {prop_shares} bid shares / {post_sh.dec_val} total)."
                    )
                else:
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "PASS",
                        rule,
                        f"[PROPOSED LOGIC PENDING POLICY VERIFICATION] Holding ({actual_val}) is strictly < {max_pct}%.",
                    )

        # ---------------- PC-06: Industry / Group Cap <= INR 50 Cr ----------------
        elif rid == "PC-06":
            cap_cr = Decimal(str(yr.get("threshold_inr_crore", "50.00")))
            threshold_str = f"<= INR {cap_cr} Cr"
            lineage["exposure_snapshot"] = exp_snap.snapshot_id if exp_snap else None
            lineage["scenario"] = scenario.scenario_id if scenario else None
            ex_cr = parse_decimal_safe(exp_snap.existing_exposure_cr) if exp_snap else None

            if scenario is None or prop_cr is None or exp_snap is None or ex_cr is None:
                status_4state = "MANUAL_REVIEW"
                explanation = "Missing active bid scenario or internal Exposure Summary snapshot."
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
                elif exp_date_gap_days is not None and mvmt_status == "UNKNOWN":
                    status_4state = "MANUAL_REVIEW"
                    explanation = (
                        f"Dated exposure ({actual_val}) <= INR {cap_cr} Cr, but exposure snapshot precedes appraisal date "
                        f"by {exp_date_gap_days} days with UNKNOWN post-cutoff movement."
                    )
                else:
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "PASS",
                        rule,
                        f"Post-deal industry/group exposure ({actual_val}) <= INR {cap_cr} Cr (headroom {headroom}).",
                    )

        # ---------------- PC-07: Post-Listing Stop-Loss 5% [STAGE B] ----------------
        elif rid == "PC-07":
            # Stage B (post-listing) stop-loss. Threshold (5% below acquisition price) is the
            # existing provisional rule — not altered. A CONFIRMED breach (an observed post-listing
            # price below the trigger) is a factual FAIL regardless of clause-verification status;
            # missing inputs stay in MANUAL_REVIEW; an unverified clause without a confirmed breach
            # stays in MANUAL_REVIEW; a verified clause without breach is CONDITIONAL (monitoring).
            threshold_str = "5% below acquisition price (Post-Listing Stage B)"
            post_list_ev = _pick_usable(by_name, "post_listing_price_stage_b")
            post_list_px = (
                post_list_ev.dec_val
                if (post_list_ev and post_list_ev.is_usable_numeric and post_list_ev.dec_val is not None)
                else None
            )
            lineage["scenario_assumed_price"] = str(sc_price) if sc_price is not None else None
            if post_list_ev:
                lineage["post_listing_price_stage_b"] = post_list_ev.lineage_dict()

            if sc_price is None:
                status_4state = "MANUAL_REVIEW"
                auto_blocked = True
                actual_val = "Pending acquisition / bid price"
                explanation = "Acquisition / assumed bid price missing for stop-loss calculation."
            else:
                trigger = sc_price * Decimal("0.95")
                actual_val = (
                    f"Trigger INR {format_decimal_display(trigger, 'INR')} "
                    f"(at bid INR {format_decimal_display(sc_price, 'INR')})"
                )
                if post_list_px is not None and post_list_px < trigger:
                    status_4state = "FAIL"
                    auto_blocked = True
                    headroom = (
                        f"INR {format_decimal_display(post_list_px - trigger, 'INR')} "
                        f"(post-listing {format_decimal_display(post_list_px, 'INR')} < trigger)"
                    )
                    explanation = (
                        f"Confirmed Stage B post-listing breach: observed price "
                        f"INR {format_decimal_display(post_list_px, 'INR')} is below the stop-loss {actual_val}."
                    )
                elif post_list_px is not None:
                    headroom = f"+INR {format_decimal_display(post_list_px - trigger, 'INR')} above trigger"
                    if not rule.verified:
                        status_4state = "MANUAL_REVIEW"
                        auto_blocked = True
                        explanation = (
                            f"Post-listing price INR {format_decimal_display(post_list_px, 'INR')} is at/above trigger, "
                            "but Stage B rule is held in MANUAL_REVIEW while the Day-1 policy trigger mode/owner remain unverified."
                        )
                    else:
                        status_4state = "CONDITIONAL"
                        auto_blocked = False
                        explanation = (
                            f"No breach: post-listing price INR {format_decimal_display(post_list_px, 'INR')} >= trigger; "
                            f"Post-Listing desk continues monitoring at {actual_val}."
                        )
                elif not rule.verified:
                    status_4state = "MANUAL_REVIEW"
                    auto_blocked = True
                    explanation = (
                        "Stage B post-listing rule held in MANUAL_REVIEW while Day-1 policy trigger mode/owner remain "
                        "unverified (no observed post-listing price available to confirm a breach)."
                    )
                else:
                    status_4state = "CONDITIONAL"
                    auto_blocked = False
                    explanation = (
                        f"Pre-IC gate satisfied conditionally: Post-Listing desk must monitor stop-loss trigger at {actual_val}."
                    )

        # ---------------- PC-08_10: Issuer, Annual & Overall Exposure Limits ----------------
        elif rid == "PC-08_10":
            threshold_str = "Headroom >= 0 across Issuer, Annual & Overall caps"
            lineage["exposure_snapshot"] = exp_snap.snapshot_id if exp_snap else None
            lineage["scenario"] = scenario.scenario_id if scenario else None

            if scenario is None or prop_cr is None or exp_snap is None:
                status_4state = "MANUAL_REVIEW"
                explanation = "Missing bid scenario or internal limits snapshot."
            else:
                ex_cr = parse_decimal_safe(exp_snap.existing_exposure_cr) or Decimal("0")
                iss_lim = parse_decimal_safe(exp_snap.issuer_limit_cr)
                ann_lim = parse_decimal_safe(exp_snap.annual_limit_cr)
                ov_lim = parse_decimal_safe(exp_snap.overall_limit_cr)
                if iss_lim is None or ann_lim is None or ov_lim is None:
                    status_4state = "MANUAL_REVIEW"
                    explanation = "One or more internal limits (issuer/annual/overall) missing in Exposure Snapshot."
                else:
                    post_util = ex_cr + prop_cr + mvmt_cr
                    hr_iss = iss_lim - post_util
                    hr_ann = ann_lim - post_util
                    hr_ov = ov_lim - post_util
                    min_hr = min(hr_iss, hr_ann, hr_ov)
                    actual_val = f"Util INR {format_decimal_display(post_util, 'INR_CRORE')} Cr"
                    headroom = f"Min Headroom INR {format_decimal_display(min_hr, 'INR_CRORE')} Cr (Iss {format_decimal_display(hr_iss, 'INR_CRORE')})"
                    if min_hr < Decimal("0"):
                        status_4state = "FAIL"
                        explanation = f"Limit breach: {headroom} < 0 against post-deal utilisation {actual_val}."
                    elif exp_date_gap_days is not None and mvmt_status == "UNKNOWN":
                        status_4state = "MANUAL_REVIEW"
                        explanation = (
                            f"Dated utilisation ({actual_val}) within limits, but post-cutoff movements since "
                            f"{exp_snap.as_of_date} are UNKNOWN ({exp_date_gap_days}d gap)."
                        )
                    else:
                        status_4state, auto_blocked, explanation = _finalize_status(
                            "PASS",
                            rule,
                            f"All internal limits (Issuer={iss_lim}, Annual={ann_lim}, Overall={ov_lim} Cr) retain non-negative headroom.",
                        )

        out_rows.append(
            ComplianceTest(
                test_id=f"cmp-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                rule_id=rid,
                scenario_id=scenario.scenario_id if scenario else None,
                lifecycle_stage=stage,
                policy_clause=clause_lbl,
                is_provisional_rule=not rule.verified,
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
    db.flush()

    _sync_policy_breach_exceptions(db, deal, out_rows, scenario)
    db.flush()
    return out_rows


def _sync_policy_breach_exceptions(
    db: Session, deal: Deal, out_rows: list[ComplianceTest], scenario: Any | None
) -> None:
    """Category 6 (POLICY_BREACH_OR_AMBIGUITY) producer.

    In this unit it captures a CONFIRMED Stage-B PC-07 breach (status_4state == FAIL): a Category 6
    exception linked to rule PC-07 with the observed evidence. Idempotent & transaction-safe (keyed
    by linked_entity_id="PC-07"): creates one OPEN record when none exists, resolves the OPEN record
    when PC-07 is no longer a confirmed breach, and never overwrites RESOLVED/ACKNOWLEDGED records.
    It never manufactures a breach from missing data (a MANUAL_REVIEW/incomplete PC-07 produces no
    Category 6), preserves Stage A/Stage B separation, and does not alter any rule's `verified` flag.

    Pre-IC rule FAILs (PC-02/03/04/06/08_10) are intentionally NOT emitted as Category 6 here so the
    frozen Phase 5.1 synthetic baseline exception counts are preserved; extending Category 6 to those
    is deferred pending explicit authorization (see Unit 3C report).
    """
    pc07 = next((t for t in out_rows if t.rule_id == "PC-07"), None)
    confirmed_breach = pc07 is not None and pc07.status_4state == "FAIL"

    existing = db.execute(
        select(ExceptionRecord).where(
            ExceptionRecord.deal_id == deal.deal_id,
            ExceptionRecord.category == "POLICY_BREACH_OR_AMBIGUITY",
            ExceptionRecord.linked_entity_type == "POLICY_RULE",
            ExceptionRecord.linked_entity_id == "PC-07",
        )
    ).scalars().all()

    if confirmed_breach:
        assert pc07 is not None
        if not existing:  # no prior record (any status) -> create one OPEN Category 6
            db.add(
                ExceptionRecord(
                    exception_id=f"exc-{uuid4().hex[:10]}",
                    deal_id=deal.deal_id,
                    category="POLICY_BREACH_OR_AMBIGUITY",
                    severity="CRITICAL",
                    linked_entity_type="POLICY_RULE",
                    linked_entity_id="PC-07",
                    conflict_candidates_json=pc07.inputs_lineage_json or "[]",
                    trigger_detail=(
                        f"PC-07 Stage B post-listing breach [{pc07.lifecycle_stage}] "
                        f"(scenario {scenario.scenario_id if scenario else 'N/A'}): {pc07.explanation}"
                    ),
                    resolution_status="OPEN",
                )
            )
    else:
        for e in existing:
            if e.resolution_status == "OPEN":
                e.resolution_status = "RESOLVED"


def compute_clearance_summary(
    db: Session,
    deal_id: str,
    compliance_tests: list[ComplianceTest],
) -> tuple[str, list[str]]:
    """Aggregate overall IC approval clearance & explicit blocking reasons."""
    blockers: list[str] = []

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

    fails = [t.rule_id for t in compliance_tests if t.status_4state == "FAIL"]
    if fails:
        blockers.append(f"Policy breach (FAIL) on: {', '.join(fails)}.")

    manual_pre = [
        t.rule_id
        for t in compliance_tests
        if t.status_4state == "MANUAL_REVIEW" and t.lifecycle_stage == "PRE_IC"
    ]
    if manual_pre:
        blockers.append(f"Pre-IC checks held in MANUAL_REVIEW: {', '.join(manual_pre)}.")

    unverified = [t.rule_id for t in compliance_tests if t.is_provisional_rule]
    if unverified:
        blockers.append(
            f"Provisional unverified policy clauses pending Day-1 sign-off ({len(unverified)} rules)."
        )

    if fails:
        return "BLOCKED_POLICY_FAIL", blockers
    if open_crit or manual_pre:
        return "BLOCKED_EXCEPTIONS_OR_MANUAL_REVIEW", blockers
    if unverified:
        return "BLOCKED_PROVISIONAL_CLAUSES", blockers

    if any(t.status_4state == "CONDITIONAL" for t in compliance_tests):
        return "READY_WITH_CONDITIONS", blockers
    return "READY_FOR_IC_APPROVAL", blockers
