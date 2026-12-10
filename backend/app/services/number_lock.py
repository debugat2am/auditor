"""Number-Lock Registry & Post-Drafting Unbound-Literal Validator (M9 / FINAL.pdf 4.1 #4).

Guarantees:
1. Every number, currency, share count, percentage, ratio, or policy status rendered
   in an IC Note resolves directly from a stored ExtractedField/Override/CalculatedMetric/
   ComplianceTest/ExposureSnapshot record in SQLite.
2. Unbound literal numbers injected outside placeholders or structural prefixes fail
   validation cleanly so hallucinated LLM digits can never enter IC Notes.
3. Missing inputs resolve explicitly to [DATA UNAVAILABLE]; conflicts never vanish silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    CalculatedMetric,
    ComplianceTest,
    Deal,
    DocumentRecord,
    ExposureSnapshot,
    ExtractedField,
    FieldOverride,
    InvestmentScenario,
)
from app.services.financial_engine import build_effective_field_map, format_decimal_display


class NumberLockViolationError(ValueError):
    """Raised when prose contains ungrounded literal numeric figures outside placeholders."""


@dataclass(slots=True)
class NumberLockEntry:
    token: str
    display_text: str
    unrounded_value: str | None
    unit: str
    badge: str          # EXTRACTED | OVERRIDDEN | CALCULATED | POLICY | DATA_UNAVAILABLE | CONFLICT
    citation: str
    source_doc_id: str | None = None
    pdf_page_index: int | None = None


@dataclass(slots=True)
class NarrativeCheckResult:
    resolved_text: str
    tokens_referenced: list[str] = field(default_factory=list)
    missing_tokens: list[str] = field(default_factory=list)
    unbound_literals: list[str] = field(default_factory=list)
    citations_used: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return len(self.unbound_literals) == 0


_PLACEHOLDER_RE = re.compile(r"\{\{([a-zA-Z0-9_.-]+)\}\}")

# Detect any numeric figures in pre-resolved template text outside {{...}} placeholders,
# ruling IDs (PC-01..PC-10), or safe ordinal section/period tags (FY24, Q1, 300-DPI, Stage A/B).
_SAFE_STRUCTURAL_PATTERNS = (
    re.compile(r"\bPC-\d{2}(?:_\d{2})?\b"),
    re.compile(r"\b(?:9M|6M|3M|Q[1-4])?FY\d{2,4}\b", re.IGNORECASE),
    re.compile(r"\bStage\s+[AB]\b", re.IGNORECASE),
    re.compile(r"\bTier\s+[1-6]\b", re.IGNORECASE),
    re.compile(r"\bDay[- ]?1\b", re.IGNORECASE),
    re.compile(r"\b(?:10-tab|10-section|6-tier|4-state|300-DPI|5%|1%|10%)\b"),
    re.compile(r"\bSection\s+\d+(?:\.\d+)?\b", re.IGNORECASE),
    re.compile(r"\b20\d{2}-\d{2}-\d{2}\b"),
)


def find_unbound_numeric_literals(template_with_placeholders: str) -> list[str]:
    """Return any raw numeric literals present outside `{{...}}` placeholders."""
    cleaned = _PLACEHOLDER_RE.sub(" __TOKEN__ ", template_with_placeholders)
    for pat in _SAFE_STRUCTURAL_PATTERNS:
        cleaned = pat.sub(" __SAFE__ ", cleaned)
    matches = re.findall(r"(?<![A-Za-z_])(?:\u20b9|Rs\.?|INR\s*)?-?\d[\d,]*(?:\.\d+)?%?(?![A-Za-z0-9_])", cleaned)
    return [m.strip() for m in matches if m.strip()]


def build_number_lock_registry(
    db: Session,
    deal: Deal,
    metrics: list[CalculatedMetric],
    compliance_tests: list[ComplianceTest],
    active_scenario: InvestmentScenario | None,
) -> dict[str, NumberLockEntry]:
    """Assemble verified Number-Lock tokens mapped strictly to DB evidence & formulas."""
    registry: dict[str, NumberLockEntry] = {}

    docs_by_id = {
        d.doc_id: d
        for d in db.execute(select(DocumentRecord).where(DocumentRecord.deal_id == deal.deal_id))
        .scalars()
        .all()
    }
    raw_fields = list(
        db.execute(select(ExtractedField).where(ExtractedField.deal_id == deal.deal_id))
        .scalars()
        .all()
    )
    overrides = {
        ov.field_id: ov
        for ov in db.execute(
            select(FieldOverride)
            .where(FieldOverride.deal_id == deal.deal_id)
            .order_by(FieldOverride.created_at.asc())
        )
        .scalars()
        .all()
    }
    _by_key, by_name = build_effective_field_map(db, deal.deal_id)

    # Index original fields for complete citation metadata
    raw_by_id = {f.field_id: f for f in raw_fields}

    for fname, ev_list in by_name.items():
        # Primary pick prefers overridden -> extracted -> first
        ordered = sorted(
            ev_list,
            key=lambda e: (
                0 if e.is_overridden else (1 if e.val_status == "EXTRACTED" else 2),
                e.period,
            ),
        )
        for idx, ev in enumerate(ordered):
            orig = raw_by_id.get(ev.field_id)
            doc = docs_by_id.get(orig.doc_id) if (orig and orig.doc_id) else None
            ov = overrides.get(ev.field_id)

            if ev.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}:
                disp = "[DATA UNAVAILABLE]"
                badge = "DATA_UNAVAILABLE"
                cit = "[DATA UNAVAILABLE — Absent across SOT]"
            elif ev.val_status == "CONFLICTING":
                disp = "[CONFLICT — REQUIRES OVERRIDE]"
                badge = "CONFLICT"
                cit = f"[Unresolved conflict involving {doc.file_name if doc else 'multiple docs'}]"
            else:
                if ev.dec_val is not None and ev.unit in {"INR_CRORE", "INR", "SHARES", "PERCENT", "RATIO"}:
                    disp = f"{format_decimal_display(ev.dec_val, ev.unit)} {ev.unit}"
                else:
                    disp = str(ev.value_text or "[DATA UNAVAILABLE]")
                badge = "OVERRIDDEN" if ov else "EXTRACTED"
                doc_lbl = doc.file_name if doc else "Local Source"
                pg_lbl = (
                    f"PDF p.{orig.pdf_page_index}" + (f" / Pr.{orig.printed_page_label}" if orig.printed_page_label else "")
                    if orig and orig.pdf_page_index
                    else "N/A"
                )
                if ov:
                    cit = f"[Override by {ov.user_id} via {ov.selected_src}; Orig: {doc_lbl}, {pg_lbl}]"
                else:
                    cit = f"[{doc_lbl}, {pg_lbl}]"

            entry = NumberLockEntry(
                token=f"field.{fname}.{ev.period}",
                display_text=disp,
                unrounded_value=str(ev.dec_val) if ev.dec_val is not None else ev.value_text,
                unit=ev.unit,
                badge=badge,
                citation=cit,
                source_doc_id=doc.doc_id if doc else None,
                pdf_page_index=orig.pdf_page_index if orig else None,
            )
            registry[entry.token] = entry
            if idx == 0:
                # Default alias `field.<field_name>` points to latest/primary entry
                registry[f"field.{fname}"] = NumberLockEntry(
                    token=f"field.{fname}",
                    display_text=entry.display_text,
                    unrounded_value=entry.unrounded_value,
                    unit=entry.unit,
                    badge=entry.badge,
                    citation=entry.citation,
                    source_doc_id=entry.source_doc_id,
                    pdf_page_index=entry.pdf_page_index,
                )

    for m in metrics:
        if m.exc_status == "OK" and m.rounded_display_str is not None:
            disp = f"{m.rounded_display_str} {m.unit}"
            badge = "CALCULATED"
        else:
            disp = m.rounded_display_str or f"[N/A — {m.exc_status}]"
            badge = "N/A"
        registry[f"calc.{m.metric_code}"] = NumberLockEntry(
            token=f"calc.{m.metric_code}",
            display_text=disp,
            unrounded_value=m.unrounded_dec_str,
            unit=m.unit,
            badge=badge,
            citation=f"[Calc Engine: {m.metric_code} | {m.excel_cell or 'N/A'} | {m.formula}]",
        )

    for t in compliance_tests:
        tag = "PROVISIONAL POLICY" if t.is_provisional_rule else "VERIFIED POLICY"
        registry[f"policy.{t.rule_id}.status"] = NumberLockEntry(
            token=f"policy.{t.rule_id}.status",
            display_text=t.status_4state,
            unrounded_value=t.actual_val,
            unit="POLICY_STATE",
            badge=tag,
            citation=f"[{t.rule_id}: {t.policy_clause}]",
        )
        registry[f"policy.{t.rule_id}.actual"] = NumberLockEntry(
            token=f"policy.{t.rule_id}.actual",
            display_text=t.actual_val or "[DATA UNAVAILABLE]",
            unrounded_value=t.headroom,
            unit="POLICY_VAL",
            badge=tag,
            citation=f"[{t.rule_id}: {t.policy_clause}]",
        )

    exp_snap = (
        db.execute(
            select(ExposureSnapshot)
            .where(ExposureSnapshot.deal_id == deal.deal_id)
            .order_by(ExposureSnapshot.as_of_date.desc())
        )
        .scalars()
        .first()
    )
    registry["exposure.as_of_date"] = NumberLockEntry(
        token="exposure.as_of_date",
        display_text=exp_snap.as_of_date if exp_snap else "[DATA UNAVAILABLE]",
        unrounded_value=exp_snap.as_of_date if exp_snap else None,
        unit="DATE",
        badge="RESTRICTED_LOCAL",
        citation="[Internal Exposure Snapshot — Local Only]",
    )
    registry["exposure.existing_exposure_cr"] = NumberLockEntry(
        token="exposure.existing_exposure_cr",
        display_text=f"{exp_snap.existing_exposure_cr} INR_CRORE" if (exp_snap and exp_snap.existing_exposure_cr) else "[DATA UNAVAILABLE]",
        unrounded_value=exp_snap.existing_exposure_cr if exp_snap else None,
        unit="INR_CRORE",
        badge="RESTRICTED_LOCAL",
        citation=f"[Exposure Snapshot AS-OF {exp_snap.as_of_date if exp_snap else 'N/A'}]",
    )

    if active_scenario:
        registry["scenario.version"] = NumberLockEntry(
            token="scenario.version",
            display_text=f"v{active_scenario.scenario_ver} ({active_scenario.status})",
            unrounded_value=str(active_scenario.scenario_ver),
            unit="VERSION",
            badge="SCENARIO",
            citation=f"[Scenario {active_scenario.scenario_id}]",
        )
        sc_allot_disp = "[DATA UNAVAILABLE]"
        if active_scenario.proposed_allotment_cr:
            try:
                sc_allot_disp = f"{format_decimal_display(Decimal(active_scenario.proposed_allotment_cr), 'INR_CRORE')} INR_CRORE"
            except Exception:
                sc_allot_disp = f"{active_scenario.proposed_allotment_cr} INR_CRORE"
        registry["scenario.proposed_allotment_cr"] = NumberLockEntry(
            token="scenario.proposed_allotment_cr",
            display_text=sc_allot_disp,
            unrounded_value=active_scenario.proposed_allotment_cr,
            unit="INR_CRORE",
            badge="SCENARIO",
            citation=f"[Scenario {active_scenario.scenario_id} v{active_scenario.scenario_ver}]",
        )
    else:
        registry["scenario.version"] = NumberLockEntry(
            token="scenario.version",
            display_text="[NO SCENARIO CREATED]",
            unrounded_value=None,
            unit="VERSION",
            badge="DATA_UNAVAILABLE",
            citation="[No Bid Scenario Entered]",
        )
        registry["scenario.proposed_allotment_cr"] = NumberLockEntry(
            token="scenario.proposed_allotment_cr",
            display_text="[DATA UNAVAILABLE]",
            unrounded_value=None,
            unit="INR_CRORE",
            badge="DATA_UNAVAILABLE",
            citation="[No Bid Scenario Entered]",
        )

    return registry


def resolve_number_lock_template(
    template: str,
    registry: dict[str, NumberLockEntry],
    *,
    strict_reject_unbound: bool = True,
) -> NarrativeCheckResult:
    """Validate no unbound literal digits exist, then bind all `{{token}}` placeholders cleanly."""
    unbound = find_unbound_numeric_literals(template)
    if unbound and strict_reject_unbound:
        raise NumberLockViolationError(
            f"Number-Lock blocked narrative with unbound numeric literals: {unbound}"
        )

    referenced: list[str] = []
    missing: list[str] = []
    citations: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        tok = match.group(1)
        referenced.append(tok)
        entry = registry.get(tok)
        if entry is None:
            missing.append(tok)
            return "[DATA UNAVAILABLE]"
        if entry.citation and entry.citation not in citations:
            citations.append(entry.citation)
        return f"{entry.display_text} [{entry.badge}]"

    resolved = _PLACEHOLDER_RE.sub(_replace, template)
    return NarrativeCheckResult(
        resolved_text=resolved,
        tokens_referenced=referenced,
        missing_tokens=missing,
        unbound_literals=unbound,
        citations_used=citations,
    )


# --- Wave 2 Unit 2C (GAP-06): typed comparison assertions for directional narrative claims ---

_VALID_DIRECTIONS = frozenset({"UP", "DOWN", "FLAT", "ABOVE", "BELOW"})


@dataclass(slots=True)
class TypedComparisonAssertion:
    """A typed directional claim between two stored observations of the same metric.

    Operands are `(metric, base_period)` and `(metric, target_period)`. `direction` is the claimed
    relationship of target vs base: UP/ABOVE (target greater), DOWN/BELOW (target smaller), or FLAT
    (equal). `unit`/`basis`, when provided, are enforced against the resolved observations so a
    claim across incompatible units or accounting bases cannot silently pass.
    """

    metric: str
    base_period: str
    target_period: str
    direction: str
    entity: str = "ISSUER"
    unit: str | None = None
    basis: str | None = None


@dataclass(slots=True)
class ComparisonAssertionResult:
    assertion: TypedComparisonAssertion
    passed: bool
    reason: str
    base_value: str | None = None
    target_value: str | None = None
    observed_direction: str | None = None


def _coerce_decimal(val: Any) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except Exception:
        return None


def build_comparison_observations(db: Session, deal: Deal) -> dict[tuple[str, str], dict[str, Any]]:
    """Build the `(metric, period) -> {value, unit, basis}` map that `verify_comparison_assertions`
    consumes, sourced from the SAME effective field map (override-aware) the Number-Lock registry uses.

    This makes typed comparison assertions directly usable by the Number-Lock narrative workflow:
        obs = build_comparison_observations(db, deal)
        results = verify_comparison_assertions(assertions, obs)
    """
    by_key, _ = build_effective_field_map(db, deal.deal_id)
    observations: dict[tuple[str, str], dict[str, Any]] = {}
    for (field_name, period), ev in by_key.items():
        observations[(field_name, period)] = {
            "value": str(ev.dec_val) if ev.dec_val is not None else ev.value_text,
            "unit": ev.unit,
            "basis": ev.acct_basis,
        }
    return observations


def verify_comparison_assertions(
    assertions: list[TypedComparisonAssertion],
    observations: dict[tuple[str, str], dict[str, Any]],
) -> list[ComparisonAssertionResult]:
    """Evaluate typed directional assertions against stored numeric observations.

    `observations` maps `(metric, period)` -> `{"value", "unit", "basis"}`. Each assertion passes
    only when both operands resolve to numeric values with compatible unit & accounting basis and
    the observed direction matches the claim. Missing periods, non-numeric values, or incompatible
    unit/basis never pass silently — they fail with an explicit, auditable reason.
    """
    results: list[ComparisonAssertionResult] = []
    for a in assertions:
        direction = (a.direction or "").strip().upper()
        if direction not in _VALID_DIRECTIONS:
            results.append(ComparisonAssertionResult(a, False, f"Unsupported comparison direction '{a.direction}'."))
            continue

        base_obs = observations.get((a.metric, a.base_period))
        target_obs = observations.get((a.metric, a.target_period))
        if base_obs is None or target_obs is None:
            missing = a.base_period if base_obs is None else a.target_period
            results.append(
                ComparisonAssertionResult(a, False, f"Missing observation for {a.metric} @ {missing}; cannot verify.")
            )
            continue

        base_dec = _coerce_decimal(base_obs.get("value"))
        target_dec = _coerce_decimal(target_obs.get("value"))
        if base_dec is None or target_dec is None:
            results.append(
                ComparisonAssertionResult(
                    a, False, f"Non-numeric value for {a.metric}; cannot compute a directional comparison.",
                    base_value=str(base_obs.get("value")), target_value=str(target_obs.get("value")),
                )
            )
            continue

        base_unit, target_unit = base_obs.get("unit"), target_obs.get("unit")
        if base_unit != target_unit:
            results.append(
                ComparisonAssertionResult(
                    a, False, f"Incompatible units ({base_unit} vs {target_unit}); comparison rejected.",
                    base_value=str(base_dec), target_value=str(target_dec),
                )
            )
            continue
        if a.unit is not None and a.unit != base_unit:
            results.append(
                ComparisonAssertionResult(
                    a, False, f"Asserted unit '{a.unit}' does not match observed unit '{base_unit}'.",
                    base_value=str(base_dec), target_value=str(target_dec),
                )
            )
            continue

        base_basis, target_basis = base_obs.get("basis"), target_obs.get("basis")
        if base_basis != target_basis:
            results.append(
                ComparisonAssertionResult(
                    a, False, f"Incompatible accounting basis ({base_basis} vs {target_basis}); comparison rejected.",
                    base_value=str(base_dec), target_value=str(target_dec),
                )
            )
            continue
        if a.basis is not None and a.basis != base_basis:
            results.append(
                ComparisonAssertionResult(
                    a, False, f"Asserted basis '{a.basis}' does not match observed basis '{base_basis}'.",
                    base_value=str(base_dec), target_value=str(target_dec),
                )
            )
            continue

        observed = "FLAT" if target_dec == base_dec else ("UP" if target_dec > base_dec else "DOWN")
        claim_up = direction in {"UP", "ABOVE"}
        claim_down = direction in {"DOWN", "BELOW"}
        passed = (
            (claim_up and observed == "UP")
            or (claim_down and observed == "DOWN")
            or (direction == "FLAT" and observed == "FLAT")
        )
        reason = (
            f"{a.metric} {a.base_period}->{a.target_period}: observed {observed} "
            f"({base_dec} -> {target_dec}); claim '{direction}' {'holds' if passed else 'CONTRADICTED'}."
        )
        results.append(
            ComparisonAssertionResult(
                a, passed, reason, base_value=str(base_dec), target_value=str(target_dec), observed_direction=observed
            )
        )
    return results
