"""Pydantic request and response schemas for AUditor Phase 1 baseline APIs."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from app.schemas.common import UtcDateTime
from pydantic import BaseModel, ConfigDict, Field


class PolicyRuleSummary(BaseModel):
    rule_id: str
    lifecycle_stage: str
    clause_ref: str
    verified: bool
    threshold_expr: str
    uc2_verbatim_rule: str

    model_config = ConfigDict(from_attributes=True)


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app_name: str
    version: str
    code_revision: str = "unknown"
    python_version: str
    database: dict[str, Any]
    configs: dict[str, Any]
    storage: dict[str, Any]
    capabilities: dict[str, Any]
    public_demo_mode: bool = False


class CaseCreate(BaseModel):
    issuer_name: str = Field(..., min_length=2, max_length=255)
    segment: Literal["MAINBOARD", "SME"] = "MAINBOARD"
    offer_type: Literal["FRESH", "OFS", "MIXED", "UNKNOWN"] = "UNKNOWN"
    appraisal_as_of_date: str = Field(..., min_length=8, max_length=64)
    prepared_by: str = Field(default="analyst_default", min_length=2, max_length=128)
    is_synthetic_demo: bool = False


class CaseSummary(BaseModel):
    deal_id: str
    issuer_name: str
    segment: str
    offer_type: str
    appraisal_as_of_date: str
    active_ver: str
    status: str
    is_synthetic_demo: bool
    prepared_by: str
    approved_by: str | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime
    document_count: int = 0
    extracted_fields_count: int = 0
    pending_fields_count: int = 0
    open_conflicts_count: int = 0
    open_exceptions_count: int = 0
    policy_gate_status: str = "NOT_EVALUATED"

    model_config = ConfigDict(from_attributes=True)


class AuditEventSummary(BaseModel):
    event_id: str
    deal_id: str
    actor_id: str
    role: str
    action_type: str
    ts: UtcDateTime
    source_ref: str | None = None
    reason: str | None = None
    version_tag: str

    model_config = ConfigDict(from_attributes=True)


class CaseDetail(CaseSummary):
    recent_audit_events: list[AuditEventSummary] = Field(default_factory=list)
    seeded_policy_rules_count: int = 0
    exceptions_count: int = 0
