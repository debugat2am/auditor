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
    AuditEvent,
    ComplianceTest,
    Deal,
    ExceptionRecord,
    ExtractedField,
    FieldOverride,
    PolicyRule,
)
from app.services.case_integrity import (
    BID_RULES,
    annual_review_gap,
    integrity_blockers,
    latest_annual_review,
    verdict_holds,
)
from app.services.display_labels import field_label, label as code_label
from app.services.config_loader import get_policy_rules_yaml, stop_loss_factor
from app.services.exposure_source import UNDATED, governing_exposure, iso_date
from app.services.financial_engine import (
    EffectiveValue,
    ONE_CRORE,
    _pick_latest_fy_series,
    other_series_note,
    exposure_amount, concentration_base, exposure_movement,
    build_effective_field_map,
    format_decimal_display,
    parse_decimal_safe,
)
from app.services.rating_text import canonical_rating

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

# The policy text we hold sets no SME threshold for these rules, so each one names its own way forward.
_SME_ESCALATE = ("Escalate to: the bank's investment policy owner, for a written SME position. "
                 "Until then the note can be completed as a draft, but not approved.")
SME_REVIEW_GUIDANCE = {
    "PC-01": "Requires SME review; the mainboard rating floor does not apply. Evidence needed: any current rating "
             "rationale with grade, outlook and date, or a statement that the issuer is unrated. Reviewer action: "
             f"assess credit standing and record it as a comment. {_SME_ESCALATE}",
    "PC-02": "Requires SME review; the mainboard issue-size limit does not apply. Evidence needed: total issue size "
             "from the offer document or exchange page. Reviewer action: confirm the size and record whether it is "
             f"acceptable for an SME issue. {_SME_ESCALATE}",
    "PC-06": "Requires SME review; the mainboard industry and group limit does not apply. Evidence needed: industry "
             "and group balances in the exposure file at the appraisal date. Reviewer action: record the balances "
             f"after this bid as a comment. {_SME_ESCALATE}",
}


def _parse_rating_grade(text: str | None) -> tuple[str | None, int | None, bool]:
    """Extract normalized S&P/CRISIL/ICRA long-term grade token, ordinal rank, and watch/neg flag."""
    if not text:
        return None, None, False
    text = canonical_rating(text)
    up = text.upper()
    # Grades are printed in capitals. A lone letter followed by a word ("A long-term rating") is an
    # article, and two different grades in one text need a person to choose.
    grades = {
        m.group(1)
        for m in re.finditer(r"(?<![A-Za-z0-9+-])(AAA|AA[+-]?|BBB[+-]?|BB[+-]?|A[+-]?|B[+-]?|C|D)(?![A-Za-z0-9+-])", text)
        if len(m.group(1)) > 1 or not re.match(r"\s+(?!Stable|Positive|Negative|Watch|Issuer)[A-Za-z]", text[m.end():], re.I)
    }
    if len(grades) != 1:
        return None, None, False
    grade = grades.pop()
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


def _still_needed(inputs: dict[str, Any]) -> str:
    """Names only the inputs that are missing."""
    missing = [name for name, found in inputs.items() if not found]
    return f"Not tested. Still needed: {'; '.join(missing)}."


def _profit_hold(series: list[EffectiveValue], years: int) -> str:
    """Which of the required years cannot be compared, and what a reviewer has to settle."""
    if len(series) < years:
        return f"PAT was read for {len(series)} of the {years} required years."
    if int(series[-1].period[2:]) - int(series[0].period[2:]) != years - 1:
        return f"The years read are not consecutive: {', '.join(v.period for v in series)}."
    if unsettled := [v.period for v in series if not v.is_usable_numeric]:
        return f"PAT for {', '.join(unsettled)} is in conflict or waits for a reviewer."
    groups: dict[str, list[str]] = {}
    for v in series:
        groups.setdefault({"CONSOLIDATED": "consolidated", "STANDALONE": "standalone"}.get(v.acct_basis, "basis not stated"), []).append(v.period)
    if len(groups) == 1:  # one basis, but a year comes from another document's series
        return "The PAT years are not one comparable series."
    words = "; ".join(f"{', '.join(periods)} {basis}" for basis, periods in groups.items())
    sign = " PAT is positive in each year on its own basis." if all(v.dec_val > 0 for v in series) else ""
    return f"The years are mixed-basis: {words}.{sign} A reviewer decides whether the rule may be applied across that change."


