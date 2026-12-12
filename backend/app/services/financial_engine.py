"""[Proposal module M6] Deterministic Python Decimal Financial Calculation Engine (M6).

Follows AUreka UC2 AUditor Phase 3 Final Design Proposal (Section 6):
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
from app.services.config_loader import get_policy_rules_yaml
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
    method: str = ""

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
                method=f.extraction_method or "",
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
                method=f.extraction_method or "",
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
    # One observation per fiscal year: prefer CONSOLIDATED over STANDALONE over unspecified so a
    # filing that prints both bases never double-counts a year or mixes bases within one series.
    rank = {"CONSOLIDATED": 0, "STANDALONE": 1}
    best: dict[int, EffectiveValue] = {}
    for yr, c in fy_items:
        cur = best.get(yr)
        if cur is None or rank.get(c.acct_basis, 2) < rank.get(cur.acct_basis, 2):
            best[yr] = c
    return [best[y] for y in sorted(best)]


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



def _print_tolerance_ok(printed_text: str | None, printed: Decimal, computed: Decimal) -> bool:
    """Rounding-aware comparison: RHP ratios are printed to 2 dp, so allow half a unit of the last
    printed decimal or the configured relative band (default 0.05%), whichever is larger."""
    txt = (printed_text or "").replace(",", "").strip()
    decimals = len(txt.split(".")[1]) if "." in txt else 0
    half_ulp = Decimal(5) / (Decimal(10) ** (decimals + 1))
    rel = abs(computed) * Decimal(str(settings.RATIO_COMPARISON_TOLERANCE_PCT)) / HUNDRED
    return abs(printed - computed) <= max(half_ulp, rel)


def _by_period(by_name: dict[str, list[EffectiveValue]], name: str, require_table: bool = False) -> dict[str, EffectiveValue]:
    """period -> usable observation, preferring CONSOLIDATED."""
    rank = {"CONSOLIDATED": 0, "STANDALONE": 1}
    out: dict[str, EffectiveValue] = {}
    for c in by_name.get(name, []):
        if c.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"} or c.dec_val is None:
            continue
        if require_table and not (c.method.startswith("RESTATED_TABLE") or c.method.startswith("PDFPLUMBER_TABLE") or c.is_overridden):
            continue  # printed value without an explicit period column cannot be matched per period
        cur = out.get(c.period)
        if cur is None or rank.get(c.acct_basis, 2) < rank.get(cur.acct_basis, 2):
            out[c.period] = c
    return out


def reconcile_basis_for_offer_price(by_name: dict[str, list[EffectiveValue]]) -> list[dict[str, Any]]:
    """Recompute RoNW, NAV, EPS and P/E from restated statement values and compare with the printed
    Basis-for-Offer-Price table. Any discrepancy beyond print rounding is flagged SELF_RECONCILE_MISMATCH
    even when a verbatim quote matched (proposal Section 4.1 #3)."""
    out: list[dict[str, Any]] = []
    pat, nw = _by_period(by_name, "pat"), _by_period(by_name, "net_worth")
    p_ronw, p_nav, p_eps = (_by_period(by_name, n, require_table=True) for n in ("roe_ronw_pct", "nav_per_share", "eps_basic_or_diluted"))
    shares = _pick_single(by_name, "pre_post_issue_share_count")

    def _emit(code: str, formula: str, variant: str, period: str, unit: str, computed: Decimal, printed: EffectiveValue, lineage: dict[str, Any]) -> None:
        ok = _print_tolerance_ok(printed.value_text, printed.dec_val, computed)  # type: ignore[arg-type]
        out.append(
            {
                "metric_code": code,
                "scenario_id": None,
                "formula": formula,
                "formula_variant": variant,
                "input_lineage": {**lineage, "printed": printed.lineage_dict()},
                "unrounded_dec_str": str(computed),
                "rounded_display_str": f"{format_decimal_display(computed, unit)} (printed {printed.value_text})"
                + ("" if ok else " — MISMATCH"),
                "unit": unit,
                "period": period,
                "stub_flag": False,
                "excel_cell": "Engine Check (No Workbook Cell)",
                "exc_status": "OK" if ok else "SELF_RECONCILE_MISMATCH",
            }
        )

    for period, printed in p_ronw.items():
        if period in pat and period in nw and nw[period].dec_val and nw[period].dec_val > 0:
            with localcontext() as ctx:
                ctx.prec = settings.DECIMAL_PRECISION
                comp = (pat[period].dec_val / nw[period].dec_val) * HUNDRED  # type: ignore[operator]
            _emit(f"self_reconcile_ronw_{period.lower()}", "(PAT / Net Worth) * 100", "BASIS_FOR_OFFER_PRICE", period, "PERCENT", comp, printed,
                  {"pat": pat[period].lineage_dict(), "net_worth": nw[period].lineage_dict()})
    if shares and shares.is_usable_numeric and shares.dec_val and shares.dec_val > 0:
        for period, printed in p_nav.items():
            if period in nw:
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    comp = (nw[period].dec_val * ONE_CRORE) / shares.dec_val  # type: ignore[operator]
                _emit(f"self_reconcile_nav_{period.lower()}", "(Net Worth INR Cr * 10^7) / pre-issue shares", "BASIS_FOR_OFFER_PRICE", period, "INR", comp, printed,
                      {"net_worth": nw[period].lineage_dict(), "pre_issue_shares": shares.lineage_dict()})
        for period, printed in p_eps.items():
            if period in pat and re.fullmatch(r"FY\d{2}", period):
                with localcontext() as ctx:
                    ctx.prec = settings.DECIMAL_PRECISION
                    comp = (pat[period].dec_val * ONE_CRORE) / shares.dec_val  # type: ignore[operator]
                _emit(f"self_reconcile_eps_{period.lower()}", "(PAT INR Cr * 10^7) / pre-issue shares (weighted-average proxy)", "BASIS_FOR_OFFER_PRICE", period, "INR", comp, printed,
                      {"pat": pat[period].lineage_dict(), "pre_issue_shares": shares.lineage_dict()})
    # P/E at cap: cap price / printed latest-FY EPS vs printed P/E
    pe_printed = _pick_single(by_name, "pe_ratio_at_cap_printed")
    cap_px = _pick_single(by_name, "price_band_cap")
    fy_eps = sorted((p for p in p_eps if re.fullmatch(r"FY\d{2}", p)))
    if pe_printed and pe_printed.dec_val is not None and cap_px and cap_px.dec_val and fy_eps:
        eps_latest = p_eps[fy_eps[-1]]
        if eps_latest.dec_val and eps_latest.dec_val > 0:
            with localcontext() as ctx:
                ctx.prec = settings.DECIMAL_PRECISION
                comp = cap_px.dec_val / eps_latest.dec_val
            _emit("self_reconcile_pe_cap", "price_band_cap / printed basic EPS (latest FY)", "BASIS_FOR_OFFER_PRICE", fy_eps[-1], "RATIO", comp, pe_printed,
                  {"price_band_cap": cap_px.lineage_dict(), "eps": eps_latest.lineage_dict()})
    return out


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

    results.extend(reconcile_basis_for_offer_price(by_name))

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
                _pc07 = next((r for r in (get_policy_rules_yaml().get("rules") or []) if r.get("rule_id") == "PC-07"), {})
                _stop_pct = Decimal(str(_pc07.get("stop_loss_pct", "5.00")))
                stop_loss_px = sc_price * (HUNDRED - _stop_pct) / HUNDRED
            results.append(
                {
                    "metric_code": "scenario_stop_loss_trigger_inr",
                    "scenario_id": scenario.scenario_id,
                    "formula": f"assumed_price_inr * (100 - stop_loss_pct={_stop_pct}) / 100 (below acquisition price)",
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
            existing_sh = parse_decimal_safe(exp_snap.existing_shares) if exp_snap else Decimal("0")
            if existing_sh is not None:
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

    # Self-reconciliation mismatches surface as Unsupported-Calculation exceptions (never silent).
    db.execute(
        delete(ExceptionRecord).where(
            ExceptionRecord.deal_id == deal.deal_id,
            ExceptionRecord.category == "UNSUPPORTED_CALCULATION",
            ExceptionRecord.linked_entity_type == "METRIC",
            ExceptionRecord.resolution_status == "OPEN",
        )
    )
    for item in results:
        if item["exc_status"] == "SELF_RECONCILE_MISMATCH":
            db.add(
                ExceptionRecord(
                    exception_id=f"exc-{uuid4().hex[:10]}",
                    deal_id=deal.deal_id,
                    category="UNSUPPORTED_CALCULATION",
                    severity="HIGH",
                    linked_entity_type="METRIC",
                    linked_entity_id=item["metric_code"],
                    conflict_candidates_json=json.dumps(item["input_lineage"], ensure_ascii=False, default=str),
                    trigger_detail=f"Self-reconciliation mismatch on {item['metric_code']} ({item['period']}): {item['rounded_display_str']}",
                    resolution_status="OPEN",
                )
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
    return stored
