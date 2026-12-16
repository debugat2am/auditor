"""Append-only reconciliation of extraction-time exception counts with the post-recalculation state.

Extraction raises exceptions (missing fields, conflicts). The recalculation that follows can clear some
(a ratio satisfied by a deterministic calculation) or add policy exceptions. The extraction audit event
keeps the count it raised; once recalculation has run, one follow-up event records both numbers so the
audit trail, Exception Queue and Exception Report agree. Audit events are never edited.

Extraction runs are queued on the session (`queue_extraction_finalization`) and finalized by
`finalize_extraction_audit`, which `reassess_after_input_change` calls. Every caller that recalculates
after extraction — API routes, the demo loader and direct scripts — is therefore covered, whether or not
it committed in between. A run is finalized at most once.
"""

from __future__ import annotations

import json
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, Deal, ExceptionRecord

FOLLOW_UP_ACTION = "EXTRACTION_EXCEPTIONS_RECOUNTED"
_QUEUE_KEY = "auditor.extraction_runs_to_finalize"


def queue_extraction_finalization(db: Session, deal_id: str, run_id: str, raised: int, actor_id: str) -> None:
    db.info.setdefault(_QUEUE_KEY, []).append(
        {"deal_id": deal_id, "run_id": run_id, "raised": raised, "actor_id": actor_id}
    )


def open_exception_counts(db: Session, deal_id: str) -> tuple[int, int]:
    rows = db.scalars(
        select(ExceptionRecord).where(ExceptionRecord.deal_id == deal_id, ExceptionRecord.resolution_status == "OPEN")
    ).all()
    return len(rows), sum(1 for e in rows if e.severity == "CRITICAL")


def finalize_extraction_audit(db: Session, deal: Deal | str) -> int:
    """Append one follow-up event per queued extraction run of this deal; return the open-exception count.

    Idempotent: a run already finalized (queued twice, or a follow-up already stored) gets no second event.
    """
    deal_id = deal if isinstance(deal, str) else deal.deal_id
    open_count, open_critical = open_exception_counts(db, deal_id)
    queue: list[dict] = db.info.get(_QUEUE_KEY, [])
    mine = [q for q in queue if q["deal_id"] == deal_id]
    if not mine:
        return open_count
    db.info[_QUEUE_KEY] = [q for q in queue if q["deal_id"] != deal_id]
    already = set(
        db.scalars(
            select(AuditEvent.source_ref).where(AuditEvent.deal_id == deal_id, AuditEvent.action_type == FOLLOW_UP_ACTION)
        ).all()
    )
    for q in mine:
        if q["run_id"] in already:
            continue
        already.add(q["run_id"])
        db.add(
            AuditEvent(
                event_id=f"evt-{uuid4().hex[:12]}",
                deal_id=deal_id,
                actor_id=q["actor_id"],
                role="ANALYST",
                action_type=FOLLOW_UP_ACTION,
                source_ref=q["run_id"],
                after_json=json.dumps(
                    {
                        "run_id": q["run_id"],
                        "exceptions_raised_at_extraction": q["raised"],
                        "open_exceptions_after_recalculation": open_count,
                        "open_critical_after_recalculation": open_critical,
                    }
                ),
                reason=(
                    f"Exceptions re-counted after recalculation: {q['raised']} raised at extraction, "
                    f"{open_count} open ({open_critical} critical)"
                ),
            )
        )
    return open_count
