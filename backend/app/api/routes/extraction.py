"""Cited Extraction, Coverage Summary, and Exceptions endpoints (Phase 2)."""

from __future__ import annotations

import json
from pathlib import Path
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
from app.services.access_control import (
    REDACTED,
    AccessContext,
    can_view_confidentiality,
    require_access_context,
    require_write_access,
)
from app.services.config_loader import load_field_catalog_raw
from app.services.document_classifier import RESTRICTED_CONFIDENTIALITY
from app.services.extractor import build_coverage_summary, run_deal_extraction
from app.services.ocr_provider import get_ocr_provider, get_vision_provider

router = APIRouter(prefix="/api/cases/{deal_id}", tags=["extraction"])

# Document types eligible for the guarded external Vision fallback (public price-band ads only).
_VISION_ELIGIBLE_DOC_TYPES = frozenset({"PRICE_BAND_AD"})
_VISION_ELIGIBLE_TIERS = frozenset({"PUBLIC_FILING", "LICENSED_EXTERNAL"})


def _get_deal_or_404(deal_id: str, db: Session) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Case '{deal_id}' was not found.",
        )
    return deal


def _resolve_crop_png(deal_id: str, crop_uri: str | None) -> Path:
    """Resolve a field crop URI to an on-disk PNG using the same traversal guards as artifact serving."""
    clean_rel = (crop_uri or "").replace("\\", "/").lstrip("/")
    allowed_prefixes = (f"pages/{deal_id}/", f"crops/{deal_id}/")
    if not clean_rel or ".." in clean_rel or not clean_rel.startswith(allowed_prefixes):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid crop artifact path.")
    storage_root = settings.STORAGE_ROOT.resolve()
    target = (storage_root / clean_rel).resolve()
    if storage_root not in target.parents or not target.exists() or target.suffix.lower() != ".png":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Crop artifact PNG not found.")
    return target


def _field_or_404(deal_id: str, field_id: str, db: Session) -> ExtractedField:
    field = db.get(ExtractedField, field_id)
    if field is None or field.deal_id != deal_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Extracted field not found.")
    return field


def _single_field_view(
    field: ExtractedField, deal_id: str, db: Session, ctx: AccessContext
) -> ExtractedFieldView:
    doc = db.get(DocumentRecord, field.doc_id) if field.doc_id else None
    page = db.get(DocumentPage, field.page_id) if field.page_id else None
    docs_by_id = {doc.doc_id: doc} if doc else {}
    pages_by_id = {page.page_id: page} if page else {}
    return _field_to_view(field, docs_by_id, pages_by_id, deal_id, ctx)


def _field_to_view(
    f: ExtractedField,
    docs_by_id: dict[str, DocumentRecord],
    pages_by_id: dict[str, DocumentPage],
    deal_id: str,
    ctx: AccessContext,
    latest_override: FieldOverride | None = None,
) -> ExtractedFieldView:
    doc = docs_by_id.get(f.doc_id) if f.doc_id else None
    page = pages_by_id.get(f.page_id) if f.page_id else None
    # GAP-15: fields sourced from restricted documents have their values/evidence masked for callers
    # without restricted clearance; non-confidential metadata (name/domain/status) stays visible.
    visible = can_view_confidentiality(ctx, doc.confidentiality if doc else None)
    crop_url = f"/api/cases/{deal_id}/artifacts/{f.crop_uri}" if (visible and f.crop_uri) else None
    page_png_url = (
        f"/api/cases/{deal_id}/artifacts/{page.png_uri}" if (visible and page and page.png_uri) else None
    )

    return ExtractedFieldView(
        field_id=f.field_id,
        deal_id=f.deal_id,
        doc_id=f.doc_id,
        doc_name=(doc.file_name if doc else None) if visible else REDACTED,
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
        raw_value=f.raw_value if visible else REDACTED,
        raw_unit=f.raw_unit if visible else None,
        norm_dec=f.norm_dec if visible else None,
        norm_unit=f.norm_unit if visible else None,
        period=f.period,
        acct_basis=f.acct_basis,
        section_ref=(f.section_ref if visible else REDACTED),
        pdf_page_index=f.pdf_page_index,
        printed_page_label=f.printed_page_label,
        verbatim_quote=(f.verbatim_quote if visible else REDACTED),
        crop_url=crop_url,
        page_png_url=page_png_url,
        extraction_method=getattr(f, "extraction_method", "DETERMINISTIC_TEXT"),
        confidence=f.confidence,
        confidence_basis=f.confidence_basis,
        val_status=f.val_status,
        override_value=(latest_override.revised_value if latest_override else None) if visible else REDACTED,
        override_unit=(latest_override.revised_unit if latest_override else None) if visible else None,
        override_by=latest_override.user_id if latest_override else None,
        override_reason=(latest_override.reason if latest_override else None) if visible else REDACTED,
    )


