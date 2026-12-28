"""Pydantic schemas for Phase 3 Financial Engine, Policy Gates, Scenarios, and Overrides."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from app.schemas.common import UtcDateTime
from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from app.services.config_loader import stop_loss_factor
from app.services.financial_engine import parse_decimal_safe


class CalculatedMetricView(BaseModel):
    calc_id: str
    deal_id: str
    scenario_id: str | None = None
    metric_code: str
    formula: str
    formula_variant: str
    input_lineage: dict[str, Any] = Field(default_factory=dict)
    unrounded_dec_str: str | None = None
    rounded_display_str: str | None = None
    unit: str
    period: str
    stub_flag: bool
    parity_ok: bool | None = None
    excel_cell: str | None = None
    exc_status: str


class ComplianceTestView(BaseModel):
    test_id: str
    deal_id: str
    rule_id: str
    rule_name: str = ""
    scenario_id: str | None = None
    lifecycle_stage: str
    policy_clause: str
    is_provisional_rule: bool
    threshold: str
    actual_val: str | None = None
    headroom: str | None = None
    status_4state: Literal["PASS", "FAIL", "CONDITIONAL", "MANUAL_REVIEW"]
    auto_blocked_flag: bool
    explanation: str
    inputs_lineage: dict[str, Any] = Field(default_factory=dict)
    reviewer_note: str | None = None


class ScenarioCreate(BaseModel):
    input_mode: Literal["SHARES", "LOTS", "ALLOTMENT_CR"] = "SHARES"
    lots_or_shares: str = Field(..., min_length=1, max_length=64)
    assumed_price_inr: str = Field(..., min_length=1, max_length=64)
    observed_price_inr: Decimal | None = Field(default=None, ge=0, max_digits=24, decimal_places=8)
    current_price_inr: Decimal | None = Field(default=None, ge=0, max_digits=24, decimal_places=8)
    post_cutoff_mvmt: Literal["UNKNOWN", "CONFIRMED_ZERO", "QUANTIFIED"] = "UNKNOWN"
    post_cutoff_mvmt_cr: str | None = Field(default=None, max_length=64)
    author: str = Field(default="analyst_default", min_length=2, max_length=128)
    notes: str | None = None

    @field_validator("lots_or_shares", "assumed_price_inr")
    @classmethod
    def validate_bid_number(cls, value: str) -> str:
        raw = value.strip()
        if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3})?(?:\.[0-9]+)?", raw) or not raw:
            raise ValueError("Enter a decimal number.")
        number = Decimal(raw.replace(",", ""))
        if number.adjusted() >= 15 or number.as_tuple().exponent < -8:
            raise ValueError("Use up to 15 integer digits and eight decimal places.")
        return format(number, "f")

    @field_validator("observed_price_inr", "current_price_inr", mode="before")
    @classmethod
    def _empty_price_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _validate_scenario_inputs(self) -> "ScenarioCreate":
        if self.post_cutoff_mvmt == "QUANTIFIED":
            raw = (self.post_cutoff_mvmt_cr or "").strip()
            sign = raw[:1] if raw.startswith(("+", "-")) else ""
            try:
                amount = self.validate_bid_number(raw[len(sign):])
            except ValueError as exc:
                raise ValueError("Enter the exposure change as a signed amount in crore, without units or %.") from exc
            self.post_cutoff_mvmt_cr = ("-" if sign == "-" else "") + amount
        if self.observed_price_inr is None and self.current_price_inr is not None:
            self.observed_price_inr = self.current_price_inr
        return self


class ScenarioView(BaseModel):
    @computed_field
    @property
    def stop_loss_trigger_inr(self) -> str | None:
        price = parse_decimal_safe(self.assumed_price_inr)
        if price is None:
            return None
        return str((price * stop_loss_factor()).quantize(Decimal("0.01")))

    scenario_id: str
    deal_id: str
    input_mode: str
    lots_or_shares: str
    assumed_price_inr: str | None = None
    proposed_shares_calc: str | None = None
    proposed_allotment_cr: str | None = None
    observed_price_inr: str | None = None
    post_cutoff_mvmt: str
    post_cutoff_mvmt_cr: str | None = None
    scenario_ver: int
    parent_scenario_id: str | None = None
    author: str
    status: str
    approved_by: str | None = None
    approved_at: UtcDateTime | None = None
    notes: str | None = None
    created_at: UtcDateTime
    # Set on the current bid when the lot size behind its share count has changed.
    quantity_issue: str | None = None

    model_config = ConfigDict(from_attributes=True)


class _ReviewerRequest(BaseModel):
    """Spaces are removed before length checks, so a blank reason or clause is refused."""

    model_config = ConfigDict(str_strip_whitespace=True)


class ScenarioApproveRequest(_ReviewerRequest):
    reviewer_id: str = Field(default="reviewer_default", min_length=2, max_length=128)
    role: Literal["REVIEWER", "AUDITOR", "ANALYST"] = "REVIEWER"
    reason: str = Field(..., min_length=3, max_length=500)


class FieldOverrideCreate(_ReviewerRequest):
    field_id: str = Field(..., min_length=3, max_length=64)
    revised_value: str = Field(..., min_length=1, max_length=500)
    revised_unit: str | None = Field(default=None, max_length=64)
    # Needed only when a missing annual figure is supplied, so ratios use it for the right year.
    period: str | None = Field(default=None, pattern=r"^FY\d{2}$")
    # Needed only when the source does not say. A corrected amount alone never settles the basis.
    # NOT_STATED withdraws a basis that a reviewer stated earlier.
    acct_basis: Literal["CONSOLIDATED", "STANDALONE", "NOT_STATED"] | None = None
    selected_src: str | None = Field(default="REVIEWER_MANUAL_OVERRIDE", max_length=128)
    reason: str = Field(..., min_length=3, max_length=1000)
    reviewer_id: str = Field(default="reviewer_default", min_length=2, max_length=128)
    reviewer_role: Literal["REVIEWER", "ANALYST", "AUDITOR"] = "REVIEWER"


class FieldOverrideView(BaseModel):
    override_id: str
    deal_id: str
    field_id: str
    field_name: str
    user_id: str
    reviewer_role: str
    original_value: str | None = None
    original_unit: str | None = None
    revised_value: str
    revised_unit: str | None = None
    revised_basis: str | None = None
    basis_stated_by: str | None = None
    normalized_revised_dec: str | None = None
    selected_src: str | None = None
    reason: str
    created_at: UtcDateTime

    model_config = ConfigDict(from_attributes=True)


class ExceptionResolveRequest(_ReviewerRequest):
    resolution_status: Literal["RESOLVED", "ACKNOWLEDGED"] = "ACKNOWLEDGED"
    reviewer_id: str = Field(default="reviewer_default", min_length=2, max_length=128)
    role: Literal["REVIEWER", "ANALYST"] = "REVIEWER"
    reason: str = Field(..., min_length=3, max_length=500)


class SegmentChangeRequest(_ReviewerRequest):
    segment: Literal["MAINBOARD", "SME"]
    reason: str = Field(..., min_length=3, max_length=500)


class ExposureSourceRequest(_ReviewerRequest):
    """Which of the disagreeing exposure files governs."""

    doc_id: str = Field(..., min_length=3, max_length=64)
    evidence_revision: str = Field(..., min_length=8, max_length=64)
    reason: str = Field(..., min_length=3, max_length=500)


class AnnualLimitReviewCreate(_ReviewerRequest):
    """PC-09 evidence: the approved limit and the amount already used, each with a cited page."""

    scenario_id: str = Field(..., min_length=3, max_length=64)
    financial_year: str = Field(..., pattern=r"^FY\d{2}$")
    approved_limit_cr: str = Field(..., min_length=1, max_length=64)
    utilised_cr: str = Field(..., min_length=1, max_length=64)
    basis: Literal["ALLOTMENT", "SUBSCRIPTION"]
    clause_ref: str = Field(..., min_length=2, max_length=80)
    limit_doc_id: str = Field(..., min_length=3, max_length=64)
    limit_page: int = Field(..., ge=1)
    usage_doc_id: str = Field(..., min_length=3, max_length=64)
    usage_page: int = Field(..., ge=1)
    # The evidence shown when the form was opened. A form opened before a new upload is refused.
    evidence_revision: str = Field(..., min_length=8, max_length=64)
    # Every other active policy or exposure file, with the reason it does not govern this limit.
    set_aside_doc_ids: list[str] = Field(default_factory=list, max_length=100)
    source_choice_reason: str | None = Field(default=None, min_length=3, max_length=500)
    reason: str = Field(..., min_length=3, max_length=500)


class PolicyRuleVerifyRequest(_ReviewerRequest):
    verified: bool = True
    clause_ref: str = Field(..., min_length=2, max_length=128)
    reviewer_id: str = Field(default="reviewer_default", min_length=2, max_length=128)
    reason: str = Field(..., min_length=3, max_length=500)


class ReviewCommentCreate(_ReviewerRequest):
    target_type: Literal["FIELD", "EXCEPTION", "SCENARIO", "COMPLIANCE", "DEAL"] = "DEAL"
    target_id: str = Field(..., min_length=1, max_length=64)
    user_id: str = Field(default="reviewer_default", min_length=2, max_length=128)
    comment_text: str = Field(..., min_length=2, max_length=1000)


class ReviewCommentView(BaseModel):
    comment_id: str
    deal_id: str
    user_id: str
    target_type: str
    target_id: str
    comment_text: str
    created_at: UtcDateTime

    model_config = ConfigDict(from_attributes=True)


class EvaluateRequest(BaseModel):
    scenario_id: str | None = None
    # None keeps the case's stored strict-mode setting; True/False changes it for every later evaluation.
    strict_clause_verification: bool | None = None
    actor_id: str = "analyst_default"


class EvidenceStateView(BaseModel):
    """Which files the figures come from."""

    revision: str
    extracted_at: UtcDateTime | None = None
    pending_files: list[str] = Field(default_factory=list)


class Phase3EvaluationSummary(BaseModel):
    deal_id: str
    active_scenario: ScenarioView | None = None
    scenarios: list[ScenarioView] = Field(default_factory=list)
    metrics: list[CalculatedMetricView] = Field(default_factory=list)
    compliance_tests: list[ComplianceTestView] = Field(default_factory=list)
    overrides: list[FieldOverrideView] = Field(default_factory=list)
    comments: list[ReviewCommentView] = Field(default_factory=list)
    overall_clearance_status: str
    clearance_blockers: list[str] = Field(default_factory=list)
    strict_clause_verification: bool = False
    # {"case": ..., "document": ...} when the case segment contradicts the cited listing segment.
    segment_conflict: dict[str, str] | None = None
    # [{"label": ..., "options": [{"doc_id", "file_name", "value"}]}] while exposure files disagree.
    exposure_conflict: list[dict[str, Any]] = Field(default_factory=list)
    # {"columns", "basis", "rows": [{"label", "cells"}], "note"}: the statements by year, each column with its accounting basis.
    financial_history: dict[str, Any] | None = None
    evidence: EvidenceStateView
    provisional_policy_notice: str
    llm_calls_made: int = 0
