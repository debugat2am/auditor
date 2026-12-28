"""[Proposal module M1] Document Vault endpoints: upload, classification, page index browser, and local assets."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import get_db
from app.db.models import Deal, DocumentPage, DocumentRecord
from app.schemas.document import (
    DocumentDetail,
    DocumentPageInfo,
    DocumentSummary,
    DocumentUploadResponse,
)
from app.services.document_classifier import RESTRICTED_CONFIDENTIALITY
from app.services.page_indexer import DuplicateDocumentError, ingest_and_index_document
from app.services.pdf_parser import CorruptedDocumentError
from app.services.synthetic_bundle import generate_synthetic_demo_bundle

router = APIRouter(prefix="/api/cases/{deal_id}", tags=["documents"])


def _get_deal_or_404(deal_id: str, db: Session) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Case '{deal_id}' was not found.",
        )
    return deal


def _doc_to_summary(doc: DocumentRecord, db: Session) -> DocumentSummary:
    ocr_count = (
        db.execute(
            select(func.count())
            .select_from(DocumentPage)
            .where(DocumentPage.doc_id == doc.doc_id, DocumentPage.ocr_used.is_(True))
        ).scalar()
        or 0
    )
    digital_count = max(0, int(doc.page_count or 0) - int(ocr_count))
    return DocumentSummary(
        doc_id=doc.doc_id,
        deal_id=doc.deal_id,
        file_name=doc.file_name,
        doc_type=doc.doc_type,
        source_tier=doc.source_tier,
        version_dt=doc.version_dt,
        source_owner=doc.source_owner,
        confidentiality=doc.confidentiality,
        local_only_isolated=doc.confidentiality in RESTRICTED_CONFIDENTIALITY,
        sha256=doc.sha256,
        supersedes_doc_id=doc.supersedes_doc_id,
        is_active=doc.is_active,
        is_synthetic_doc=doc.is_synthetic_doc,
        page_count=doc.page_count,
        ocr_pages_count=int(ocr_count),
        digital_pages_count=digital_count,
        retrieval_ts=doc.retrieval_ts,
        ingest_ts=doc.ingest_ts,
    )


@router.get("/documents", response_model=list[DocumentSummary])
def list_documents(deal_id: str, db: Session = Depends(get_db)) -> list[DocumentSummary]:
    """List all uploaded documents (active and superseded) for an IPO case."""
    _get_deal_or_404(deal_id, db)
    docs = (
        db.execute(
            select(DocumentRecord)
            .where(DocumentRecord.deal_id == deal_id)
            .order_by(DocumentRecord.source_tier.asc(), DocumentRecord.ingest_ts.desc())
        )
        .scalars()
        .all()
    )
    return [_doc_to_summary(d, db) for d in docs]


@router.post("/documents", response_model=DocumentUploadResponse, status_code=status.HTTP_201_CREATED)
def upload_document(
    deal_id: str,
    file: UploadFile = File(...),
    doc_type: str = Form("AUTO"),
    confidentiality: str = Form("AUTO"),
    version_dt: str = Form(""),
    source_owner: str = Form("analyst_default"),
    retrieval_ts: str = Form(""),
    supersedes_doc_id: str = Form(""),
    is_synthetic_doc: bool = Form(False),
    allow_ocr: bool = Form(True),
    db: Session = Depends(get_db),
) -> DocumentUploadResponse:
    """Validate, classify, store locally, and page-index an uploaded document.

    A plain function: FastAPI runs it in a worker thread, so OCR does not freeze other users.
    """
    deal = _get_deal_or_404(deal_id, db)
    content = file.file.read()

    try:
        res = ingest_and_index_document(
            db=db,
            deal=deal,
            file_name=file.filename or "upload.pdf",
            content=content,
            doc_type=doc_type,
            confidentiality=confidentiality,
            version_dt=version_dt,
            source_owner=source_owner,
            retrieval_ts=retrieval_ts,
            supersedes_doc_id=supersedes_doc_id.strip() or None,
            is_synthetic_doc=is_synthetic_doc,
            allow_ocr=allow_ocr,
        )
    except DuplicateDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "DUPLICATE_DOCUMENT",
                "message": str(exc),
                "existing_doc_id": exc.existing_doc_id,
                "existing_file_name": exc.existing_file_name,
                "sha256": exc.sha256,
            },
        ) from exc
    except CorruptedDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "INVALID_OR_CORRUPTED_DOCUMENT", "message": str(exc)},
        ) from exc

    return DocumentUploadResponse(
        status="indexed",
        document=_doc_to_summary(res.document, db),
        warnings=res.warnings,
        pages_indexed=len(res.pages),
        ocr_pages=res.ocr_pages,
        digital_pages=res.digital_pages,
        tables_detected=res.tables_detected,
        metadata_extra={"classification_basis": res.classification_basis},
    )


@router.get("/documents/{doc_id}", response_model=DocumentDetail)
def get_document_detail(deal_id: str, doc_id: str, db: Session = Depends(get_db)) -> DocumentDetail:
    """Return full indexed pages (digital text / OCR text / rendered PNG links) for a document."""
    _get_deal_or_404(deal_id, db)
    doc = db.get(DocumentRecord, doc_id)
    if doc is None or doc.deal_id != deal_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    pages = (
        db.execute(
            select(DocumentPage)
            .where(DocumentPage.doc_id == doc_id)
            .order_by(DocumentPage.pdf_page_index.asc())
        )
        .scalars()
        .all()
    )

    page_infos: list[DocumentPageInfo] = []
    for p in pages:
        preview = ""
        if p.text_uri:
            txt_abs = settings.STORAGE_ROOT / p.text_uri
            if txt_abs.exists():
                preview = txt_abs.read_text(encoding="utf-8")[:1600]
        tables = json.loads(p.tables_json) if p.tables_json else []
        png_url = f"/api/cases/{deal_id}/artifacts/{p.png_uri}" if p.png_uri else None
        page_infos.append(
            DocumentPageInfo(
                page_id=p.page_id,
                doc_id=p.doc_id,
                pdf_page_index=p.pdf_page_index,
                printed_page_label=p.printed_page_label,
                char_count=p.char_count,
                ocr_used=p.ocr_used,
                ocr_conf=p.ocr_conf,
                tables_count=len(tables),
                text_preview=preview,
                png_url=png_url,
            )
        )

    summary = _doc_to_summary(doc, db)
    return DocumentDetail(**summary.model_dump(), pages=page_infos)


@router.post("/load-synthetic-demo", response_model=list[DocumentUploadResponse])
def load_synthetic_demo_documents(deal_id: str, db: Session = Depends(get_db)) -> list[DocumentUploadResponse]:
    """Load the synthetic multi-document demo packet (allowed ONLY on `is_synthetic_demo=true` cases)."""
    deal = _get_deal_or_404(deal_id, db)
    if not deal.is_synthetic_demo:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Synthetic demo documents can only be loaded into a case marked `is_synthetic_demo=true`.",
        )

    bundle = generate_synthetic_demo_bundle(issuer_name=deal.issuer_name)
    responses: list[DocumentUploadResponse] = []
    for spec in bundle:
        try:
            res = ingest_and_index_document(
                db=db,
                deal=deal,
                file_name=spec.file_name,
                content=spec.content,
                doc_type=spec.doc_type,
                confidentiality=spec.confidentiality,
                version_dt=spec.version_dt,
                source_owner="synthetic_demo_generator",
                retrieval_ts=spec.version_dt,
                is_synthetic_doc=True,
                allow_ocr=True,
                actor_id="synthetic_demo",
            )
            responses.append(
                DocumentUploadResponse(
                    status="indexed",
                    document=_doc_to_summary(res.document, db),
                    warnings=res.warnings,
                    pages_indexed=len(res.pages),
                    ocr_pages=res.ocr_pages,
                    digital_pages=res.digital_pages,
                    tables_detected=res.tables_detected,
                    metadata_extra={"classification_basis": res.classification_basis},
                )
            )
        except DuplicateDocumentError:
            # Skip already-loaded synthetic items cleanly on idempotent demo re-click
            continue
    return responses


@router.get("/artifacts/{asset_path:path}")
def serve_deal_visual_artifact(deal_id: str, asset_path: str, db: Session = Depends(get_db)):
    """Serve deal-scoped PNG page renders or citation crops cleanly without path traversal."""
    _get_deal_or_404(deal_id, db)
    clean_rel = asset_path.replace("\\", "/").lstrip("/")
    allowed_prefixes = (f"pages/{deal_id}/", f"crops/{deal_id}/")
    if ".." in clean_rel or not clean_rel.startswith(allowed_prefixes):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid artifact path.")

    storage_root = settings.STORAGE_ROOT.resolve()
    target = (storage_root / clean_rel).resolve()
    if storage_root not in target.parents or not target.exists() or target.suffix.lower() != ".png":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artifact PNG not found.")
    return FileResponse(target, media_type="image/png")


@router.get("/documents/{doc_id}/section-index")
def get_document_section_index(deal_id: str, doc_id: str, db: Session = Depends(get_db)):
    """Chapter index (outline or headings) used to scope extraction domains to their chapters."""
    from app.db.models import DocumentPage
    from app.services.section_index import build_section_index

    _get_deal_or_404(deal_id, db)
    doc = db.get(DocumentRecord, doc_id)
    if doc is None or doc.deal_id != deal_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    pages = (
        db.execute(select(DocumentPage).where(DocumentPage.doc_id == doc_id).order_by(DocumentPage.pdf_page_index.asc()))
        .scalars()
        .all()
    )
    texts: dict[int, str] = {}
    for pg in pages:
        if pg.text_uri:
            tp = settings.STORAGE_ROOT / pg.text_uri
            if tp.exists():
                texts[pg.pdf_page_index] = tp.read_text(encoding="utf-8")
    return build_section_index(doc.file_path, texts, page_count=len(pages)).to_dict()
