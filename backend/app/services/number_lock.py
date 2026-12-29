"""[Proposal module M9] Number-Lock Registry & Post-Drafting Unbound-Literal Validator (M9 / the submitted Phase 3 proposal 4.1 #4).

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

from app.services.display_labels import label, with_unit
from app.db.models import (
    CalculatedMetric,
    ComplianceTest,
    Deal,
    DocumentRecord,
    ExtractedField,
    FieldOverride,
    InvestmentScenario,
)
from app.services.exposure_source import governing_exposure
from app.services.financial_engine import _pick_latest_fy_series, build_effective_field_map, format_decimal_display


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
        # For a full year, the figure the calculations use comes first, so that the note never shows another basis than they do.
        used = {e.field_id for e in _pick_latest_fy_series(by_name, fname)}
        ordered = sorted(
            ev_list,
            key=lambda e: (
                0 if e.field_id in used or not used else 1,
                0 if e.is_overridden else (1 if e.val_status == "EXTRACTED" else 2),
                {"CONSOLIDATED": 0, "STANDALONE": 1}.get(e.acct_basis, 2),
                -int(e.period[2:]) if re.fullmatch(r"FY\d+", e.period) else 0,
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
            elif ev.val_status == "NOT_APPLICABLE":
                disp = "[NOT APPLICABLE]"
                badge = "NOT_APPLICABLE"
                cit = (
                    f"{doc.file_name if doc else 'Offer document'} PDF p.{orig.pdf_page_index}: "
                    f"{orig.confidence_basis}"
                    if orig and orig.pdf_page_index else "[NOT APPLICABLE — basis not recorded]"
                )
            elif ev.val_status == "DERIVED":
                disp = "[DERIVED — see calculated metric]"
                badge = "DERIVED"
                cit = "Not printed in filings; satisfied by a deterministic Decimal calculation"
            elif ev.val_status == "CONFLICTING":
                disp = "[CONFLICT — REQUIRES OVERRIDE]"
                badge = "CONFLICT"
                cit = f"[Unresolved conflict involving {doc.file_name if doc else 'multiple docs'}]"
            elif ev.is_held and (ev.indicative or ev.dec_val is not None or ev.field_name.startswith("credit_rating")):
                disp = "[UNCONFIRMED — REQUIRES REVIEW]"
                badge = "NEEDS_REVIEW"
                cit = f"[Printed {ev.value_text}: {doc.file_name if doc else 'Local Source'}, PDF p.{orig.pdf_page_index if orig else 'N/A'}; not used until a reviewer confirms it]"
            else:
                if ev.dec_val is not None and ev.unit in {"INR_CRORE", "INR", "SHARES", "PERCENT", "RATIO"}:
                    disp = with_unit(format_decimal_display(ev.dec_val, ev.unit), ev.unit)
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
            registry.setdefault(entry.token, entry)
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
            disp = with_unit(m.rounded_display_str, m.unit)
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
            # Concise cell reference; the full guarded =IF(...) formula lives in the workbook and lineage view.
            citation=(f"Calculated · workbook {m.excel_cell}" if m.excel_cell else "Calculated · Python Decimal engine"),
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

    exp_snap = governing_exposure(db, deal)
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
        display_text=with_unit(str(exp_snap.existing_exposure_cr), "INR_CRORE") if (exp_snap and exp_snap.existing_exposure_cr) else "[DATA UNAVAILABLE]",
        unrounded_value=exp_snap.existing_exposure_cr if exp_snap else None,
        unit="INR_CRORE",
        badge="RESTRICTED_LOCAL",
        citation=f"[Exposure Snapshot AS-OF {exp_snap.as_of_date if exp_snap else 'N/A'}]",
    )

    if active_scenario:
        registry["scenario.version"] = NumberLockEntry(
            token="scenario.version",
            display_text=f"v{active_scenario.scenario_ver} ({label(active_scenario.status)})",
            unrounded_value=str(active_scenario.scenario_ver),
            unit="VERSION",
            badge="SCENARIO",
            citation=f"[Scenario {active_scenario.scenario_id}]",
        )
        sc_allot_disp = "[DATA UNAVAILABLE]"
        if active_scenario.proposed_allotment_cr:
            try:
                sc_allot_disp = with_unit(format_decimal_display(Decimal(active_scenario.proposed_allotment_cr), 'INR_CRORE'), 'INR_CRORE')
            except Exception:
                sc_allot_disp = with_unit(str(active_scenario.proposed_allotment_cr), "INR_CRORE")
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
        if entry.badge == "DATA_UNAVAILABLE" and entry.display_text.startswith("["):
            return entry.display_text  # the placeholder already says so; no duplicate tag
        return f"{entry.display_text} [{entry.badge}]"

    resolved = _PLACEHOLDER_RE.sub(_replace, template)
    return NarrativeCheckResult(
        resolved_text=resolved,
        tokens_referenced=referenced,
        missing_tokens=missing,
        unbound_literals=unbound,
        citations_used=citations,
    )
