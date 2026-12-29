"""[Proposal module M8/M9] Synchronized Export Pack Orchestrator: Exceptions Report, Audit CSV/JSON & Manifest."""

from __future__ import annotations

import csv
import html
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import openpyxl
import pymupdf
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.schemas.common import utc_iso
from app.db.models import (
    AuditEvent,
    Deal,
    ExceptionRecord,
    FieldOverride,
    InvestmentScenario,
)
from app.schemas.export import (
    ExportBundleSummary,
    ExportFileArtifact,
    ExportReviewStatus,
)
from app.services.case_integrity import evidence_revision, last_full_run, unread_documents
from app.services.gap_reasons import exception_details
from app.services.docx_note_exporter import export_ic_note_docx_and_pdf
from app.services.financial_engine import compute_and_store_financial_metrics
from app.services.policy_engine import compute_clearance_summary, evaluate_policy_compliance
from app.services.scenario_service import get_latest_scenario
from app.services.xlsx_exporter import export_ipo_working_xlsx

_THIN = Side(border_style="thin", color="CBD5E1")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_HDR_FILL = PatternFill("solid", fgColor="E2E8F0")


def _wrap_text(text: str, width: int = 92) -> list[str]:
    """Word-wrap text without mid-word truncation so long exception details stay legible."""
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= width:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def _put(page: Any, y: float, text: str, fontsize: float, color: tuple[float, float, float]) -> None:
    """Draw one line at baseline y. The built-in font prints ₹, dashes and Indian scripts as dots."""
    if text.isascii():
        page.insert_text((40, y), text, fontsize=fontsize, color=color)
        return
    rgb = ",".join(str(round(c * 255)) for c in color)
    page.insert_htmlbox(
        pymupdf.Rect(40, y - fontsize * 1.15, 570, y + fontsize * 0.6),
        f'<p style="margin:0;font-family:sans-serif;font-size:{fontsize}px;line-height:1.2;color:rgb({rgb})">{html.escape(text)}</p>',
        scale_low=0,
    )


