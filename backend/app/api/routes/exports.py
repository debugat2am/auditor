"""Phase 4 Export Endpoints: Generate, Inspect Manifest, and Download Deliverables."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.database import get_db
from app.db.models import AuditEvent, Deal
from app.schemas.export import ExportBundleSummary, ExportGenerateRequest
from app.services.bundle_exporter import generate_full_export_bundle

router = APIRouter(prefix="/api/cases/{deal_id}/exports", tags=["phase4-exports"])

_SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MEDIA_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
    ".csv": "text/csv",
    ".json": "application/json",
    ".png": "image/png",
}


def _get_deal_or_404(deal_id: str, db: Session) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Case '{deal_id}' was not found.",
        )
    return deal


@router.post("/generate", response_model=ExportBundleSummary)
def generate_exports_bundle(
    deal_id: str,
    payload: ExportGenerateRequest | None = None,
    db: Session = Depends(get_db),
) -> ExportBundleSummary:
    """Build synchronized XLSX/DOCX/PDF/Exceptions/Audit pack & run COM parity/sync verification."""
    deal = _get_deal_or_404(deal_id, db)
    req = payload or ExportGenerateRequest()
    return generate_full_export_bundle(db=db, deal=deal, actor_id=req.actor_id)


@router.get("/latest", response_model=ExportBundleSummary | None)
def get_latest_export_bundle(deal_id: str, db: Session = Depends(get_db)) -> ExportBundleSummary | None:
    """Return latest generated export manifest for this case without triggering regeneration."""
    _get_deal_or_404(deal_id, db)
    base_dir = settings.STORAGE_ROOT / "exports" / deal_id
    if not base_dir.exists():
        return None
    manifests = sorted(base_dir.glob("exp-*/manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not manifests:
        return None
    data = json.loads(manifests[0].read_text(encoding="utf-8"))
    bundle = ExportBundleSummary(**data)
    # Preserve the original manifest and downloads. Mark the first subsequent
    # input or decision change only on the current view of the bundle.
    change = db.scalar(select(AuditEvent).where(
        AuditEvent.deal_id == deal_id,
        AuditEvent.ts > bundle.generated_at,
        AuditEvent.action_type.in_({
            "FIELD_OVERRIDDEN", "EXTRACTION_RUN_COMPLETED", "DOCUMENT_INGESTED", "DOCUMENT_SUPERSEDED",
            "EXCEPTION_RESOLVED", "SCENARIO_FORKED_FROM_APPROVED", "SCENARIO_CREATED", "SCENARIO_APPROVED",
            "POLICY_CLAUSE_VERIFIED", "OFFER_STRUCTURE_SET_FROM_EVIDENCE",
        }),
    ).order_by(AuditEvent.ts, AuditEvent.event_id).limit(1))
    if change:
        bundle.stale_since = change.ts
        bundle.stale_reason = change.action_type
    return bundle


@router.get("/{export_run_id}/download/{filename}")
def download_export_artifact(
    deal_id: str,
    export_run_id: str,
    filename: str,
    db: Session = Depends(get_db),
):
    """Safely serve generated XLSX/DOCX/PDF/CSV/JSON or preview PNG files."""
    _get_deal_or_404(deal_id, db)
    if not _SAFE_FILE_RE.fullmatch(export_run_id) or not _SAFE_FILE_RE.fullmatch(filename):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid filename or run ID.")

    export_root = (settings.STORAGE_ROOT / "exports" / deal_id / export_run_id).resolve()
    target = (export_root / filename).resolve()
    if export_root not in target.parents or not target.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Export file not found.")

    ext = target.suffix.lower()
    if ext not in _MEDIA_TYPES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unsupported file type.")
    return FileResponse(target, media_type=_MEDIA_TYPES[ext], filename=target.name)
