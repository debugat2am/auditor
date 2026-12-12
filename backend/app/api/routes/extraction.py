"""Cited Extraction, Coverage Summary, and Exceptions endpoints (Phase 2)."""

from __future__ import annotations

import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import get_db
from app.db.models import (
    AuditEvent,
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
from app.services.extractor import build_coverage_summary, run_deal_extraction
from app.services.llm_adapter import transcribe_public_ad
from app.services.ocr_provider import RapidOCRProvider, TesseractProvider, get_ocr_provider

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
        override_by=latest_override.user_id if latest_override else None,
        override_reason=latest_override.reason if latest_override else None,
    )


def _exc_to_view(e: ExceptionRecord) -> ExceptionView:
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
        trigger_detail=e.trigger_detail,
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

    out = run_deal_extraction(
        db=db,
        deal=deal,
        doc_ids=req.doc_ids,
        use_llm_if_configured=req.use_llm_if_configured,
        confidence_threshold=req.confidence_threshold,
        actor_id=req.actor_id,
    )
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
    return ExtractionRunResponse(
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
        exceptions=[_exc_to_view(e) for e in out["exceptions"]],
    )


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
    _get_deal_or_404(deal_id, db)
    rows = (
        db.execute(
            select(ExceptionRecord)
            .where(ExceptionRecord.deal_id == deal_id)
            .order_by(ExceptionRecord.severity.asc(), ExceptionRecord.category.asc())
        )
        .scalars()
        .all()
    )
    return [_exc_to_view(r) for r in rows]


def _review_crop(db: Session, deal_id: str, field_id: str, *, vision: bool):
    field = db.get(ExtractedField, field_id)
    if not field or field.deal_id != deal_id or not field.doc_id:
        raise HTTPException(404, "Cited field not found.")
    doc = db.get(DocumentRecord, field.doc_id)
    if not doc or doc.deal_id != deal_id or not doc.is_active:
        raise HTTPException(404, "Active document not found.")

    event = AuditEvent(
        event_id=f"evt-{uuid4().hex}", deal_id=deal_id, actor_id="analyst_default",
        role="ANALYST", action_type="VISION_FALLBACK" if vision else "RE_OCR",
        source_ref=field_id, reason="Evidence crop review",
    )
    provider = "gemini" if vision else "local"
    outcome = "failed"
    try:
        if vision:
            if doc.confidentiality != "PUBLIC_FILING" or doc.doc_type != "PRICE_BAND_AD":
                raise HTTPException(403, "Vision is limited to public price-band ads.")
            if settings.LLM_PROVIDER.lower() != "gemini" or not settings.GEMINI_API_KEY.strip():
                raise HTTPException(503, "Vision requires Gemini to be configured on the server.")
        if not field.crop_uri:
            raise HTTPException(404, "No evidence crop available.")
        root = (settings.STORAGE_ROOT / "crops" / deal_id).resolve()
        path = (settings.STORAGE_ROOT / field.crop_uri).resolve()
        if (path.parent != root or not path.name.startswith(f"{doc.doc_id}_p")
                or path.suffix != ".png" or not path.is_file()):
            raise HTTPException(404, "Evidence crop not found.")
        png = path.read_bytes()
        if vision:
            text = transcribe_public_ad(png)
        else:
            primary = get_ocr_provider(settings.OCR_BACKEND)
            alternate = TesseractProvider() if primary.name == "rapidocr" else RapidOCRProvider()
            provider = alternate.name
            if not alternate.is_available():
                raise HTTPException(503, f"Alternate OCR engine {provider} unavailable.")
            text = alternate.extract_text(png).text
        outcome = "success" if text else "empty"
        return {"provider": provider, "text": text}
    except HTTPException as exc:
        outcome = f"HTTP {exc.status_code}"
        raise
    except Exception as exc:
        raise HTTPException(502, "Crop transcription failed.") from exc
    finally:
        event.after_json = json.dumps({"doc_id": doc.doc_id, "provider": provider, "outcome": outcome})
        db.add(event)
        db.commit()


@router.post("/fields/{field_id}/re-ocr")
def re_ocr(deal_id: str, field_id: str, db: Session = Depends(get_db)):
    return _review_crop(db, deal_id, field_id, vision=False)


@router.post("/fields/{field_id}/vision-fallback")
def vision_fallback(deal_id: str, field_id: str, db: Session = Depends(get_db)):
    return _review_crop(db, deal_id, field_id, vision=True)
