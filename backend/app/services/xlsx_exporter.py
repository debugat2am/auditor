"""[Proposal module M9] Proposed 10-Tab IPO Working Excel Exporter & Windows Excel COM Parity Verifier (M9).

Architecture aligned to the submitted Phase 3 proposal Section 6 & Section 8:
- Each sheet reports clause verification for the evaluated policy pack.
- Pure minimal monochrome banking typography: white canvas, black/slate text,
  subtle light-grey table headers (#E2E8F0 / #F1F5F9), thin #CBD5E1 borders.
- Live Excel formulas strictly use explicit `=IF(...)` N/A guards (NEVER `=IFERROR(...)`).
- Recalculates saved workbook via native Microsoft Excel COM (`OfficeCOMBridge`),
  reads evaluated formula results back via `openpyxl(..., data_only=True)`, verifies
  zero Excel errors and parity against Python Decimal `CalculatedMetric` values, and
  updates `CalculatedMetric.parity_ok` cleanly (never masking mismatches).
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import uuid4

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.services.config_loader import get_policy_rules_yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.services.config_loader import stop_loss_factor
from app.db.models import (
    AuditEvent,
    CalculatedMetric,
    ComplianceTest,
    Deal,
    DocumentRecord,
    ExceptionRecord,
    ExtractedField,
    FieldOverride,
    InvestmentScenario,
)
from app.schemas.export import ExcelParityCheckResult, ExportReviewStatus
from app.services.committee_metrics import Row, allocation_list, anchor_sheet_rows, financial_rows, peer_list, resolve_formula, valuation_rows
from app.services.exposure_source import governing_exposure
from app.services.gap_reasons import exception_details
from app.services.financial_engine import exposure_amount, concentration_base, exposure_movement, build_effective_field_map, parse_decimal_safe, _pick_latest_fy_series, _pick_single, fiscal_window
from app.services.office_bridge import office_backend_label, get_office_bridge
from app.services.policy_engine import compute_clearance_summary, policy_clause_summary

_THIN = Side(border_style="thin", color="CBD5E1")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_FONT_TITLE = Font(name="Calibri", size=12, bold=True, color="0F172A")
_FONT_SUB = Font(name="Calibri", size=9, italic=True, color="475569")
_FONT_HDR = Font(name="Calibri", size=10, bold=True, color="0F172A")
_FONT_BODY = Font(name="Calibri", size=10, color="0F172A")
_FONT_FORMULA = Font(name="Calibri", size=10, bold=True, color="0F172A")
_FILL_HDR = PatternFill("solid", fgColor="E2E8F0")
_FILL_SUB = PatternFill("solid", fgColor="F1F5F9")
_FILL_OVR = PatternFill("solid", fgColor="F8FAFC")

_EXCEL_ERRORS = frozenset({"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!"})


def _style_header_row(ws, row_idx: int, col_count: int) -> None:
    for c in range(1, col_count + 1):
        cell = ws.cell(row=row_idx, column=c)
        cell.font = _FONT_HDR
        cell.fill = _FILL_HDR
        cell.border = _BORDER
        cell.alignment = Alignment(vertical="center", wrap_text=True)


def _with_basis_note(references: str, how: str | None) -> str:
    """Adds how the basis was found when the table itself does not print it, with the page that supports it."""
    _before, found, note = (how or "").partition("Basis: ")
    return references if not found else f"{'' if references == '—' else references + chr(10)}{found}{note}"


def _corroborating_text(raw: str | None) -> str:
    """Same-value readings on other pages/bases, one per line: document, page, basis and quote."""
    if not raw:
        return "—"
    try:
        refs = json.loads(raw)
    except (TypeError, ValueError):
        return "—"
    lines = []
    for r in refs if isinstance(refs, list) else []:
        if not isinstance(r, dict):
            continue
        page = f"PDF p.{r.get('pdf_page_index') or '?'}" + (f" / Pr.{r['printed_page_label']}" if r.get("printed_page_label") else "")
        basis = "basis not stated" if r.get("acct_basis") in (None, "NOT_APPLICABLE") else str(r["acct_basis"]).title()
        quote = " ".join(str(r.get("verbatim_quote") or "").split())
        lines.append(f"{r.get('doc_name') or 'Source'} ({page}, {basis}): {r.get('raw_value') or ''}" + (f" — \"{quote[:160]}\"" if quote else ""))
    return "\n".join(lines) or "—"


def _style_title_block(ws, deal: Deal, title: str, col_count: int, clause_summary: str) -> int:
    ws.cell(row=1, column=1, value=title).font = _FONT_TITLE
    sub = (
        clause_summary
        + (" | HYPOTHETICAL SYNTHETIC TEST CASE — NOT TONBO OR AU BANK DATA" if deal.is_synthetic_demo else "")
    )
    ws.cell(row=2, column=1, value=sub).font = _FONT_SUB
    ws.cell(row=3, column=1, value=f"Deal: {deal.issuer_name} ({deal.deal_id}) | As-Of: {deal.appraisal_as_of_date} | Version: {deal.active_ver}").font = _FONT_SUB
    for col in range(1, col_count + 1):
        ws.column_dimensions[get_column_letter(col)].width = max(18, ws.column_dimensions[get_column_letter(col)].width or 18)
    return 5


def _write_table_row(ws, row_idx: int, values: list[Any], *, numeric_cols: set[int] | None = None, is_override: bool = False, text_only: bool = False) -> None:
    for c_idx, val in enumerate(values, start=1):
        cell = ws.cell(row=row_idx, column=c_idx, value=val)
        if text_only and isinstance(val, str) and val.startswith("="):
            cell.data_type = "s"
        if cell.data_type == "f":
            # Percentage formulas already return percentage points. Display only,
            # preserving the full formula result for parity and downstream cells.
            cell.number_format = "#,##0" if values[1] == "SHARES" else "0.00"
        cell.font = _FONT_BODY
        cell.border = _BORDER
        if is_override:
            cell.fill = _FILL_OVR
        if numeric_cols and c_idx in numeric_cols and isinstance(val, (int, float)):
            cell.alignment = Alignment(horizontal="right", vertical="center")
        else:
            cell.alignment = Alignment(vertical="center", wrap_text=True)


def _write_metric_rows(ws, start: int, rows: list[Row], parity_cells: dict[str, tuple[str, str]]) -> None:
    """Write a committee block: inputs with their checks, then live formulas registered for parity."""
    for offset, item in enumerate(rows):
        at = start + offset
        if item.header:
            _write_table_row(ws, at, [item.label, "Unit", "Value / Formula", "Source / Lineage", "Check", item.note or "Notes"])
            _style_header_row(ws, at, 6)
            continue
        _write_table_row(ws, at, [item.label, item.unit, item.value, item.source, item.check, item.note], numeric_cols={3}, text_only=True)
        if item.formula:
            cell = ws.cell(at, 3, resolve_formula(item.formula, start, rows))
            cell.font = _FONT_FORMULA
            cell.number_format = {"COUNT": "0", "SHARES": "#,##0"}.get(item.unit, "0.00")
        if item.note.startswith("="):
            ws.cell(at, 6, resolve_formula(item.note, start, rows)).number_format = "0.00"
        if item.metric:
            parity_cells[item.metric["metric_code"]] = (ws.title, f"C{at}")
            if item.check == "CALCULATED":  # any other text is a check that formulas read
                ws.cell(at, 5, f'=IF(ISNUMBER(C{at}),"CALCULATED","HELD")')


def _to_excel_number(val: Decimal | None) -> float | None:
    if val is None:
        return None
    return float(val)


def export_ipo_working_xlsx(
    db: Session,
    deal: Deal,
    out_path: Path,
    *,
    export_run_id: str,
    clearance_status: str,
    metrics: list[CalculatedMetric],
    compliance_tests: list[ComplianceTest],
    active_scenario: InvestmentScenario | None,
    review: ExportReviewStatus | None = None,
) -> tuple[Path, ExcelParityCheckResult]:
    """Generate the proposed 10-tab XLSX workbook, recalculate via Excel COM, and verify parity."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _by_key, by_name = build_effective_field_map(db, deal.deal_id)
    docs_by_id = {
        d.doc_id: d
        for d in db.execute(select(DocumentRecord).where(DocumentRecord.deal_id == deal.deal_id))
        .scalars()
        .all()
    }
    raw_fields = list(
        db.execute(select(ExtractedField).where(ExtractedField.deal_id == deal.deal_id).order_by(ExtractedField.domain, ExtractedField.field_name))
        .scalars()
        .all()
    )
    # Order chronologically ascending so ov_by_fid selects the latest override per field_id cleanly.
    overrides = list(
        db.execute(select(FieldOverride).where(FieldOverride.deal_id == deal.deal_id).order_by(FieldOverride.created_at.asc()))
        .scalars()
        .all()
    )
    unique_override_fields = len({o.field_id for o in overrides})
    total_override_events = len(overrides)
    overrides_count_by_fid: dict[str, int] = {}
    for o in overrides:
        overrides_count_by_fid[o.field_id] = overrides_count_by_fid.get(o.field_id, 0) + 1
    exceptions = list(
        db.execute(select(ExceptionRecord).where(ExceptionRecord.deal_id == deal.deal_id).order_by(ExceptionRecord.severity, ExceptionRecord.category))
        .scalars()
        .all()
    )
    exp_snap = governing_exposure(db, deal)
    metrics_by_code = {m.metric_code: m for m in metrics}

    def _ev(fname: str, period: str | None = None):
        if period:
            return next((v for v in _pick_latest_fy_series(by_name, fname) if v.period == period), None)
        return _pick_single(by_name, fname)

    def _usable_num(fname: str, period: str | None = None) -> float | None:
        ev = _ev(fname, period)
        if ev and ev.is_usable_numeric:
            return _to_excel_number(ev.dec_val)
        return None

    def _disp_or_tag(fname: str) -> str | float:
        return _display_value(_ev(fname))

    def _display_value(ev) -> str | float:
        if not ev or ev.val_status in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL"}:
            return "[DATA UNAVAILABLE]"
        if ev.val_status == "NOT_APPLICABLE":
            return "[NOT APPLICABLE — cited basis]"
        if ev.val_status == "DERIVED":
            return "[DERIVED — see calculated metric]"
        if ev.val_status == "CONFLICTING":
            return "[CONFLICT — REQUIRES OVERRIDE]"
        if ev.is_held and (ev.indicative or ev.dec_val is not None or ev.field_name.startswith("credit_rating")):
            return "[UNCONFIRMED — REQUIRES REVIEW]"
        if ev.is_usable_numeric and ev.unit in {"INR_CRORE", "INR", "SHARES", "PERCENT", "RATIO", "COUNT"}:
            return float(ev.dec_val)
        return str(ev.value_text or "[DATA UNAVAILABLE]")

    wb = openpyxl.Workbook()
    # Remove default sheet after creating structured 10 tabs
    ws0 = wb.active
    ws0.title = "00_Control"
    ws1 = wb.create_sheet("01_Offer_Summary")
    ws2 = wb.create_sheet("02_Valuation_&_Peers")
    ws3 = wb.create_sheet("03_Restated_Financials")
    ws4 = wb.create_sheet("04_Objects_&_Rating")
    ws5 = wb.create_sheet("05_Risks_&_Peer_Market")
    ws6 = wb.create_sheet("06_Anchor_&_Exposure")
    ws7 = wb.create_sheet("07_Policy_Compliance")
    ws8 = wb.create_sheet("08_Lineage_&_Sources")
    ws9 = wb.create_sheet("09_Exceptions")

    for ws in wb.worksheets:
        ws.views.sheetView[0].showGridLines = True

    # Parity registry mapping metric_code -> (sheet_name, cell_coord)
    parity_cells: dict[str, tuple[str, str]] = {}

    clause_summary = policy_clause_summary(compliance_tests)
    pending = [t.rule_id for t in compliance_tests if t.is_provisional_rule]

    # ---------------- 00_Control ----------------
    r = _style_title_block(ws0, deal, "AUditor — IPO Investment Working Control Sheet", 4, clause_summary)
    ws0.column_dimensions["A"].width = 34
    ws0.column_dimensions["B"].width = 68
    ws0.column_dimensions["C"].width = 24
    ws0.column_dimensions["D"].width = 36
    _write_table_row(ws0, r, ["Control Parameter", "Value", "Status", "Governance Note"])
    _style_header_row(ws0, r, 4)
    ctrl_rows = [
        ["Export Run ID", export_run_id, "TRACKED", "Synchronized XLSX / DOCX / PDF / Exceptions / Audit"],
        ["Workbook", "IPO Investment Working", "10 sheets", "See 07_Policy_Compliance for individual verdicts"],
        ["Synthetic Test Case Flag", str(deal.is_synthetic_demo), "SYNTHETIC" if deal.is_synthetic_demo else "LIVE_DEAL", "Never use synthetic figures as Tonbo or AU Bank data"],
        ["Clearance Gate Verdict", clearance_status, "GATED", "Blocks IC sign-off on missing/conflicting/provisional/FAIL items"],
        ["Policy Clause Pack", clause_summary, "Pending clauses" if pending else "—",
         ", ".join(pending) or "—"],
        ["Active Bid Scenario", f"v{active_scenario.scenario_ver} ({active_scenario.status})" if active_scenario else "None", active_scenario.status if active_scenario else "MISSING", "Calculated in Python Decimal (0 LLM calls)"],
        ["Reviewer Overrides (Fields / Events)", f"{unique_override_fields} field(s) / {total_override_events} event(s)", "IMMUTABLE", f"Unique overridden fields={unique_override_fields}; total override ledger events={total_override_events}; original citations preserved"],
        ["Open Exceptions Count", sum(1 for e in exceptions if e.resolution_status == "OPEN"), "MONITOR", "See 09_Exceptions tab"],
        ["Formula Recalculation Parity", "PENDING_CHECK", "PENDING", f"Stamped after full recalculation in {office_backend_label(get_office_bridge(settings.OFFICE_BACKEND).name)}"],
    ]
    for offset, row_vals in enumerate(ctrl_rows, start=1):
        _write_table_row(ws0, r + offset, row_vals)
    parity_stamp_row = r + len(ctrl_rows)
    if review:
        ws0.cell(row=4, column=1, value=review.heading).font = _FONT_TITLE
        _write_table_row(ws0, parity_stamp_row + 2, ["Review status", review.heading, "", "Applies to every sheet"])
        for offset, text in enumerate(review.lines(), start=parity_stamp_row + 3):
            _write_table_row(ws0, offset, ["", text, "", ""], text_only=True)

    # ---------------- 01_Offer_Summary ----------------
    r = _style_title_block(ws1, deal, "01 · Issuer Profile & Offer Structure (Explicit =IF Formulas)", 6, clause_summary)
    ws1.column_dimensions["A"].width = 34
    ws1.column_dimensions["B"].width = 16
    ws1.column_dimensions["C"].width = 22
    ws1.column_dimensions["D"].width = 38
    ws1.column_dimensions["E"].width = 20
    ws1.column_dimensions["F"].width = 32
    _write_table_row(ws1, r, ["Line Item", "Unit", "Value / Formula", "Source Citation", "Status", "Notes / Overrides"])
    _style_header_row(ws1, r, 6)

    def _src(fname: str) -> tuple[str, str, str, bool]:
        ev = _ev(fname)
        if not ev:
            return "[DATA UNAVAILABLE]", "MISSING", "", False
        return ev.source_desc, ev.val_status, "Reviewer Override Applied" if ev.is_overridden else "", ev.is_overridden

    s_name, st_name, nt_name, ov_name = _src("issuer_legal_name")
    _write_table_row(ws1, 6, ["Issuer Legal Name", "TEXT", _disp_or_tag("issuer_legal_name"), s_name, st_name, nt_name], is_override=ov_name)
    # Row 7..13 numeric inputs used cleanly in formulas!
    s_tot, st_tot, nt_tot, ov_tot = _src("total_offer_shares")
    _write_table_row(ws1, 7, ["Total Offer Shares", "SHARES", _usable_num("total_offer_shares"), s_tot, st_tot, nt_tot], numeric_cols={3}, is_override=ov_tot)
    s_fr, st_fr, nt_fr, ov_fr = _src("fresh_issue_shares")
    _write_table_row(ws1, 8, ["Fresh Issue Shares", "SHARES", _usable_num("fresh_issue_shares"), s_fr, st_fr, nt_fr], numeric_cols={3}, is_override=ov_fr)
    s_ofs, st_ofs, nt_ofs, ov_ofs = _src("ofs_shares")
    _write_table_row(ws1, 9, ["Offer for Sale (OFS) Shares", "SHARES", _usable_num("ofs_shares"), s_ofs, st_ofs, nt_ofs], numeric_cols={3}, is_override=ov_ofs)
    s_fl, st_fl, nt_fl, ov_fl = _src("price_band_floor")
    _write_table_row(ws1, 10, ["Price Band Floor", "INR", _usable_num("price_band_floor"), s_fl, st_fl, nt_fl], numeric_cols={3}, is_override=ov_fl)
    s_cp, st_cp, nt_cp, ov_cp = _src("price_band_cap")
    _write_table_row(ws1, 11, ["Price Band Cap", "INR", _usable_num("price_band_cap"), s_cp, st_cp, nt_cp], numeric_cols={3}, is_override=ov_cp)
    s_lot, st_lot, nt_lot, ov_lot = _src("lot_size_shares")
    _write_table_row(ws1, 12, ["Bid Lot Size", "SHARES", _usable_num("lot_size_shares"), s_lot, st_lot, nt_lot], numeric_cols={3}, is_override=ov_lot)

    # Live Excel formulas on rows 13..15 (explicit =IF guards, NEVER =IFERROR)
    _write_table_row(ws1, 13, [
        "Calculated: Issue Size at Floor", "INR_CRORE",
        '=IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C10)),C7<=0,C10<=0),"N/A - Missing Share/Floor",(C7*C10)/10000000)',
        "Formula: Total Offer Shares * Floor Price / 10^7", "CALCULATED", "Live Excel formula"
    ])
    ws1.cell(13, 3).font = _FONT_FORMULA
    parity_cells["issue_size_floor_cr"] = ("01_Offer_Summary", "C13")

    _write_table_row(ws1, 14, [
        "Calculated: Gross Issue Size at Cap", "INR_CRORE",
        '=IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C11)),C7<=0,C11<=0),"N/A - Missing Share/Cap",(C7*C11)/10000000)',
        "Formula: Total Offer Shares * Cap Price / 10^7", "CALCULATED", "Live Excel formula"
    ])
    ws1.cell(14, 3).font = _FONT_FORMULA
    parity_cells["issue_size_cap_cr"] = ("01_Offer_Summary", "C14")

    _write_table_row(ws1, 15, [
        "Self-Reconcile: (Fresh + OFS) - Total Offer Delta", "SHARES",
        '=IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C8)),NOT(ISNUMBER(C9))),"N/A - Missing Offer Split",(C8+C9)-C7)',
        "Self-Reconciliation Invariant (Must Equal 0)", "SELF_RECONCILE", "Flags mismatch if <> 0"
    ])
    ws1.cell(15, 3).font = _FONT_FORMULA
    parity_cells["self_reconcile_offer_shares_delta"] = ("01_Offer_Summary", "C15")

    _write_table_row(ws1, 16, ["CIN", "TEXT", _disp_or_tag("cin_number"), _src("cin_number")[0], _src("cin_number")[1], ""])
    _write_table_row(ws1, 17, ["Listing Segment", "ENUM", _disp_or_tag("ipo_segment"), _src("ipo_segment")[0], _src("ipo_segment")[1], ""])
    _write_table_row(ws1, 18, ["Bid Open Date", "DATE", _disp_or_tag("bid_open_date"), _src("bid_open_date")[0], _src("bid_open_date")[1], ""])
    _write_table_row(ws1, 19, ["Bid Close Date", "DATE", _disp_or_tag("bid_close_date"), _src("bid_close_date")[0], _src("bid_close_date")[1], ""])

    for row, key in enumerate(("employee_reserved_shares", "employee_discount_per_share"), 20):
        _write_table_row(ws1, row, [key, "SHARES" if row == 20 else "INR", _usable_num(key), _src(key)[0], _src(key)[1]], numeric_cols={3})
    _write_table_row(ws1, 22, ["Net size at cap", "INR_CRORE",
        '=IF(COUNT(C14,C20,C21)=3,C14-C20*C21/10000000,"N/A - Missing concession inputs")',
        "Assumes full employee reservation", "CALCULATED"])
    parity_cells["net_issue_size_cap_cr"] = (ws1.title, "C22")
    _write_table_row(ws1, 23, ["Pre-issue shares", "SHARES", _usable_num("pre_post_issue_share_count")], numeric_cols={3})
    _write_table_row(ws1, 24, ["Post-issue shares check", "SHARES",
        """=IF(COUNT(C23,C8,'02_Valuation_&_Peers'!C6)=3,C23+C8-'02_Valuation_&_Peers'!C6,"N/A - Missing shares")"""])
    parity_cells["self_reconcile_post_shares_delta"] = (ws1.title, "C24")

    proxy = metrics_by_code.get("post_issue_free_float_pct")
    if proxy:
        _write_table_row(ws1, 25, ["Offer / post-issue shares", "PERCENT", proxy.formula,
                                   "Proxy only. PC-04 requires eligible float."])
        parity_cells["post_issue_free_float_pct"] = (ws1.title, "C25")
    for idx, key in enumerate(("allotment_date", "listing_date"), 26):
        _write_table_row(ws1, idx, [key, "DATE", _disp_or_tag(key), _src(key)[0], _src(key)[1],
                                    "Indicative schedule"], text_only=True)

    # ---------------- 02_Valuation_&_Peers ----------------
    _style_title_block(ws2, deal, "02 · Post-Issue Capitalization & Implied Valuation Multiples", 6, clause_summary)
    ws2.column_dimensions["A"].width = 36
    ws2.column_dimensions["B"].width = 16
    ws2.column_dimensions["C"].width = 22
    ws2.column_dimensions["D"].width = 38
    _write_table_row(ws2, 5, ["Metric / Input", "Unit", "Value / Formula", "Source / Lineage", "Status", "Notes"])
    _style_header_row(ws2, 5, 6)

    _write_table_row(ws2, 6, ["Post-Issue Total Shares", "SHARES", _usable_num("post_issue_total_shares"), _src("post_issue_total_shares")[0], _src("post_issue_total_shares")[1], "Denominator for MCap & Holding %"], numeric_cols={3}, is_override=_src("post_issue_total_shares")[3])
    _write_table_row(ws2, 7, ["Basic / Diluted EPS", "INR", _usable_num("eps_basic_or_diluted"), _src("eps_basic_or_diluted")[0], _src("eps_basic_or_diluted")[1], "Guarded for <= 0 in P/E formulas"], numeric_cols={3}, is_override=_src("eps_basic_or_diluted")[3])
    _write_table_row(ws2, 8, ["Price Band Floor (Linked)", "INR", "=IF(ISNUMBER('01_Offer_Summary'!C10),'01_Offer_Summary'!C10,\"N/A - Missing price\")", "Linked to 01_Offer_Summary!C10", "LINKED", ""])
    _write_table_row(ws2, 9, ["Price Band Cap (Linked)", "INR", "=IF(ISNUMBER('01_Offer_Summary'!C11),'01_Offer_Summary'!C11,\"N/A - Missing price\")", "Linked to 01_Offer_Summary!C11", "LINKED", ""])

    _write_table_row(ws2, 10, [
        "Calculated: Post-Issue Market Cap (Floor)", "INR_CRORE",
        '=IF(OR(NOT(ISNUMBER(C6)),NOT(ISNUMBER(C8)),C6<=0,C8<=0),"N/A - Missing Post-Shares/Floor",(C6*C8)/10000000)',
        "(Post-Issue Shares * Floor Price) / 10^7", "CALCULATED", "Check PC-02 Floor"
    ])
    ws2.cell(10, 3).font = _FONT_FORMULA
    parity_cells["post_issue_mcap_floor_cr"] = ("02_Valuation_&_Peers", "C10")

    _write_table_row(ws2, 11, [
        "Calculated: Post-Issue Market Cap (Cap)", "INR_CRORE",
        '=IF(OR(NOT(ISNUMBER(C6)),NOT(ISNUMBER(C9)),C6<=0,C9<=0),"N/A - Missing Post-Shares/Cap",(C6*C9)/10000000)',
        "(Post-Issue Shares * Cap Price) / 10^7", "CALCULATED", "Check PC-02 Cap (>= INR 2,000 Cr)"
    ])
    ws2.cell(11, 3).font = _FONT_FORMULA
    parity_cells["post_issue_mcap_cap_cr"] = ("02_Valuation_&_Peers", "C11")

    _write_table_row(ws2, 12, [
        "Calculated: Implied P/E Multiple (Floor)", "RATIO",
        '=IF(OR(NOT(ISNUMBER(C8)),NOT(ISNUMBER(C7)),C8<=0,C7<=0),"N/A - Non-positive EPS/Price",C8/C7)',
        "Floor Price / EPS (explicit <= 0 guard)", "CALCULATED", ""
    ])
    ws2.cell(12, 3).font = _FONT_FORMULA
    parity_cells["implied_pe_floor"] = ("02_Valuation_&_Peers", "C12")

    _write_table_row(ws2, 13, [
        "Calculated: Implied P/E Multiple (Cap)", "RATIO",
        '=IF(OR(NOT(ISNUMBER(C9)),NOT(ISNUMBER(C7)),C9<=0,C7<=0),"N/A - Non-positive EPS/Price",C9/C7)',
        "Cap Price / EPS (explicit <= 0 guard)", "CALCULATED", ""
    ])
    ws2.cell(13, 3).font = _FONT_FORMULA
    parity_cells["implied_pe_cap"] = ("02_Valuation_&_Peers", "C13")

    _write_table_row(ws2, 14, ["Peer P/E (first reported)", "RATIO", _usable_num("peer_pe_ratio"),
                               _src("peer_pe_ratio")[0], _src("peer_pe_ratio")[1], "See peer rows below"], numeric_cols={3})
    _write_table_row(ws2, 15, ["EPS on pre-offer shares", "INR",
        """=IF(AND(ISNUMBER('03_Restated_Financials'!E9),'01_Offer_Summary'!C23>0),'03_Restated_Financials'!E9*10000000/'01_Offer_Summary'!C23,"N/A - Missing annual PAT or shares")""",
        "Full FY, current capital"])
    parity_cells["pre_offer_eps"] = (ws2.title, "C15")
    for row, label, price_cell in ((16, "floor", "C8"), (17, "cap", "C9")):
        _write_table_row(ws2, row, [f"Pre-offer P/E at {label}", "RATIO",
            f'=IF(AND(ISNUMBER({price_cell}),ISNUMBER(C15),C15>0,{price_cell}>0),{price_cell}/C15,"N/A - Missing price or EPS")'])
        parity_cells[f"pre_offer_pe_{label}"] = (ws2.title, f"C{row}")
    _write_table_row(ws2, 19, ["Comparable", "Period key", "P/E", "RoNW (%)", "Source"])
    _style_header_row(ws2, 19, 5)
    for idx, peer in enumerate(peer_list(by_name), 20):
        def peer_number(name):
            return next((_to_excel_number(v.dec_val) for v in by_name.get(name, [])
                         if v.period == peer.period and v.is_usable_numeric), None)
        _write_table_row(ws2, idx, [peer.value_text, peer.period, peer_number("peer_pe_ratio"),
                                    peer_number("peer_ronw_pct"), peer.source_desc], numeric_cols={3, 4}, text_only=True)

    _write_metric_rows(ws2, *valuation_rows(by_name), parity_cells)

    # ---------------- 03_Restated_Financials ----------------
    _style_title_block(ws3, deal, "03 · Normalized Historical Financials (INR Crore, Cross-Basis Guarded)", 6, clause_summary)
    ws3.column_dimensions["A"].width = 34
    ws3.column_dimensions["B"].width = 16
    ws3.column_dimensions["C"].width = 18
    ws3.column_dimensions["D"].width = 18
    ws3.column_dimensions["E"].width = 18
    ws3.column_dimensions["F"].width = 28

    # Determine up to 3 latest FY period labels present
    periods_sorted = fiscal_window(by_name)

    _write_table_row(ws3, 5, ["Financial Metric", "Unit", periods_sorted[0], periods_sorted[1], periods_sorted[2], "Formula / Basis Guard"])
    _style_header_row(ws3, 5, 6)

    def _period_basis(p_lbl: str) -> str:
        for mk in ("revenue_from_operations", "pat", "ebitda"):
            ev = _ev(mk, p_lbl)
            if ev and ev.acct_basis != "NOT_APPLICABLE":
                return ev.acct_basis
        return "NOT_APPLICABLE"

    _write_table_row(ws3, 6, ["Accounting Basis Tag", "ENUM", _period_basis(periods_sorted[0]), _period_basis(periods_sorted[1]), _period_basis(periods_sorted[2]), "Must match for YoY growth & 3Y profit"])

    fin_row_specs = [
        (7, "Revenue from Operations", "revenue_from_operations"),
        (8, "EBITDA", "ebitda"),
        (9, "Profit After Tax (PAT)", "pat"),
        (10, "Net Worth", "net_worth"),
        (11, "Total Debt", "total_debt"),
        (12, "Average shareholders’ funds", "average_equity"),
        (18, "Total income", "total_income"),
    ]
    for r_num, lbl, m_key in fin_row_specs:
        v0 = _usable_num(m_key, periods_sorted[0])
        v1 = _usable_num(m_key, periods_sorted[1])
        v2 = _usable_num(m_key, periods_sorted[2])
        _write_table_row(ws3, r_num, [lbl, "INR_CRORE", v0, v1, v2, "Normalized from RHP units (/10 if Million)"], numeric_cols={3, 4, 5})
        for col_i in (3, 4, 5):
            if ws3.cell(r_num, col_i).value is not None:
                ws3.cell(r_num, col_i).number_format = "#,##0.00"

    # Derived ratio formulas on Latest FY column E (col 5 = `periods_sorted[2]`)
    _write_table_row(ws3, 13, ["Latest EBITDA Margin (%)", "PERCENT", "", "", '=IF(OR(NOT(ISNUMBER(E7)),NOT(ISNUMBER(E8)),E7<=0),"N/A - Zero/Missing Rev",(E8/E7)*100)', "Formula: (EBITDA / Revenue) * 100"])
    ws3.cell(13, 5).font = _FONT_FORMULA
    parity_cells["ebitda_margin_latest_pct"] = ("03_Restated_Financials", "E13")

    margin = metrics_by_code.get("pat_margin_latest_pct")
    base = "E18" if margin and margin.formula_variant == "TOTAL_INCOME" else "E7"
    _write_table_row(ws3, 14, ["Latest PAT Margin (%)", "PERCENT", "", "",
        f'=IF(OR(NOT(ISNUMBER({base})),NOT(ISNUMBER(E9)),{base}<=0),"N/A - Zero/Missing base",(E9/{base})*100)',
        "PAT / total income" if base == "E18" else "PAT / operating revenue"])
    ws3.cell(14, 5).font = _FONT_FORMULA
    parity_cells["pat_margin_latest_pct"] = ("03_Restated_Financials", "E14")

    denom = "E12" if _ev("average_equity", periods_sorted[-1]) else "E10"
    _write_table_row(ws3, 15, ["Reconciled return (%)", "PERCENT", "", "",
        f'=IF(OR(NOT(ISNUMBER({denom})),NOT(ISNUMBER(E9)),{denom}<=0),"N/A - Non-positive equity",(E9/{denom})*100)',
        "Average equity" if denom == "E12" else "Closing net worth"])
    ws3.cell(15, 5).font = _FONT_FORMULA
    parity_cells["reconciled_ronw_pct"] = ("03_Restated_Financials", "E15")

    _write_table_row(ws3, 16, [f"Revenue YoY Growth ({periods_sorted[1]} -> {periods_sorted[2]})", "PERCENT", "", "", '=IF(OR(D6<>E6,D6="NOT_APPLICABLE",NOT(ISNUMBER(D7)),NOT(ISNUMBER(E7)),D7<=0),"N/A - Cross-basis/Zero Base",((E7/D7)-1)*100)', "Blocks Standalone vs Consolidated mix"])
    ws3.cell(16, 5).font = _FONT_FORMULA
    if f"revenue_yoy_growth_{periods_sorted[2].lower()}_pct" in metrics_by_code:
        parity_cells[f"revenue_yoy_growth_{periods_sorted[2].lower()}_pct"] = ("03_Restated_Financials", "E16")

    _write_table_row(ws3, 17, ["Debt to equity", "RATIO", "", "",
        '=IF(AND(ISNUMBER(E11),ISNUMBER(E10),E10>0),E11/E10,"N/A - Missing debt or equity")'])
    parity_cells["reconciled_debt_to_equity"] = (ws3.title, "E17")
    _write_table_row(ws3, 19, ["Reconciliation", "Period", "Numerator", "Denominator", "Result", "Basis"])
    _style_header_row(ws3, 19, 6)
    row = 20
    # Replay independent formulas from each metric's cited operands, including older years.
    for code, metric in metrics_by_code.items():
        if code.startswith("stub_annualised_revenue_guard_"):
            _write_table_row(ws3, row, ["Stub period", metric.period, "", "", "N/A - No annualisation"])
        elif code.startswith(("self_reconcile_ronw_", "self_reconcile_eps_", "self_reconcile_nav_", "self_reconcile_pe_")):
            lineage = json.loads(metric.input_lineage_json)
            num, den, scale = {
                "ronw": ("pat", "equity", 100),
                "nav": ("numerator", "shares", 10000000),
                "eps": ("numerator", "shares", 10000000),
                "pe": ("price_band_cap", "eps", 1),
            }[code.split("_")[2]]
            _write_table_row(ws3, row, [code, metric.period, float(lineage[num]["value"]),
                float(lineage[den]["value"]), f'=IF(D{row}>0,C{row}*{scale}/D{row},"N/A - Denominator")',
                metric.formula], numeric_cols={3, 4})
        else:
            continue
        parity_cells[code] = (ws3.title, f"E{row}")
        row += 1
    # A ratio needs comparable numerator and denominator bases even when both cells have numbers.
    for row, left, right in ((13, "ebitda", "revenue_from_operations"),
                             (14, "pat", "total_income" if base == "E18" else "revenue_from_operations"),
                             (15, "pat", "average_equity" if denom == "E12" else "net_worth"),
                             (17, "total_debt", "net_worth")):
        bases = {v.acct_basis for key in (left, right) if (v := _ev(key, periods_sorted[-1]))
                 and v.acct_basis != "NOT_APPLICABLE"}
        if len(bases) > 1:
            ws3.cell(row, 5).value = "N/A - Mixed accounting bases"

    _write_metric_rows(ws3, *financial_rows(by_name, metrics_by_code), parity_cells)
    row = ws3.max_row + 2
    _write_table_row(ws3, row, ["Operating cash flow", "INR_CRORE", *(_usable_num("operating_cash_flow", p) for p in periods_sorted), "Cash flow statement; a minus sign is cash used"], numeric_cols={3, 4, 5})
    for col_i in (3, 4, 5):
        if ws3.cell(row, col_i).value is not None:
            ws3.cell(row, col_i).number_format = "#,##0.00"

    # ---------------- 04_Objects_&_Rating ----------------
    _style_title_block(ws4, deal, "04 · Objects of the Offer & Credit Rating Assessment", 5, clause_summary)
    _write_table_row(ws4, 5, ["Field", "Value", "Unit", "Source Citation", "Status"])
    _style_header_row(ws4, 5, 5)
    for idx_r, fname in enumerate(("pure_ofs_na_flag", "object_line_items", "object_amounts_inr", "deployment_schedule", "credit_rating_grade", "credit_rating_agency_outlook", "rating_scope"), start=6):
        s, st, _nt, ov = _src(fname)
        _write_table_row(ws4, idx_r, [fname, _disp_or_tag(fname), _ev(fname).unit if _ev(fname) else "TEXT", s, st], is_override=ov)

    # ---------------- 05_Risks_&_Peer_Market ----------------
    _style_title_block(ws5, deal, "05 · Risk Factors, Litigations & Exchange / Market Snapshots", 5, clause_summary)
    _write_table_row(ws5, 5, ["Field", "Value", "Classification", "Source Citation", "Governance Note"])
    _style_header_row(ws5, 5, 5)
    market_fields = [
        ("risk_factor_headings", "OFFICIAL_FILING", "Issuer's heading, prospectus order"),
        ("top_quantified_risks", "OFFICIAL_FILING", "Figure given under that heading"),
        ("material_litigations", "OFFICIAL_FILING", "Outstanding litigations"),
        ("statutory_regulatory_flags", "OFFICIAL_FILING", "Regulatory disclosures"),
        ("total_subscription_times", "EXCHANGE_OFFICIAL", "Bound to appraisal_as_of_date"),
        ("qib_subscription_times", "EXCHANGE_OFFICIAL", "Bound to appraisal_as_of_date"),
        ("nii_subscription_times", "EXCHANGE_OFFICIAL", "Bound to appraisal_as_of_date"),
        ("rii_subscription_times", "EXCHANGE_OFFICIAL", "Bound to appraisal_as_of_date"),
        ("peer_ev_ebitda", "PEER_COMPARISON", "Do not substitute P/E"),
        ("issue_status", "EXCHANGE_OFFICIAL", "Status at capture"),
        ("product_lines", "OFFICIAL_FILING", "Issuer categories"),
        ("governance_notes", "OFFICIAL_FILING", "Issuer statement"),
        ("fiscal_period_labels", "OFFICIAL_FILING", "Statement columns"),
        ("working_capital_days", "OFFICIAL_FILING", "Days"),
        ("anchor_terms_summary", "OFFICIAL_FILING", "Anchor lock-in"),
        ("pe_ratio_at_cap_printed", "OFFICIAL_FILING", "Basic EPS"),
        ("indicative_gmp_snapshot", "UNOFFICIAL_INDICATIVE_ONLY", "EXCLUDED FROM ALL MATH & POLICY CHECKS"),
        ("issuer_strengths", "ISSUER_CLAIM", "Quoted, not verified"),
        ("industry_statements", "ISSUER_CLAIM", "Quoted, not verified"),
        ("industry_report_source", "ISSUER_CLAIM", "Report behind the industry figures"),
    ]
    ws5.column_dimensions["A"].width = 32
    ws5.column_dimensions["B"].width = 75
    ws5.column_dimensions["D"].width = 44
    idx_r = 6
    for fname, cls_tag, g_note in market_fields:
        entries = sorted(by_name.get(fname, []), key=lambda item: item.period)
        for entry in entries or [None]:
            note = f"{g_note} ({entry.period})" if entry and entry.period != "IPO_OFFER" else g_note
            source = entry.source_desc if entry else "[DATA UNAVAILABLE]"
            _write_table_row(ws5, idx_r, [fname, _display_value(entry), cls_tag, source, note],
                             is_override=bool(entry and entry.is_overridden), text_only=True)
            idx_r += 1

    # ---------------- 06_Anchor_&_Exposure ----------------
    _style_title_block(ws6, deal, "06 · Anchor Book, Internal Exposure Snapshot & Active Bid Scenario", 5, clause_summary)
    ws6.column_dimensions["A"].width = 36
    ws6.column_dimensions["B"].width = 16
    ws6.column_dimensions["C"].width = 22
    ws6.column_dimensions["D"].width = 38
    _write_table_row(ws6, 5, ["Parameter", "Unit", "Value / Formula", "Source / Local Guard", "Status"])
    _style_header_row(ws6, 5, 5)

    ex_sh = _to_excel_number(exposure_amount(exp_snap.existing_shares)) if exp_snap else None
    ex_cr = _to_excel_number(concentration_base(exp_snap)) if exp_snap else None
    iss_lim = _to_excel_number(exposure_amount(exp_snap.issuer_limit_cr)) if exp_snap else None
    ann_lim = _to_excel_number(exposure_amount(exp_snap.annual_limit_cr)) if exp_snap else None
    ov_lim = _to_excel_number(exposure_amount(exp_snap.overall_limit_cr)) if exp_snap else None

    sc_sh = float(parse_decimal_safe(active_scenario.proposed_shares_calc) or 0) if (active_scenario and active_scenario.proposed_shares_calc) else None
    sc_px = float(parse_decimal_safe(active_scenario.assumed_price_inr) or 0) if (active_scenario and active_scenario.assumed_price_inr) else None
    sc_mvmt = _to_excel_number(exposure_movement(active_scenario))

    _write_table_row(ws6, 6, ["Existing Bank Shares", "SHARES", ex_sh, f"Exposure Snapshot ({exp_snap.as_of_date if exp_snap else 'N/A'})", "RESTRICTED_LOCAL"], numeric_cols={3})
    _write_table_row(ws6, 7, ["Existing Industry / Group Exposure", "INR_CRORE", ex_cr, "Parsed 100% locally (0 LLM)", "RESTRICTED_LOCAL"], numeric_cols={3})
    _write_table_row(ws6, 8, ["Issuer Exposure Limit", "INR_CRORE", iss_lim, "Internal Limit", "RESTRICTED_LOCAL"], numeric_cols={3})
    _write_table_row(ws6, 9, ["Annual Limit", "INR_CRORE", ann_lim, "Internal Limit", "RESTRICTED_LOCAL"], numeric_cols={3})
    _write_table_row(ws6, 10, ["Overall Limit", "INR_CRORE", ov_lim, "Internal Limit", "RESTRICTED_LOCAL"], numeric_cols={3})
    _write_table_row(ws6, 11, ["Scenario Proposed Bid Shares", "SHARES", sc_sh, f"Scenario {active_scenario.scenario_id if active_scenario else 'N/A'}", active_scenario.status if active_scenario else "MISSING"], numeric_cols={3})
    _write_table_row(ws6, 12, ["Scenario Assumed Price", "INR", sc_px, "Scenario Input", active_scenario.status if active_scenario else "MISSING"], numeric_cols={3})
    _write_table_row(ws6, 13, ["Post-Cutoff Exposure Movement", "INR_CRORE", sc_mvmt, active_scenario.post_cutoff_mvmt if active_scenario else "UNKNOWN", "SIGN_OFF_REQ"], numeric_cols={3})

    _write_table_row(ws6, 14, [
        "Calculated: Proposed Allotment", "INR_CRORE",
        '=IF(OR(NOT(ISNUMBER(C11)),NOT(ISNUMBER(C12)),C11<=0,C12<=0),"N/A - No Active Scenario",(C11*C12)/10000000)',
        "Scenario Shares * Assumed Price / 10^7", "CALCULATED"
    ])
    ws6.cell(14, 3).font = _FONT_FORMULA
    parity_cells["scenario_proposed_allotment_cr"] = ("06_Anchor_&_Exposure", "C14")

    pc07_cfg = next((r for r in (get_policy_rules_yaml().get("rules") or []) if r.get("rule_id") == "PC-07"), {})
    stop_pct = Decimal(str(pc07_cfg.get("stop_loss_pct", "5.00")))
    stop_factor_str = format(stop_loss_factor(), "f")
    _write_table_row(ws6, 15, [
        f"Calculated: Post-Listing Stop-Loss Trigger ({stop_pct.normalize():f}%)", "INR",
        f'=IF(OR(NOT(ISNUMBER(C12)),C12<=0),"N/A - No Bid Price",C12*{stop_factor_str})',
        f"Assumed Bid Price * {stop_factor_str} (Stage B Monitoring; stop_loss_pct from policy YAML)", "CALCULATED"
    ])
    ws6.cell(15, 3).font = _FONT_FORMULA
    parity_cells["scenario_stop_loss_trigger_inr"] = ("06_Anchor_&_Exposure", "C15")

    for idx_r, anchor_f in enumerate(("anchor_total_shares", "anchor_amount_inr", "anchor_issue_price", "anchor_investor_names"), start=17):
        _write_table_row(ws6, idx_r, [anchor_f, _ev(anchor_f).unit if _ev(anchor_f) else "TEXT", _disp_or_tag(anchor_f), _src(anchor_f)[0], _src(anchor_f)[1]])

    if any(v.period.startswith("ALLOCATION_") for v in by_name.get("anchor_investor_names", [])):
        ws6["A20"] = "First allocation (full list below)"
    scoped = json.loads(exp_snap.policy_inputs_json or "{}") if exp_snap else {}
    for idx, key in enumerate(("previous_audited_net_worth_cr", "application_cr", "outstanding_subscriptions_cr"), 22):
        _write_table_row(ws6, idx, [key, "INR_CRORE", _to_excel_number(exposure_amount(scoped.get(key))),
                                    "RESTRICTED_LOCAL"], numeric_cols={3})
    _write_table_row(ws6, 26, ["Allocation", "Investor", "Shares", "Citation"])
    _style_header_row(ws6, 26, 4)
    quantities = {v.period: _to_excel_number(v.dec_val) for v in by_name.get("anchor_per_investor_shares", [])
                  if v.is_usable_numeric}
    for idx, investor in enumerate(allocation_list(by_name), 27):
        _write_table_row(ws6, idx, [investor.period, investor.value_text, quantities.get(investor.period),
                                    investor.source_desc], numeric_cols={3}, text_only=True)

    ws6.column_dimensions["F"].width = 20
    _write_metric_rows(ws6, *anchor_sheet_rows(by_name), parity_cells)

    # ---------------- 07_Policy_Compliance ----------------
    _style_title_block(ws7, deal, "07 · Investment Policy Compliance Matrix (PC-01..PC-10)", 8, clause_summary)
    ws7.column_dimensions["A"].width = 14
    ws7.column_dimensions["B"].width = 14
    ws7.column_dimensions["C"].width = 24
    ws7.column_dimensions["D"].width = 26
    ws7.column_dimensions["E"].width = 24
    ws7.column_dimensions["F"].width = 20
    ws7.column_dimensions["G"].width = 18
    ws7.column_dimensions["H"].width = 42
    _write_table_row(ws7, 5, ["Rule ID", "Stage", "Policy Clause Flag", "Threshold", "Live Excel Metric Formula", "Engine Headroom", "4-State Verdict", "Explanation & Audit Note"])
    _style_header_row(ws7, 5, 8)

    live_policy_formulas = {
        "PC-02": "='02_Valuation_&_Peers'!C11",
        "PC-05": '=IF(OR(NOT(ISNUMBER(\'06_Anchor_&_Exposure\'!C6)),NOT(ISNUMBER(\'06_Anchor_&_Exposure\'!C11)),NOT(ISNUMBER(\'02_Valuation_&_Peers\'!C6)),\'02_Valuation_&_Peers\'!C6<=0),"N/A - Missing Inputs",((\'06_Anchor_&_Exposure\'!C6+\'06_Anchor_&_Exposure\'!C11)/\'02_Valuation_&_Peers\'!C6)*100)',
        "PC-06": """=IF(COUNT('06_Anchor_&_Exposure'!C7,'06_Anchor_&_Exposure'!C13:C14)=3,SUM('06_Anchor_&_Exposure'!C7,'06_Anchor_&_Exposure'!C13:C14),"N/A - Exposure or movement missing")""",
        "PC-07": "='06_Anchor_&_Exposure'!C15",
    }

    for idx_t, t in enumerate(compliance_tests, start=6):
        lineage = json.loads(t.inputs_lineage_json or "{}")
        sizes = lineage.get("application_vs_bid_cr")
        unreconciled = bool(sizes) and Decimal(sizes["bid_allotment_cr"]) > Decimal(sizes["application_cr"])
        if t.rule_id in {"PC-08", "PC-10"} and (t.headroom is not None or unreconciled):
            pack = get_policy_rules_yaml()
            config = (pack["sme"]["rules"][t.rule_id] if deal.segment == "SME" else
                      next(row for row in pack["rules"] if row["rule_id"] == t.rule_id))
            pct = Decimal(config["threshold_pct"])
            ref = "'06_Anchor_&_Exposure'!C"
            end = 24 if t.rule_id == "PC-10" else 23
            live_policy_formulas[t.rule_id] = (
                f'=IF(COUNT({ref}22:C{end})<>{end - 21},"N/A - Missing subscription",'
                f'IF(AND({ref}22*{pct}/100-SUM({ref}23:C{end})>=0,ISNUMBER({ref}14),{ref}14>{ref}23),'
                f'"N/A - Bid exceeds application",{ref}22*{pct}/100-SUM({ref}23:C{end})))'
            )
        if t.rule_id == "PC-09":
            live_policy_formulas[t.rule_id] = "N/A - Annual limit unverified"
            if review := lineage.get("annual_limit_review"):
                _write_table_row(ws7, 18, ["PC-09 input", "INR_CRORE", _to_excel_number(Decimal(review["approved_limit_cr"])),
                                           f"Approved limit {review['financial_year']}", review["limit_source"]], numeric_cols={3})
                _write_table_row(ws7, 19, ["PC-09 input", "INR_CRORE", _to_excel_number(Decimal(review["utilised_cr"])),
                                           "Used before this bid", review["usage_source"]], numeric_cols={3})
                bid_cell = f"'06_Anchor_&_Exposure'!C{23 if review['basis'] == 'SUBSCRIPTION' else 14}"
                allotted = "'06_Anchor_&_Exposure'!C14"
                if t.headroom is None and not unreconciled:
                    live_policy_formulas[t.rule_id] = "N/A - Subscription book not confirmed"
                elif review["basis"] == "SUBSCRIPTION":
                    live_policy_formulas[t.rule_id] = (
                        f'=IF(COUNT(C18:C19,{bid_cell})<>3,"N/A - Bid amount missing",'
                        f'IF(AND(C18-C19-{bid_cell}>=0,ISNUMBER({allotted}),{allotted}>{bid_cell}),'
                        f'"N/A - Bid exceeds application",C18-C19-{bid_cell}))'
                    )
                else:
                    live_policy_formulas[t.rule_id] = f'=IF(COUNT(C18:C19,{bid_cell})=3,C18-C19-{bid_cell},"N/A - Bid amount missing")'
        formula_or_val = live_policy_formulas.get(t.rule_id, t.actual_val or "[N/A]")
        _write_table_row(ws7, idx_t, [
            t.rule_id,
            t.lifecycle_stage,
            "Pending manual review" if t.is_provisional_rule else f"VERIFIED ({t.policy_clause})",
            t.threshold,
            formula_or_val,
            t.headroom or "—",
            t.status_4state,
            t.explanation,
        ])
        if t.rule_id == "PC-05":
            parity_cells["scenario_bank_holding_pct"] = ("07_Policy_Compliance", f"E{idx_t}")
        elif t.rule_id == "PC-06":
            parity_cells["scenario_post_deal_group_exposure_cr"] = ("07_Policy_Compliance", f"E{idx_t}")

    # ---------------- 08_Lineage_&_Sources ----------------
    _style_title_block(ws8, deal, "08 · Field Extraction, Overrides & Source Provenance Ledger", 9, clause_summary)
    _write_table_row(ws8, 5, ["Field Name", "Domain", "Period / Basis", "Original Extracted Value", "Effective Value", "Status", "Document & Page Citation", "Verbatim Quote", "Additional Source References"])
    _style_header_row(ws8, 5, 9)
    ws8.column_dimensions["I"].width = 60
    ov_by_fid = {o.field_id: o for o in overrides}
    for idx_f, f in enumerate(raw_fields, start=6):
        doc = docs_by_id.get(f.doc_id) if f.doc_id else None
        ov = ov_by_fid.get(f.field_id)
        doc_pg = (
            f"{doc.file_name} (PDF p.{f.pdf_page_index or '?'} / Pr.{f.printed_page_label or 'N/A'})"
            if doc
            else "Absent"
        )
        ov_cnt = overrides_count_by_fid.get(f.field_id, 0)
        ov_badge = f" [LATEST OVERRIDE · {ov_cnt} events]" if ov_cnt > 1 else " [OVERRIDE]"
        eff_disp = f"{ov.revised_value} ({ov.revised_unit}){ov_badge}" if ov else (f"{f.raw_value} ({f.raw_unit})" if f.raw_value else "[DATA UNAVAILABLE]")
        _write_table_row(ws8, idx_f, [
            f.field_name,
            f.domain,
            f"{f.period} / {f.acct_basis}" + (f" ({ov.revised_basis} stated by {ov.basis_stated_by})" if ov and ov.revised_basis else ""),
            f"{f.raw_value} ({f.raw_unit})" if f.raw_value else "[DATA UNAVAILABLE]",
            eff_disp,
            f.val_status,
            doc_pg,
            f.verbatim_quote or "—",
            _with_basis_note(_corroborating_text(f.corroborating_sources_json), f.confidence_basis),
        ], is_override=bool(ov), text_only=True)

    # ---------------- 09_Exceptions ----------------
    _style_title_block(ws9, deal, "09 · Unified UC2 Exceptions Queue & Calculation Parity Log", 5, clause_summary)
    _write_table_row(ws9, 5, ["Exception ID", "Category", "Severity", "Status", "Trigger Detail & Competing Candidates"])
    _style_header_row(ws9, 5, 5)
    _write_exceptions_rows(ws9, exceptions, exception_details(db, deal, exceptions))

    wb.save(out_path)
    wb.close()

    # Sync real workbook cell coordinates onto CalculatedMetric rows before IC Note binding
    for metric_code, (sh_name, coord) in parity_cells.items():
        py_m = metrics_by_code.get(metric_code)
        if py_m is not None:
            py_m.excel_cell = f"{sh_name}!{coord}"
    db.flush()

    # Recalculate via Windows Excel COM (or optional LibreOffice) and read back evaluated cells
    parity = verify_workbook_recalculation(
        db=db,
        deal=deal,
        xlsx_path=out_path,
        metrics_by_code=metrics_by_code,
        parity_cells=parity_cells,
        parity_stamp_row=parity_stamp_row,
    )

    # Synchronize finalized exception state (including any auto-resolved or newly added WORKBOOK parity exceptions)
    # back into 00_Control and 09_Exceptions so XLSX, IC Note, and Exception Report agree identically.
    final_exceptions = list(
        db.execute(select(ExceptionRecord).where(ExceptionRecord.deal_id == deal.deal_id).order_by(ExceptionRecord.severity, ExceptionRecord.category))
        .scalars()
        .all()
    )
    final_clearance, _final_blockers = compute_clearance_summary(db, deal.deal_id, compliance_tests)
    _sync_post_parity_workbook_sheets(
        xlsx_path=out_path,
        clearance_status=final_clearance,
        final_exceptions=final_exceptions,
        details=exception_details(db, deal, final_exceptions),
        recalc_succeeded=parity.recalc_succeeded,
        bridge=get_office_bridge(settings.OFFICE_BACKEND),
    )
    return out_path, parity


