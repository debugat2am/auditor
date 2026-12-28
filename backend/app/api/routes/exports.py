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
from app.db.models import AuditEvent, Deal, ICNoteSection
from app.schemas.export import ExportBundleSummary, ExportGenerateRequest, ExportHistoryItem, ICNoteSectionsResponse, ICNoteSectionView
from app.services.audit_actions import changes_export_content
from app.services.bundle_exporter import generate_full_export_bundle
from app.services.scenario_service import get_latest_scenario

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
    # Preserve the original manifest and downloads. Mark the first later event that could change
    # the pack's content (fail-closed: unknown actions count) only on the current view of the bundle.
    later = db.execute(select(AuditEvent).where(
        AuditEvent.deal_id == deal_id,
        AuditEvent.ts > bundle.generated_at,
    ).order_by(AuditEvent.ts, AuditEvent.event_id)).scalars()
    change = next((e for e in later if changes_export_content(e)), None)
    if change:
        bundle.stale_since = change.ts
        bundle.stale_reason = change.action_type
    return bundle


@router.get("/history", response_model=list[ExportHistoryItem])
def list_export_history(deal_id: str, db: Session = Depends(get_db)) -> list[ExportHistoryItem]:
    """Earlier packs, newest first. They are never rewritten; each keeps the status it was issued with."""
    _get_deal_or_404(deal_id, db)
    items = []
    for path in (settings.STORAGE_ROOT / "exports" / deal_id).glob("exp-*/manifest.json"):
        bundle = ExportBundleSummary(**json.loads(path.read_text(encoding="utf-8")))
        review = bundle.review_status
        items.append(ExportHistoryItem(
            export_run_id=bundle.export_run_id, generated_at=bundle.generated_at,
            heading=review.heading if review else "Status not recorded",
            evidence_revision=review.evidence_revision if review else None,
            scenario_version=review.scenario_version if review else None,
            note_url=next((a.download_url for a in bundle.artifacts if a.key == "ic_note_pdf"), None),
        ))
    return sorted(items, key=lambda i: i.generated_at, reverse=True)[1:]


def _json_or(raw: str | None, default):
    try:
        return json.loads(raw) if raw else default
    except ValueError:
        return default


@router.get("/ic-note/sections", response_model=ICNoteSectionsResponse)
def get_ic_note_sections(deal_id: str, db: Session = Depends(get_db)) -> ICNoteSectionsResponse:
    """Sections of the last generated IC Note, with the calculated figures each one cites."""
    _get_deal_or_404(deal_id, db)
    rows = db.execute(
        select(ICNoteSection).where(ICNoteSection.deal_id == deal_id).order_by(ICNoteSection.order_idx)
    ).scalars().all()
    sc = get_latest_scenario(db, deal_id)
    approved = sc is not None and sc.status == "APPROVED"
    return ICNoteSectionsResponse(
        deal_id=deal_id,
        sections=[
            ICNoteSectionView(
                section_id=r.section_id,
                order_idx=r.order_idx,
                section_name=r.section_name,
                rev_status=r.rev_status,
                narrative=r.narrative_placeholders,
                verified_facts=_json_or(r.verified_facts_json, []),
                calculated_facts=_json_or(r.calculated_facts_json, {}),
                sources=_json_or(r.sources_json, []),
            )
            for r in rows
        ],
        scenario_status=sc.status if sc else None,
        approved_by=sc.approved_by if approved else None,
        approved_at=sc.approved_at if approved else None,
        review_note=(
            "Sections are system drafts; no per-section reviewer sign-off is recorded. "
            + (f"Scenario approved by {sc.approved_by}." if approved else "The case has no approved scenario.")
            if rows else "No IC Note has been generated for this case yet."
        ),
    )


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
