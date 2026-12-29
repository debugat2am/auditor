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
from app.services.conflict_detector import INDICATIVE_DOC_TYPES, OTHER_SERIES, SUGGESTION
from app.services.config_loader import get_field_catalog, get_policy_rules_yaml, stop_loss_factor
from app.db.models import (
    CalculatedMetric,
    Deal,
    DocumentRecord,
    ExceptionRecord,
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
    quote: str = ""
    cited: bool = False             # document, page and quote are all recorded
    parsed_from_text: bool = False  # no normalised number was stored, so the first number in the text is used
    indicative: bool = False        # only an unofficial public page gives it

    @property
    def is_held(self) -> bool:
        """A suggestion for the reviewer, or a figure that only an unofficial page gives. No calculation uses it until a reviewer enters it."""
        return (self.method == SUGGESTION or self.indicative and self.val_status == "NEEDS_REVIEW") and not self.is_overridden

    @property
    def other_series(self) -> bool:
        """Only a second document gives this year on this basis, and it shows no comparable series. Editing the amount changes nothing."""
        return self.method.endswith(OTHER_SERIES)

    @property
    def is_usable_numeric(self) -> bool:
        return (
            self.dec_val is not None
            and not self.is_held
            and self.val_status not in {"CONFLICTING", "MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}
        )

    @property
    def is_usable_text(self) -> bool:
        return (
            bool(self.value_text)
            and not self.is_held
            and self.val_status not in {"CONFLICTING", "MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}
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


# Keep accounting signs intact when finding a numeric token inside a labelled value.
ACCOUNTING_NUMBER = (
    r"\(\s*(?:(?:₹|Rs\.?|INR)\s*)?-?(?P<amount>\d[\d,]*(?:\.\d*)?|\.\d+)"
    r"\s*(?P<inner_unit>%|crores?|cr\.?|mn|millions?|lakhs?)?\s*\)"
)


def parse_decimal_safe(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    cleaned = str(raw).replace(",", "").strip()
    if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?", cleaned):
        return Decimal(cleaned)
    m = re.search(rf"{ACCOUNTING_NUMBER}|-?\d+(?:\.\d+)?", cleaned, re.IGNORECASE)
    if m and m["amount"] is not None:
        return Decimal(m["amount"]).copy_negate()
    if not m:
        return None
    try:
        return Decimal(m.group(0))
    except InvalidOperation:
        return None


def exposure_amount(raw):
    """Accept an explicit nonnegative balance only. Percentage text is a different unit.

    Commas have to group the digits as in 1,234,567 or 12,34,567; "4,9" may be a decimal comma, so it is not read.
    """
    text = str(raw).strip() if raw is not None else ""
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d+)?", text):
        return None
    return Decimal(text.replace(",", ""))


def concentration_base(snapshot):
    if snapshot is None:
        return None
    scoped = json.loads(snapshot.policy_inputs_json or "{}")
    values = [exposure_amount(scoped.get(k)) for k in ("industry_allotment_cr", "group_allotment_cr")]
    if None not in values:
        return max(values)
    return exposure_amount(snapshot.existing_exposure_cr)


def exposure_movement(scenario):
    if scenario and scenario.post_cutoff_mvmt == "CONFIRMED_ZERO":
        return Decimal(0)
    if scenario and scenario.post_cutoff_mvmt == "QUANTIFIED":
        return parse_decimal_safe(scenario.post_cutoff_mvmt_cr)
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


def canonical_period(period: str) -> str:
    """One key per full year, so that FY2026 and FY26 meet in every check, the workbook and the note."""
    m = re.fullmatch(r"FY20(\d{2})", (period or "").strip().upper())
    return f"FY{m[1]}" if m else period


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
                period=canonical_period(f.period),
                acct_basis=ov.revised_basis or f.acct_basis,
                val_status="OVERRIDDEN",
                source_desc=f"Override by {ov.user_id} ({ov.selected_src or src})"
                + (f", {ov.revised_basis.lower()} basis stated by {ov.basis_stated_by}" if ov.revised_basis else ""),
                is_overridden=True,
                method=f.extraction_method or "",
                quote=f.verbatim_quote or "",
                cited=bool(f.doc_id and f.pdf_page_index and f.verbatim_quote),
                parsed_from_text=ov is None and f.norm_dec is None,
            )
        else:
            dec_v = parse_decimal_safe(f.norm_dec) if f.norm_dec is not None else parse_decimal_safe(f.raw_value)
            ev = EffectiveValue(
                field_id=f.field_id,
                field_name=f.field_name,
                value_text=f.raw_value,
                dec_val=dec_v,
                unit=f.norm_unit or f.raw_unit or "TEXT",
                period=canonical_period(f.period),
                acct_basis=f.acct_basis,
                val_status=f.val_status,
                source_desc=src,
                is_overridden=False,
                method=f.extraction_method or "",
                quote=f.verbatim_quote or "",
                cited=bool(f.doc_id and f.pdf_page_index and f.verbatim_quote),
                parsed_from_text=ov is None and f.norm_dec is None,
                # The grey market premium is unofficial by nature, is shown as such and enters no calculation.
                # Ratings and issuer scope can change a verdict just as easily as a number.
                indicative=bool(doc and doc.doc_type in INDICATIVE_DOC_TYPES
                                and f.field_name != "indicative_gmp_snapshot"),
            )
        by_key[(f.field_name, ev.period)] = ev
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
        return None
    if field_name == "eps_basic_or_diluted":
        annual = _pick_latest_fy_series(by_name, field_name)
        if annual:
            return annual[-1]
        if any(v.period != "IPO_OFFER" for v in candidates):
            return next((v for v in candidates if v.period == "IPO_OFFER"), None)
    # Prefer overridden or valid extracted over missing
    for c in candidates:
        if c.val_status == "OVERRIDDEN":
            return c
    for c in candidates:
        if c.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}:
            return c
    return candidates[0]


def _basis_rank(v: EffectiveValue) -> int:
    """Consolidated first, then standalone, then a figure from another series, then one without a stated basis."""
    return 2 if v.other_series else {"CONSOLIDATED": 0, "STANDALONE": 1}.get(v.acct_basis, 3)


def other_series_note(by_name: dict[str, list[EffectiveValue]], field_name: str, years: list[str]) -> str:
    """Which year has a figure that only another document gives on that basis, with its source. Empty when there is none."""
    found = [v for v in by_name.get(field_name, []) if v.other_series and v.period in years]
    return "; ".join(f"the {v.acct_basis.lower()} figure for {v.period} comes only from {v.source_desc}, which does not show a series "
                     "comparable with the prospectus, reviewer to confirm" for v in found)


def _pick_latest_fy_series(
    by_name: dict[str, list[EffectiveValue]],
    field_name: str,
) -> list[EffectiveValue]:
    """Return full-FY observations ordered chronologically (e.g., FY24, FY25, FY26)."""
    cands = by_name.get(field_name, [])
    fy_items: list[tuple[int, EffectiveValue]] = []
    for c in cands:
        if c.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}:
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
        if cur is None or _basis_rank(c) < _basis_rank(cur):
            best[yr] = c
    # The same amount under both labels is one figure tagged twice, not a consolidated figure of its own: a summary titled
    # "consolidated" repeats a year that was drawn up standalone. Taking the consolidated label would hide the change of basis.
    # It is taken only when the two bases also agree in every other year that has both, as they do for a group whose
    # subsidiaries are empty. An amount that a reviewer typed says nothing about its basis.
    both: dict[int, bool] = {}
    for yr in best:
        two = {b: [c for y, c in fy_items if y == yr and c.acct_basis == b] for b in rank}
        if all(two.values()):
            both[yr] = any(c.is_overridden for group in two.values() for c in group) or not {
                c.dec_val for c in two["CONSOLIDATED"]}.isdisjoint(c.dec_val for c in two["STANDALONE"])
    for yr, same in both.items():
        if same and not (len(both) > 1 and all(both.values())):
            best[yr] = next(c for y, c in fy_items if y == yr and c.acct_basis == "STANDALONE")
    return [best[y] for y in sorted(best)]


def fiscal_window(by_name):
    periods = [v.period for key in ("revenue_from_operations", "pat", "net_worth", "ebitda", "total_debt")
               for v in _pick_latest_fy_series(by_name, key)]
    if not periods:
        return ["FY_MISSING_3", "FY_MISSING_2", "FY_MISSING_1"]
    last = max(periods, key=lambda v: int(v[2:]) + (2000 if len(v) == 4 else 0))
    return [f"FY{int(last[2:]) - i:0{len(last)-2}d}" for i in (2, 1, 0)]


def _pick_stub_periods(by_name: dict[str, list[EffectiveValue]], field_name: str) -> list[EffectiveValue]:
    cands = _by_period(by_name, field_name).values()
    return [
        c
        for c in cands
        if re.match(r"^(?:9M|6M|3M|Q[1-4])FY\d{2,4}$", c.period.upper())
        and c.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}
    ]


