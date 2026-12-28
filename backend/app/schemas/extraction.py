"""Pydantic schemas for cited Field Extraction, Conflicts, Exceptions, and Coverage."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.schemas.common import UtcDateTime
from pydantic import BaseModel, Field


class ExtractRequest(BaseModel):
    doc_ids: list[str] | None = None
    use_llm_if_configured: bool = False
    confidence_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    actor_id: str = "analyst_default"


class ExtractedFieldView(BaseModel):
    field_id: str
    deal_id: str
    doc_id: str | None = None
    doc_name: str | None = None
    doc_type: str | None = None
    source_tier: int | None = None
    confidentiality: str | None = None
    page_id: str | None = None
    run_id: str | None = None
    field_name: str
    domain: str
    sot_domain: str
    is_mandatory: bool
    missing_severity: str
    raw_value: str | None = None
    raw_unit: str | None = None
    norm_dec: str | None = None
    norm_unit: str | None = None
    period: str
    acct_basis: str
    section_ref: str | None = None
    pdf_page_index: int | None = None
    printed_page_label: str | None = None
    verbatim_quote: str | None = None
    crop_url: str | None = None
    page_png_url: str | None = None
    extraction_method: str
    confidence: float
    confidence_basis: str | None = None
    val_status: str
    override_value: str | None = None
    override_unit: str | None = None
    override_basis: str | None = None
    override_by: str | None = None
    override_reason: str | None = None
    # Same-value readings from other pages or bases (document, page, quote, basis); evidence only.
    corroborating_sources: list[dict[str, Any]] = Field(default_factory=list)


class ExceptionView(BaseModel):
    exception_id: str
    deal_id: str
    category: str
    severity: str
    linked_entity_type: str
    linked_entity_id: str
    conflict_candidates: list[dict[str, Any]] = Field(default_factory=list)
    trigger_detail: str
    resolution_status: str


class CoverageSummary(BaseModel):
    catalog_version: str
    catalog_reconciled_with_detailed_data_doc: bool
    catalog_reconciliation_notice: str
    total_catalog_fields: int
    critical_catalog_fields: int
    populated_catalog_fields: int
    not_applicable_fields: int = 0
    applicable_catalog_fields: int | None = None
    populated_pct: float  # of applicable fields
    provisional_only_fields: int = 0  # every value waits for a reviewer
    disputed_only_fields: int = 0  # every value is disputed, or waits beside a disputed one
    partly_held_fields: int = 0  # counted as populated, but the value of some year is held
    value_rows: int = 0  # one row for each field, year and basis
    usable_value_rows: int = 0
    cited_value_rows: int = 0  # usable rows with a document, a page and a quote
    cited_populated_fields: int  # fields whose usable rows are all cited
    cited_pct: float | None  # cited_value_rows of usable_value_rows; None when no row is usable
    missing_critical_count: int
    missing_non_critical_count: int
    conflicting_fields_count: int
    needs_review_count: int
    open_exceptions_count: int
    local_isolated_docs_count: int
    external_llm_calls_made: int


class ExtractionRunResponse(BaseModel):
    run_id: str
    deal_id: str
    model_name: str
    temperature: float
    duration_ms: int
    run_ts: UtcDateTime
    docs_scanned: int
    local_only_isolated_docs: list[str]
    coverage: CoverageSummary
    fields: list[ExtractedFieldView]
    exceptions: list[ExceptionView]
