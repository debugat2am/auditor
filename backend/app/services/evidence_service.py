"""[Proposal modules M8/M10] Evidence for the judging criteria, computed only from recorded data.

* ``effort_ledger``: measured automated runtime, recorded reviewer actions, and paired manual
  and tool-assisted timings entered by a reviewer. Time saved is reported only when both sides
  of the pair exist, and is graded TIMED or ESTIMATE. The elapsed span between audit events is
  shown for context only: it misses reading time before the first click, so it is never used
  as tool time.
* ``correction_walkthrough``: read-only replay of conflict -> reviewer decision -> recalculation
  -> approval gate, built from stored exceptions, overrides and audit events.
* ``extraction_coverage_report``: mandatory-field coverage with every gap listed. It measures
  coverage and citation completeness, never accuracy: accuracy needs independent labels.

No LLM is used and nothing here writes except ``record_manual_baseline``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AuditEvent,
    ComplianceTest,
    Deal,
    ExceptionRecord,
    ExtractedField,
    ExtractionRun,
    FieldOverride,
)
from app.services.case_integrity import evidence_revision
from app.services.config_loader import get_field_catalog
from app.services.policy_engine import compute_clearance_summary

BASELINE_ACTION = "MANUAL_BASELINE_RECORDED"
BASELINE_METHODS = ("STOPWATCH_TIMED", "SELF_REPORTED_ESTIMATE")
# Actions written by the demo seeder or system guards are automated, not reviewer effort.
AUTOMATED_ACTORS = frozenset({"synthetic_demo", "analyst_demo", "system_guard"})


def _iso(ts: datetime | None) -> str | None:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.isoformat()


def _events(db: Session, deal_id: str) -> list[AuditEvent]:
    return list(
        db.execute(select(AuditEvent).where(AuditEvent.deal_id == deal_id).order_by(AuditEvent.ts.asc()))
        .scalars()
        .all()
    )


# ----------------------------------------------------------------------------- A. effort ledger
TIMING_MODES = ("MANUAL", "TOOL_ASSISTED")


def _timing_context(db: Session, deal: Deal) -> str:
    return f"{evidence_revision(db, deal.deal_id)}@{deal.appraisal_as_of_date}"


def _machine_work(events: list[AuditEvent]) -> dict[str, Any]:
    """Separate recorded stages. Legacy exports without a duration are never counted as zero seconds."""
    reads, exports = [], []
    for event in events:
        if event.action_type in {"DOCUMENT_INGESTED", "EXPORT_BUNDLE_GENERATED"}:
            data = json.loads(event.after_json or "{}")
            (reads if event.action_type == "DOCUMENT_INGESTED" else exports).append(data)

    def measured(records, key, divisor):
        values = [Decimal(str(item[key])) for item in records if item.get(key) is not None]
        return {"measured": len(values), "seconds": float(sum(values) / divisor) if values else None}

    return {
        "reading": {"documents": len(reads), "pages": sum(r.get("pages") or 0 for r in reads),
                    "ocr_pages": sum(r.get("ocr_pages") or 0 for r in reads), **measured(reads, "read_seconds", 1)},
        "reports": {"exports": len(exports), **measured(exports, "report_ms", 1000)},
    }


def record_manual_baseline(
    db: Session, deal: Deal, *, minutes: Decimal, method: str, measured_by: str, scope: str, notes: str | None,
    mode: str = "MANUAL",
) -> AuditEvent:
    if mode not in TIMING_MODES:
        raise ValueError(f"mode must be one of {TIMING_MODES}")
    if method not in BASELINE_METHODS:
        raise ValueError(f"method must be one of {BASELINE_METHODS}")
    if minutes <= 0:
        raise ValueError("minutes must be positive")
    ev = AuditEvent(
        event_id=f"evt-{uuid4().hex[:12]}",
        deal_id=deal.deal_id,
        actor_id=measured_by,
        role="REVIEWER",
        action_type=BASELINE_ACTION,
        source_ref="effort-ledger",
        after_json=json.dumps({"minutes": str(minutes), "method": method, "scope": scope.strip(), "mode": mode,
                               "context": _timing_context(db, deal)}),
        reason=notes,
    )
    db.add(ev)
    db.commit()
    return ev


def effort_ledger(db: Session, deal: Deal) -> dict[str, Any]:
    runs = list(
        db.execute(select(ExtractionRun).where(ExtractionRun.deal_id == deal.deal_id).order_by(ExtractionRun.run_ts))
        .scalars()
        .all()
    )
    measured_ms = [r.duration_ms for r in runs if r.duration_ms is not None]
    events = _events(db, deal.deal_id)
    human = [
        e for e in events
        if e.role in ("ANALYST", "REVIEWER")
        and e.action_type != BASELINE_ACTION
        and e.actor_id not in AUTOMATED_ACTORS
        and e.source_ref != "DEMO_INITIALIZER"
    ]
    automated_events = len([e for e in events if e not in human and e.action_type != BASELINE_ACTION])
    baselines = [e for e in events if e.action_type == BASELINE_ACTION]

    span_min: Decimal | None = None
    if len(human) >= 2:
        first, last = human[0].ts, human[-1].ts
        span_min = (Decimal((last - first).total_seconds()) / Decimal(60)).quantize(Decimal("0.1"), ROUND_HALF_UP)

    def _timing(mode: str) -> dict[str, Any] | None:
        for b in reversed(baselines):
            data = json.loads(b.after_json or "{}")
            if data.get("mode", "MANUAL") == mode:
                return {
                    "minutes": data.get("minutes"),
                    "method": data.get("method"),
                    "scope": data.get("scope"),
                    "context": data.get("context"),
                    "measured_by": b.actor_id,
                    "recorded_at": _iso(b.ts),
                    "notes": b.reason,
                }
        return None

    latest = _timing("MANUAL")
    tool = _timing("TOOL_ASSISTED")
    saving: dict[str, Any]
    def normalized_scope(timing):
        return " ".join((timing.get("scope") or "").casefold().split())

    if latest and tool and (not normalized_scope(latest) or normalized_scope(latest) != normalized_scope(tool)):
        saving = {"available": False, "reason": "Tasks differ. Compare the same deliverables, including the same review steps."}
    elif latest and tool and not (latest["context"] == tool["context"] == _timing_context(db, deal)):
        saving = {"available": False, "reason": "Timings need the same current files and appraisal date. Repeat the comparison on this case."}
    elif latest and tool:
        manual_m, tool_m = Decimal(latest["minutes"]), Decimal(tool["minutes"])
        pct = ((manual_m - tool_m) / manual_m * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)
        both_timed = latest["method"] == tool["method"] == "STOPWATCH_TIMED"
        saving = {
            "available": True,
            "manual_minutes": str(manual_m),
            "tool_minutes": str(tool_m),
            "pct_saved": str(pct),
            "evidence_grade": "TIMED" if both_timed else "ESTIMATE",
            "basis": (
                f"One manual timing ({latest['method'].replace('_', ' ').lower()}, {latest['measured_by']}) against one "
                f"tool-assisted timing ({tool['method'].replace('_', ' ').lower()}, {tool['measured_by']}). "
                "A single pair is an anecdote, not a study: repeat with different reviewers and documents."
                + ("" if both_timed else " At least one side is an estimate, so treat the figure as indicative only.")
            ),
        }
    else:
        missing = [n for n, v in (("a manual timing", latest), ("a tool-assisted timing", tool)) if v is None]
        saving = {
            "available": False,
            "reason": f"Time saved is not claimed: record {' and '.join(missing)} for the same scope of work.",
        }

    return {
        "deal_id": deal.deal_id,
        "automated": {
            **_machine_work(events),
            "extraction_runs": len(runs),
            "measured_runs": len(measured_ms),
            "total_seconds": str((Decimal(sum(measured_ms)) / 1000).quantize(Decimal("0.01"))) if measured_ms else None,
            "runs": [
                {"run_id": r.run_id, "seconds": None if r.duration_ms is None else r.duration_ms / 1000, "at": _iso(r.run_ts)}
                for r in runs
            ],
        },
        "reviewer": {
            "actions": len(human),
            "first_action_at": _iso(human[0].ts) if human else None,
            "last_action_at": _iso(human[-1].ts) if human else None,
            "elapsed_span_minutes": None if span_min is None else str(span_min),
            "by_action": _count(h.action_type for h in human),
            "automated_events_excluded": automated_events,
        },
        "manual_baseline": latest,
        "tool_timing": tool,
        "baseline_history": len(baselines),
        "time_saved": saving,
    }


def _count(items: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return out


# ----------------------------------------------------------------------- B. walkthrough replay
def correction_walkthrough(db: Session, deal: Deal) -> dict[str, Any]:
    events = _events(db, deal.deal_id)
    overrides = list(
        db.execute(select(FieldOverride).where(FieldOverride.deal_id == deal.deal_id).order_by(FieldOverride.created_at))
        .scalars()
        .all()
    )
    conflicts = list(
        db.execute(
            select(ExceptionRecord).where(
                ExceptionRecord.deal_id == deal.deal_id,
                ExceptionRecord.category == "CONFLICTING_SOURCE_VALUES",
            )
        )
        .scalars()
        .all()
    )
    steps: list[dict[str, Any]] = []

    for c in conflicts:
        steps.append(
            {
                "kind": "CONFLICT_DETECTED",
                "title": "Sources disagree",
                "detail": c.trigger_detail,
                "status": c.resolution_status,
                "candidates": json.loads(c.conflict_candidates_json or "[]"),
                "field_id": c.linked_entity_id,
                "at": None,
            }
        )
    for o in overrides:
        steps.append(
            {
                "kind": "REVIEWER_DECISION",
                "title": f"Reviewer set {o.field_name or 'a field'}",
                "detail": f"{o.original_value or '[none]'} {o.original_unit or ''} -> {o.revised_value} {o.revised_unit or ''}".strip(),
                "source": o.selected_src,
                "reason": o.reason,
                "actor": o.user_id,
                "original_preserved": True,
                "at": _iso(o.created_at),
            }
        )
        steps.append(
            {
                "kind": "RECALCULATED",
                "title": "Recalculated",
                "detail": "Metrics, policy checks and exceptions were recomputed in the same database transaction "
                "as this decision, so no stale figure can be read in between.",
                "at": _iso(o.created_at),
            }
        )
    for e in events:
        if e.action_type in ("POLICY_RE_EVALUATED", "EXPORT_BUNDLE_GENERATED", "SCENARIO_APPROVED", "EXCEPTION_RESOLVED"):
            steps.append(
                {
                    "kind": {
                        "POLICY_RE_EVALUATED": "RECALCULATED",
                        "EXPORT_BUNDLE_GENERATED": "REGENERATED",
                        "SCENARIO_APPROVED": "APPROVED",
                        "EXCEPTION_RESOLVED": "EXCEPTION_RESOLVED",
                    }[e.action_type],
                    "title": e.action_type.replace("_", " ").capitalize(),
                    "detail": e.reason or "",
                    "actor": e.actor_id,
                    "at": _iso(e.ts),
                    "event_id": e.event_id,
                }
            )
    steps.sort(key=lambda s: (s["at"] is not None, s["at"] or ""))

    tests = list(db.execute(select(ComplianceTest).where(ComplianceTest.deal_id == deal.deal_id)).scalars().all())
    clearance, blockers = compute_clearance_summary(db, deal.deal_id, tests)
    steps.append(
        {
            "kind": "APPROVAL_GATE",
            "title": "Approval gate (live)",
            "detail": clearance,
            "blockers": blockers,
            "approval_possible": not blockers,
            "at": None,
        }
    )
    return {"deal_id": deal.deal_id, "read_only": True, "steps": steps, "recorded_events": len(events)}


# -------------------------------------------------------------------- C. extraction coverage
def extraction_coverage_report(db: Session, deal: Deal) -> dict[str, Any]:
    catalog = [s for s in get_field_catalog() if s.mandatory]
    rows = list(db.execute(select(ExtractedField).where(ExtractedField.deal_id == deal.deal_id)).scalars().all())
    by_name: dict[str, list[ExtractedField]] = {}
    for r in rows:
        by_name.setdefault(r.field_name, []).append(r)

    items = []
    counts = {"CITED": 0, "REVIEWER_SET": 0, "CONFLICT": 0, "NOT_APPLICABLE": 0, "PROVISIONAL": 0, "UNCITED": 0,
              "MISSING": 0}
    for spec in catalog:
        rs = by_name.get(spec.name, [])
        cited = [
            r for r in rs
            if r.val_status in ("EXTRACTED", "DERIVED") and r.raw_value and r.doc_id and r.pdf_page_index and r.verbatim_quote
        ]
        if any(r.val_status == "OVERRIDDEN" for r in rs):
            state = "REVIEWER_SET"
        elif any(r.val_status == "CONFLICTING" for r in rs):
            state = "CONFLICT"
        elif cited:
            state = "CITED"
        elif any(r.val_status == "NEEDS_REVIEW" and r.raw_value and r.doc_id and r.pdf_page_index and r.verbatim_quote
                 for r in rs):
            # Cited, but low-confidence or from an indicative source only: not counted as populated.
            state = "PROVISIONAL"
        elif any(r.val_status == "NOT_APPLICABLE" for r in rs):
            state = "NOT_APPLICABLE"
        elif any(r.raw_value for r in rs):
            state = "UNCITED"
        else:
            state = "MISSING"
        counts[state] += 1
        first = (cited or rs or [None])[0]
        items.append(
            {
                "field": spec.name,
                "domain": spec.domain,
                "severity": spec.severity,
                "state": state,
                "value": getattr(first, "raw_value", None),
                "page": getattr(first, "pdf_page_index", None),
                "observations": len(rs),
            }
        )
    total = len(catalog)
    populated = counts["CITED"] + counts["REVIEWER_SET"]
    eligible = total - counts["NOT_APPLICABLE"]
    return {
        "deal_id": deal.deal_id,
        "mandatory_total": total,
        "counts": counts,
        "raw_coverage": f"{populated}/{total}",
        "eligible_coverage": f"{populated}/{eligible}",
        "eligible_definition": "Mandatory fields minus fields recorded as not applicable to this offer.",
        "accuracy": {
            "measured": False,
            "reason": "Coverage is not accuracy. Accuracy needs independent labels; none are stored for this case.",
        },
        "gaps": [i for i in items if i["state"] not in ("CITED", "REVIEWER_SET")],
        "fields": items,
    }


# ------------------------------------------------------------- E. independent traceability
def traceability_audit(db: Session, deal: Deal) -> dict[str, Any]:
    """Re-verify, from the page text stored on disk, every value the IC Note can draw on.

    This is independent of the extraction run: it ignores the stored confidence and citation
    flags and checks the quote and value against the page again. Calculated metrics pass only
    when every input they used passes.
    """
    from app.config import settings
    from app.db.models import CalculatedMetric, DocumentPage
    from app.services.citation_validator import printed_parts, verify_quote_and_value_on_page
    from app.services.financial_engine import build_effective_field_map

    by_key, _ = build_effective_field_map(db, deal.deal_id)
    page_cache: dict[tuple[str, int], str | None] = {}

    def page_text(doc_id: str, idx: int) -> str | None:
        key = (doc_id, idx)
        if key not in page_cache:
            pg = db.execute(
                select(DocumentPage).where(DocumentPage.doc_id == doc_id, DocumentPage.pdf_page_index == idx)
            ).scalars().first()
            text = None
            if pg is not None and pg.text_uri:
                path = settings.STORAGE_ROOT / pg.text_uri
                if path.exists():
                    text = path.read_text(encoding="utf-8")
            page_cache[key] = text
        return page_cache[key]

    overrides = {
        o.field_id: o
        for o in db.execute(select(FieldOverride).where(FieldOverride.deal_id == deal.deal_id)).scalars().all()
    }
    rows: list[dict[str, Any]] = []
    status_by_field: dict[str, str] = {}
    for (_name, _period), ev in sorted(by_key.items()):
        if ev.val_status == "NOT_APPLICABLE" and not ev.is_overridden:
            # A not-applicable decision carries no value, but its basis quote must still be on the cited page.
            f = db.get(ExtractedField, ev.field_id)
            text = page_text(f.doc_id, f.pdf_page_index) if f and f.doc_id and f.pdf_page_index else None
            ok = bool(text and f.verbatim_quote
                      and verify_quote_and_value_on_page(text, f.verbatim_quote, f.verbatim_quote).passed)
            rows.append({"field": ev.field_name, "period": ev.period, "value": None,
                         "doc_id": f.doc_id if f else None, "page": f.pdf_page_index if f else None,
                         "kind": "NOT_APPLICABLE_BASIS", "status": "PASS" if ok else "FAIL",
                         "reason": ("Not-applicable basis quote found on the cited page." if ok
                                    else "Not-applicable basis quote not found on the cited page.")})
            continue
        if ev.val_status in ("MISSING_CRITICAL", "MISSING_NON_CRITICAL", "NOT_APPLICABLE") or not (ev.value_text or ev.dec_val is not None):
            continue
        f = db.get(ExtractedField, ev.field_id)
        row: dict[str, Any] = {
            "field": ev.field_name, "period": ev.period, "value": ev.value_text,
            "doc_id": f.doc_id if f else None, "page": f.pdf_page_index if f else None,
        }
        if ev.is_overridden:
            o = overrides.get(ev.field_id)
            ok = bool(o and o.reason and o.reason.strip() and o.user_id)
            row.update(kind="REVIEWER_SET", status="PASS" if ok else "FAIL",
                       reason=("Reviewer decision with stated reason; original citation kept." if ok
                               else "Override lacks a reviewer or a reason."))
        elif ev.val_status == "DERIVED":
            row.update(kind="DERIVED", status="PASS", reason="Derived from other cited fields.")
        elif f is None or not f.doc_id or not f.pdf_page_index:
            row.update(kind="EXTRACTED", status="FAIL", reason="No source page recorded.")
        else:
            text = page_text(f.doc_id, f.pdf_page_index)
            if text is None:
                row.update(kind="EXTRACTED", status="FAIL", reason="Stored page text is missing on disk.")
            else:
                checks = [verify_quote_and_value_on_page(text, part, f.verbatim_quote) for part in printed_parts(f.field_name, f.raw_value)]
                chk = next((c for c in checks if not c.passed), checks[0])
                row.update(kind="EXTRACTED", status="PASS" if chk.passed else "FAIL", reason=chk.reason)
        status_by_field[ev.field_id] = row["status"]
        rows.append(row)

    metric_rows = []
    for m in db.execute(select(CalculatedMetric).where(CalculatedMetric.deal_id == deal.deal_id)).scalars().all():
        try:
            lineage = json.loads(m.input_lineage_json or "{}")
        except ValueError:
            lineage = {}
        ids = [v.get("field_id") for v in lineage.values() if isinstance(v, dict) and v.get("field_id")]
        if m.unrounded_dec_str is None:
            continue
        failing = [i for i in ids if status_by_field.get(i) == "FAIL"]
        unknown = [i for i in ids if i not in status_by_field]
        status = "FAIL" if failing else ("PASS" if ids and not unknown else "UNTRACED")
        metric_rows.append({"metric": m.metric_code, "period": m.period, "value": m.rounded_display_str,
                            "inputs": len(ids), "status": status})

    def tally(items: list[dict[str, Any]]) -> dict[str, int]:
        return _count(i["status"] for i in items)

    return {
        "deal_id": deal.deal_id,
        "method": "Quotes and values re-checked against page text stored at ingestion; stored citation flags ignored.",
        "values": {"total": len(rows), **tally(rows)},
        "metrics": {"total": len(metric_rows), **tally(metric_rows)},
        "failures": [r for r in rows if r["status"] == "FAIL"] + [m for m in metric_rows if m["status"] != "PASS"],
        "value_rows": rows,
    }
