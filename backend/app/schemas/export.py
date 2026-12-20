"""Pydantic schemas for Phase 4 Exports, Number-Lock, Excel Parity, and DOCX/PDF Sync."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.schemas.common import UtcDateTime
from pydantic import BaseModel, Field


class ExportFileArtifact(BaseModel):
    key: str
    label: str
    file_name: str
    format: str
    size_bytes: int
    download_url: str


class ExcelParityCheckResult(BaseModel):
    recalc_backend: str
    recalc_succeeded: bool
    formula_error_cells: list[dict[str, str]] = Field(default_factory=list)
    parity_checks: list[dict[str, Any]] = Field(default_factory=list)
    all_parity_passed: bool
    warnings: list[str] = Field(default_factory=list)


class DocxPdfSyncResult(BaseModel):
    conversion_backend: str
    toc_updated: bool
    headers_footers_updated: bool
    bookmarks_exported: bool
    docx_sections_count: int
    pdf_page_count: int
    headings_matched: int
    headings_total: int
    sync_passed: bool
    preview_image_urls: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


class NumberLockResult(BaseModel):
    tokens_registered: int
    tokens_referenced: int
    missing_tokens: list[str] = Field(default_factory=list)
    unbound_literal_violations: list[str] = Field(default_factory=list)
    number_lock_passed: bool


class ExportGenerateRequest(BaseModel):
    actor_id: str = "analyst_default"
    use_llm_prose_if_configured: bool = False
    allow_draft_with_blockers: bool = True


class ExportBundleSummary(BaseModel):
    export_run_id: str
    deal_id: str
    generated_at: UtcDateTime
    is_synthetic_demo: bool
    has_unverified_clauses: bool
    clearance_status: str
    number_lock: NumberLockResult
    excel_parity: ExcelParityCheckResult
    docx_pdf_sync: DocxPdfSyncResult
    artifacts: list[ExportFileArtifact] = Field(default_factory=list)
    provisional_notice: str
    stale_since: UtcDateTime | None = None
    stale_reason: str | None = None


class ICNoteSectionView(BaseModel):
    """One IC Note section as last generated. `rev_status` is the stored status: no per-section sign-off exists."""

    section_id: str
    order_idx: int
    section_name: str
    rev_status: str
    narrative: str
    verified_facts: list[Any] = Field(default_factory=list)
    calculated_facts: dict[str, Any] = Field(default_factory=dict)
    sources: list[Any] = Field(default_factory=list)


class ICNoteSectionsResponse(BaseModel):
    deal_id: str
    sections: list[ICNoteSectionView]
    # Genuine decision state from the case's latest scenario; never inferred from the note itself.
    scenario_status: str | None = None
    approved_by: str | None = None
    approved_at: UtcDateTime | None = None
    review_note: str
