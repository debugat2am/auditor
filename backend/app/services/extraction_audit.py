"""Append-only reconciliation of extraction-time exception counts with the post-recalculation state.

Extraction raises exceptions (missing fields, conflicts). The recalculation that follows can clear some
(a ratio satisfied by a deterministic calculation) or add policy exceptions. The extraction audit event
keeps the count it raised; after recalculation one follow-up event records both numbers, so the audit
trail, Exception Queue and Exception Report agree. Audit events are never edited.

Eligibility is derived from persisted records only (no session memory), so it is transaction-aware:

* Only the deal's latest `ExtractionRun` that exists in the current transaction is considered. A rolled-back
  extraction does not exist and is never recounted; a superseded older run never receives a newer count.
* A run gets at most one follow-up. The event id is derived from the run id, so a retry cannot store two.
* The count is attributed to the run only if nothing that can change inputs or exception state happened
  after its completion event (override, exception resolution, new document, newer extraction, scenario or
  clause change, ...). Only the neutral actions listed below may come in between. An unknown action type
  therefore blocks the recount rather than risk a misattribution.
* A recalculation in a later session (after the extraction was committed and the session closed) still finds
  and recounts the run, provided the conditions above hold.
"""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, Deal, ExceptionRecord, ExtractionRun
from app.schemas.common import as_utc

RUN_ACTION = "EXTRACTION_RUN_COMPLETED"
FOLLOW_UP_ACTION = "EXTRACTION_EXCEPTIONS_RECOUNTED"

# Actions that neither change extracted inputs nor exception state.
NEUTRAL_ACTIONS = frozenset({
    "LOCAL_ISOLATED_EXTRACTION",          # written by the extraction itself
    "OFFER_STRUCTURE_SET_FROM_EVIDENCE",  # case header only
    "REVIEW_COMMENT_ADDED",
    "DUPLICATE_DOCUMENT_REJECTED",
    "EXCEL_PARITY_VERIFIED",
    "EXPORT_BUNDLE_GENERATED",
    "IC_NOTE_DOCX_PDF_SYNCED",
})


def _insert_for(db: Session):
    """Dialect insert construct supporting ON CONFLICT DO NOTHING (SQLite in all deployments; Postgres-safe)."""
    if db.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert


def follow_up_event_id(run_id: str) -> str:
    return f"evt-recount-{run_id}"


def open_exception_counts(db: Session, deal_id: str) -> tuple[int, int]:
    rows = db.scalars(
        select(ExceptionRecord).where(ExceptionRecord.deal_id == deal_id, ExceptionRecord.resolution_status == "OPEN")
    ).all()
    return len(rows), sum(1 for e in rows if e.severity == "CRITICAL")


def _run_completion_event(db: Session, deal_id: str, run_id: str) -> AuditEvent | None:
    events = db.scalars(
        select(AuditEvent).where(AuditEvent.deal_id == deal_id, AuditEvent.action_type == RUN_ACTION)
    ).all()
    mine = [e for e in events if (e.source_ref or "").split(" ")[0] == run_id]
    return max(mine, key=lambda e: as_utc(e.ts)) if mine else None


def finalize_extraction_audit(db: Session, deal: Deal | str) -> int:
    """Append the follow-up count event for the latest eligible extraction run; return the open count."""
    deal_id = deal if isinstance(deal, str) else deal.deal_id
    open_count, open_critical = open_exception_counts(db, deal_id)

    run = db.scalars(
        select(ExtractionRun).where(ExtractionRun.deal_id == deal_id).order_by(ExtractionRun.run_ts.desc()).limit(1)
    ).first()
    if run is None:
        return open_count
    run_event = _run_completion_event(db, deal_id, run.run_id)
    if run_event is None:
        return open_count
    event_id = follow_up_event_id(run.run_id)
    if db.get(AuditEvent, event_id) is not None:
        return open_count  # already recounted (this or an earlier session/retry)

    run_ts = as_utc(run_event.ts)
    later = db.scalars(
        select(AuditEvent).where(AuditEvent.deal_id == deal_id, AuditEvent.event_id != run_event.event_id)
    ).all()
    if any(as_utc(e.ts) > run_ts and e.action_type not in NEUTRAL_ACTIONS for e in later):
        return open_count  # inputs changed since this run; its count stays as raised

    raised = json.loads(run_event.after_json or "{}").get("exceptions")
    row = {
        "event_id": event_id,
        "deal_id": deal_id,
        "actor_id": run_event.actor_id,
        "role": run_event.role,
        "action_type": FOLLOW_UP_ACTION,
        "source_ref": run.run_id,
        "after_json": json.dumps(
            {
                "run_id": run.run_id,
                "exceptions_raised_at_extraction": raised,
                "open_exceptions_after_recalculation": open_count,
                "open_critical_after_recalculation": open_critical,
            }
        ),
        "reason": (
            f"Exceptions re-counted after recalculation: {raised} raised at extraction, "
            f"{open_count} open ({open_critical} critical)"
        ),
        "version_tag": run_event.version_tag,
    }
    # Two requests can pass the existence check above for the same run. The event id is deterministic,
    # so the second insert is skipped atomically instead of failing the caller's whole transaction.
    # The caller's own pending rows are flushed first and outside this statement, so their integrity
    # errors still surface. (No savepoint: pysqlite's default transaction handling breaks SAVEPOINT.)
    db.flush()
    db.execute(_insert_for(db)(AuditEvent).values(**row).on_conflict_do_nothing(index_elements=["event_id"]))
    return open_count