def export_exception_report(
    db: Session,
    deal: Deal,
    xlsx_path: Path,
    pdf_path: Path,
    export_run_id: str,
    review: ExportReviewStatus | None = None,
) -> tuple[Path, Path]:
    """Generate monochrome Exception Report in both .xlsx and .pdf formats."""
    exceptions = list(
        db.execute(
            select(ExceptionRecord)
            .where(ExceptionRecord.deal_id == deal.deal_id)
            .order_by(ExceptionRecord.severity.asc(), ExceptionRecord.category.asc())
        )
        .scalars()
        .all()
    )
    details = exception_details(db, deal, exceptions)
    cat_counts = Counter(e.category for e in exceptions)
    total_cnt = len(exceptions)
    open_cnt = sum(1 for e in exceptions if e.resolution_status == "OPEN")
    resolved_cnt = total_cnt - open_cnt
    open_by_sev = Counter(e.severity for e in exceptions if e.resolution_status == "OPEN")
    res_by_sev = Counter(e.severity for e in exceptions if e.resolution_status != "OPEN")

    wb = openpyxl.Workbook()
    ws_sum = wb.active
    ws_sum.title = "01_Exception_Summary"
    ws_det = wb.create_sheet("02_Exceptions_Detail")

    ws_sum.cell(1, 1, "AUditor — UC2 Unified Exception Report").font = Font(name="Calibri", size=12, bold=True)
    ws_sum.cell(2, 1, f"Deal: {deal.issuer_name} ({deal.deal_id}) | Export Run: {export_run_id} | Synthetic: {deal.is_synthetic_demo}").font = Font(name="Calibri", size=9, italic=True, color="475569")
    ws_sum.column_dimensions["A"].width = 34
    ws_sum.column_dimensions["B"].width = 12
    ws_sum.column_dimensions["C"].width = 12
    ws_sum.column_dimensions["D"].width = 16
    ws_sum.column_dimensions["E"].width = 16
    ws_sum.column_dimensions["F"].width = 14
    ws_sum.column_dimensions["G"].width = 18

    for col_i, title in enumerate(
        ("Exception Category", "Total", "Open", "Resolved/Ack", "CRITICAL Open", "HIGH Open", "LOW/MED Open"),
        start=1,
    ):
        c = ws_sum.cell(4, col_i, title)
        c.font = Font(name="Calibri", size=10, bold=True)
        c.fill = _HDR_FILL
        c.border = _BORDER

    uc2_categories = [
        "MISSING_MANDATORY_FIELD",
        "CONFLICTING_SOURCE_VALUES",
        "STALE_SUPERSEDED_DATA",
        "UNSUPPORTED_CALCULATION",
        "LOW_CONFIDENCE_OR_TABLE",
        "POLICY_BREACH_OR_AMBIGUITY",
        "MISSING_PAGES",
    ]
    for idx_c, cat in enumerate(uc2_categories, start=5):
        cat_rows = [e for e in exceptions if e.category == cat]
        tot = len(cat_rows)
        opn = sum(1 for e in cat_rows if e.resolution_status == "OPEN")
        res = tot - opn
        crit_opn = sum(1 for e in cat_rows if e.resolution_status == "OPEN" and e.severity == "CRITICAL")
        high_opn = sum(1 for e in cat_rows if e.resolution_status == "OPEN" and e.severity == "HIGH")
        lm_opn = sum(1 for e in cat_rows if e.resolution_status == "OPEN" and e.severity in {"LOW", "MEDIUM"})
        for col_i, val in enumerate((cat, tot, opn, res, crit_opn, high_opn, lm_opn), start=1):
            cell = ws_sum.cell(idx_c, col_i, val)
            cell.border = _BORDER
            cell.font = Font(name="Calibri", size=10)

    tot_row = 5 + len(uc2_categories)
    tot_vals = (
        "TOTAL (ALL CATEGORIES)",
        total_cnt,
        open_cnt,
        resolved_cnt,
        open_by_sev.get("CRITICAL", 0),
        open_by_sev.get("HIGH", 0),
        open_by_sev.get("LOW", 0) + open_by_sev.get("MEDIUM", 0),
    )
    for col_i, val in enumerate(tot_vals, start=1):
        cell = ws_sum.cell(tot_row, col_i, val)
        cell.border = _BORDER
        cell.fill = _HDR_FILL
        cell.font = Font(name="Calibri", size=10, bold=True)

    if review:
        for row, text in enumerate([review.heading, *review.lines()], start=tot_row + 2):
            ws_sum.cell(row, 1, text).font = Font(name="Calibri", size=10, bold=row == tot_row + 2)
        ws_sum.cell(3, 1, review.heading).font = Font(name="Calibri", size=11, bold=True)

    ws_det.column_dimensions["A"].width = 16
    ws_det.column_dimensions["B"].width = 28
    ws_det.column_dimensions["C"].width = 12
    ws_det.column_dimensions["D"].width = 14
    ws_det.column_dimensions["E"].width = 62
    ws_det.column_dimensions["F"].width = 48

    for col_i, title in enumerate(("Exception ID", "Category", "Severity", "Status", "Trigger Detail", "Competing Candidates"), start=1):
        c = ws_det.cell(1, col_i, title)
        c.font = Font(name="Calibri", size=10, bold=True)
        c.fill = _HDR_FILL
        c.border = _BORDER

    for r_idx, e in enumerate(exceptions, start=2):
        row_vals = [
            e.exception_id,
            e.category,
            e.severity,
            e.resolution_status,
            details[e.exception_id],
            e.conflict_candidates_json if e.conflict_candidates_json != "[]" else "—",
        ]
        for col_i, val in enumerate(row_vals, start=1):
            c = ws_det.cell(r_idx, col_i, val)
            c.border = _BORDER
            c.font = Font(name="Calibri", size=9.5)
            c.alignment = Alignment(vertical="top", wrap_text=True)

    wb.save(xlsx_path)
    wb.close()

    # Render clean monochrome Exception Report PDF directly via PyMuPDF
    pdf_doc = pymupdf.open()
    page = pdf_doc.new_page(width=595, height=842)
    y = 48
    _put(page, y, "AUditor — UC2 Exception Report", fontsize=14, color=(0.06, 0.09, 0.16))
    y += 18
    _put(
        page, y,
        f"Deal: {deal.issuer_name} ({deal.deal_id}) | Run: {export_run_id} | Synthetic: {deal.is_synthetic_demo}",
        fontsize=9,
        color=(0.28, 0.33, 0.41),
    )
    y += 16
    _put(
        page, y,
        f"Summary: {total_cnt} Total | {open_cnt} Open | {resolved_cnt} Resolved/Ack",
        fontsize=9.5,
        color=(0.06, 0.09, 0.16),
    )
    y += 14
    _put(
        page, y,
        (
            f"Open by Severity: CRITICAL={open_by_sev.get('CRITICAL', 0)}, HIGH={open_by_sev.get('HIGH', 0)}, "
            f"MEDIUM={open_by_sev.get('MEDIUM', 0)}, LOW={open_by_sev.get('LOW', 0)} | "
            f"Resolved CRITICAL={res_by_sev.get('CRITICAL', 0)}"
        ),
        fontsize=9,
        color=(0.28, 0.33, 0.41),
    )
    y += 12
    if review:
        for i, text in enumerate([review.heading, *review.lines()]):
            for wrapped in _wrap_text(text, width=98):
                _put(page, y, wrapped, fontsize=11 if i == 0 else 8.5, color=(0.06, 0.09, 0.16))
                y += 14 if i == 0 else 11
        y += 2
    page.draw_line((40, y), (555, y), color=(0.79, 0.83, 0.88), width=1)
    y += 16

    for cat in uc2_categories:
        cat_rows = [e for e in exceptions if e.category == cat]
        cnt = len(cat_rows)
        opn = sum(1 for e in cat_rows if e.resolution_status == "OPEN")
        res = cnt - opn
        sev_bits = []
        for sv in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
            sc_open = sum(1 for e in cat_rows if e.resolution_status == "OPEN" and e.severity == sv)
            sc_res = sum(1 for e in cat_rows if e.resolution_status != "OPEN" and e.severity == sv)
            if sc_open and sc_res:
                sev_bits.append(f"{sv}:{sc_open} open/{sc_res} resolved")
            elif sc_open:
                sev_bits.append(f"{sv}:{sc_open} open")
            elif sc_res:
                sev_bits.append(f"{sv}:{sc_res} resolved")
        sev_txt = f" ({', '.join(sev_bits)})" if sev_bits else ""
        _put(page, y, f"{cat}: {cnt} total | {opn} open | {res} resolved{sev_txt}", fontsize=9, color=(0.06, 0.09, 0.16))
        y += 14
    y += 10

    for e in exceptions:
        if y > 770:
            page = pdf_doc.new_page(width=595, height=842)
            y = 48
        line = f"[{e.severity} | {e.resolution_status}] {e.category}: {details[e.exception_id]}"
        for wrapped_line in _wrap_text(line, width=92):
            if y > 780:
                page = pdf_doc.new_page(width=595, height=842)
                y = 48
            _put(page, y, wrapped_line, fontsize=8.5, color=(0.06, 0.09, 0.16))
            y += 12
        y += 4

    pdf_doc.save(str(pdf_path))
    pdf_doc.close()
    return xlsx_path, pdf_path


