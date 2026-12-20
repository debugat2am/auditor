"""Pydantic schemas for Document Vault, ingestion, and Page Indexing."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.schemas.common import UtcDateTime
from pydantic import BaseModel, ConfigDict, Field


class DocumentSummary(BaseModel):
    doc_id: str
    deal_id: str
    file_name: str
    doc_type: str
    source_tier: int
    version_dt: str | None = None
    source_owner: str
    confidentiality: str
    local_only_isolated: bool = False
    sha256: str
    supersedes_doc_id: str | None = None
    is_active: bool
    is_synthetic_doc: bool
    page_count: int
    ocr_pages_count: int = 0
    digital_pages_count: int = 0
    retrieval_ts: str | None = None
    ingest_ts: UtcDateTime

    model_config = ConfigDict(from_attributes=True)


class DocumentPageInfo(BaseModel):
    page_id: str
    doc_id: str
    pdf_page_index: int
    printed_page_label: str | None = None
    char_count: int
    ocr_used: bool
    ocr_conf: float | None = None
    tables_count: int = 0
    text_preview: str = ""
    png_url: str | None = None


class DocumentDetail(DocumentSummary):
    pages: list[DocumentPageInfo] = Field(default_factory=list)


class DocumentUploadResponse(BaseModel):
    status: str
    document: DocumentSummary
    warnings: list[str] = Field(default_factory=list)
    pages_indexed: int
    ocr_pages: int
    digital_pages: int
    tables_detected: int
    metadata_extra: dict[str, Any] = Field(default_factory=dict)