def _exc_to_view(e: ExceptionRecord, ctx: AccessContext) -> ExceptionView:
    try:
        candidates = json.loads(e.conflict_candidates_json or "[]")
    except Exception:
        candidates = []
    candidates = candidates if isinstance(candidates, list) else []
    # GAP-15: exposure-linked and policy-breach exceptions can embed restricted exposure evidence;
    # mask their detail/candidates for callers without restricted clearance.
    from app.services.access_control import EXPOSURE_DEPENDENT_RULE_IDS

    restricted_exc = (
        e.category == "POLICY_BREACH_OR_AMBIGUITY" or e.linked_entity_id in EXPOSURE_DEPENDENT_RULE_IDS
    )
    if restricted_exc and not ctx.can_view_restricted:
        trigger_detail = REDACTED
        candidates = []
    else:
        trigger_detail = e.trigger_detail
    return ExceptionView(
        exception_id=e.exception_id,
        deal_id=e.deal_id,
        category=e.category,
        severity=e.severity,
        linked_entity_type=e.linked_entity_type,
        linked_entity_id=e.linked_entity_id,
        conflict_candidates=candidates,
        trigger_detail=trigger_detail,
        resolution_status=e.resolution_status,
    )


@router.post("/extract", response_model=ExtractionRunResponse)
def execute_extraction(
    deal_id: str,
    payload: ExtractRequest | None = None,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> ExtractionRunResponse:
    """Run cited extraction, 6-tier SOT reconciliation, conflict checks, and coverage scoring."""
    require_write_access(ctx)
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
        fields=[_field_to_view(f, docs_by_id, pages_by_id, deal_id, ctx) for f in out["fields"]],
        exceptions=[_exc_to_view(e, ctx) for e in out["exceptions"]],
    )


@router.get("/fields")
def list_extracted_fields(
    deal_id: str,
    domain: str | None = Query(default=None),
    val_status: str | None = Query(default=None),
    include_missing: bool = Query(default=True),
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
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
            _field_to_view(f, docs_by_id, pages_by_id, deal_id, ctx, ov_map.get(f.field_id)).model_dump()
            for f in filtered
        ],
    }


@router.get("/exceptions", response_model=list[ExceptionView])
def list_exceptions(
    deal_id: str,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> list[ExceptionView]:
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
    return [_exc_to_view(r, ctx) for r in rows]


@router.post("/fields/{field_id}/re-ocr", response_model=ExtractedFieldView)
def reocr_field_crop(
    deal_id: str,
    field_id: str,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> ExtractedFieldView:
    """Re-run OCR locally on a field's saved citation crop (GAP-10, Exhibit A).

    Fully local/offline (RapidOCR -> Tesseract), zero network. Enforces Unit 4A write + confidentiality
    gates and preserves the prior extracted value in the immutable audit ledger.
    """
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    field = _field_or_404(deal_id, field_id, db)

    doc = db.get(DocumentRecord, field.doc_id) if field.doc_id else None
    # GAP-15: a caller without restricted clearance must not re-OCR a restricted-document crop
    # (doing so would surface the very text that Unit 4A masks for that caller).
    if doc is not None and not can_view_confidentiality(ctx, doc.confidentiality):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Re-OCR of a restricted-confidentiality document crop requires restricted clearance.",
        )
    if not field.crop_uri:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This field has no saved citation crop to re-OCR.",
        )

    target = _resolve_crop_png(deal_id, field.crop_uri)
    image_bytes = target.read_bytes()
    provider = get_ocr_provider(settings.OCR_BACKEND)
    result = provider.extract_text(image_bytes)  # local, offline — no network

    before = {
        "raw_value": field.raw_value,
        "extraction_method": field.extraction_method,
        "confidence": field.confidence,
    }
    field.raw_value = result.text
    field.extraction_method = "OCR_REOCR"
    field.confidence = float(result.confidence)
    field.confidence_basis = f"Local Re-OCR via {result.provider} on citation crop"
    db.flush()
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=ctx.effective_role,
            role=ctx.effective_role,
            action_type="FIELD_REOCR_CROP",
            source_ref=f"{field.field_id}:{field.field_name} (crop={field.crop_uri}; provider={result.provider})",
            before_json=json.dumps(before),
            after_json=json.dumps(
                {
                    "raw_value": field.raw_value,
                    "extraction_method": field.extraction_method,
                    "confidence": field.confidence,
                }
            ),
            reason="Local offline Re-OCR of Exhibit A citation crop (original value preserved).",
            version_tag=deal.active_ver,
        )
    )
    db.commit()
    db.refresh(field)
    return _single_field_view(field, deal_id, db, ctx)