def export_audit_trail_csv_and_json(
    db: Session,
    deal: Deal,
    csv_path: Path,
    json_path: Path,
    export_run_id: str,
) -> tuple[Path, Path]:
    """Export immutable chronological AuditEvent CSV and structured JSON bundle."""
    events = list(
        db.execute(
            select(AuditEvent)
            .where(AuditEvent.deal_id == deal.deal_id)
            .order_by(AuditEvent.ts.asc())
        )
        .scalars()
        .all()
    )
    overrides = list(
        db.execute(
            select(FieldOverride)
            .where(FieldOverride.deal_id == deal.deal_id)
            .order_by(FieldOverride.created_at.asc())
        )
        .scalars()
        .all()
    )
    scenarios = list(
        db.execute(
            select(InvestmentScenario)
            .where(InvestmentScenario.deal_id == deal.deal_id)
            .order_by(InvestmentScenario.scenario_ver.asc())
        )
        .scalars()
        .all()
    )

    headers = [
        "event_id",
        "deal_id",
        "ts",
        "actor_id",
        "role",
        "action_type",
        "source_ref",
        "version_tag",
        "reason",
        "before_json",
        "after_json",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        for ev in events:
            writer.writerow([
                ev.event_id,
                ev.deal_id,
                utc_iso(ev.ts),
                ev.actor_id,
                ev.role,
                ev.action_type,
                ev.source_ref or "",
                ev.version_tag,
                ev.reason or "",
                ev.before_json or "",
                ev.after_json or "",
            ])

    payload = {
        "export_run_id": export_run_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "timestamp_convention": "All timestamps are UTC (ISO 8601 with +00:00). IST = UTC+05:30.",
        "deal": {
            "deal_id": deal.deal_id,
            "issuer_name": deal.issuer_name,
            "segment": deal.segment,
            "offer_type": deal.offer_type,
            "appraisal_as_of_date": deal.appraisal_as_of_date,
            "active_ver": deal.active_ver,
            "status": deal.status,
            "is_synthetic_demo": deal.is_synthetic_demo,
        },
        "audit_events": [
            {
                "event_id": ev.event_id,
                "ts": utc_iso(ev.ts),
                "actor_id": ev.actor_id,
                "role": ev.role,
                "action_type": ev.action_type,
                "source_ref": ev.source_ref,
                "version_tag": ev.version_tag,
                "reason": ev.reason,
                "before_json": ev.before_json,
                "after_json": ev.after_json,
            }
            for ev in events
        ],
        "unique_overridden_fields": len({o.field_id for o in overrides}),
        "override_events_count": len(overrides),
        "field_overrides": [
            {
                "override_id": o.override_id,
                "field_id": o.field_id,
                "field_name": o.field_name,
                "original_value": o.original_value,
                "revised_value": o.revised_value,
                "revised_unit": o.revised_unit,
                "revised_basis": o.revised_basis,
                "basis_stated_by": o.basis_stated_by,
                "selected_src": o.selected_src,
                "reason": o.reason,
                "user_id": o.user_id,
                "reviewer_role": o.reviewer_role,
                "created_at": utc_iso(o.created_at),
            }
            for o in overrides
        ],
        "scenarios": [
            {
                "scenario_id": s.scenario_id,
                "scenario_ver": s.scenario_ver,
                "input_mode": s.input_mode,
                "lots_or_shares": s.lots_or_shares,
                "assumed_price_inr": s.assumed_price_inr,
                "proposed_shares_calc": s.proposed_shares_calc,
                "proposed_allotment_cr": s.proposed_allotment_cr,
                "post_cutoff_mvmt": s.post_cutoff_mvmt,
                "status": s.status,
                "approved_by": s.approved_by,
                "created_at": utc_iso(s.created_at),
            }
            for s in scenarios
        ],
    }
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return csv_path, json_path


def review_status_of(
    db: Session, deal: Deal, scenario: InvestmentScenario | None, blockers: list[str]
) -> ExportReviewStatus:
    """An approval counts only while nothing blocks it; everything else is a draft and says why."""
    approved = not blockers and deal.status == "APPROVED" and scenario is not None and scenario.status == "APPROVED"
    run = last_full_run(db, deal.deal_id)
    return ExportReviewStatus(
        heading=f"APPROVED BY {scenario.approved_by}" if approved
        else "DRAFT — REVIEW BLOCKED" if blockers else "DRAFT — AWAITING APPROVAL",
        reasons=blockers,
        evidence_revision=evidence_revision(db, deal.deal_id),
        scenario_version=scenario.scenario_ver if scenario else None,
        extracted_at=run.run_ts if run else None,
        pending_files=unread_documents(db, deal.deal_id),
    )


def generate_full_export_bundle(
    db: Session,
    deal: Deal,
    *,
    actor_id: str = "analyst_default",
) -> ExportBundleSummary:
    """Build synchronized XLSX, DOCX, PDF, Exception Report, and Audit Trail under one Run ID."""
    report_started = time.perf_counter()
    export_run_id = f"exp-{uuid4().hex[:10]}"
    export_dir = settings.STORAGE_ROOT / "exports" / deal.deal_id / export_run_id
    preview_dir = export_dir
    export_dir.mkdir(parents=True, exist_ok=True)

    # 1. Fresh deterministic Decimal evaluation + policy gates (ZERO LLM calls)
    active_sc = get_latest_scenario(db, deal.deal_id)
    metrics = compute_and_store_financial_metrics(db, deal, scenario=active_sc)
    tests = evaluate_policy_compliance(db, deal, scenario=active_sc)
    clearance_status, blockers = compute_clearance_summary(db, deal.deal_id, tests)
    review = review_status_of(db, deal, active_sc, blockers)

    ver_clean = deal.active_ver.replace(".", "_")
    xlsx_name = f"IPO_Working_{deal.deal_id}_{ver_clean}.xlsx"
    docx_name = f"IC_Note_{deal.deal_id}_{ver_clean}.docx"
    pdf_name = f"IC_Note_{deal.deal_id}_{ver_clean}.pdf"
    exc_xlsx_name = f"Exception_Report_{deal.deal_id}.xlsx"
    exc_pdf_name = f"Exception_Report_{deal.deal_id}.pdf"
    audit_csv_name = f"Audit_Trail_{deal.deal_id}.csv"
    audit_json_name = f"Audit_Trail_{deal.deal_id}.json"

    # 2. Build 10-tab XLSX + COM Formula Recalculation & Decimal Read-Back Parity
    #    (automatically resolves/logs any WORKBOOK parity exceptions & refreshes 00_Control/09_Exceptions).
    xlsx_path, parity_res = export_ipo_working_xlsx(
        db=db,
        deal=deal,
        out_path=export_dir / xlsx_name,
        export_run_id=export_run_id,
        clearance_status=clearance_status,
        metrics=metrics,
        compliance_tests=tests,
        active_scenario=active_sc,
        review=review,
    )

    # Recompute finalized clearance status & blockers AFTER parity exception updates so
    # IC Note Section 1, IC Note Section 8, Excel Control, Exception Report & Manifest match identically.
    clearance_status, blockers = compute_clearance_summary(db, deal.deal_id, tests)
    review = review_status_of(db, deal, active_sc, blockers)

    # 3. Build Number-Lock 10-section DOCX + Word COM Field/TOC Update + Synchronized PDF
    docx_path, pdf_path, nl_res, sync_res = export_ic_note_docx_and_pdf(
        db=db,
        deal=deal,
        docx_path=export_dir / docx_name,
        pdf_path=export_dir / pdf_name,
        preview_dir=preview_dir,
        export_run_id=export_run_id,
        clearance_status=clearance_status,
        blockers=blockers,
        metrics=metrics,
        compliance_tests=tests,
        active_scenario=active_sc,
        review=review,
    )

    # 4. Build Unified Exception Report (XLSX + PDF)
    exc_xlsx, exc_pdf = export_exception_report(
        db=db,
        deal=deal,
        xlsx_path=export_dir / exc_xlsx_name,
        pdf_path=export_dir / exc_pdf_name,
        export_run_id=export_run_id,
        review=review,
    )

    # 5. Record EXPORT_BUNDLE_GENERATED audit event before writing Audit CSV/JSON so export run is included
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=actor_id,
            role="ANALYST",
            action_type="EXPORT_BUNDLE_GENERATED",
            source_ref=export_run_id,
            after_json=json.dumps({
                "report_ms": round((time.perf_counter() - report_started) * 1000),
                "number_lock_passed": nl_res.number_lock_passed,
                "excel_parity_passed": parity_res.all_parity_passed,
                "docx_pdf_sync_passed": sync_res.sync_passed,
            }),
            reason="Generated synchronized XLSX/DOCX/PDF/Exceptions/Audit deliverables bundle",
            version_tag=deal.active_ver,
        )
    )
    db.flush()

    audit_csv, audit_json = export_audit_trail_csv_and_json(
        db=db,
        deal=deal,
        csv_path=export_dir / audit_csv_name,
        json_path=export_dir / audit_json_name,
        export_run_id=export_run_id,
    )

    file_specs = [
        ("ipo_working_xlsx", "IPO Working Workbook (10-Tab Formula XLSX)", xlsx_path, "XLSX"),
        ("ic_note_docx", "Investment Committee Note (Editable DOCX)", docx_path, "DOCX"),
        ("ic_note_pdf", "Investment Committee Note (Synced PDF w/ Bookmarks)", pdf_path, "PDF"),
        ("exception_report_xlsx", "Unified Exception Report (XLSX)", exc_xlsx, "XLSX"),
        ("exception_report_pdf", "Unified Exception Report (PDF)", exc_pdf, "PDF"),
        ("audit_trail_csv", "Immutable Audit Trail (CSV)", audit_csv, "CSV"),
        ("audit_trail_json", "Immutable Audit & Scenario Ledger (JSON)", audit_json, "JSON"),
    ]
    artifacts = [
        ExportFileArtifact(
            key=k,
            label=lbl,
            file_name=p.name,
            format=fmt,
            size_bytes=p.stat().st_size if p.exists() else 0,
            download_url=f"/api/cases/{deal.deal_id}/exports/{export_run_id}/download/{p.name}",
        )
        for k, lbl, p, fmt in file_specs
        if p.exists()
    ]

    summary = ExportBundleSummary(
        export_run_id=export_run_id,
        deal_id=deal.deal_id,
        generated_at=datetime.now(timezone.utc),
        is_synthetic_demo=deal.is_synthetic_demo,
        has_unverified_clauses=any(t.is_provisional_rule for t in tests),
        clearance_status=clearance_status,
        number_lock=nl_res,
        excel_parity=parity_res,
        docx_pdf_sync=sync_res,
        artifacts=artifacts,
        review_status=review,
        provisional_notice=(
            "Generated deliverables reflect proposed 10-tab XLSX and 10-section IC Note structures pending Day-1 reconciliation with AU Bank templates & Investment Policy."
        ),
    )
    (export_dir / "manifest.json").write_text(summary.model_dump_json(indent=2), encoding="utf-8")
    db.commit()
    return summary
