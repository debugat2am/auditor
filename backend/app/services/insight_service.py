"""[Proposal modules M6/M9] Deterministic explainability helpers — no LLM.

* ``find_binding_constraints``: largest ticket each exposure/holding rule allows.
* ``build_metric_lineage``: "Why this number?" chain for one calculated metric.

Everything is Python ``Decimal``. Caps come from ``policy_rules.yaml`` and the
exposure snapshot; because the clauses are unverified every result is labelled
PROVISIONAL.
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
    ExposureSnapshot,
    ExtractedField,
)
from app.services.financial_engine import (
    build_effective_field_map,
    format_decimal_display,
    get_policy_rules_yaml,
    parse_decimal_safe,
)
from app.services.scenario_service import get_latest_scenario

CRORE = Decimal("10000000")
PROVISIONAL_NOTE = (
    "PROVISIONAL: derived from unverified policy clauses and synthetic exposure data; "
    "a human must verify the clause before relying on any limit."
)


def find_binding_constraints(db: Session, deal: Deal, scenario_id: str | None = None) -> dict[str, Any]:
    scenario = get_latest_scenario(db, deal.deal_id, scenario_id)
    snap = (
        db.execute(
            select(ExposureSnapshot)
            .where(ExposureSnapshot.deal_id == deal.deal_id)
            .order_by(ExposureSnapshot.as_of_date.desc())
        )
        .scalars()
        .first()
    )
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

    existing = parse_decimal_safe(snap.existing_exposure_cr) or Decimal("0")
    mvmt = (
        parse_decimal_safe(scenario.post_cutoff_mvmt_cr) or Decimal("0")
        if scenario.post_cutoff_mvmt == "QUANTIFIED"
        else Decimal("0")
    )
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
    if pc06.get("threshold_inr_crore") is not None:
        cap = Decimal(str(pc06["threshold_inr_crore"]))
        add("PC-06", "Industry / group cap", cap - existing - mvmt, f"cap {cap} − existing {existing} − movement {mvmt}")
    # PC-08..10 limits
    for rid in ("PC-08", "PC-09", "PC-10"):
        r = rules.get(rid, {})
        lim = parse_decimal_safe(getattr(snap, str(r.get("limit_field", "")), None))
        label = f"{r.get('limit_label', rid)} exposure limit"
        if lim is None:
            add(rid, label, None, "limit missing in exposure snapshot")
        else:
            add(rid, label, lim - existing - mvmt, f"limit {lim} − existing {existing} − movement {mvmt}")
    # PC-05 holding (strictly < max_pct)
    pc05 = rules.get("PC-05", {})
    _, by_name = build_effective_field_map(db, deal.deal_id)
    post_rows = by_name.get("post_issue_total_shares") or []
    post_sh = next((e.dec_val for e in post_rows if getattr(e, "is_usable_numeric", False) and e.dec_val), None)
    ex_sh = parse_decimal_safe(snap.existing_shares)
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
    if numeric:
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
    input_fids = {i.get("field_id") for i in inputs if i.get("field_id")}
    for t in db.execute(q).scalars().all():
        blob = t.inputs_lineage_json or ""
        if any(fid and fid in blob for fid in input_fids) or m.metric_code in blob:
            tests.append(
                {"rule_id": t.rule_id, "status": t.status_4state, "actual_val": t.actual_val, "explanation": t.explanation}
            )
    return {
        "calc_id": m.calc_id,
        "metric_code": m.metric_code,
        "chain": ["source crop", "verbatim quote", "extracted value", "formula", "policy check", "IC Note sentence"],
        "inputs": inputs,
        "formula": m.formula,
        "value": m.rounded_display_str,
        "unrounded": m.unrounded_dec_str,
        "unit": m.unit,
        "excel_cell": m.excel_cell,
        "policy_checks": tests,
        "ic_note_sentence": (
            f"{m.metric_code} is {m.rounded_display_str} {m.unit} (formula: {m.formula}); "
            "figure is injected into the IC Note by Number-Lock from this calculated metric."
        ),
        "llm_used": False,
    }
