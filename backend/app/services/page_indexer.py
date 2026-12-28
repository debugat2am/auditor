"""[Proposal module M2/M3] Document Vault ingestion, SHA-256 deduplication, page indexing, and PNG crops."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import pymupdf
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import AuditEvent, ComplianceTest, Deal, DocumentPage, DocumentRecord
from app.services.case_integrity import is_evidence
from app.services.document_classifier import (
    ALLOWED_EXTENSIONS,
    MAX_UPLOAD_BYTES,
    classify_document,
    compute_sha256,
    sanitize_filename,
)
from app.services.page_gaps import page_gap_warning
from app.services.pdf_parser import CorruptedDocumentError, DocumentParser
from app.services.policy_engine import evaluate_policy_compliance
from app.services.scenario_service import expire_approval, get_latest_scenario


class DuplicateDocumentError(ValueError):
    """Raised when an active document with identical SHA-256 already exists in the deal."""

    def __init__(self, existing_doc_id: str, existing_file_name: str, sha256: str) -> None:
        self.existing_doc_id = existing_doc_id
        self.existing_file_name = existing_file_name
        self.sha256 = sha256
        super().__init__(
            f"Duplicate SHA-256 '{sha256[:12]}...' matches active document "
            f"'{existing_file_name}' ({existing_doc_id})."
        )


@dataclass(slots=True)
class IngestResult:
    document: DocumentRecord
    pages: list[DocumentPage]
    warnings: list[str]
    ocr_pages: int
    digital_pages: int
    tables_detected: int
    classification_basis: str


def ingest_and_index_document(
    db: Session,
    deal: Deal,
    file_name: str,
    content: bytes,
    doc_type: str = "AUTO",
    confidentiality: str = "AUTO",
    version_dt: str | None = None,
    source_owner: str = "analyst_default",
    retrieval_ts: str | None = None,
    supersedes_doc_id: str | None = None,
    is_synthetic_doc: bool = False,
    allow_ocr: bool = True,
    actor_id: str = "analyst_default",
    parser: DocumentParser | None = None,
) -> IngestResult:
    """Validate, parse, classify, persist, and page-index an uploaded document."""
    safe_name = sanitize_filename(file_name)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise CorruptedDocumentError(
            f"Extension '{ext}' is not supported. Allowed: {sorted(ALLOWED_EXTENSIONS)}"
        )
    if len(content) > MAX_UPLOAD_BYTES:
        raise CorruptedDocumentError(
            f"File exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB safety limit."
        )

    sha256_hex = compute_sha256(content)
    dup = db.execute(
        select(DocumentRecord).where(
            DocumentRecord.deal_id == deal.deal_id,
            DocumentRecord.sha256 == sha256_hex,
            DocumentRecord.is_active.is_(True),
        )
    ).scalar_one_or_none()
    if dup is not None:
        # Persist explicit audit trace of duplicate upload rejection before returning HTTP 409
        db.add(
            AuditEvent(
                event_id=f"evt-{uuid4().hex[:12]}",
                deal_id=deal.deal_id,
                actor_id=actor_id,
                role="ANALYST",
                action_type="DUPLICATE_DOCUMENT_REJECTED",
                source_ref=f"{safe_name} (sha256={sha256_hex[:12]})",
                reason=f"Matched existing active document {dup.doc_id} ({dup.file_name})",
                version_tag=deal.active_ver,
            )
        )
        db.commit()
        raise DuplicateDocumentError(dup.doc_id, dup.file_name, sha256_hex)

    superseded_target: DocumentRecord | None = None
    if supersedes_doc_id:
        superseded_target = db.get(DocumentRecord, supersedes_doc_id)
        if superseded_target is None or superseded_target.deal_id != deal.deal_id:
            raise CorruptedDocumentError(
                f"supersedes_doc_id '{supersedes_doc_id}' was not found in deal '{deal.deal_id}'."
            )

    doc_parser = parser or DocumentParser()
    read_started = time.perf_counter()
    parsed_pages = doc_parser.parse_bytes(safe_name, content, allow_ocr=allow_ocr)
    read_seconds = round(time.perf_counter() - read_started, 1)
    sample_text = "\n".join(p.combined_text[:4500] for p in parsed_pages[:2])
    cls_res = classify_document(
        file_name=safe_name,
        requested_doc_type=doc_type,
        requested_confidentiality=confidentiality,
        sample_text=sample_text,
    )

    if superseded_target is not None and is_evidence(superseded_target.doc_type) and not is_evidence(cls_res.doc_type):
        raise CorruptedDocumentError(
            f"A sample template cannot replace evidence. '{superseded_target.file_name}' stays active."
        )

    doc_id = f"doc-{uuid4().hex[:10]}"
    uploads_dir = settings.STORAGE_ROOT / "uploads" / deal.deal_id
    pages_dir = settings.STORAGE_ROOT / "pages" / deal.deal_id / doc_id
    uploads_dir.mkdir(parents=True, exist_ok=True)
    pages_dir.mkdir(parents=True, exist_ok=True)

    stored_upload_path = uploads_dir / f"{doc_id}_{safe_name}"
    stored_upload_path.write_bytes(content)

    if superseded_target is not None:
        superseded_target.is_active = False

    doc_record = DocumentRecord(
        doc_id=doc_id,
        deal_id=deal.deal_id,
        file_name=safe_name,
        doc_type=cls_res.doc_type,
        source_tier=cls_res.source_tier,
        version_dt=(version_dt or "").strip() or None,
        source_owner=source_owner.strip() or "analyst_default",
        confidentiality=cls_res.confidentiality,
        sha256=sha256_hex,
        supersedes_doc_id=superseded_target.doc_id if superseded_target else None,
        is_active=True,
        is_synthetic_doc=bool(is_synthetic_doc or deal.is_synthetic_demo),
        page_count=len(parsed_pages),
        file_path=str(stored_upload_path),
        retrieval_ts=(retrieval_ts or "").strip() or None,
    )
    db.add(doc_record)
    db.flush()

    page_records: list[DocumentPage] = []
    ocr_pages = 0
    digital_pages = 0
    tables_detected = 0
    warnings: list[str] = []

    if cls_res.doc_type == "SAMPLE_TEMPLATE":
        warnings.append(
            "TIER_6_TEMPLATE_ONLY: Sample templates are indexed for format/formula reconciliation only and blocked from ExtractedField SOT."
        )
    if not allow_ocr and any(len(p.digital_text) < 40 for p in parsed_pages):
        warnings.append("Some pages had low digital text while OCR was disabled.")
    if repaired := sum(p.digits_missing and p.ocr_used for p in parsed_pages):
        warnings.append(f"{repaired} page(s) had text without its digits; the printed numbers were read by OCR.")

    if unread := [str(p.pdf_page_index) for p in parsed_pages if p.digits_missing and not p.ocr_used]:
        warnings.append(
            f"The digits are missing from the text of page(s) {', '.join(unread)} and OCR did not run. "
            "Numbers on these pages were not read; check them by hand."
        )

    if gap := page_gap_warning(safe_name, [(p.pdf_page_index, p.printed_page_label) for p in parsed_pages], cls_res.doc_type):
        warnings.append(gap)

    for parsed in parsed_pages:
        if parsed.ocr_used:
            ocr_pages += 1
            if parsed.ocr_conf is not None and parsed.ocr_conf < 0.70:
                warnings.append(
                    f"Page {parsed.pdf_page_index}: Low OCR confidence ({parsed.ocr_conf:.2f}); manual PNG review recommended."
                )
        else:
            digital_pages += 1
        tables_detected += len(parsed.tables)

        png_rel = f"pages/{deal.deal_id}/{doc_id}/page_{parsed.pdf_page_index:04d}.png"
        txt_rel = f"pages/{deal.deal_id}/{doc_id}/page_{parsed.pdf_page_index:04d}.txt"
        (settings.STORAGE_ROOT / png_rel).write_bytes(parsed.png_bytes)
        (settings.STORAGE_ROOT / txt_rel).write_text(parsed.combined_text, encoding="utf-8")

        p_rec = DocumentPage(
            page_id=f"pg-{uuid4().hex[:10]}",
            doc_id=doc_id,
            pdf_page_index=parsed.pdf_page_index,
            printed_page_label=parsed.printed_page_label,
            char_count=parsed.char_count,
            ocr_used=parsed.ocr_used,
            ocr_conf=parsed.ocr_conf,
            tables_json=json.dumps(parsed.tables, ensure_ascii=False),
            text_uri=txt_rel,
            png_uri=png_rel,
        )
        db.add(p_rec)
        page_records.append(p_rec)

    if superseded_target is not None:
        db.add(
            AuditEvent(
                event_id=f"evt-{uuid4().hex[:12]}",
                deal_id=deal.deal_id,
                actor_id=actor_id,
                role="ANALYST",
                action_type="DOCUMENT_SUPERSEDED",
                source_ref=f"{superseded_target.doc_id} -> {doc_id}",
                reason=f"Superseded previous file '{superseded_target.file_name}' with '{safe_name}'",
                version_tag=deal.active_ver,
            )
        )

    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=actor_id,
            role="ANALYST",
            action_type="DOCUMENT_INGESTED",
            source_ref=f"{doc_id}:{safe_name}",
            after_json=json.dumps(
                {
                    "doc_type": cls_res.doc_type,
                    "source_tier": cls_res.source_tier,
                    "confidentiality": cls_res.confidentiality,
                    "sha256": sha256_hex,
                    "pages": len(page_records),
                    "ocr_pages": ocr_pages,
                    "ocr_pages_missing_digits": sum(p.digits_missing and p.ocr_used for p in parsed_pages),
                    "read_seconds": read_seconds,
                }
            ),
            reason=f"Ingested ({cls_res.classification_basis})",
            version_tag=deal.active_ver,
        )
    )
    if is_evidence(doc_record.doc_type):
        db.flush()
        # New evidence reopens the decision now, even if the extraction that follows fails.
        expire_approval(db, deal, f"New evidence uploaded: {safe_name}. Extract and review it before approving again.")
        if db.execute(select(ComplianceTest.test_id).where(ComplianceTest.deal_id == deal.deal_id).limit(1)).first():
            evaluate_policy_compliance(db, deal, scenario=get_latest_scenario(db, deal.deal_id))
    db.commit()
    db.refresh(doc_record)

    return IngestResult(
        document=doc_record,
        pages=page_records,
        warnings=warnings,
        ocr_pages=ocr_pages,
        digital_pages=digital_pages,
        tables_detected=tables_detected,
        classification_basis=cls_res.classification_basis,
    )


def create_citation_crop(
    deal_id: str,
    doc: DocumentRecord,
    page: DocumentPage,
    search_snippet: str,
    field_name: str,
) -> tuple[str | None, dict[str, float] | None]:
    """Generate a high-clarity PNG crop around matching evidence on the source page."""
    if not page.png_uri:
        return None, None
    page_png_path = settings.STORAGE_ROOT / page.png_uri
    if not page_png_path.exists():
        return None, None

    crops_dir = settings.STORAGE_ROOT / "crops" / deal_id
    crops_dir.mkdir(parents=True, exist_ok=True)
    crop_rel = f"crops/{deal_id}/{doc.doc_id}_p{page.pdf_page_index}_{field_name}_{uuid4().hex[:6]}.png"
    crop_abs = settings.STORAGE_ROOT / crop_rel

    # Attempt exact PDF coordinate search via PyMuPDF if source is a PDF with text layer
    src_path = Path(doc.file_path)
    bbox_dict: dict[str, float] | None = None
    if src_path.exists() and src_path.suffix.lower() == ".pdf" and not page.ocr_used and search_snippet:
        try:
            with pymupdf.open(str(src_path)) as pdf:
                pdf_page = pdf.load_page(page.pdf_page_index - 1)
                probe = " ".join(search_snippet.split())[:64]
                rects = pdf_page.search_for(probe)
                if not rects and len(probe) > 20:
                    rects = pdf_page.search_for(probe[:24])
                if rects:
                    r = rects[0]
                    pad_x, pad_y = 60, 42
                    clip = pymupdf.Rect(
                        max(0.0, r.x0 - pad_x),
                        max(0.0, r.y0 - pad_y),
                        min(pdf_page.rect.width, r.x1 + pad_x * 2),
                        min(pdf_page.rect.height, r.y1 + pad_y),
                    )
                    pix = pdf_page.get_pixmap(matrix=pymupdf.Matrix(2.5, 2.5), clip=clip, alpha=False)
                    crop_abs.write_bytes(pix.tobytes("png"))
                    bbox_dict = {"x0": round(r.x0, 2), "y0": round(r.y0, 2), "x1": round(r.x1, 2), "y1": round(r.y1, 2)}
                    return crop_rel, bbox_dict
        except Exception:
            pass

    # Fallback: crop central horizontal band or full rendered image cleanly via Pillow
    try:
        with Image.open(page_png_path) as img:
            w, h = img.size
            crop_box = (0, 0, w, max(1, int(h * 0.65)))
            cropped = img.crop(crop_box)
            cropped.save(crop_abs, format="PNG")
            bbox_dict = {"x0": 0.0, "y0": 0.0, "x1": float(w), "y1": float(crop_box[3])}
            return crop_rel, bbox_dict
    except Exception:
        return None, None
