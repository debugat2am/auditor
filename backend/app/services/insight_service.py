"""[Proposal modules M6/M9] Deterministic explainability helpers — no LLM.

* ``find_binding_constraints``: largest ticket each exposure/holding rule allows.
* ``build_metric_lineage``: "Why this number?" chain for one calculated metric.

Everything is Python ``Decimal``. Caps come from ``policy_rules.yaml`` and the
exposure snapshot. Every binding-constraint result is labelled PROVISIONAL: the
analysis excludes subscription checks. PC-09 (annual limit) counts only when a
reviewer has recorded current evidence on an allotment basis.
"""

from __future__ import annotations

import json
from decimal import Decimal, ROUND_FLOOR, localcontext
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    CalculatedMetric,
    ComplianceTest,
    Deal,
    ExtractedField,
)
from app.services.case_integrity import annual_review_gap, latest_annual_review, unread_documents
from app.services.exposure_source import governing_exposure
from app.services.financial_engine import (
    build_effective_field_map,
    exposure_amount, concentration_base, exposure_movement,
    format_decimal_display,
    get_policy_rules_yaml,
    parse_decimal_safe,
)
from app.services.scenario_service import get_latest_scenario

CRORE = Decimal("10000000")
PROVISIONAL_NOTE = (
    "Provisional allotment analysis. It excludes subscription checks, and the annual limit unless a current "
    "allotment-basis review is recorded. "
    "Verify both existing balances and any changes after the snapshot."
)


def find_binding_constraints(db: Session, deal: Deal, scenario_id: str | None = None) -> dict[str, Any]:
    scenario = get_latest_scenario(db, deal.deal_id, scenario_id)
    snap = governing_exposure(db, deal)
    rules = {r["rule_id"]: r for r in (get_policy_rules_yaml().get("rules") or [])}
    out: dict[str, Any] = {
        "deal_id": deal.deal_id,
        "scenario_id": scenario.scenario_id if scenario else None,
        "provisional": True,
        "notice": PROVISIONAL_NOTE,
        "constraints": [],
        "binding_rule_id": None,
        "max_ticket_cr": None,
    }
    if snap is None or scenario is None:
        out["notice"] += " No exposure snapshot or scenario: nothing can be computed."
        return out

    existing = concentration_base(snap)
    mvmt = exposure_movement(scenario)
    price = parse_decimal_safe(scenario.assumed_price_inr)
    rows: list[dict[str, Any]] = []

    def add(rule_id: str, label: str, max_cr: Decimal | None, basis: str, note: str = "") -> None:
        rows.append(
            {
                "rule_id": rule_id,
                "label": label,
                "max_ticket_cr": None if max_cr is None else str(max(max_cr, Decimal("0"))),
                "max_ticket_display": "n/a" if max_cr is None else f"INR {format_decimal_display(max(max_cr, Decimal('0')), 'INR_CRORE')} Cr",
                "basis": basis,
                "note": note,
                "already_breached": bool(max_cr is not None and max_cr < 0),
            }
        )

    # PC-06 group cap
    pc06 = rules.get("PC-06", {})
    if snap.doubt_text("PC-06") and deal.segment != "SME":
        add("PC-06", "Industry / group cap", None, "Exposure files disagree" if snap.dispute_text("PC-06") else "Balances not usable")
    elif deal.segment != "SME" and existing is not None and mvmt is not None and pc06.get("threshold_inr_crore") is not None:
        cap = Decimal(str(pc06["threshold_inr_crore"]))
        add("PC-06", "Industry / group cap", cap - existing - mvmt, f"cap {cap} − existing {existing} − movement {mvmt}")
    # Subscription limits cannot establish an allotment ticket.
    for rid in ("PC-08", "PC-10"):
        add(rid, rules[rid]["name"], None, "Requires independent subscription review")
    review = latest_annual_review(db, deal.deal_id)
    if (review is not None and review.basis == "ALLOTMENT"
            and annual_review_gap(db, deal, scenario, review, parse_decimal_safe(scenario.proposed_allotment_cr)) is None):
        limit, used = Decimal(review.approved_limit_cr), Decimal(review.utilised_cr)
        add("PC-09", rules["PC-09"]["name"], limit - used, f"{review.financial_year} limit {limit} − used {used}")
    else:
        add("PC-09", rules["PC-09"]["name"], None, "Requires a current annual limit review on an allotment basis")
    # PC-05 holding (strictly < max_pct)
    pc05 = get_policy_rules_yaml()["sme"]["rules"]["PC-05"] if deal.segment == "SME" else rules["PC-05"]
    _, by_name = build_effective_field_map(db, deal.deal_id)
    post_rows = by_name.get("post_issue_total_shares") or []
    post_sh = next((e.dec_val for e in post_rows if getattr(e, "is_usable_numeric", False) and e.dec_val), None)
    ex_sh = exposure_amount(snap.existing_shares)
    if post_sh and ex_sh is not None and price and price > 0:
        pct = Decimal(str(pc05.get("threshold_pct", "1.00")))
        with localcontext() as ctx:
            ctx.prec = settings.DECIMAL_PRECISION
            ceiling = post_sh * pct / Decimal("100") - ex_sh  # shares must stay strictly below this
            max_shares = (ceiling - Decimal("1")).to_integral_value(rounding=ROUND_FLOOR) if ceiling == ceiling.to_integral_value() else ceiling.to_integral_value(rounding=ROUND_FLOOR)
            max_cr = max_shares * price / CRORE
        add(
            "PC-05",
            "Bank holding cap",
            max_cr,
            f"< {pct}% of {post_sh} post-issue shares − {ex_sh} existing = at most {max_shares} shares at INR {price}",
            "Strict inequality: the share count that lands exactly on the cap is excluded.",
        )
    else:
        add("PC-05", "Bank holding cap", None, "needs post-issue shares, existing shares and an assumed price")

    out["constraints"] = rows
    numeric = [r for r in rows if r["max_ticket_cr"] is not None]
    pending = unread_documents(db, deal.deal_id)
    doubt = snap.dispute_text("PC-05") or snap.dispute_text("PC-06") or snap.unfit.get("PC-05") or (snap.unfit.get("PC-06") if deal.segment != "SME" else None)
    if pending or doubt:
        out["notice"] = ("No ticket size can be suggested. " + (doubt or f"Extract the new evidence first: {', '.join(pending[:3])}."))
    elif numeric:
        best = min(numeric, key=lambda r: Decimal(r["max_ticket_cr"]))
        out["binding_rule_id"] = best["rule_id"]
        out["max_ticket_cr"] = best["max_ticket_cr"]
        out["max_ticket_display"] = best["max_ticket_display"]
    return out


