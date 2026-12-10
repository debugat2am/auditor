"""Deterministic Python Decimal Financial Calculation Engine (M6).

Follows AUreka UC2 TraceNote Phase 3 Final Design Proposal (Section 6):
- Zero LLM usage for any numeric calculation, ratio, scaling, or guard.
- Uses finite Python Decimal (prec=28, ROUND_HALF_UP for display formatting)
  while preserving full unrounded Decimal strings in `unrounded_dec_str`.
- Guards against Div/0, non-positive denominators, cross-basis comparisons,
  stub/part-year annualisation, and unresolved source conflicts.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    CalculatedMetric,
    Deal,
    DocumentRecord,
    ExceptionRecord,
    ExposureSnapshot,
    ExtractedField,
    FieldOverride,
    InvestmentScenario,
)

# Wave 3 Unit 3C: metric exc_status values that represent a genuinely UNSUPPORTED calculation
# (Category 4). Missing-input / inapplicable states (MISSING_INPUT, UNAVAILABLE_MISSING_DENOMINATOR,
# INAPPLICABLE, BLOCKED_CONFLICT already carried as a Category-2 conflict) are deliberately excluded.
_CAT4_METRIC_TRIGGERS = frozenset(
    {
        "SELF_RECONCILE_MISMATCH",
        "UNSUPPORTED_NON_POSITIVE_BASE",
        "NON_COMPARABLE_PERIOD",
        "STUB_ANNUALISATION_BLOCKED",
    }
)

ONE_CRORE = Decimal("10000000")
HUNDRED = Decimal("100")


@dataclass(slots=True)
class EffectiveValue:
    field_id: str
    field_name: str
    value_text: str | None
    dec_val: Decimal | None
    unit: str
    period: str
    acct_basis: str
    val_status: str
    source_desc: str
    is_overridden: bool = False

    @property
    def is_usable_numeric(self) -> bool:
        return (
            self.dec_val is not None
            and self.val_status not in {"CONFLICTING", "MISSING_CRITICAL", "MISSING_NON_CRITICAL"}
        )

    @property
    def is_usable_text(self) -> bool:
        return (
            bool(self.value_text)
            and self.val_status not in {"CONFLICTING", "MISSING_CRITICAL", "MISSING_NON_CRITICAL"}
        )

    def lineage_dict(self) -> dict[str, Any]:
        return {
            "field_id": self.field_id,
            "field_name": self.field_name,
            "value": str(self.dec_val) if self.dec_val is not None else self.value_text,
            "unit": self.unit,
            "period": self.period,
            "acct_basis": self.acct_basis,
            "status": self.val_status,
            "source": self.source_desc,
            "overridden": self.is_overridden,
        }


def parse_decimal_safe(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    cleaned = str(raw).replace(",", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    if not m:
        return None
    try:
        return Decimal(m.group(0))
    except InvalidOperation:
        return None


def normalize_override_decimal(revised_value: str, revised_unit: str | None) -> tuple[Decimal | None, str]:
    """Normalize a reviewer override string + unit cleanly into standard engine unit."""
    unit = (revised_unit or "TEXT").upper().strip()
    dec = parse_decimal_safe(revised_value)
    if dec is None:
        return None, unit
    with localcontext() as ctx:
        ctx.prec = settings.DECIMAL_PRECISION
        if unit in {"INR_MILLION", "MILLION"}:
            return dec / Decimal("10"), "INR_CRORE"
        if unit in {"INR_LAKH", "LAKH"}:
            return dec / Decimal("100"), "INR_CRORE"
        if unit == "LAKH_SHARES":
            return dec * Decimal("100000"), "SHARES"
        if unit == "CRORE_SHARES":
            return dec * ONE_CRORE, "SHARES"
        if unit == "MILLION_SHARES":
            return dec * Decimal("1000000"), "SHARES"
    return dec, unit


def format_decimal_display(dec: Decimal, unit: str) -> str:
    """Round deterministically via ROUND_HALF_UP strictly for human display."""
    with localcontext() as ctx:
        ctx.prec = settings.DECIMAL_PRECISION
        ctx.rounding = ROUND_HALF_UP
        if unit == "SHARES":
            return f"{dec.quantize(Decimal('1')):,}"
        if unit in {"INR_CRORE", "INR", "PERCENT", "RATIO"}:
            return f"{dec.quantize(Decimal('0.01'))}"
    return str(dec)


def build_effective_field_map(
    db: Session,
    deal_id: str,
) -> tuple[dict[tuple[str, str], EffectiveValue], dict[str, list[EffectiveValue]]]:
    """Load extracted fields overlaid cleanly with latest reviewer overrides (preserving originals)."""
    docs = {
        d.doc_id: d
        for d in db.execute(select(DocumentRecord).where(DocumentRecord.deal_id == deal_id)).scalars().all()
    }
    fields = list(
        db.execute(select(ExtractedField).where(ExtractedField.deal_id == deal_id))
        .scalars()
        .all()
    )
    overrides = list(
        db.execute(
            select(FieldOverride)
            .where(FieldOverride.deal_id == deal_id)
            .order_by(FieldOverride.created_at.asc())
        )
        .scalars()
        .all()
    )
    latest_override_by_field_id: dict[str, FieldOverride] = {}
    for ov in overrides:
        latest_override_by_field_id[ov.field_id] = ov

    by_key: dict[tuple[str, str], EffectiveValue] = {}
    by_name: dict[str, list[EffectiveValue]] = {}

    for f in fields:
        doc = docs.get(f.doc_id) if f.doc_id else None
        src = (
            f"{doc.file_name} (p.{f.pdf_page_index})"
            if doc and f.pdf_page_index
            else ("UNAVAILABLE" if not doc else doc.file_name)
        )
        ov = latest_override_by_field_id.get(f.field_id)
        if ov is not None:
            norm_dec, norm_u = normalize_override_decimal(ov.revised_value, ov.revised_unit or f.norm_unit)
            if ov.normalized_revised_dec is not None:
                try:
                    norm_dec = Decimal(ov.normalized_revised_dec)
                except InvalidOperation:
                    pass
            ev = EffectiveValue(
                field_id=f.field_id,
                field_name=f.field_name,
                value_text=ov.revised_value,
                dec_val=norm_dec,
                unit=norm_u,
                period=f.period,
                acct_basis=f.acct_basis,
                val_status="OVERRIDDEN",
                source_desc=f"Override by {ov.user_id} ({ov.selected_src or src})",
                is_overridden=True,
            )
        else:
            dec_v = parse_decimal_safe(f.norm_dec) if f.norm_dec is not None else parse_decimal_safe(f.raw_value)
            ev = EffectiveValue(
                field_id=f.field_id,
                field_name=f.field_name,
                value_text=f.raw_value,
                dec_val=dec_v,
                unit=f.norm_unit or f.raw_unit or "TEXT",
                period=f.period,
                acct_basis=f.acct_basis,
                val_status=f.val_status,
                source_desc=src,
                is_overridden=False,
            )
        by_key[(f.field_name, f.period)] = ev
        by_name.setdefault(f.field_name, []).append(ev)

    return by_key, by_name


def _pick_single(
    by_name: dict[str, list[EffectiveValue]],
    field_name: str,
    preferred_period: str | None = None,
) -> EffectiveValue | None:
    candidates = by_name.get(field_name, [])
    if not candidates:
        return None
    if preferred_period:
        for c in candidates:
            if c.period == preferred_period:
                return c
    # Prefer overridden or valid extracted over missing
    for c in candidates:
        if c.val_status == "OVERRIDDEN":
            return c
    for c in candidates:
        if c.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}:
            return c
    return candidates[0]


def _pick_latest_fy_series(
    by_name: dict[str, list[EffectiveValue]],
    field_name: str,
) -> list[EffectiveValue]:
    """Return full-FY observations ordered chronologically (e.g., FY24, FY25, FY26)."""
    cands = by_name.get(field_name, [])
    fy_items: list[tuple[int, EffectiveValue]] = []
    for c in cands:
        if c.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}:
            continue
        m = re.fullmatch(r"FY(\d{2,4})", c.period.upper())
        if m:
            yr = int(m.group(1))
            if yr < 100:
                yr += 2000
            fy_items.append((yr, c))
    fy_items.sort(key=lambda x: x[0])
    return [x[1] for x in fy_items]


def _pick_stub_periods(by_name: dict[str, list[EffectiveValue]], field_name: str) -> list[EffectiveValue]:
    cands = by_name.get(field_name, [])
    return [
        c
        for c in cands
        if re.match(r"^(?:9M|6M|3M|Q[1-4])FY\d{2,4}$", c.period.upper())
        and c.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}
    ]


def _guard_binary(
    metric_code: str,
    formula: str,
    a: EffectiveValue | None,
    b: EffectiveValue | None,
    unit: str,
    period: str,
    excel_cell: str,
    compute_fn,
    *,
    scenario_id: str | None = None,
    require_b_positive: bool = False,
    formula_variant: str = "BANK_STANDARD",
    stub_flag: bool = False,
) -> dict[str, Any]:
    lineage: dict[str, Any] = {}
    if a:
        lineage[a.field_name] = a.lineage_dict()
    if b:
        lineage[b.field_name] = b.lineage_dict()

    for label, item in (("primary", a), ("secondary", b)):
        if item is None or item.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}:
            return {
                "metric_code": metric_code,
                "scenario_id": scenario_id,
                "formula": formula,
                "formula_variant": formula_variant,
                "input_lineage": lineage,
                "unrounded_dec_str": None,
                "rounded_display_str": f"N/A — Missing {label} input",
                "unit": unit,
                "period": period,
                "stub_flag": stub_flag,
                "excel_cell": excel_cell,
                "exc_status": "MISSING_INPUT",
            }
        if item.val_status == "CONFLICTING":
            return {
                "metric_code": metric_code,
                "scenario_id": scenario_id,
                "formula": formula,
                "formula_variant": formula_variant,
                "input_lineage": lineage,
                "unrounded_dec_str": None,
                "rounded_display_str": f"N/A — Conflicting {item.field_name} (requires override)",
                "unit": unit,
                "period": period,
                "stub_flag": stub_flag,
                "excel_cell": excel_cell,
                "exc_status": "BLOCKED_CONFLICT",
            }
        if item.dec_val is None:
            return {
                "metric_code": metric_code,
                "scenario_id": scenario_id,
                "formula": formula,
                "formula_variant": formula_variant,
                "input_lineage": lineage,
                "unrounded_dec_str": None,
                "rounded_display_str": f"N/A — Non-numeric {item.field_name}",
                "unit": unit,
                "period": period,
                "stub_flag": stub_flag,
                "excel_cell": excel_cell,
                "exc_status": "UNPARSEABLE_INPUT",
            }

    assert a is not None and b is not None
    assert a.dec_val is not None and b.dec_val is not None

    if require_b_positive and b.dec_val <= Decimal("0"):
        return {
            "metric_code": metric_code,
            "scenario_id": scenario_id,
            "formula": formula,
            "formula_variant": formula_variant,
            "input_lineage": lineage,
            "unrounded_dec_str": None,
            "rounded_display_str": f"N/A — Non-positive denominator ({b.field_name}={b.dec_val})",
            "unit": unit,
            "period": period,
            "stub_flag": stub_flag,
            "excel_cell": excel_cell,
            "exc_status": "UNSUPPORTED_NON_POSITIVE_BASE",
        }

    with localcontext() as ctx:
        ctx.prec = settings.DECIMAL_PRECISION
        val_dec: Decimal = compute_fn(a.dec_val, b.dec_val)

    return {
        "metric_code": metric_code,
        "scenario_id": scenario_id,
        "formula": formula,
        "formula_variant": formula_variant,
        "input_lineage": lineage,
        "unrounded_dec_str": str(val_dec),
        "rounded_display_str": format_decimal_display(val_dec, unit),
        "unit": unit,
        "period": period,
        "stub_flag": stub_flag,
        "excel_cell": excel_cell,
        "exc_status": "OK",
    }


# ---------------------------------------------------------------------------
# Wave 3 Unit 3A: EPS weighted-average denominator/basis guard, Fixed-₹ Fresh
# Issue, and conditional Price Sensitivity. Engine-only metrics (no workbook
# cell) so they add no Excel parity dependency and emit no ExceptionRecords.
# ---------------------------------------------------------------------------

_ENGINE_ONLY_CELL = "Engine Check (No Workbook Cell)"


def _eps_unavailable(code: str, period: str, lineage: dict[str, Any], reason: str) -> dict[str, Any]:
    return {
        "metric_code": code,
        "scenario_id": None,
        "formula": "(PAT_INR_crore * 1e7) / weighted_avg_shares  [Basic EPS reconciliation]",
        "formula_variant": "EPS_BASIS_WEIGHTED_AVG_RECONCILIATION",
        "input_lineage": {**lineage, "unavailable_reason": reason},
        "unrounded_dec_str": None,
        "rounded_display_str": f"[DATA UNAVAILABLE — {reason}]",
        "unit": "INR",
        "period": period,
        "stub_flag": False,
        "excel_cell": _ENGINE_ONLY_CELL,
        "exc_status": "UNAVAILABLE_MISSING_DENOMINATOR",
    }


def _eps_rows_with_basis(db: Session, deal_id: str) -> list[dict[str, Any]]:
    """Read EPS ExtractedField rows directly (carrying eps_basis, which the effective-field map
    collapses). Overridden EPS is a documented edge case not handled here."""
    rows = db.execute(
        select(ExtractedField).where(
            ExtractedField.deal_id == deal_id,
            ExtractedField.field_name == "eps_basic_or_diluted",
        )
    ).scalars().all()
    out: list[dict[str, Any]] = []
    for r in rows:
        if r.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "CONFLICTING"}:
            continue
        out.append(
            {
                "field_id": r.field_id,
                "dec": parse_decimal_safe(r.norm_dec if r.norm_dec is not None else r.raw_value),
                "basis": (r.eps_basis or "UNKNOWN"),
                "period": r.period,
                "acct_basis": r.acct_basis,
                "raw": r.raw_value,
                "doc_id": r.doc_id,
            }
        )
    return out


def _period_compatible(a: str, b: str) -> bool:
    a_u, b_u = a.upper(), b.upper()
    if a_u == b_u:
        return True
    # A generic (non-FY) period is treated as issuer-wide and compatible with an FY figure.
    generic = {"IPO_OFFER", "NOT_APPLICABLE"}
    return a_u in generic or b_u in generic


def _basis_compatible(a: str, b: str) -> bool:
    if a == "NOT_APPLICABLE" or b == "NOT_APPLICABLE":
        return True
    return a == b


def _compute_eps_reconciliation(
    db: Session, deal: Deal, by_name: dict[str, list[EffectiveValue]], pat_fys: list[EffectiveValue]
) -> list[dict[str, Any]]:
    """EPS reconciliation with strict weighted-average denominator & basis guards.

    Basic EPS is reconciled ONLY against `weighted_avg_shares` (never pre/post-issue shares) for a
    compatible period & accounting basis, and against a compatible PAT. Diluted/Unknown EPS yields
    UNAVAILABLE (no diluted weighted-average shares input is defined in the proposal/catalog — a
    documented ambiguity, OQ pending). Missing/incompatible inputs -> UNAVAILABLE_MISSING_DENOMINATOR;
    a true divergence -> SELF_RECONCILE_MISMATCH.
    """
    results: list[dict[str, Any]] = []
    wavg = _pick_single(by_name, "weighted_avg_shares")
    for er in _eps_rows_with_basis(db, deal.deal_id):
        basis, period, acct = er["basis"], er["period"], er["acct_basis"]
        code = f"eps_reconcile_{basis.lower()}_{period.lower()}"
        lineage: dict[str, Any] = {
            "extracted_eps": er["raw"],
            "eps_basis": basis,
            "period": period,
            "acct_basis": acct,
            "eps_field_id": er["field_id"],
        }
        if basis != "BASIC":
            results.append(
                _eps_unavailable(
                    code, period, lineage,
                    "no compatible weighted-average denominator for this EPS basis "
                    "(Basic reconciles against weighted_avg_shares; a diluted weighted-average shares "
                    "input is not defined in the catalog — deferred, OQ/Day-1)",
                )
            )
            continue
        if er["dec"] is None:
            results.append(_eps_unavailable(code, period, lineage, "extracted Basic EPS value is not numeric"))
            continue
        if not (wavg and wavg.is_usable_numeric and wavg.dec_val and wavg.dec_val > 0):
            results.append(
                _eps_unavailable(
                    code, period, lineage,
                    "weighted-average shares denominator absent/non-positive; never substituting "
                    "pre/post-issue shares",
                )
            )
            continue
        if not _period_compatible(wavg.period, period):
            results.append(
                _eps_unavailable(code, period, lineage, f"weighted-average shares period {wavg.period} != EPS period {period}")
            )
            continue
        pat_match = next(
            (p for p in pat_fys if p.is_usable_numeric and _period_compatible(p.period, period) and _basis_compatible(p.acct_basis, acct)),
            None,
        )
        if pat_match is None or pat_match.dec_val is None:
            results.append(_eps_unavailable(code, period, lineage, "no comparable PAT (matching period/basis) to reconcile Basic EPS"))
            continue
        with localcontext() as ctx:
            ctx.prec = settings.DECIMAL_PRECISION
            computed = (pat_match.dec_val * ONE_CRORE) / wavg.dec_val  # PAT crore -> INR, / shares -> INR/share
            extracted = er["dec"]
            denom = max(abs(extracted), Decimal("1e-9"))
            diff_pct = (abs(computed - extracted) / denom) * HUNDRED
        tol_pct = Decimal(str(settings.RATIO_COMPARISON_TOLERANCE_PCT))
        status = "OK" if diff_pct <= tol_pct else "SELF_RECONCILE_MISMATCH"
        lineage.update(
            {
                "pat": pat_match.lineage_dict(),
                "weighted_avg_shares": wavg.lineage_dict(),
                "computed_eps_inr": str(computed),
                "diff_pct_vs_extracted": str(diff_pct),
                "tolerance_pct": str(tol_pct),
            }
        )
        results.append(
            {
                "metric_code": code,
                "scenario_id": None,
                "formula": "(PAT_INR_crore * 1e7) / weighted_avg_shares  [Basic EPS reconciliation]",
                "formula_variant": "EPS_BASIS_WEIGHTED_AVG_RECONCILIATION",
                "input_lineage": lineage,
                "unrounded_dec_str": str(computed),
                "rounded_display_str": format_decimal_display(computed, "INR"),
                "unit": "INR",
                "period": period,
                "stub_flag": False,
                "excel_cell": _ENGINE_ONLY_CELL,
                "exc_status": status,
            }
        )
    return results


def _compute_fixed_rupee_and_price_sensitivity(
    by_name: dict[str, list[EffectiveValue]],
    pre_shares: EffectiveValue | None,
    floor_px: EffectiveValue | None,
    cap_px: EffectiveValue | None,
) -> list[dict[str, Any]]:
    """Fixed-₹ Fresh Issue (share count varies with price) + conditional Price Sensitivity.

    Only applies to a fixed-rupee issue, i.e. when `fresh_issue_amount_inr` is present. For a
    share-count issue (amount absent) nothing is emitted (the existing fresh_issue_shares path
    governs). fresh_shares(price) = fresh_issue_amount_inr(INR) / price. Price Sensitivity is produced
    only when floor < cap and pre-issue shares exist; otherwise an explicit INAPPLICABLE/MISSING_INPUT
    marker is emitted (never a fabricated number, never a silent zero).
    """
    results: list[dict[str, Any]] = []
    amt = _pick_single(by_name, "fresh_issue_amount_inr")
    if not (amt and amt.is_usable_numeric and amt.dec_val and amt.dec_val > 0):
        return results  # not a fixed-rupee issue -> inapplicable, emit nothing

    with localcontext() as ctx:
        ctx.prec = settings.DECIMAL_PRECISION
        amt_inr = amt.dec_val * ONE_CRORE  # fresh_issue_amount_inr is extracted in INR_CRORE

    def _fresh_at(px_ev: EffectiveValue | None, tag: str, cell_hint: str) -> dict[str, Any]:
        base = {
            "metric_code": f"fixed_rupee_fresh_shares_at_{tag}",
            "scenario_id": None,
            "formula": f"fresh_issue_amount_inr / {tag}_price  [fixed-rupee fresh issue -> shares vary with price]",
            "formula_variant": "FIXED_RUPEE_FRESH_ISSUE",
            "unit": "SHARES",
            "period": "IPO_OFFER",
            "stub_flag": False,
            "excel_cell": _ENGINE_ONLY_CELL,
        }
        if not (px_ev and px_ev.is_usable_numeric and px_ev.dec_val and px_ev.dec_val > 0):
            return {
                **base,
                "input_lineage": {"fresh_issue_amount_inr": amt.lineage_dict(), f"{tag}_price": None},
                "unrounded_dec_str": None,
                "rounded_display_str": f"[REVIEW — {tag} price missing/non-positive]",
                "exc_status": "MISSING_INPUT",
            }
        with localcontext() as ctx:
            ctx.prec = settings.DECIMAL_PRECISION
            shares = amt_inr / px_ev.dec_val
        return {
            **base,
            "input_lineage": {"fresh_issue_amount_inr": amt.lineage_dict(), f"{tag}_price": px_ev.lineage_dict()},
            "unrounded_dec_str": str(shares),
            "rounded_display_str": format_decimal_display(shares, "SHARES"),
            "exc_status": "OK",
        }

    results.append(_fresh_at(floor_px, "floor", "floor"))
    results.append(_fresh_at(cap_px, "cap", "cap"))

    # Conditional Price Sensitivity: only when the band is a genuine floor<cap range with pre-shares.
    ps = {
        "metric_code": "price_sensitivity_post_shares_floor_vs_cap",
        "scenario_id": None,
        "formula": "pre_issue_shares + (fresh_issue_amount_inr / price) evaluated at floor vs cap",
        "formula_variant": "CONDITIONAL_PRICE_SENSITIVITY",
        "unit": "SHARES",
        "period": "IPO_OFFER",
        "stub_flag": False,
        "excel_cell": _ENGINE_ONLY_CELL,
    }
    floor_ok = floor_px and floor_px.is_usable_numeric and floor_px.dec_val and floor_px.dec_val > 0
    cap_ok = cap_px and cap_px.is_usable_numeric and cap_px.dec_val and cap_px.dec_val > 0
    if not (floor_ok and cap_ok) or floor_px.dec_val >= cap_px.dec_val:  # type: ignore[union-attr]
        results.append(
            {
                **ps,
                "input_lineage": {
                    "floor_price": floor_px.lineage_dict() if floor_ok else None,
                    "cap_price": cap_px.lineage_dict() if cap_ok else None,
                },
                "unrounded_dec_str": None,
                "rounded_display_str": "[N/A — price band is not a genuine floor<cap range]",
                "exc_status": "INAPPLICABLE",
            }
        )
        return results
    if not (pre_shares and pre_shares.is_usable_numeric and pre_shares.dec_val is not None):
        results.append(
            {
                **ps,
                "input_lineage": {"floor_price": floor_px.lineage_dict(), "cap_price": cap_px.lineage_dict()},  # type: ignore[union-attr]
                "unrounded_dec_str": None,
                "rounded_display_str": "[REVIEW — pre-issue shares missing]",
                "exc_status": "MISSING_INPUT",
            }
        )
        return results
    with localcontext() as ctx:
        ctx.prec = settings.DECIMAL_PRECISION
        fresh_floor = amt_inr / floor_px.dec_val  # type: ignore[union-attr]
        fresh_cap = amt_inr / cap_px.dec_val  # type: ignore[union-attr]
        post_floor = pre_shares.dec_val + fresh_floor
        post_cap = pre_shares.dec_val + fresh_cap
        share_swing = post_floor - post_cap  # lower price (floor) -> more fresh shares
    results.append(
        {
            **ps,
            "input_lineage": {
                "fresh_issue_amount_inr": amt.lineage_dict(),
                "pre_issue_shares": pre_shares.lineage_dict(),
                "floor_price": floor_px.lineage_dict(),  # type: ignore[union-attr]
                "cap_price": cap_px.lineage_dict(),  # type: ignore[union-attr]
                "post_issue_shares_at_floor": str(post_floor),
                "post_issue_shares_at_cap": str(post_cap),
            },
            "unrounded_dec_str": str(share_swing),
            "rounded_display_str": (
                f"{format_decimal_display(post_floor, 'SHARES')} (floor) vs "
                f"{format_decimal_display(post_cap, 'SHARES')} (cap)"
            ),
            "exc_status": "OK",
        }
    )
    return results


def compute_and_store_financial_metrics(
    db: Session,
    deal: Deal,
    scenario: InvestmentScenario | None = None,
) -> list[CalculatedMetric]:
    """Deterministically compute and persist Phase 3 `CalculatedMetric` records."""
    _by_key, by_name = build_effective_field_map(db, deal.deal_id)
    results: list[dict[str, Any]] = []

    total_offer = _pick_single(by_name, "total_offer_shares")
    fresh_shares = _pick_single(by_name, "fresh_issue_shares")
    ofs_shares = _pick_single(by_name, "ofs_shares")
    pre_shares = _pick_single(by_name, "pre_post_issue_share_count")
    post_shares = _pick_single(by_name, "post_issue_total_shares")
    floor_px = _pick_single(by_name, "price_band_floor")
    cap_px = _pick_single(by_name, "price_band_cap")
    eps = _pick_single(by_name, "eps_basic_or_diluted")

    # 1. Offer Sizing & Post-Issue Market Cap (Floor & Cap)
    results.append(
        _guard_binary(
            "issue_size_floor_cr",
            '=IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C10)),C7<=0,C10<=0),"N/A - Missing Share/Floor",(C7*C10)/10000000)',
            total_offer,
            floor_px,
            "INR_CRORE",
            "IPO_OFFER",
            "01_Offer_Summary!C13",
            lambda s, p: (s * p) / ONE_CRORE,
        )
    )
    results.append(
        _guard_binary(
            "issue_size_cap_cr",
            '=IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C11)),C7<=0,C11<=0),"N/A - Missing Share/Cap",(C7*C11)/10000000)',
            total_offer,
            cap_px,
            "INR_CRORE",
            "IPO_OFFER",
            "01_Offer_Summary!C14",
            lambda s, p: (s * p) / ONE_CRORE,
        )
    )
    results.append(
        _guard_binary(
            "post_issue_mcap_floor_cr",
            '=IF(OR(NOT(ISNUMBER(C6)),NOT(ISNUMBER(C8)),C6<=0,C8<=0),"N/A - Missing Post-Shares/Floor",(C6*C8)/10000000)',
            post_shares,
            floor_px,
            "INR_CRORE",
            "IPO_OFFER",
            "02_Valuation_&_Peers!C10",
            lambda s, p: (s * p) / ONE_CRORE,
        )
    )
    results.append(
        _guard_binary(
            "post_issue_mcap_cap_cr",
            '=IF(OR(NOT(ISNUMBER(C6)),NOT(ISNUMBER(C9)),C6<=0,C9<=0),"N/A - Missing Post-Shares/Cap",(C6*C9)/10000000)',
            post_shares,
            cap_px,
            "INR_CRORE",
            "IPO_OFFER",
            "02_Valuation_&_Peers!C11",
            lambda s, p: (s * p) / ONE_CRORE,
        )
    )

    # 2. Implied P/E Multiples (Floor & Cap) with non-positive EPS guard
    results.append(
        _guard_binary(
            "implied_pe_floor",
            '=IF(OR(NOT(ISNUMBER(C8)),NOT(ISNUMBER(C7)),C8<=0,C7<=0),"N/A - Non-positive EPS/Price",C8/C7)',
            floor_px,
            eps,
            "RATIO",
            "IPO_OFFER",
            "02_Valuation_&_Peers!C12",
            lambda p, e: p / e,
            require_b_positive=True,
        )
    )
    results.append(
        _guard_binary(
            "implied_pe_cap",
            '=IF(OR(NOT(ISNUMBER(C9)),NOT(ISNUMBER(C7)),C9<=0,C7<=0),"N/A - Non-positive EPS/Price",C9/C7)',
            cap_px,
            eps,
            "RATIO",
            "IPO_OFFER",
            "02_Valuation_&_Peers!C13",
            lambda p, e: p / e,
            require_b_positive=True,
        )
    )

    # 3. Free Float % Proxy (Offer Shares / Post-Issue Shares * 100)
    results.append(
        _guard_binary(
            "post_issue_free_float_pct",
            "=IF(OR(NOT(ISNUMBER('01_Offer_Summary'!C7)),NOT(ISNUMBER('02_Valuation_&_Peers'!C6)),'02_Valuation_&_Peers'!C6<=0),\"N/A - Missing Shares\",('01_Offer_Summary'!C7/'02_Valuation_&_Peers'!C6)*100)",
            total_offer,
            post_shares,
            "PERCENT",
            "IPO_OFFER",
            "07_Policy_Compliance!E9",
            lambda offer, post: (offer / post) * HUNDRED,
            require_b_positive=True,
            formula_variant="OFFER_SHARES_PROXY_PENDING_LOCKIN_RULE",
        )
    )

    # 4. Self-Reconciliation Identity Checks (Offer Shares Sum & Pre+Fresh = Post)
    if (
        fresh_shares and fresh_shares.is_usable_numeric
        and ofs_shares and ofs_shares.is_usable_numeric
        and total_offer and total_offer.is_usable_numeric
    ):
        assert fresh_shares.dec_val is not None and ofs_shares.dec_val is not None and total_offer.dec_val is not None
        diff = (fresh_shares.dec_val + ofs_shares.dec_val) - total_offer.dec_val
        results.append(
            {
                "metric_code": "self_reconcile_offer_shares_delta",
                "scenario_id": None,
                "formula": '=IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C8)),NOT(ISNUMBER(C9))),"N/A - Missing Offer Split",(C8+C9)-C7)',
                "formula_variant": "SELF_RECONCILIATION",
                "input_lineage": {
                    "fresh_issue_shares": fresh_shares.lineage_dict(),
                    "ofs_shares": ofs_shares.lineage_dict(),
                    "total_offer_shares": total_offer.lineage_dict(),
                },
                "unrounded_dec_str": str(diff),
                "rounded_display_str": format_decimal_display(diff, "SHARES"),
                "unit": "SHARES",
                "period": "IPO_OFFER",
                "stub_flag": False,
                "excel_cell": "01_Offer_Summary!C15",
                "exc_status": "OK" if diff == Decimal("0") else "SELF_RECONCILE_MISMATCH",
            }
        )

    if (
        pre_shares and pre_shares.is_usable_numeric
        and fresh_shares and fresh_shares.is_usable_numeric
        and post_shares and post_shares.is_usable_numeric
    ):
        assert pre_shares.dec_val is not None and fresh_shares.dec_val is not None and post_shares.dec_val is not None
        post_delta = (pre_shares.dec_val + fresh_shares.dec_val) - post_shares.dec_val
        results.append(
            {
                "metric_code": "self_reconcile_post_shares_delta",
                "scenario_id": None,
                "formula": "(pre_issue_shares + fresh_issue_shares) - post_issue_total_shares",
                "formula_variant": "SELF_RECONCILIATION",
                "input_lineage": {
                    "pre_issue_shares": pre_shares.lineage_dict(),
                    "fresh_issue_shares": fresh_shares.lineage_dict(),
                    "post_issue_total_shares": post_shares.lineage_dict(),
                },
                "unrounded_dec_str": str(post_delta),
                "rounded_display_str": format_decimal_display(post_delta, "SHARES"),
                "unit": "SHARES",
                "period": "IPO_OFFER",
                "stub_flag": False,
                "excel_cell": "Engine Check (No Workbook Cell)",
                "exc_status": "OK" if post_delta == Decimal("0") else "SELF_RECONCILE_MISMATCH",
            }
        )

    # 5. Financial KPI Margins, RoNW Self-Reconciliation & Basis-Guarded Growth
    rev_fys = _pick_latest_fy_series(by_name, "revenue_from_operations")
    ebitda_fys = _pick_latest_fy_series(by_name, "ebitda")
    pat_fys = _pick_latest_fy_series(by_name, "pat")
    nw_fys = _pick_latest_fy_series(by_name, "net_worth")
    debt_fys = _pick_latest_fy_series(by_name, "total_debt")

    if rev_fys and ebitda_fys:
        latest_rev = rev_fys[-1]
        latest_eb = next((e for e in ebitda_fys if e.period == latest_rev.period), ebitda_fys[-1])
        results.append(
            _guard_binary(
                "ebitda_margin_latest_pct",
                '=IF(OR(NOT(ISNUMBER(E7)),NOT(ISNUMBER(E8)),E7<=0),"N/A - Zero/Missing Rev",(E8/E7)*100)',
                latest_eb,
                latest_rev,
                "PERCENT",
                latest_rev.period,
                "03_Restated_Financials!E13",
                lambda eb, rev: (eb / rev) * HUNDRED,
                require_b_positive=True,
            )
        )

    if rev_fys and pat_fys:
        latest_rev = rev_fys[-1]
        latest_pat = next((p for p in pat_fys if p.period == latest_rev.period), pat_fys[-1])
        results.append(
            _guard_binary(
                "pat_margin_latest_pct",
                '=IF(OR(NOT(ISNUMBER(E7)),NOT(ISNUMBER(E9)),E7<=0),"N/A - Zero/Missing Rev",(E9/E7)*100)',
                latest_pat,
                latest_rev,
                "PERCENT",
                latest_rev.period,
                "03_Restated_Financials!E14",
                lambda pat, rev: (pat / rev) * HUNDRED,
                require_b_positive=True,
            )
        )

    if pat_fys and nw_fys:
        latest_pat = pat_fys[-1]
        latest_nw = next((n for n in nw_fys if n.period == latest_pat.period), nw_fys[-1])
        ronw_res = _guard_binary(
            "reconciled_ronw_pct",
            '=IF(OR(NOT(ISNUMBER(E10)),NOT(ISNUMBER(E9)),E10<=0),"N/A - Non-positive Net Worth",(E9/E10)*100)',
            latest_pat,
            latest_nw,
            "PERCENT",
            latest_pat.period,
            "03_Restated_Financials!E15",
            lambda pat, nw: (pat / nw) * HUNDRED,
            require_b_positive=True,
            formula_variant="SELF_RECONCILIATION",
        )
        extracted_ronw = _pick_single(by_name, "roe_ronw_pct")
        if ronw_res["exc_status"] == "OK" and extracted_ronw and extracted_ronw.is_usable_numeric:
            assert extracted_ronw.dec_val is not None
            comp_ronw = Decimal(ronw_res["unrounded_dec_str"])
            if abs(comp_ronw - extracted_ronw.dec_val) > Decimal("0.50"):
                ronw_res["exc_status"] = "SELF_RECONCILE_MISMATCH"
        results.append(ronw_res)

    if debt_fys and nw_fys:
        latest_debt = debt_fys[-1]
        latest_nw = next((n for n in nw_fys if n.period == latest_debt.period), nw_fys[-1])
        results.append(
            _guard_binary(
                "reconciled_debt_to_equity",
                "total_debt / net_worth",
                latest_debt,
                latest_nw,
                "RATIO",
                latest_debt.period,
                "Engine Check (No Workbook Cell)",
                lambda dt, nw: dt / nw,
                require_b_positive=True,
                formula_variant="SELF_RECONCILIATION",
            )
        )

    # YoY Revenue Growth (strict basis check: block Standalone vs Consolidated mix)
    if len(rev_fys) >= 2:
        prev_rev, curr_rev = rev_fys[-2], rev_fys[-1]
        if (
            prev_rev.acct_basis != curr_rev.acct_basis
            and prev_rev.acct_basis != "NOT_APPLICABLE"
            and curr_rev.acct_basis != "NOT_APPLICABLE"
        ):
            results.append(
                {
                    "metric_code": f"revenue_yoy_growth_{curr_rev.period.lower()}_pct",
                    "scenario_id": None,
                    "formula": f"((Revenue_{curr_rev.period} / Revenue_{prev_rev.period}) - 1) * 100",
                    "formula_variant": "NON_COMPARABLE_PERIOD",
                    "input_lineage": {"prior": prev_rev.lineage_dict(), "current": curr_rev.lineage_dict()},
                    "unrounded_dec_str": None,
                    "rounded_display_str": (
                        f"N/A — Cross-basis mismatch ({prev_rev.acct_basis} vs {curr_rev.acct_basis})"
                    ),
                    "unit": "PERCENT",
                    "period": f"{prev_rev.period}_TO_{curr_rev.period}",
                    "stub_flag": False,
                    "excel_cell": "03_Restated_Financials!E16",
                    "exc_status": "NON_COMPARABLE_PERIOD",
                }
            )
        else:
            results.append(
                _guard_binary(
                    f"revenue_yoy_growth_{curr_rev.period.lower()}_pct",
                    '=IF(OR(D6<>E6,D6="NOT_APPLICABLE",NOT(ISNUMBER(D7)),NOT(ISNUMBER(E7)),D7<=0),"N/A - Cross-basis/Zero Base",((E7/D7)-1)*100)',
                    curr_rev,
                    prev_rev,
                    "PERCENT",
                    f"{prev_rev.period}_TO_{curr_rev.period}",
                    "03_Restated_Financials!E16",
                    lambda curr, prev: ((curr / prev) - Decimal("1")) * HUNDRED,
                    require_b_positive=True,
                )
            )

    # Guard against silent stub annualisation if stub/part-year financials exist
    stub_revs = _pick_stub_periods(by_name, "revenue_from_operations")
    for stub in stub_revs:
        results.append(
            {
                "metric_code": f"stub_annualised_revenue_guard_{stub.period.lower()}",
                "scenario_id": None,
                "formula": "Zero silent annualisation without explicit Sample/RHP annualisation rule",
                "formula_variant": "STUB_ANNUALISATION_BLOCKED",
                "input_lineage": {stub.field_name: stub.lineage_dict()},
                "unrounded_dec_str": None,
                "rounded_display_str": f"N/A — {stub.period} stub period (no silent annualisation)",
                "unit": "INR_CRORE",
                "period": stub.period,
                "stub_flag": True,
                "excel_cell": "Engine Guard (No Workbook Cell)",
                "exc_status": "STUB_ANNUALISATION_BLOCKED",
            }
        )

    # 5b. Wave 3 Unit 3A: EPS weighted-average/basis guard, Fixed-₹ Fresh Issue, Price Sensitivity
    results.extend(_compute_eps_reconciliation(db, deal, by_name, pat_fys))
    results.extend(_compute_fixed_rupee_and_price_sensitivity(by_name, pre_shares, floor_px, cap_px))

    # 6. Active Scenario Ticket, Holding %, Exposure & Stop-Loss Calculations
    if scenario is not None:
        exp_snap = (
            db.execute(
                select(ExposureSnapshot)
                .where(ExposureSnapshot.deal_id == deal.deal_id)
                .order_by(ExposureSnapshot.as_of_date.desc())
            )
            .scalars()
            .first()
        )
        prop_shares = parse_decimal_safe(scenario.proposed_shares_calc)
        prop_allot_cr = parse_decimal_safe(scenario.proposed_allotment_cr)
        sc_price = parse_decimal_safe(scenario.assumed_price_inr)

        if prop_allot_cr is not None:
            results.append(
                {
                    "metric_code": "scenario_proposed_allotment_cr",
                    "scenario_id": scenario.scenario_id,
                    "formula": "(proposed_shares * assumed_price_inr) / 10000000",
                    "formula_variant": f"SCENARIO_v{scenario.scenario_ver}",
                    "input_lineage": {
                        "scenario_id": scenario.scenario_id,
                        "input_mode": scenario.input_mode,
                        "lots_or_shares": scenario.lots_or_shares,
                        "assumed_price_inr": scenario.assumed_price_inr,
                        "proposed_shares": str(prop_shares) if prop_shares is not None else None,
                    },
                    "unrounded_dec_str": str(prop_allot_cr),
                    "rounded_display_str": format_decimal_display(prop_allot_cr, "INR_CRORE"),
                    "unit": "INR_CRORE",
                    "period": "IPO_OFFER",
                    "stub_flag": False,
                    "excel_cell": "06_Anchor_&_Exposure!C14",
                    "exc_status": "OK",
                }
            )

        if sc_price is not None:
            with localcontext() as ctx:
                ctx.prec = settings.DECIMAL_PRECISION
                stop_loss_px = sc_price * Decimal("0.95")
            results.append(
                {
                    "metric_code": "scenario_stop_loss_trigger_inr",
                    "scenario_id": scenario.scenario_id,
                    "formula": "assumed_price_inr * 0.95 (5% below acquisition price)",
                    "formula_variant": "STAGE_B_POST_LISTING_PROPOSED",
                    "input_lineage": {"assumed_price_inr": scenario.assumed_price_inr},
                    "unrounded_dec_str": str(stop_loss_px),
                    "rounded_display_str": format_decimal_display(stop_loss_px, "INR"),
                    "unit": "INR",
                    "period": "POST_LISTING",
                    "stub_flag": False,
                    "excel_cell": "06_Anchor_&_Exposure!C15",
                    "exc_status": "OK",
                }
            )

        if prop_shares is not None and post_shares and post_shares.is_usable_numeric and post_shares.dec_val and post_shares.dec_val > 0:
            # Unit 3B anti-silent-zero: a MISSING ExposureSnapshot (or a snapshot without a parseable
            # existing_shares) yields MISSING_INPUT — it is NEVER substituted with Decimal("0"). An
            # explicitly recorded existing_shares (including "0") from a present snapshot computes normally.
            existing_sh = parse_decimal_safe(exp_snap.existing_shares) if exp_snap else None
            if exp_snap is None or existing_sh is None:
                reason = (
                    "exposure snapshot absent" if exp_snap is None else "existing_shares missing in snapshot"
                )
                results.append(
                    {
                        "metric_code": "scenario_bank_holding_pct",
                        "scenario_id": scenario.scenario_id,
                        "formula": "((existing_shares + proposed_shares) / post_issue_total_shares) * 100",
                        "formula_variant": "PROPOSED_PC05_PENDING_VERIFICATION",
                        "input_lineage": {
                            "existing_shares": f"[DATA UNAVAILABLE — {reason}]",
                            "proposed_shares": str(prop_shares),
                            "post_issue_total_shares": post_shares.lineage_dict(),
                        },
                        "unrounded_dec_str": None,
                        "rounded_display_str": "[DATA UNAVAILABLE]",
                        "unit": "PERCENT",
                        "period": "IPO_OFFER",
                        "stub_flag": False,
                        "excel_cell": "07_Policy_Compliance!E10",
                        "exc_status": "MISSING_INPUT",
                    }
                )
            else:
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    holding_pct = ((existing_sh + prop_shares) / post_shares.dec_val) * HUNDRED
                results.append(
                    {
                        "metric_code": "scenario_bank_holding_pct",
                        "scenario_id": scenario.scenario_id,
                        "formula": "((existing_shares + proposed_shares) / post_issue_total_shares) * 100",
                        "formula_variant": "PROPOSED_PC05_PENDING_VERIFICATION",
                        "input_lineage": {
                            "existing_shares": str(existing_sh),
                            "proposed_shares": str(prop_shares),
                            "post_issue_total_shares": post_shares.lineage_dict(),
                        },
                        "unrounded_dec_str": str(holding_pct),
                        "rounded_display_str": format_decimal_display(holding_pct, "PERCENT"),
                        "unit": "PERCENT",
                        "period": "IPO_OFFER",
                        "stub_flag": False,
                        "excel_cell": "07_Policy_Compliance!E10",
                        "exc_status": "OK",
                    }
                )

        if exp_snap and exp_snap.existing_exposure_cr and prop_allot_cr is not None:
            ex_cr = parse_decimal_safe(exp_snap.existing_exposure_cr)
            mv_cr = (
                parse_decimal_safe(scenario.post_cutoff_mvmt_cr) or Decimal("0")
                if scenario.post_cutoff_mvmt == "QUANTIFIED"
                else Decimal("0")
            )
            if ex_cr is not None:
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    total_exp = ex_cr + prop_allot_cr + mv_cr
                results.append(
                    {
                        "metric_code": "scenario_post_deal_group_exposure_cr",
                        "scenario_id": scenario.scenario_id,
                        "formula": "existing_exposure_cr + proposed_allotment_cr + post_cutoff_mvmt_cr",
                        "formula_variant": f"SCENARIO_v{scenario.scenario_ver}",
                        "input_lineage": {
                            "existing_exposure_cr": str(ex_cr),
                            "proposed_allotment_cr": str(prop_allot_cr),
                            "post_cutoff_mvmt": scenario.post_cutoff_mvmt,
                            "post_cutoff_mvmt_cr": str(mv_cr),
                        },
                        "unrounded_dec_str": str(total_exp),
                        "rounded_display_str": format_decimal_display(total_exp, "INR_CRORE"),
                        "unit": "INR_CRORE",
                        "period": "IPO_OFFER",
                        "stub_flag": False,
                        "excel_cell": "07_Policy_Compliance!E11",
                        "exc_status": "OK",
                    }
                )

    # Persist freshly calculated rows cleanly
    db.execute(delete(CalculatedMetric).where(CalculatedMetric.deal_id == deal.deal_id))
    stored: list[CalculatedMetric] = []
    for item in results:
        row = CalculatedMetric(
            calc_id=f"calc-{uuid4().hex[:10]}",
            deal_id=deal.deal_id,
            scenario_id=item["scenario_id"],
            metric_code=item["metric_code"],
            formula=item["formula"],
            formula_variant=item["formula_variant"],
            input_lineage_json=json.dumps(item["input_lineage"], ensure_ascii=False),
            unrounded_dec_str=item["unrounded_dec_str"],
            rounded_display_str=item["rounded_display_str"],
            unit=item["unit"],
            period=item["period"],
            stub_flag=item["stub_flag"],
            parity_ok=None,
            excel_cell=item["excel_cell"],
            exc_status=item["exc_status"],
        )
        db.add(row)
        stored.append(row)
    db.flush()

    _sync_unsupported_calculation_exceptions(db, deal.deal_id, stored)
    db.flush()
    return stored


def _sync_unsupported_calculation_exceptions(
    db: Session, deal_id: str, stored: list[CalculatedMetric]
) -> None:
    """Category 4 (UNSUPPORTED_CALCULATION) producer for engine-level blocked calculations.

    Idempotent & transaction-safe: keyed by metric_code (linked_entity_type="METRIC"), it creates an
    OPEN exception for each currently-unsupported metric that has none, resolves OPEN ones whose
    calculation now succeeds, and never touches WORKBOOK-parity exceptions or RESOLVED/ACKNOWLEDGED
    records. Legitimate zero/optional/inapplicable/missing-input metrics do not trigger it.
    """
    triggers: dict[str, dict[str, str]] = {
        m.metric_code: {
            "detail": f"{m.metric_code} ({m.period}): {m.exc_status} — {m.rounded_display_str}",
            "lineage": m.input_lineage_json,
        }
        for m in stored
        if m.exc_status in _CAT4_METRIC_TRIGGERS
    }
    existing = db.execute(
        select(ExceptionRecord).where(
            ExceptionRecord.deal_id == deal_id,
            ExceptionRecord.category == "UNSUPPORTED_CALCULATION",
            ExceptionRecord.linked_entity_type == "METRIC",
        )
    ).scalars().all()
    by_metric: dict[str, list[ExceptionRecord]] = {}
    for e in existing:
        by_metric.setdefault(e.linked_entity_id, []).append(e)

    for metric_code, info in triggers.items():
        if metric_code not in by_metric:  # no prior record (any status) -> create one
            db.add(
                ExceptionRecord(
                    exception_id=f"exc-{uuid4().hex[:10]}",
                    deal_id=deal_id,
                    category="UNSUPPORTED_CALCULATION",
                    severity="HIGH",
                    linked_entity_type="METRIC",
                    linked_entity_id=metric_code,
                    conflict_candidates_json=info["lineage"] or "[]",
                    trigger_detail=info["detail"],
                    resolution_status="OPEN",
                )
            )
    for metric_code, recs in by_metric.items():
        if metric_code not in triggers:  # calculation now supported -> resolve OPEN ones cleanly
            for e in recs:
                if e.resolution_status == "OPEN":
                    e.resolution_status = "RESOLVED"