@router.post("/fields/{field_id}/vision-fallback", response_model=ExtractedFieldView)
def vision_fallback_field_crop(
    deal_id: str,
    field_id: str,
    db: Session = Depends(get_db),
    ctx: AccessContext = Depends(require_access_context),
) -> ExtractedFieldView:
    """Strictly guarded external Vision fallback for PUBLIC_FILING price-band-ad crops only (GAP-10).

    Disabled by default. Ineligible documents (INTERNAL_POLICY, RESTRICTED_EXPOSURE, RHP, or any
    non-PRICE_BAND_AD type) return 403 BEFORE any provider is consulted, so their content is never
    transmitted externally even when a provider is configured.
    """
    require_write_access(ctx)
    deal = _get_deal_or_404(deal_id, db)
    field = _field_or_404(deal_id, field_id, db)

    doc = db.get(DocumentRecord, field.doc_id) if field.doc_id else None
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The owning document for this field was not found.",
        )
    # HARD EGRESS GUARD (evaluated before any provider call): only public price-band advertisements.
    eligible = doc.doc_type in _VISION_ELIGIBLE_DOC_TYPES and doc.confidentiality in _VISION_ELIGIBLE_TIERS
    if not eligible:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Vision fallback is restricted to PUBLIC_FILING price-band advertisement documents. "
                "This document is not eligible and its content will not be transmitted externally."
            ),
        )
    # Defensive 4A clearance check (public tiers are viewable by all, but keep the gate explicit).
    if not can_view_confidentiality(ctx, doc.confidentiality):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient clearance.")

    provider = get_vision_provider()
    if not provider.is_enabled():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Vision fallback is disabled (offline / not configured). No external call was made.",
        )
    if not field.crop_uri:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This field has no saved citation crop for vision fallback.",
        )

    target = _resolve_crop_png(deal_id, field.crop_uri)
    image_bytes = target.read_bytes()
    result = provider.run_vision_ocr(image_bytes)

    before = {
        "raw_value": field.raw_value,
        "extraction_method": field.extraction_method,
        "confidence": field.confidence,
    }
    field.raw_value = result.text
    field.extraction_method = "VISION_FALLBACK"
    field.confidence = float(result.confidence)
    field.confidence_basis = f"External Vision fallback via {result.provider} on public price-band ad crop"
    db.flush()
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=ctx.effective_role,
            role=ctx.effective_role,
            action_type="VISION_FALLBACK_CROP",
            source_ref=f"{field.field_id}:{field.field_name} (doc_type={doc.doc_type}; provider={result.provider})",
            before_json=json.dumps(before),
            after_json=json.dumps(
                {
                    "raw_value": field.raw_value,
                    "extraction_method": field.extraction_method,
                    "confidence": field.confidence,
                }
            ),
            reason="External Vision fallback on PUBLIC_FILING price-band-ad crop (original value preserved).",
            version_tag=deal.active_ver,
        )
    )
    db.commit()
    db.refresh(field)
    return _single_field_view(field, deal_id, db, ctx)