def _held_note(count: Any) -> str:
    return " The post-offer share count was found but is held until a reviewer confirms what it includes." if count and count.is_held else ""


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

    exp_snap = governing_exposure(db, deal)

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

    case_hold, bid_hold = verdict_holds(db, deal, scenario, by_name)
    annual_review, annual_gap = latest_annual_review(db, deal.deal_id), None

    def tested_bid(basis: str) -> Decimal | None:
        return amount("application_cr") if basis == "SUBSCRIPTION" else prop_cr

    def subscription_doubt() -> str | None:
        if exp_snap is not None and (clash := exp_snap.dispute_text("PC-09")):
            return clash
        if exp_snap is not None and (unusable := exp_snap.undated or exp_snap.unfit.get("PC-09")):
            return unusable
        if exp_snap is None or amount("application_cr") is None:
            return "The application amount is missing, so subscription limits cannot be tested."
        if inputs.get("subscription_segment", "").upper() != deal.segment.upper():
            return "Confirm the segment of the subscription book."
        stated = iso_date(exp_snap.as_of_date)
        if stated != iso_date(deal.appraisal_as_of_date):
            return (f"The balances are as on {stated or 'an unknown date'}; the appraisal date is {deal.appraisal_as_of_date[:10]}. "
                    "Upload the subscription balances for the appraisal date.")
        return None

    def above_application(application: Decimal) -> str:
        return (f"The bid (INR {prop_cr:.2f} Cr) exceeds the application (INR {application:.2f} Cr) in the "
                "exposure file. Upload the application for this bid, or correct the bid.")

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
        annual_reviewed = False

        # ---------------- PC-01: Credit Rating >= BBB- (Stable) ----------------
        if sme and rid in {"PC-01", "PC-02", "PC-06"}:
            threshold_str = "No corresponding SME threshold established"
            clause_lbl = sme_pack["clause_ref"]
            explanation = SME_REVIEW_GUIDANCE[rid]
        elif rid == "PC-01":
            grade_ev = _pick_usable(by_name, "credit_rating_grade")
            outlook_ev = _pick_usable(by_name, "credit_rating_agency_outlook")
            combined_txt = ", ".join(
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
            if any(ev and ev.is_held for ev in (grade_ev, outlook_ev, scope)):
                status_4state = "MANUAL_REVIEW"
                explanation = "Unconfirmed rating evidence. Verify the issuer grade, outlook and scope against the agency report."
            elif not grade_ev or not grade_ev.is_usable_text or (outlook_ev and outlook_ev.val_status == "CONFLICTING"):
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
                explanation = "Missing, non-positive, or unresolved conflicting share count / issue price." + _held_note(post_sh)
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
                    or any(v.other_series for v in series)
                    or len({v.acct_basis for v in series}) != 1):
                explanation = _profit_hold(series, years)
                if note := other_series_note(by_name, "pat", [v.period for v in series]):
                    explanation += f" {note[0].upper()}{note[1:]}."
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
                explanation = _still_needed({
                    "the shares after the issue": post and post.is_usable_numeric and post.dec_val > 0,
                    "the eligible float, without promoter and locked-in shares": eligible is not None,
                }) + _held_note(post)
                if eligible is not None and post and post.is_usable_numeric and eligible > post.dec_val:
                    explanation = "The eligible float entered is larger than the shares after the issue. Correct one of them." + _held_note(post)
                offer = _pick_usable(by_name, "total_offer_shares")
                if eligible is None and offer and offer.is_usable_numeric and post and post.is_usable_numeric and 0 < offer.dec_val <= post.dec_val:
                    explanation += (f" As a guide only: the whole offer is {offer.dec_val * 100 / post.dec_val:.2f}% of the shares after the issue. "
                                    "That is not the eligible float, so it decides nothing.")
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
            held = exposure_amount(exp_snap.existing_shares) if exp_snap else None
            if held is not None and held != held.to_integral_value():
                held = None

            if (
                scenario is None
                or prop_shares is None
                or not (post_sh and post_sh.is_usable_numeric and post_sh.dec_val and post_sh.dec_val > 0)
                or held is None
            ):
                status_4state = "MANUAL_REVIEW"
                explanation = _still_needed({
                    "the bid": scenario is not None and prop_shares is not None,
                    "the shares after the issue": post_sh and post_sh.is_usable_numeric and post_sh.dec_val and post_sh.dec_val > 0,
                    "the bank's present shareholding from an exposure file":
                        held is not None,
                }) + _held_note(post_sh)
            else:
                ex_sh = held
                assert exp_snap is not None and post_sh.dec_val is not None
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    hold_pct = ((ex_sh + prop_shares) / post_sh.dec_val) * Decimal("100")
                actual_val = f"{format_decimal_display(hold_pct, 'PERCENT')}%"
                hr_pct = max_pct - hold_pct
                headroom = f"{format_decimal_display(hr_pct, 'PERCENT')}%"
                if exp_snap.as_of_date == UNDATED or iso_date(exp_snap.as_of_date) != iso_date(deal.appraisal_as_of_date) and mvmt_status != "CONFIRMED_ZERO":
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
                explanation = _still_needed({
                    "the bid": scenario is not None and prop_cr is not None,
                    "the industry and group balances from an exposure file": ex_cr is not None,
                    "the movement since the date of that file": scenario is None or mvmt_cr is not None,
                })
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
        elif (
            rid == "PC-09"
            and annual_review is not None
            and (annual_gap := annual_review_gap(db, deal, scenario, annual_review, tested_bid(annual_review.basis))) is None
        ):
            review = annual_review
            limit, used = Decimal(review.approved_limit_cr), Decimal(review.utilised_cr)
            bid = tested_bid(review.basis)
            clause_lbl = f"{review.clause_ref[:80]} [EVIDENCE REVIEWED]"
            threshold_str = f"<= INR {limit:.2f} Cr in {review.financial_year}"
            lineage["annual_limit_review"] = {
                "review_id": review.review_id, "reviewer": review.reviewer_id, "basis": review.basis,
                "financial_year": review.financial_year, "approved_limit_cr": review.approved_limit_cr,
                "utilised_cr": review.utilised_cr, "this_bid_cr": str(bid) if bid is not None else None,
                "limit_source": f"{review.limit_doc_id} p.{review.limit_page}",
                "usage_source": f"{review.usage_doc_id} p.{review.usage_page}",
                "evidence_revision": review.evidence_revision,
                "source_choice_reason": review.source_choice_reason,
            }
            # The subscription basis reads the same book as PC-08 and PC-10, so it needs the same checks.
            doubt = subscription_doubt() if review.basis == "SUBSCRIPTION" else None
            if used > limit:
                doubt = None  # already over the limit, whatever this bid adds
            if bid is None or doubt:
                explanation = doubt or "The bid amount is missing, so the annual limit cannot be tested."
            else:
                total, remaining = used + bid, limit - used - bid
                actual_val = f"INR {total:.2f} Cr"
                headroom = f"INR {remaining:.2f} Cr"
                status_4state = "FAIL" if remaining < 0 else "PASS"
                auto_blocked = remaining < 0
                annual_reviewed = True
                if remaining >= 0 and review.basis == "SUBSCRIPTION" and prop_cr is not None and prop_cr > bid:
                    lineage["application_vs_bid_cr"] = {"application_cr": str(bid), "bid_allotment_cr": str(prop_cr)}
                    status_4state, auto_blocked, headroom, annual_reviewed = "MANUAL_REVIEW", True, None, False
                explanation = (above_application(bid) + " " if status_4state == "MANUAL_REVIEW" else "") + (
                    f"INR {used} Cr used + {bid} Cr this bid against INR {limit} Cr for {review.financial_year}. "
                    f"Evidence reviewed by {review.reviewer_id}: {review.reason}"
                )
        elif rid == "PC-09":
            clause_lbl = "Annual envelope unavailable [MANUAL REVIEW]"
            explanation = "Annual envelope unavailable. A reviewer must record the approved limit and the amount used, with page evidence, for this bid version."
            if annual_review is not None and annual_gap:
                explanation = annual_gap
        elif rid in {"PC-08", "PC-10"}:
            pct = Decimal(yr["threshold_pct"])
            threshold_str = f"<= {pct}% of previous audited net worth"
            lineage["exposure_snapshot"] = exp_snap.snapshot_id if exp_snap else None
            net = amount(yr["basis"])
            application = amount("application_cr")
            outstanding = amount("outstanding_subscriptions_cr") if rid == "PC-10" else Decimal(0)
            if application is not None and prop_cr is not None:
                lineage["application_vs_bid_cr"] = {"application_cr": str(application), "bid_allotment_cr": str(prop_cr)}
            if not net or not application or outstanding is None:
                explanation = _still_needed({
                    "the bank's audited net worth": net, "the subscription amount applied for": application,
                    "the outstanding subscriptions": outstanding is not None,
                }) + " The amount applied for is tested, not the expected allotment."
            elif doubt := subscription_doubt():
                explanation = doubt
            else:
                used = application + outstanding
                remaining = net * pct / 100 - used
                actual_val = f"INR {used:.2f} Cr"
                headroom = f"INR {remaining:.2f} Cr"
                if remaining >= 0 and prop_cr is not None and prop_cr > application:
                    # Shares are allotted out of an application, so the bid cannot be larger than it.
                    headroom = None
                    explanation = above_application(application)
                else:
                    status_4state, auto_blocked, explanation = _finalize_status(
                        "FAIL" if remaining < 0 else "PASS", rule, "Subscription against prior audited net worth."
                    )

        # Disputed figures were removed above, so a rule that needs one is already in manual review.
        if exp_snap and status_4state == "MANUAL_REVIEW" and rid != "PC-09" and (clash := exp_snap.doubt_text(rid)):
            explanation = clash
        hold = case_hold or (bid_hold if rid in BID_RULES else None)
        if hold and status_4state in {"PASS", "CONDITIONAL"}:
            status_4state, auto_blocked = "MANUAL_REVIEW", True
            explanation = f"[Held: {hold}] {explanation}"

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
                is_provisional_rule=(not rule.verified or rid == "PC-09") and not annual_reviewed or (sme and rid in {"PC-01", "PC-02", "PC-06"}),
                threshold=threshold_str,
                actual_val=actual_val,
                headroom=headroom,
                status_4state=status_4state,
                auto_blocked_flag=auto_blocked,
                explanation=explanation,
                inputs_lineage_json=json.dumps(lineage, ensure_ascii=False),
            )
        )

    previous = {t.rule_id: t.status_4state for t in db.execute(
        select(ComplianceTest).where(ComplianceTest.deal_id == deal.deal_id)).scalars()}
    changed = {t.rule_id: t.status_4state for t in out_rows if previous.get(t.rule_id, t.status_4state) != t.status_4state}
    if changed:
        db.add(
            AuditEvent(
                event_id=f"evt-{uuid4().hex[:12]}",
                deal_id=deal.deal_id,
                actor_id="system_policy_engine",
                role="SYSTEM",
                action_type="VERDICTS_CHANGED",
                source_ref=scenario.scenario_id if scenario else None,
                before_json=json.dumps({r: previous[r] for r in changed}),
                after_json=json.dumps(changed),
                reason=", ".join(f"{r} {previous[r]} → {s}" for r, s in changed.items()),
                version_tag=deal.active_ver,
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

    integrity = integrity_blockers(db, deal_id, compliance_tests)
    blockers.extend(integrity)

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
    if integrity or open_crit or missing or manual_pre:
        return "BLOCKED_EXCEPTIONS_OR_MANUAL_REVIEW", blockers
    if unverified:
        return "BLOCKED_PROVISIONAL_CLAUSES", blockers

    if any(t.status_4state == "CONDITIONAL" for t in compliance_tests):
        return "READY_WITH_CONDITIONS", blockers
    return "READY_FOR_IC_APPROVAL", blockers