def build_metric_lineage(db: Session, deal: Deal, calc_id: str) -> dict[str, Any] | None:
    m = db.get(CalculatedMetric, calc_id)
    if m is None or m.deal_id != deal.deal_id:
        return None
    try:
        lineage = json.loads(m.input_lineage_json or "{}")
    except ValueError:
        lineage = {}
    inputs: list[dict[str, Any]] = []
    for key, val in lineage.items():
        if not isinstance(val, dict):
            continue
        item: dict[str, Any] = {"input": key, **val}
        fid = val.get("field_id")
        f = db.get(ExtractedField, fid) if fid else None
        if f is not None and f.deal_id == deal.deal_id:
            item.update(
                {
                    "doc_id": f.doc_id,
                    "pdf_page_index": f.pdf_page_index,
                    "verbatim_quote": f.verbatim_quote,
                    "crop_uri": f.crop_uri,
                }
            )
        inputs.append(item)
    tests = []
    q = select(ComplianceTest).where(ComplianceTest.deal_id == deal.deal_id)
    if m.scenario_id:
        q = q.where(ComplianceTest.scenario_id == m.scenario_id)
    def shares_input(value: Any) -> bool:
        if isinstance(value, list):
            return any(shares_input(item) for item in value)
        if isinstance(value, dict):
            return value.get("field_id") in input_fids or any(shares_input(v) for v in value.values())
        return False

    input_fids = {i["field_id"] for i in inputs if i.get("field_id")}
    for t in db.execute(q).scalars().all():
        try:
            policy_inputs = json.loads(t.inputs_lineage_json or "{}")
        except ValueError:
            continue
        if shares_input(policy_inputs):
            tests.append(
                {"rule_id": t.rule_id, "status": t.status_4state, "actual_val": t.actual_val, "explanation": t.explanation}
            )
    return {
        "calc_id": m.calc_id,
        "metric_code": m.metric_code,
        "chain": ["source crop", "verbatim quote", "extracted value", "formula", "shared policy inputs", "calculation summary"],
        "inputs": inputs,
        "formula": m.formula,
        "value": m.rounded_display_str,
        "unrounded": m.unrounded_dec_str,
        "unit": m.unit,
        "excel_cell": m.excel_cell,
        "policy_checks": tests,
        "ic_note_sentence": f"{m.metric_code} = {m.rounded_display_str} {m.unit} ({m.period}).",
        "llm_used": False,
    }
