"""What changed since the last reviewer decision: files, verdicts and conflicts. Read-only, no AI."""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AnnualLimitReview, AuditEvent, ComplianceTest, Deal, DocumentPage, DocumentRecord, ExceptionRecord
from app.schemas.common import utc_iso
from app.services.case_integrity import ANNUAL_SOURCE_TYPES, active_evidence, as_utc, latest_annual_review, page_text_of, unread_documents

DECISIONS = ("SCENARIO_APPROVED", "ANNUAL_LIMIT_REVIEWED", "EXPOSURE_SOURCE_CHOSEN", "FIELD_OVERRIDDEN")
_LIMIT_LINE = re.compile(r"\b(annual|utili[sz]\w*|used|limit)\b", re.I)


def _limit_lines(db: Session, doc: DocumentRecord) -> list[dict[str, Any]]:
    """Printed lines about limits or usage, quoted as they are. The reviewer interprets them."""
    out: list[dict[str, Any]] = []
    if doc.doc_type not in ANNUAL_SOURCE_TYPES:
        return out
    for page in db.execute(select(DocumentPage).where(DocumentPage.doc_id == doc.doc_id).order_by(DocumentPage.pdf_page_index)).scalars():
        for line in page_text_of(page).splitlines():
            if _LIMIT_LINE.search(line) and re.search(r"\d", line) and len(out) < 3:
                out.append({"page": page.pdf_page_index, "text": " ".join(line.split())[:240]})
    return out


def changes_since_decision(db: Session, deal: Deal) -> dict[str, Any]:
    """Compare the case with the last reviewer decision made before the newest evidence arrived."""
    evidence = active_evidence(db, deal.deal_id)
    events = db.execute(
        select(AuditEvent).where(AuditEvent.deal_id == deal.deal_id).order_by(AuditEvent.ts, AuditEvent.event_id)
    ).scalars().all()
    newest = max((as_utc(d.ingest_ts) for d in evidence), default=None)
    decision = next((e for e in reversed(events) if e.action_type in DECISIONS and newest and as_utc(e.ts) < newest), None)
    if decision is None:
        return {"since": None, "documents": [], "verdicts": [], "reviewed_source": None, "conflicts": []}

    since = as_utc(decision.ts)
    pending = set(unread_documents(db, deal.deal_id))
    names = dict(db.execute(select(DocumentRecord.doc_id, DocumentRecord.file_name).where(DocumentRecord.deal_id == deal.deal_id)).all())
    documents = [
        {"doc_id": d.doc_id, "file_name": d.file_name, "doc_type": d.doc_type, "extracted": d.file_name not in pending,
         "replaces": names.get(d.supersedes_doc_id) if d.supersedes_doc_id else None, "lines": _limit_lines(db, d)}
        for d in evidence if as_utc(d.ingest_ts) > since
    ]
    # Count from the first new file: the decision's own recalculation is part of the starting point.
    arrived = min(as_utc(d.ingest_ts) for d in evidence if as_utc(d.ingest_ts) > since)
    before: dict[str, str] = {}
    for e in events:
        if e.action_type == "VERDICTS_CHANGED" and as_utc(e.ts) >= arrived:
            for rule, status in json.loads(e.before_json or "{}").items():
                before.setdefault(rule, status)
    current = db.execute(select(ComplianceTest).where(ComplianceTest.deal_id == deal.deal_id).order_by(ComplianceTest.rule_id)).scalars()
    verdicts = [
        {"rule_id": t.rule_id, "before": before[t.rule_id], "after": t.status_4state, "why": t.explanation}
        for t in current if t.rule_id in before and before[t.rule_id] != t.status_4state
    ]
    # The review in force at that decision, so the two registers can be read side by side.
    review = next((r for r in db.execute(
        select(AnnualLimitReview).where(AnnualLimitReview.deal_id == deal.deal_id).order_by(AnnualLimitReview.created_at.desc())
    ).scalars() if as_utc(r.created_at) <= since), None)
    source = None
    if review is not None:
        doc = db.get(DocumentRecord, review.usage_doc_id)
        source = {"file_name": doc.file_name, "page": review.usage_page, "utilised_cr": review.utilised_cr,
                  "reviewer": review.reviewer_id, "lines": _limit_lines(db, doc),
                  "replaced_by_new_review": latest_annual_review(db, deal.deal_id).review_id != review.review_id}
    conflicts = db.execute(select(ExceptionRecord.trigger_detail).where(
        ExceptionRecord.deal_id == deal.deal_id, ExceptionRecord.category == "CONFLICTING_SOURCE_VALUES",
        ExceptionRecord.resolution_status == "OPEN",
    )).scalars().all()
    return {
        "since": {"at": utc_iso(decision.ts), "by": decision.actor_id, "action": decision.action_type, "reason": decision.reason},
        "documents": documents, "verdicts": verdicts, "reviewed_source": source, "conflicts": list(conflicts),
    }