def _write_exceptions_rows(ws9, exceptions: list[ExceptionRecord], details: dict[str, str]) -> None:
    """Render all exception rows starting at row 6 on 09_Exceptions."""
    if ws9.max_row >= 6:
        ws9.delete_rows(6, ws9.max_row - 5)
    for idx_e, e in enumerate(exceptions, start=6):
        _write_table_row(ws9, idx_e, [e.exception_id, e.category, e.severity, e.resolution_status, details[e.exception_id]], text_only=True)


def _sync_post_parity_workbook_sheets(
    *,
    xlsx_path: Path,
    clearance_status: str,
    final_exceptions: list[ExceptionRecord],
    details: dict[str, str],
    recalc_succeeded: bool,
    bridge,
) -> None:
    """Refresh 00_Control and 09_Exceptions after parity mutations, then preserve evaluated values."""
    open_total = sum(1 for e in final_exceptions if e.resolution_status == "OPEN")
    open_crit = sum(1 for e in final_exceptions if e.resolution_status == "OPEN" and e.severity == "CRITICAL")
    open_high = sum(1 for e in final_exceptions if e.resolution_status == "OPEN" and e.severity == "HIGH")
    open_low_med = sum(
        1 for e in final_exceptions if e.resolution_status == "OPEN" and e.severity in {"LOW", "MEDIUM"}
    )
    resolved_cnt = len(final_exceptions) - open_total

    wb_sync = openpyxl.load_workbook(xlsx_path)
    ws0 = wb_sync["00_Control"]
    ws0.cell(9, 2, value=clearance_status)
    ws0.cell(13, 2, value=open_total)
    ws0.cell(
        13,
        4,
        value=f"CRITICAL={open_crit}, HIGH={open_high}, LOW/MED={open_low_med}; {resolved_cnt} resolved (Total={len(final_exceptions)}). See 09_Exceptions.",
    )
    _write_exceptions_rows(wb_sync["09_Exceptions"], final_exceptions, details)
    wb_sync.save(xlsx_path)
    wb_sync.close()

    if recalc_succeeded and bridge.is_available():
        bridge.recalculate_workbook(xlsx_path)


