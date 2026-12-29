"""Cited Extraction, Coverage Summary, and Exceptions endpoints (Phase 2)."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import get_db
from app.db.models import (
    Deal,
    DocumentPage,
    DocumentRecord,
    ExceptionRecord,
    ExtractedField,
    FieldOverride,
)
from app.schemas.extraction import (
    CoverageSummary,
    ExceptionView,
    ExtractedFieldView,
    ExtractRequest,
    ExtractionRunResponse,
)
from app.services.config_loader import load_field_catalog_raw
from app.services.document_classifier import RESTRICTED_CONFIDENTIALITY
from app.services.gap_reasons import exception_details
from app.services.extractor import (
    ExtractionRequestError,
    build_coverage_summary,
    run_deal_extraction,
    sync_offer_type_from_fields,
)
from app.services.extraction_audit import finalize_extraction_audit
from app.services.ocr_review_service import re_ocr_field, vision_fallback_field
from app.services.scenario_service import reassess_after_input_change

router = APIRouter(prefix="/api/cases/{deal_id}", tags=["extraction"])


def _get_deal_or_404(deal_id: str, db: Session) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Case '{deal_id}' was not found.",
        )
    return deal


def _field_to_view(
    f: ExtractedField,
    docs_by_id: dict[str, DocumentRecord],
    pages_by_id: dict[str, DocumentPage],
    deal_id: str,
    latest_override: FieldOverride | None = None,
) -> ExtractedFieldView:
    doc = docs_by_id.get(f.doc_id) if f.doc_id else None
    page = pages_by_id.get(f.page_id) if f.page_id else None
    crop_url = f"/api/cases/{deal_id}/artifacts/{f.crop_uri}" if f.crop_uri else None
    page_png_url = f"/api/cases/{deal_id}/artifacts/{page.png_uri}" if (page and page.png_uri) else None

    return ExtractedFieldView(
        field_id=f.field_id,
        deal_id=f.deal_id,
        doc_id=f.doc_id,
        doc_name=doc.file_name if doc else None,
        doc_type=doc.doc_type if doc else None,
        source_tier=doc.source_tier if doc else None,
        confidentiality=doc.confidentiality if doc else None,
        page_id=f.page_id,
        run_id=f.run_id,
        field_name=f.field_name,
        domain=f.domain,
        sot_domain=f.sot_domain,
        is_mandatory=f.is_mandatory,
        missing_severity=f.missing_severity,
        raw_value=f.raw_value,
        raw_unit=f.raw_unit,
        norm_dec=f.norm_dec,
        norm_unit=f.norm_unit,
        period=f.period,
        acct_basis=f.acct_basis,
        section_ref=f.section_ref,
        pdf_page_index=f.pdf_page_index,
        printed_page_label=f.printed_page_label,
        verbatim_quote=f.verbatim_quote,
        crop_url=crop_url,
        page_png_url=page_png_url,
        extraction_method=getattr(f, "extraction_method", "DETERMINISTIC_TEXT"),
        confidence=f.confidence,
        confidence_basis=f.confidence_basis,
        val_status=f.val_status,
        override_value=latest_override.revised_value if latest_override else None,
        override_unit=latest_override.revised_unit if latest_override else None,
        override_basis=latest_override.revised_basis if latest_override else None,
        override_by=latest_override.user_id if latest_override else None,
        override_reason=latest_override.reason if latest_override else None,
        corroborating_sources=_corroborating(f.corroborating_sources_json),
    )


def _corroborating(raw: str | None) -> list[dict]:
    if not raw:
        return []
    try:
        refs = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [r for r in refs if isinstance(r, dict)] if isinstance(refs, list) else []


def _exc_to_view(e: ExceptionRecord, details: dict[str, str]) -> ExceptionView:
    try:
        candidates = json.loads(e.conflict_candidates_json or "[]")
    except Exception:
        candidates = []
    return ExceptionView(
        exception_id=e.exception_id,
        deal_id=e.deal_id,
        category=e.category,
        severity=e.severity,
        linked_entity_type=e.linked_entity_type,
        linked_entity_id=e.linked_entity_id,
        conflict_candidates=candidates if isinstance(candidates, list) else [],
        trigger_detail=details.get(e.exception_id, e.trigger_detail),
        resolution_status=e.resolution_status,
    )


@router.post("/extract", response_model=ExtractionRunResponse)
def execute_extraction(
    deal_id: str,
    payload: ExtractRequest | None = None,
    db: Session = Depends(get_db),
) -> ExtractionRunResponse:
    """Run cited extraction, 6-tier SOT reconciliation, conflict checks, and coverage scoring."""
    deal = _get_deal_or_404(deal_id, db)
    req = payload or ExtractRequest()
    active_count = len(
        db.execute(
            select(DocumentRecord.doc_id).where(
                DocumentRecord.deal_id == deal_id, DocumentRecord.is_active.is_(True)
            )
        ).all()
    )
    if active_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active documents uploaded for this case. Upload documents before extracting.",
        )

    try:
        out = run_deal_extraction(
            db=db,
            deal=deal,
            doc_ids=req.doc_ids,
            use_llm_if_configured=req.use_llm_if_configured,
            confidence_threshold=req.confidence_threshold,
            actor_id=req.actor_id,
        )
    except ExtractionRequestError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    reassess_after_input_change(db, deal)
    sync_offer_type_from_fields(db, deal)
    # Recalculation can clear derived-field exceptions or add policy exceptions.
    exceptions = db.scalars(select(ExceptionRecord).where(ExceptionRecord.deal_id == deal_id)).all()
    out["coverage"]["open_exceptions_count"] = finalize_extraction_audit(db, deal)
    out["coverage"]["missing_critical_count"] = sum(1 for f in out["fields"] if f.val_status == "MISSING_CRITICAL")
    docs_by_id: dict[str, DocumentRecord] = out["docs_by_id"]
    pages = (
        db.execute(
            select(DocumentPage).where(DocumentPage.doc_id.in_(list(docs_by_id.keys())))
        )
        .scalars()
        .all()
        if docs_by_id
        else []
    )
    pages_by_id = {p.page_id: p for p in pages}

    run_obj = out["run"]
    details = exception_details(db, deal, exceptions)
    response = ExtractionRunResponse(
        run_id=run_obj.run_id,
        deal_id=deal.deal_id,
        model_name=run_obj.model_name,
        temperature=run_obj.temperature,
        duration_ms=run_obj.duration_ms or 0,
        run_ts=run_obj.run_ts,
        docs_scanned=out["docs_scanned"],
        local_only_isolated_docs=out["local_only_isolated_docs"],
        coverage=CoverageSummary(**out["coverage"]),
        fields=[_field_to_view(f, docs_by_id, pages_by_id, deal_id) for f in out["fields"]],
        exceptions=[_exc_to_view(e, details) for e in exceptions],
    )
    db.commit()
    return response


@router.get("/fields")
def list_extracted_fields(
    deal_id: str,
    domain: str | None = Query(default=None),
    val_status: str | None = Query(default=None),
    include_missing: bool = Query(default=True),
    db: Session = Depends(get_db),
) -> dict:
    """List extracted fields (with full page/quote/crop citations) and coverage summary."""
    _get_deal_or_404(deal_id, db)
    docs = (
        db.execute(select(DocumentRecord).where(DocumentRecord.deal_id == deal_id))
        .scalars()
        .all()
    )
    docs_by_id = {d.doc_id: d for d in docs}
    pages = (
        db.execute(
            select(DocumentPage).where(DocumentPage.doc_id.in_(list(docs_by_id.keys())))
        )
        .scalars()
        .all()
        if docs_by_id
        else []
    )
    pages_by_id = {p.page_id: p for p in pages}

    all_fields = (
        db.execute(
            select(ExtractedField)
            .where(ExtractedField.deal_id == deal_id)
            .order_by(ExtractedField.domain.asc(), ExtractedField.field_name.asc())
        )
        .scalars()
        .all()
    )
    all_exceptions = (
        db.execute(select(ExceptionRecord).where(ExceptionRecord.deal_id == deal_id))
        .scalars()
        .all()
    )

    local_cnt = sum(
        1 for d in docs if d.is_active and d.confidentiality in RESTRICTED_CONFIDENTIALITY
    )
    coverage = build_coverage_summary(
        stored_fields=list(all_fields),
        stored_exceptions=list(all_exceptions),
        catalog_raw=load_field_catalog_raw(),
        local_isolated_docs_count=local_cnt,
        external_llm_calls_made=0,
    )

    filtered = list(all_fields)
    if domain:
        filtered = [f for f in filtered if f.domain == domain]
    if val_status:
        filtered = [f for f in filtered if f.val_status == val_status]
    if not include_missing:
        filtered = [
            f
            for f in filtered
            if f.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}
        ]

    all_overrides = (
        db.execute(
            select(FieldOverride)
            .where(FieldOverride.deal_id == deal_id)
            .order_by(FieldOverride.created_at.asc())
        )
        .scalars()
        .all()
    )
    ov_map: dict[str, FieldOverride] = {o.field_id: o for o in all_overrides}

    return {
        "coverage": coverage,
        "fields": [
            _field_to_view(f, docs_by_id, pages_by_id, deal_id, ov_map.get(f.field_id)).model_dump()
            for f in filtered
        ],
    }


@router.get("/exceptions", response_model=list[ExceptionView])
def list_exceptions(deal_id: str, db: Session = Depends(get_db)) -> list[ExceptionView]:
    """Return all open/resolved Phase 2 exceptions for an IPO case."""
    deal = _get_deal_or_404(deal_id, db)
    rows = (
        db.execute(
            select(ExceptionRecord)
            .where(ExceptionRecord.deal_id == deal_id)
            .order_by(ExceptionRecord.severity.asc(), ExceptionRecord.category.asc())
        )
        .scalars()
        .all()
    )
    details = exception_details(db, deal, rows)
    return [_exc_to_view(r, details) for r in rows]


class FieldActionRequest(BaseModel):
    actor_id: str = "analyst_default"


@router.post("/fields/{field_id}/re-ocr")
def re_ocr_field_crop(deal_id: str, field_id: str, payload: FieldActionRequest | None = None, db: Session = Depends(get_db)):
    """Re-run OCR on the field crop with the alternate local engine; returns candidate text only."""
    deal = _get_deal_or_404(deal_id, db)
    return re_ocr_field(db, deal, field_id, (payload or FieldActionRequest()).actor_id)


@router.post("/fields/{field_id}/vision-fallback")
def vision_fallback_field_crop(deal_id: str, field_id: str, payload: FieldActionRequest | None = None, db: Session = Depends(get_db)):
    """Gated Vision fallback: public price-band ad crops only (403 for Policy / Exposure documents)."""
    deal = _get_deal_or_404(deal_id, db)
    return vision_fallback_field(db, deal, field_id, (payload or FieldActionRequest()).actor_id)
