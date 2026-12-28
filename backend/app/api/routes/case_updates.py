"""Changes since the last reviewer decision, and the reviewed Key risks paragraph."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.reviewer import require_reviewer
from app.db.database import get_db
from app.db.models import Deal, NarrativeDraft
from app.schemas.common import utc_iso
from app.services.case_integrity import evidence_revision
from app.services.change_service import changes_since_decision
from app.services.risk_draft import create_risk_draft, decide_risk_draft, latest_risk_draft

router = APIRouter(prefix="/api/cases/{deal_id}", tags=["changes-and-narrative"])


def _deal(deal_id: str, db: Session) -> Deal:
    deal = db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Case '{deal_id}' was not found.")
    return deal


def _view(db: Session, draft: NarrativeDraft | None) -> dict[str, Any] | None:
    if draft is None:
        return None
    return {
        "draft_id": draft.draft_id, "origin": draft.origin, "model_name": draft.model_name, "status": draft.status,
        "note": draft.note, "sentences": json.loads(draft.sentences_json), "reviewed_by": draft.reviewed_by,
        "review_reason": draft.review_reason, "created_at": utc_iso(draft.created_at),
        "current": draft.evidence_revision == evidence_revision(db, draft.deal_id),
    }


class DraftDecision(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    accept: bool
    reason: str = Field(..., min_length=3, max_length=500)


@router.get("/changes")
def get_changes(deal_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    return changes_since_decision(db, _deal(deal_id, db))


@router.get("/key-risks")
def get_key_risks(deal_id: str, db: Session = Depends(get_db)) -> dict[str, Any] | None:
    _deal(deal_id, db)
    return _view(db, latest_risk_draft(db, deal_id))


@router.post("/key-risks", status_code=status.HTTP_201_CREATED)
def draft_key_risks(deal_id: str, db: Session = Depends(get_db)) -> dict[str, Any] | None:
    return _view(db, create_risk_draft(db, _deal(deal_id, db), actor_id="analyst_default"))


@router.post("/key-risks/{draft_id}/decision")
def review_key_risks(
    deal_id: str, draft_id: str, payload: DraftDecision,
    reviewer: str = Depends(require_reviewer), db: Session = Depends(get_db),
) -> dict[str, Any] | None:
    return _view(db, decide_risk_draft(db, _deal(deal_id, db), draft_id, payload.accept, payload.reason, reviewer))