def verify_workbook_recalculation(
    *,
    db: Session,
    deal: Deal,
    xlsx_path: Path,
    metrics_by_code: dict[str, CalculatedMetric],
    parity_cells: dict[str, tuple[str, str]],
    parity_stamp_row: int,
) -> ExcelParityCheckResult:
    """Recalculate XLSX formulas via COM/LibreOffice, scan for formula errors, and verify Decimal parity."""
    bridge = get_office_bridge(settings.OFFICE_BACKEND)
    recalc_succeeded = False
    warnings: list[str] = []

    if bridge.is_available():
        try:
            bridge.recalculate_workbook(xlsx_path)
            recalc_succeeded = True
        except Exception as exc:
            warnings.append(f"Office recalculation error ({bridge.name}): {exc}")
    else:
        warnings.append("No Office recalculation backend available on host; cached formula values unavailable.")

    if not recalc_succeeded:
        return ExcelParityCheckResult(
            recalc_backend=bridge.name,
            recalc_succeeded=False,
            formula_error_cells=[],
            parity_checks=[],
            all_parity_passed=False,
            warnings=warnings,
        )

    wb_formula = openpyxl.load_workbook(xlsx_path)
    formula_cells = [f"{ws.title}!{c.coordinate}" for ws in wb_formula for row in ws.iter_rows() for c in row
                     if isinstance(c.value, str) and c.value.startswith("=")]
    wb_formula.close()

    wb_eval = openpyxl.load_workbook(xlsx_path, data_only=True)
    error_cells: list[dict[str, str]] = []
    parity_checks: list[dict[str, Any]] = []
    all_ok = True

    try:
        # 1. Scan EVERY worksheet cell for Excel errors (#REF!, #DIV/0!, #VALUE!, #NAME?, #N/A, #NUM!)
        for sheet_name in wb_eval.sheetnames:
            ws = wb_eval[sheet_name]
            for row in ws.iter_rows():
                for cell in row:
                    val = cell.value
                    if isinstance(val, str) and val.strip().upper() in _EXCEL_ERRORS:
                        all_ok = False
                        error_cells.append({"sheet": sheet_name, "cell": cell.coordinate, "error": val})

        # 2. Verify read-back parity against Python Decimal CalculatedMetric outputs
        tol = Decimal(str(settings.EXCEL_PARITY_REL_TOLERANCE))
        for metric_code, (sh_name, coord) in parity_cells.items():
            py_metric = metrics_by_code.get(metric_code)
            excel_val = wb_eval[sh_name][coord].value
            if py_metric is None:
                continue

            if py_metric.unrounded_dec_str is None:
                # Guard match: Excel cell must contain descriptive "N/A -" text (not a numeric value or #DIV/0!)
                is_guard = isinstance(excel_val, str) and excel_val.startswith("N/A")
                if not is_guard:
                    all_ok = False
                py_metric.parity_ok = is_guard
                parity_checks.append({
                    "metric_code": metric_code,
                    "excel_cell": f"{sh_name}!{coord}",
                    "python_status": py_metric.exc_status,
                    "python_unrounded": py_metric.unrounded_dec_str,
                    "excel_evaluated": str(excel_val),
                    "parity_ok": is_guard,
                })
            else:
                py_dec = Decimal(py_metric.unrounded_dec_str)
                try:
                    ex_dec = Decimal(str(excel_val))
                    if py_dec == 0:
                        rel_diff = abs(ex_dec)
                    else:
                        rel_diff = abs(ex_dec - py_dec) / max(abs(py_dec), Decimal("1"))
                    # Excel stores IEEE-754 double floats (~15 significant digits); tolerate <= max(1e-9, tol)
                    matched = rel_diff <= max(tol, Decimal("1e-9"))
                except (InvalidOperation, ValueError):
                    rel_diff = None
                    matched = False

                if not matched:
                    all_ok = False
                py_metric.parity_ok = matched
                parity_checks.append({
                    "metric_code": metric_code,
                    "excel_cell": f"{sh_name}!{coord}",
                    "python_unrounded": str(py_dec),
                    "excel_evaluated": str(excel_val),
                    "rel_diff": str(rel_diff) if rel_diff is not None else "NON_NUMERIC",
                    "parity_ok": matched,
                })
    finally:
        wb_eval.close()

    compared = {p["excel_cell"] for p in parity_checks}
    not_compared = [c for c in formula_cells if c not in compared]
    scope_note = (f"{len(formula_cells)} formula cells scanned for errors; {len(formula_cells) - len(not_compared)} compared "
                  f"with a Python Decimal value; {len(not_compared)} not compared")

    # Record parity mismatch exception visibly if any formula failed or diverged!
    if not all_ok:
        db.add(
            ExceptionRecord(
                exception_id=f"exc-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                category="UNSUPPORTED_CALCULATION",
                severity="CRITICAL",
                linked_entity_type="WORKBOOK",
                linked_entity_id=xlsx_path.name,
                conflict_candidates_json=json.dumps(
                    {"formula_errors": error_cells, "mismatches": [p for p in parity_checks if not p["parity_ok"]]},
                    ensure_ascii=False,
                ),
                trigger_detail=f"Excel recalculation parity/formula check failed on {xlsx_path.name}.",
                resolution_status="OPEN",
            )
        )
    else:
        # Resolve prior open WORKBOOK parity failure exceptions cleanly when new COM pass succeeds
        open_parity_excs = (
            db.execute(
                select(ExceptionRecord).where(
                    ExceptionRecord.deal_id == deal.deal_id,
                    ExceptionRecord.category == "UNSUPPORTED_CALCULATION",
                    ExceptionRecord.linked_entity_type == "WORKBOOK",
                    ExceptionRecord.resolution_status == "OPEN",
                )
            )
            .scalars()
            .all()
        )
        for pexc in open_parity_excs:
            pexc.resolution_status = "RESOLVED"

        # Stamp PASS status back into 00_Control and recalculate cleanly once so saved workbook shows PASS
        wb_stamp = openpyxl.load_workbook(xlsx_path)
        ws0 = wb_stamp["00_Control"]
        ws0.cell(parity_stamp_row, 2, value=f"PASS ({len(parity_checks)} cells verified in {office_backend_label(bridge.name)})")
        ws0.cell(parity_stamp_row, 3, value="VERIFIED_ZERO_ERRORS")
        wb_stamp.save(xlsx_path)
        wb_stamp.close()
        bridge.recalculate_workbook(xlsx_path)

    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id="system_excel_verifier",
            role="SYSTEM",
            action_type="EXCEL_PARITY_VERIFIED" if all_ok else "EXCEL_PARITY_MISMATCH",
            source_ref=f"{xlsx_path.name} ({bridge.name})",
            after_json=json.dumps({
                "checked_cells": len(parity_checks),
                "formula_errors": len(error_cells),
                "formula_cells": len(formula_cells),
                "formula_cells_not_compared": not_compared,
                "all_parity_passed": all_ok,
            }),
            reason=f"Workbook recalculated in {office_backend_label(bridge.name)}; {scope_note}.",
            version_tag=deal.active_ver,
        )
    )
    db.flush()

    return ExcelParityCheckResult(
        recalc_backend=bridge.name,
        recalc_succeeded=True,
        formula_error_cells=error_cells,
        parity_checks=parity_checks,
        all_parity_passed=all_ok,
        formula_cell_count=len(formula_cells),
        formula_cells_not_compared=not_compared,
        warnings=warnings,
    )