_PLAIN_NAMES = {"eps_basic_or_diluted": "earnings per share", "ebitda": "EBITDA", "pat": "profit after tax", "net_worth": "net worth",
                "revenue_from_operations": "revenue", "nav_per_share": "net asset value per share"}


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
        lineage[b.field_name if not a or a.field_name != b.field_name else "prior"] = b.lineage_dict()

    for label, item in (("primary", a), ("secondary", b)):
        if item is None or item.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}:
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
        if item.val_status == "CONFLICTING" or item.is_held:
            return {
                "metric_code": metric_code,
                "scenario_id": scenario_id,
                "formula": formula,
                "formula_variant": formula_variant,
                "input_lineage": lineage,
                "unrounded_dec_str": None,
                "rounded_display_str": f"N/A — {_PLAIN_NAMES.get(item.field_name, item.field_name.replace('_', ' '))}: "
                                       f"{'a reviewer has to confirm the printed figure' if item.is_held else 'sources disagree, reviewer decision needed'}",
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
            "rounded_display_str": f"N/A — {_PLAIN_NAMES.get(b.field_name, b.field_name.replace('_', ' '))} is zero or negative ({b.dec_val}), so the ratio has no meaning",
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
    out: dict[str, EffectiveValue] = {}
    for c in by_name.get(name, []):
        if c.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"} or not c.is_usable_numeric:
            continue
        if require_table and not (c.method.startswith("RESTATED_TABLE") or c.method.startswith("PDFPLUMBER_TABLE") or c.is_overridden):
            continue  # printed value without an explicit period column cannot be matched per period
        cur = out.get(c.period)
        if cur is None or _basis_rank(c) < _basis_rank(cur):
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

    average = _by_period(by_name, "average_equity")
    for period, printed in p_ronw.items():
        equity = average.get(period) or nw.get(period)
        if period in pat and equity and equity.dec_val and equity.dec_val > 0:
            with localcontext() as ctx:
                ctx.prec = settings.DECIMAL_PRECISION
                comp = (pat[period].dec_val / equity.dec_val) * HUNDRED  # type: ignore[operator]
            _emit(f"self_reconcile_ronw_{period.lower()}", f"(PAT / {equity.field_name}) * 100", "BASIS_FOR_OFFER_PRICE", period, "PERCENT", comp, printed,
                  {"pat": pat[period].lineage_dict(), "equity": equity.lineage_dict()})
            # Issuers may divide by the average of opening and closing net worth. Say so only when that average,
            # built from the two adjacent year-ends on one basis, reproduces the printed figure.
            prior = nw.get(f"FY{int(period[2:]) - 1:02d}") if re.fullmatch(r"FY\d{2}", period) else None
            if out[-1]["exc_status"] != "OK" and equity is nw.get(period) and prior and prior.is_usable_numeric \
                    and prior.acct_basis == equity.acct_basis == pat[period].acct_basis and prior.dec_val + equity.dec_val > 0:
                on_average = pat[period].dec_val / ((prior.dec_val + equity.dec_val) / 2) * HUNDRED
                if _print_tolerance_ok(printed.value_text, printed.dec_val, on_average):
                    out[-1]["rounded_display_str"] = (f"{format_decimal_display(comp, 'PERCENT')} on closing net worth "
                                                      f"(printed {printed.value_text} uses average net worth)")
                    out[-1]["input_lineage"]["opening_net_worth"] = prior.lineage_dict()
                    out[-1]["exc_status"] = "DIFFERENT_DENOMINATOR"
    for name, printed_series, numerators, count_name in (
        ("nav", p_nav, nw, "period_end_shares"), ("eps", p_eps, pat, "basic_eps_shares"),
    ):
        counts = _by_period(by_name, count_name)
        for period, printed in printed_series.items():
            if not re.fullmatch(r"FY\d{2,4}", period) or period not in numerators:
                continue
            count = counts.get(period)
            if count is None and not counts:
                count = shares
            if not count or not count.is_usable_numeric or count.dec_val <= 0:
                continue
            numerator = numerators[period]
            with localcontext() as ctx:
                ctx.prec = settings.DECIMAL_PRECISION
                comp = (numerator.dec_val * ONE_CRORE) / count.dec_val
            _emit(f"self_reconcile_{name}_{period.lower()}", f"{numerator.field_name} * 10^7 / {count.field_name}",
                  "BASIS_FOR_OFFER_PRICE" if counts else "PRE_ISSUE_PROXY", period, "INR", comp, printed,
                  {"numerator": numerator.lineage_dict(), "shares": count.lineage_dict()})
    # P/E at cap: cap price / printed latest-FY EPS vs printed P/E
    pe_printed = _pick_single(by_name, "pe_ratio_at_cap_printed")
    cap_px = _pick_single(by_name, "price_band_cap")
    fy_eps = sorted((p for p in p_eps if re.fullmatch(r"FY\d{2}", p)))
    if (pe_printed and pe_printed.is_usable_numeric and cap_px and cap_px.is_usable_numeric and fy_eps
            and pe_printed.period in {"IPO_OFFER", fy_eps[-1]}):
        eps_latest = p_eps[fy_eps[-1]]
        if eps_latest.dec_val and eps_latest.dec_val > 0:
            with localcontext() as ctx:
                ctx.prec = settings.DECIMAL_PRECISION
                comp = cap_px.dec_val / eps_latest.dec_val
            _emit("self_reconcile_pe_cap", "price_band_cap / printed basic EPS (latest FY)", "BASIS_FOR_OFFER_PRICE", fy_eps[-1], "RATIO", comp, pe_printed,
                  {"price_band_cap": cap_px.lineage_dict(), "eps": eps_latest.lineage_dict()})
    return out


def _sync_derived_requirements(
    db: Session, deal_id: str, by_name: dict[str, list[EffectiveValue]], metrics: list[CalculatedMetric],
) -> None:
    """Recheck opt-in alternatives on every calculation, preserving raw lineage and reviewer decisions."""
    successful = {
        (m.metric_code, m.unit) for m in metrics
        if m.exc_status == "OK" and not m.stub_flag and m.unrounded_dec_str is not None
        and Decimal(m.unrounded_dec_str).is_finite()
    }
    for spec in get_field_catalog():
        if not (spec.mandatory and spec.derived_metric):
            continue
        missing_status = "MISSING_CRITICAL" if spec.severity == "CRITICAL" else "MISSING_NON_CRITICAL"
        for field in by_name.get(spec.name, []):
            if field.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"}:
                continue
            row = db.get(ExtractedField, field.field_id)
            issues = db.scalars(select(ExceptionRecord).where(
                ExceptionRecord.deal_id == deal_id,
                ExceptionRecord.category == "MISSING_MANDATORY_FIELD",
                ExceptionRecord.linked_entity_type == "FIELD",
                ExceptionRecord.linked_entity_id == field.field_id,
            )).all()
            if (spec.derived_metric, spec.unit) in successful:
                # Satisfied by a clean Decimal calculation: the field is DERIVED, not missing, on every
                # screen and report (keeps "Missing Critical" equal to open critical exceptions).
                if row is not None and row.val_status != "DERIVED":
                    row.val_status = "DERIVED"
                    row.confidence_basis = f"Not printed; satisfied by calculated metric {spec.derived_metric}."
                for issue in issues:
                    if issue.resolution_status == "OPEN":
                        db.delete(issue)
                continue
            if row is not None and row.val_status == "DERIVED":
                row.val_status = missing_status
                row.confidence_basis = "No verified evidence found across active deal documents."
            if not issues:
                # An override can invalidate a previously successful calculation.
                db.add(ExceptionRecord(
                    exception_id=f"exc-{uuid4().hex[:10]}", deal_id=deal_id,
                    category="MISSING_MANDATORY_FIELD",
                    severity="CRITICAL" if spec.severity == "CRITICAL" else "LOW",
                    linked_entity_type="FIELD", linked_entity_id=field.field_id,
                    trigger_detail=f"{spec.name} missing and {spec.derived_metric} unavailable.",
                    resolution_status="OPEN",
                ))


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

    reserved = _pick_single(by_name, "employee_reserved_shares")
    discount = _pick_single(by_name, "employee_discount_per_share")
    if reserved and discount and reserved.is_usable_numeric and discount.is_usable_numeric:
        gross = next(r for r in results if r["metric_code"] == "issue_size_cap_cr")
        if gross["unrounded_dec_str"] is not None:
            net = Decimal(gross["unrounded_dec_str"]) - reserved.dec_val * discount.dec_val / ONE_CRORE
            results.append({**gross, "metric_code": "net_issue_size_cap_cr",
                "formula": "Gross cap proceeds less full employee concession",
                "input_lineage": {**gross["input_lineage"], "reserved": reserved.lineage_dict(), "discount": discount.lineage_dict()},
                "unrounded_dec_str": str(net), "rounded_display_str": format_decimal_display(net, "INR_CRORE"),
                "excel_cell": "01_Offer_Summary!C22"})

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
            "01_Offer_Summary!C25",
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

    latest = fiscal_window(by_name)[-1]

    def paired(series, ref):
        return next((e for e in series if e.period == ref.period and
                     (e.acct_basis == ref.acct_basis or "NOT_APPLICABLE" in (e.acct_basis, ref.acct_basis))), None)

    if rev_fys and ebitda_fys and rev_fys[-1].period == latest:
        latest_rev = rev_fys[-1]
        latest_eb = paired(ebitda_fys, latest_rev)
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

    if rev_fys and pat_fys and rev_fys[-1].period == latest:
        latest_rev = rev_fys[-1]
        latest_pat = paired(pat_fys, latest_rev)
        income = paired(_pick_latest_fy_series(by_name, "total_income"), latest_rev)
        results.append(_guard_binary(
            "pat_margin_latest_pct", "PAT / total income * 100" if income else "PAT / revenue * 100",
            latest_pat, income or latest_rev, "PERCENT", latest_rev.period,
            "03_Restated_Financials!E14", lambda pat, base: pat / base * HUNDRED,
            require_b_positive=True, formula_variant="TOTAL_INCOME" if income else "OPERATING_REVENUE",
        ))

    # Working template basis uses full-year earnings on the current pre-offer share count.
    # Do not substitute this for reported basic EPS or annualise interim results.
    if pat_fys and pat_fys[-1].period == latest and pre_shares and pre_shares.is_usable_numeric:
        earnings = pat_fys[-1]
        working = _guard_binary(
            "pre_offer_eps", "Annual PAT * 10^7 / pre-offer shares",
            earnings, pre_shares, "INR", latest, "02_Valuation_&_Peers!C15",
            lambda profit, shares: profit * ONE_CRORE / shares,
            require_b_positive=True, formula_variant="PRE_OFFER_CAPITAL",
        )
        results.append(working)
        if working["unrounded_dec_str"] is not None and Decimal(working["unrounded_dec_str"]) > 0:
            for label, price, cell in (("floor", floor_px, "C16"), ("cap", cap_px, "C17")):
                if price and price.is_usable_numeric and price.dec_val > 0:
                    pe = price.dec_val / Decimal(working["unrounded_dec_str"])
                    results.append({**working, "metric_code": f"pre_offer_pe_{label}",
                        "formula": f"{price.field_name} / pre-offer EPS", "unit": "RATIO",
                        "input_lineage": {**working["input_lineage"], price.field_name: price.lineage_dict()},
                        "excel_cell": f"02_Valuation_&_Peers!{cell}", "unrounded_dec_str": str(pe),
                        "rounded_display_str": format_decimal_display(pe, "RATIO")})

    if pat_fys and nw_fys and pat_fys[-1].period == latest:
        latest_pat = pat_fys[-1]
        avg = paired(_pick_latest_fy_series(by_name, "average_equity"), latest_pat)
        latest_nw = avg or paired(nw_fys, latest_pat)
        ronw_res = _guard_binary(
            "reconciled_ronw_pct",
            f"PAT / {latest_nw.field_name if latest_nw else 'equity'} * 100",
            latest_pat,
            latest_nw,
            "PERCENT",
            latest_pat.period,
            "03_Restated_Financials!E15",
            lambda pat, nw: (pat / nw) * HUNDRED,
            require_b_positive=True,
            formula_variant="SELF_RECONCILIATION",
        )
        extracted_ronw = paired(_pick_latest_fy_series(by_name, "roe_ronw_pct"), latest_pat)
        if ronw_res["exc_status"] == "OK" and extracted_ronw and extracted_ronw.is_usable_numeric:
            assert extracted_ronw.dec_val is not None
            comp_ronw = Decimal(ronw_res["unrounded_dec_str"])
            if abs(comp_ronw - extracted_ronw.dec_val) > Decimal("0.50"):
                ronw_res["exc_status"] = "SELF_RECONCILE_MISMATCH"
        results.append(ronw_res)

    reconciled = reconcile_basis_for_offer_price(by_name)
    explained = {m["period"] for m in reconciled if m["exc_status"] == "DIFFERENT_DENOMINATOR"}
    for m in results:
        if m["metric_code"] == "reconciled_ronw_pct" and m["exc_status"] == "SELF_RECONCILE_MISMATCH" and m["period"] in explained:
            m["exc_status"] = "DIFFERENT_DENOMINATOR"
    results.extend(reconciled)

    if debt_fys and nw_fys and debt_fys[-1].period == latest:
        latest_debt = debt_fys[-1]
        latest_nw = paired(nw_fys, latest_debt)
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
    if len(rev_fys) >= 2 and rev_fys[-1].period == latest and rev_fys[-2].period == fiscal_window(by_name)[-2]:
        prev_rev, curr_rev = rev_fys[-2], rev_fys[-1]
        if prev_rev.acct_basis != curr_rev.acct_basis or prev_rev.acct_basis == "NOT_APPLICABLE":
            results.append(
                {
                    "metric_code": f"revenue_yoy_growth_{curr_rev.period.lower()}_pct",
                    "scenario_id": None,
                    "formula": f"((Revenue_{curr_rev.period} / Revenue_{prev_rev.period}) - 1) * 100",
                    "formula_variant": "NON_COMPARABLE_PERIOD",
                    "input_lineage": {"prior": prev_rev.lineage_dict(), "current": curr_rev.lineage_dict()},
                    "unrounded_dec_str": None,
                    "rounded_display_str": (
                        "N/A — Accounting basis not stated on the source pages (standalone or consolidated)"
                        if prev_rev.acct_basis == curr_rev.acct_basis == "NOT_APPLICABLE"
                        else f"N/A — Cross-basis mismatch ({prev_rev.acct_basis} vs {curr_rev.acct_basis})"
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

    from app.services.committee_metrics import committee_metrics  # imports this module

    results.extend(committee_metrics(by_name, [r["metric_code"] for r in results]))

    # 6. Active Scenario Ticket, Holding %, Exposure & Stop-Loss Calculations
    if scenario is not None:
        from app.services.exposure_source import governing_exposure  # imports this module

        exp_snap = governing_exposure(db, deal)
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
                _factor = stop_loss_factor()
                stop_loss_px = sc_price * _factor
            results.append(
                {
                    "metric_code": "scenario_stop_loss_trigger_inr",
                    "scenario_id": scenario.scenario_id,
                    "formula": f"assumed_price_inr * {_factor} (stop-loss below acquisition price)",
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
            existing_sh = exposure_amount(exp_snap.existing_shares) if exp_snap else None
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

        if exp_snap and prop_allot_cr is not None:
            ex_cr = concentration_base(exp_snap)
            mv_cr = exposure_movement(scenario)
            if ex_cr is not None and mv_cr is not None:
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
    _sync_derived_requirements(db, deal.deal_id, by_name, stored)
    db.flush()
    return stored
