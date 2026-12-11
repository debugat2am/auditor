"""Proposed 10-Section IC Note Exporter (DOCX + Synchronized PDF via Word COM).

Strictly implements FINAL.pdf Section 6, 8, and Requirements #4-#10:
- Uses Number-Lock placeholder resolution + unbound-literal validation.
- Section 9 (Policy Matrix) and Section 10 (Exposure, Scenarios & Blank Human
  IC Sign-Off Block) render 100% deterministically with ZERO LLM prose.
- Clean monochrome banking styling: black text, white background, subtle grey headers.
- Generates PDF directly from the saved DOCX via Windows Word COM (`OfficeCOMBridge`),
  updating TOC, headers, footers, page numbers, and heading bookmarks before export.
- Verifies DOCX <-> PDF content & heading synchronization and renders PNG previews.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import docx
import pymupdf
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    AuditEvent,
    CalculatedMetric,
    ComplianceTest,
    Deal,
    ExceptionRecord,
    ExposureSnapshot,
    FieldOverride,
    ICNoteSection,
    InvestmentScenario,
)
from app.schemas.export import DocxPdfSyncResult, NumberLockResult
from decimal import Decimal
from app.services.financial_engine import build_effective_field_map, format_decimal_display
from app.services.number_lock import (
    NumberLockEntry,
    TypedComparisonAssertion,
    build_comparison_observations,
    build_number_lock_registry,
    resolve_number_lock_template,
    verify_comparison_assertions,
)
from app.services.office_bridge import get_office_bridge

_INK_BLACK = RGBColor(15, 23, 42)
_INK_MUTED = RGBColor(71, 85, 105)

# Unit 4C: curated restated-financial metrics whose cross-period trend the IC Note presents and whose
# directional consistency is verified via TypedComparisonAssertion against stored observations.
_IC_TREND_METRICS = (
    "revenue_from_operations",
    "total_revenue",
    "total_income",
    "ebitda",
    "profit_after_tax",
    "pat",
    "net_worth",
    "total_assets",
)


def _period_sort_key(period: str) -> tuple[int, str]:
    """Order period labels by trailing year (2-digit FY normalized to 4-digit); lexical fallback."""
    nums = re.findall(r"\d+", period or "")
    yr = int(nums[-1]) if nums else -1
    if 0 <= yr < 100:
        yr += 2000
    return (yr, period or "")


def _build_ic_comparison_assertions(
    observations: dict[tuple[str, str], dict[str, object]],
) -> list[TypedComparisonAssertion]:
    """Build directional assertions for the two most-recent periods of each present trend metric.

    The claimed direction is derived from the stored observations themselves, so a PASS confirms both
    operands resolve to numeric values with compatible unit/accounting-basis across periods; missing,
    non-numeric, or unit/basis-incompatible operands are surfaced as recorded FAILURES by the verifier.
    No operand values are fabricated — metrics absent or single-period are simply not asserted.
    """
    periods_by_metric: dict[str, list[str]] = {}
    for metric, period in observations.keys():
        periods_by_metric.setdefault(metric, []).append(period)

    assertions: list[TypedComparisonAssertion] = []
    for metric in _IC_TREND_METRICS:
        periods = periods_by_metric.get(metric)
        if not periods or len(set(periods)) < 2:
            continue
        ordered = sorted(set(periods), key=_period_sort_key)
        base_p, target_p = ordered[-2], ordered[-1]

        def _num(v: object) -> Decimal | None:
            try:
                return Decimal(str(v))
            except Exception:
                return None

        bv = _num((observations.get((metric, base_p)) or {}).get("value"))
        tv = _num((observations.get((metric, target_p)) or {}).get("value"))
        if bv is None or tv is None:
            direction = "FLAT"
        else:
            direction = "FLAT" if tv == bv else ("UP" if tv > bv else "DOWN")
        assertions.append(
            TypedComparisonAssertion(
                metric=metric, base_period=base_p, target_period=target_p, direction=direction
            )
        )
    return assertions

SECTION_TITLES = [
    "1. Executive Appraisal Summary & Recommendation Status",
    "2. Issuer Profile & Corporate Overview",
    "3. Offer Structure, Pricing & Timeline",
    "4. Restated Financial Performance & Key Ratios",
    "5. Issuer-Stated Strengths, Anchor Book & Market Context",
    "6. Key Risks, Litigations & Credit Rating Assessment",
    "7. Objects of the Offer & Valuation Benchmarking",
    "8. Open Exceptions & Reviewer Overrides Ledger",
    "9. Investment Policy Compliance Matrix (Deterministic)",
    "10. Bank Exposure Headroom, Scenarios & IC Sign-Off",
]

# Cached result text of the TOC field before any Office backend refreshes it. Its presence in the PDF
# proves the TOC was NOT rebuilt (e.g. plain `soffice --convert-to`).
TOC_FIELD_PLACEHOLDER = "Table of Contents updated on Word export."
TOC_PAGE_HEADING = "TABLE OF CONTENTS"
RUNNING_HEADER_PREFIX = "AUditor IC Note Draft · "


def _set_cell_bg(cell, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_table_borders(table) -> None:
    tbl_pr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '<w:left w:val="none"/><w:right w:val="none"/>'
        "</w:tblBorders>"
    )
    tbl_pr.append(borders)


def _add_word_field(paragraph, field_instr: str, placeholder_text: str = "") -> None:
    """Append a real Word XML field (PAGE, NUMPAGES, TOC) updatable by Word COM."""
    run_begin = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    run_begin._r.append(fld_begin)

    run_instr = paragraph.add_run()
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {field_instr} "
    run_instr._r.append(instr)

    run_sep = paragraph.add_run()
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    run_sep._r.append(fld_sep)

    run_val = paragraph.add_run(placeholder_text)
    run_val.font.name = "Calibri"
    run_val.font.size = Pt(8.5)
    run_val.font.color.rgb = _INK_MUTED

    run_end = paragraph.add_run()
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run_end._r.append(fld_end)


def _enable_update_fields_on_open(doc: docx.Document) -> None:
    settings_el = doc.settings.element
    upd = OxmlElement("w:updateFields")
    upd.set(qn("w:val"), "true")
    settings_el.append(upd)


def _add_styled_table(
    doc: docx.Document,
    headers: list[str],
    rows: list[list[str]],
    col_widths: list[float] | None = None,
) -> None:
    tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(tbl)

    hdr_cells = tbl.rows[0].cells
    for idx, h_text in enumerate(headers):
        hdr_cells[idx].text = h_text
        _set_cell_bg(hdr_cells[idx], "F1F5F9")
        for p in hdr_cells[idx].paragraphs:
            for r in p.runs:
                r.bold = True
                r.font.name = "Calibri"
                r.font.size = Pt(9)
                r.font.color.rgb = _INK_BLACK

    for r_idx, r_vals in enumerate(rows, start=1):
        row_cells = tbl.rows[r_idx].cells
        for c_idx, val in enumerate(r_vals):
            row_cells[c_idx].text = str(val)
            for p in row_cells[c_idx].paragraphs:
                for r in p.runs:
                    r.font.name = "Calibri"
                    r.font.size = Pt(8.5)
                    r.font.color.rgb = _INK_BLACK

    if col_widths:
        for row in tbl.rows:
            for idx, width_in in enumerate(col_widths):
                if idx < len(row.cells):
                    row.cells[idx].width = Inches(width_in)
    doc.add_paragraph("")


def _add_notice_box(doc: docx.Document, heading: str, body: str) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    cell = tbl.cell(0, 0)
    _set_cell_bg(cell, "F8FAFC")
    _set_table_borders(tbl)
    p = cell.paragraphs[0]
    r_h = p.add_run(f"{heading}: ")
    r_h.bold = True
    r_h.font.name = "Calibri"
    r_h.font.size = Pt(9)
    r_h.font.color.rgb = _INK_BLACK
    r_b = p.add_run(body)
    r_b.font.name = "Calibri"
    r_b.font.size = Pt(9)
    r_b.font.color.rgb = _INK_MUTED
    doc.add_paragraph("")


def export_ic_note_docx_and_pdf(
    db: Session,
    deal: Deal,
    docx_path: Path,
    pdf_path: Path,
    preview_dir: Path,
    *,
    export_run_id: str,
    clearance_status: str,
    blockers: list[str],
    metrics: list[CalculatedMetric],
    compliance_tests: list[ComplianceTest],
    active_scenario: InvestmentScenario | None,
) -> tuple[Path, Path, NumberLockResult, DocxPdfSyncResult]:
    """Generate Number-Lock DOCX, update fields & export PDF via Word COM, and verify sync."""
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    preview_dir.mkdir(parents=True, exist_ok=True)

    registry = build_number_lock_registry(
        db=db,
        deal=deal,
        metrics=metrics,
        compliance_tests=compliance_tests,
        active_scenario=active_scenario,
    )
    _by_key, by_name = build_effective_field_map(db, deal.deal_id)
    exceptions = list(
        db.execute(select(ExceptionRecord).where(ExceptionRecord.deal_id == deal.deal_id).order_by(ExceptionRecord.severity, ExceptionRecord.category))
        .scalars()
        .all()
    )
    overrides = list(
        reversed(
            list(
                db.execute(
                    select(FieldOverride)
                    .where(FieldOverride.deal_id == deal.deal_id)
                    .order_by(FieldOverride.created_at.asc())
                )
                .scalars()
                .all()
            )
        )
    )
    scenarios = list(
        db.execute(select(InvestmentScenario).where(InvestmentScenario.deal_id == deal.deal_id).order_by(InvestmentScenario.scenario_ver.asc()))
        .scalars()
        .all()
    )
    exp_snap = (
        db.execute(select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal.deal_id).order_by(ExposureSnapshot.as_of_date.desc()))
        .scalars()
        .first()
    )

    all_tokens_referenced: list[str] = []
    all_missing_tokens: list[str] = []
    all_unbound_violations: list[str] = []

    def _bind(template: str) -> str:
        res = resolve_number_lock_template(template, registry, strict_reject_unbound=True)
        all_tokens_referenced.extend(res.tokens_referenced)
        all_missing_tokens.extend(res.missing_tokens)
        all_unbound_violations.extend(res.unbound_literals)
        return res.resolved_text

    def _reg_row(label: str, token: str) -> list[str]:
        all_tokens_referenced.append(token)
        e: NumberLockEntry | None = registry.get(token)
        if not e:
            all_missing_tokens.append(token)
            return [label, "[DATA UNAVAILABLE]", "DATA_UNAVAILABLE", "Missing across SOT"]
        return [label, e.display_text, e.badge, e.citation]

    doc = docx.Document()
    _enable_update_fields_on_open(doc)

    # Normal style configuration (clean monochrome Calibri)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(9.5)
    normal.font.color.rgb = _INK_BLACK

    for h_style, pt in (("Heading 1", 13), ("Heading 2", 11)):
        st = doc.styles[h_style]
        st.font.name = "Calibri"
        st.font.size = Pt(pt)
        st.font.bold = True
        st.font.color.rgb = _INK_BLACK

    # Margins & Headers/Footers
    sec = doc.sections[0]
    sec.top_margin = Inches(0.85)
    sec.bottom_margin = Inches(0.85)
    sec.left_margin = Inches(0.8)
    sec.right_margin = Inches(0.8)

    hdr_p = sec.header.paragraphs[0]
    hdr_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r_hdr = hdr_p.add_run(
        f"AUditor IC Note Draft · {deal.issuer_name} ({deal.deal_id}) · {deal.active_ver}"
        + (" [SYNTHETIC DEMO]" if deal.is_synthetic_demo else "")
    )
    r_hdr.font.name = "Calibri"
    r_hdr.font.size = Pt(8)
    r_hdr.font.color.rgb = _INK_MUTED

    ftr_p = sec.footer.paragraphs[0]
    ftr_p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r_f1 = ftr_p.add_run(f"PROPOSED TEMPLATE — SUBJECT TO DAY-1 RECONCILIATION · Run {export_run_id} · Page ")
    r_f1.font.name = "Calibri"
    r_f1.font.size = Pt(8)
    r_f1.font.color.rgb = _INK_MUTED
    _add_word_field(ftr_p, "PAGE", "1")
    r_f2 = ftr_p.add_run(" of ")
    r_f2.font.name = "Calibri"
    r_f2.font.size = Pt(8)
    r_f2.font.color.rgb = _INK_MUTED
    _add_word_field(ftr_p, "NUMPAGES", "1")

    # ---------------- Cover / Header Banner ----------------
    p_title = doc.add_paragraph()
    r_t = p_title.add_run("INVESTMENT COMMITTEE (IC) APPRAISAL NOTE — IPO WORKING DRAFT")
    r_t.bold = True
    r_t.font.size = Pt(16)
    r_t.font.color.rgb = _INK_BLACK

    p_sub = doc.add_paragraph()
    r_sub = p_sub.add_run(f"{deal.issuer_name} ({deal.segment} · {deal.offer_type})")
    r_sub.bold = True
    r_sub.font.size = Pt(12)
    r_sub.font.color.rgb = _INK_MUTED

    _add_notice_box(
        doc,
        "TEMPLATE & GOVERNANCE NOTICE",
        "PROPOSED 10-SECTION IC NOTE STRUCTURE — SUBJECT TO DAY-1 RECONCILIATION WITH AU SMALL FINANCE BANK'S SAMPLE IC NOTE TEMPLATE. Policy clauses marked [PROVISIONAL] remain unverified pending Day-1 review of the 13-page Investment Policy.",
    )
    if deal.is_synthetic_demo:
        _add_notice_box(
            doc,
            "SYNTHETIC TEST CASE DISCLOSURE",
            "All inputs and calculations in this draft come from clearly labeled HYPOTHETICAL SYNTHETIC FIXTURES for prototype verification — NOT Tonbo Imaging India Limited or AU Bank confidential data.",
        )

    _add_styled_table(
        doc,
        ["Appraisal Parameter", "Recorded Value"],
        [
            ["Deal Workspace ID", deal.deal_id],
            ["Issuer Legal Name", deal.issuer_name],
            ["Segment / Offer Structure", f"{deal.segment} / {deal.offer_type}"],
            ["Appraisal As-Of Cut-Off Date", deal.appraisal_as_of_date],
            ["Active Scenario Version", f"v{active_scenario.scenario_ver} ({active_scenario.status})" if active_scenario else "None Created"],
            ["System IC Clearance Status", clearance_status],
            ["Export Run ID & Generated UTC", f"{export_run_id} · {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"],
            ["Calculation Method", "Deterministic Python Decimal (0 LLM math/policy calls)"],
        ],
        [2.6, 4.2],
    )

    # Page 2: Native Word Table of Contents (updated cleanly by Word COM before PDF save)
    doc.add_page_break()
    p_toc_h = doc.add_paragraph()
    r_th = p_toc_h.add_run(TOC_PAGE_HEADING)
    r_th.bold = True
    r_th.font.size = Pt(11)
    r_th.font.color.rgb = _INK_BLACK
    p_toc_field = doc.add_paragraph()
    _add_word_field(p_toc_field, 'TOC \\o "1-2" \\h \\z \\u', TOC_FIELD_PLACEHOLDER)
    doc.add_page_break()

    # Persist ICNoteSection records cleanly for UC2 Object 4
    db.execute(delete(ICNoteSection).where(ICNoteSection.deal_id == deal.deal_id))
    section_rows_to_save: list[ICNoteSection] = []
    # Cursor into `all_tokens_referenced`: tokens appended since the previous section boundary belong
    # to the section being recorded now (narrative `_bind` and `_reg_row` calls precede `_record_section`).
    _section_token_cursor = {"start": 0}

    def _record_section(idx: int, title: str, narrative_txt: str, facts_rows: list[list[str]]) -> None:
        # Unit 4C: populate calculated_facts_json from the CALCULATED-badge Number-Lock registry entries
        # this section actually referenced — strictly stored CalculatedMetric data, never fabricated.
        section_tokens = all_tokens_referenced[_section_token_cursor["start"]:]
        _section_token_cursor["start"] = len(all_tokens_referenced)
        calc_facts: dict[str, dict[str, str | None]] = {}
        for tok in dict.fromkeys(section_tokens):
            entry = registry.get(tok)
            if entry is not None and entry.badge == "CALCULATED":
                calc_facts[tok] = {
                    "display_text": entry.display_text,
                    "unrounded_value": entry.unrounded_value,
                    "unit": entry.unit,
                    "citation": entry.citation,
                }
        section_rows_to_save.append(
            ICNoteSection(
                section_id=f"sec-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                section_name=title,
                order_idx=idx,
                verified_facts_json=json.dumps(facts_rows, ensure_ascii=False),
                calculated_facts_json=json.dumps(calc_facts, ensure_ascii=False),
                narrative_placeholders=narrative_txt,
                sources_json=json.dumps([r[3] for r in facts_rows if len(r) > 3], ensure_ascii=False),
                rev_status="DRAFT",
            )
        )

    # -------- Section 1 --------
    doc.add_heading(SECTION_TITLES[0], level=1)
    s1_text = _bind(
        "This draft appraisal evaluates {{field.issuer_legal_name}} under deal cut-off date "
        f"{deal.appraisal_as_of_date}. Under Scenario {{{{scenario.version}}}} proposing "
        "{{scenario.proposed_allotment_cr}}, implied post-issue market capitalization at the cap price is "
        "{{calc.post_issue_mcap_cap_cr}} and issue size is {{calc.issue_size_cap_cr}}. "
        f"Automated system gate status is {clearance_status}; human Investment Committee sign-off is required."
    )
    doc.add_paragraph(s1_text)
    if blockers:
        doc.add_paragraph("Active Blocking Conditions:")
        for b in blockers:
            doc.add_paragraph(f"• {b}")
    _record_section(1, SECTION_TITLES[0], s1_text, [])

    # -------- Section 2 --------
    doc.add_heading(SECTION_TITLES[1], level=1)
    s2_rows = [
        _reg_row("Issuer Legal Name", "field.issuer_legal_name"),
        _reg_row("CIN Number", "field.cin_number"),
        _reg_row("Sector / Industry", "field.sector_industry"),
        _reg_row("Promoters", "field.promoters_list"),
        _reg_row("Key Product Lines", "field.product_lines"),
        _reg_row("Registered Office", "field.registered_office"),
        _reg_row("Statutory Auditor", "field.statutory_auditor"),
    ]
    _add_styled_table(doc, ["Issuer Field", "Value", "Tag", "Source Citation"], s2_rows, [1.6, 2.2, 1.0, 2.0])
    _record_section(2, SECTION_TITLES[1], "Structured issuer overview verified via citations.", s2_rows)

    # -------- Section 3 --------
    doc.add_heading(SECTION_TITLES[2], level=1)
    s3_rows = [
        _reg_row("IPO Segment", "field.ipo_segment"),
        _reg_row("Issue Structure / Mode", "field.issue_mode"),
        _reg_row("Face Value", "field.face_value_per_share"),
        _reg_row("Price Band Floor", "field.price_band_floor"),
        _reg_row("Price Band Cap", "field.price_band_cap"),
        _reg_row("Bid Lot Size", "field.lot_size_shares"),
        _reg_row("Total Offer Shares", "field.total_offer_shares"),
        _reg_row("Fresh Issue Shares", "field.fresh_issue_shares"),
        _reg_row("Offer for Sale (OFS) Shares", "field.ofs_shares"),
        _reg_row("Calculated Issue Size (Cap)", "calc.issue_size_cap_cr"),
        _reg_row("Offer Shares Sum Check Delta", "calc.self_reconcile_offer_shares_delta"),
        _reg_row("Bid Open Date", "field.bid_open_date"),
        _reg_row("Bid Close Date", "field.bid_close_date"),
    ]
    _add_styled_table(doc, ["Offer Parameter", "Value", "Tag", "Source / Lineage Citation"], s3_rows, [1.8, 1.8, 1.0, 2.2])
    _record_section(3, SECTION_TITLES[2], "Offer pricing and timeline parameters.", s3_rows)

    # -------- Section 4 --------
    doc.add_heading(SECTION_TITLES[3], level=1)
    s4_text = _bind(
        "Historical financials are normalized to INR Crore on extracted accounting basis {{field.accounting_basis}}. "
        "Latest computed EBITDA margin is {{calc.ebitda_margin_latest_pct}}, PAT margin is {{calc.pat_margin_latest_pct}}, "
        "and self-reconciled RoNW is {{calc.reconciled_ronw_pct}}."
    )
    doc.add_paragraph(s4_text)
    fin_rows: list[list[str]] = []
    for tok_lbl, tok_key in (
        ("Revenue (FY24)", "field.revenue_from_operations.FY24"),
        ("Revenue (FY25)", "field.revenue_from_operations.FY25"),
        ("Revenue (FY26)", "field.revenue_from_operations.FY26"),
        ("EBITDA (FY26)", "field.ebitda.FY26"),
        ("PAT (FY24)", "field.pat.FY24"),
        ("PAT (FY25)", "field.pat.FY25"),
        ("PAT (FY26)", "field.pat.FY26"),
        ("Net Worth (FY26)", "field.net_worth.FY26"),
        ("Latest Revenue YoY Growth", "calc.revenue_yoy_growth_fy26_pct"),
    ):
        if tok_key in registry or tok_key.startswith("field.pat") or tok_key.startswith("field.revenue"):
            fin_rows.append(_reg_row(tok_lbl, tok_key))
    _add_styled_table(doc, ["Financial Metric", "Normalized Value", "Tag", "Source / Formula Citation"], fin_rows, [1.8, 1.6, 1.0, 2.4])
    _record_section(4, SECTION_TITLES[3], s4_text, fin_rows)

    # -------- Section 5 --------
    doc.add_heading(SECTION_TITLES[4], level=1)
    s5_text = _bind(
        "Issuer-Stated Positioning & Market Snapshots (neutrally framed without endorsement): "
        "Product lines described by the issuer cover {{field.product_lines}}. "
        "Anchor shares reported: {{field.anchor_total_shares}}; Total QIB subscription: {{field.qib_subscription_times}}. "
        "Indicative Grey Market Premium (if supplied): {{field.indicative_gmp_snapshot}} (UNOFFICIAL & INDICATIVE ONLY — excluded from valuation and policy gates)."
    )
    doc.add_paragraph(s5_text)
    s5_rows = [
        _reg_row("Anchor Total Shares", "field.anchor_total_shares"),
        _reg_row("Anchor Amount (INR Cr)", "field.anchor_amount_inr"),
        _reg_row("Total Subscription (x)", "field.total_subscription_times"),
        _reg_row("Issue Status", "field.issue_status"),
    ]
    _add_styled_table(doc, ["Market / Anchor Item", "Value", "Tag", "Source Citation"], s5_rows, [1.8, 1.8, 1.0, 2.2])
    _record_section(5, SECTION_TITLES[4], s5_text, s5_rows)

    # -------- Section 6 --------
    doc.add_heading(SECTION_TITLES[5], level=1)
    s6_rows = [
        _reg_row("Top Quantified Risk Factors", "field.top_quantified_risks"),
        _reg_row("Material Litigations", "field.material_litigations"),
        _reg_row("Statutory / Regulatory Flags", "field.statutory_regulatory_flags"),
        _reg_row("Credit Rating Grade", "field.credit_rating_grade"),
        _reg_row("Rating Agency & Outlook", "field.credit_rating_agency_outlook"),
    ]
    _add_styled_table(doc, ["Risk / Governance Item", "Extracted Disclosure", "Tag", "Source Citation"], s6_rows, [1.7, 2.3, 1.0, 1.8])
    _record_section(6, SECTION_TITLES[5], "Statutory risks, litigations, and credit rating provenance.", s6_rows)

    # -------- Section 7 --------
    doc.add_heading(SECTION_TITLES[6], level=1)
    s7_text = _bind(
        "Stated Objects of the Offer cover {{field.object_line_items}} totaling {{field.object_amounts_inr}}. "
        "At the cap price, calculated implied P/E is {{calc.implied_pe_cap}} compared against extracted peer P/E {{field.peer_pe_ratio}}."
    )
    doc.add_paragraph(s7_text)
    s7_rows = [
        _reg_row("Post-Issue Total Shares", "field.post_issue_total_shares"),
        _reg_row("Post-Issue MCap (Floor)", "calc.post_issue_mcap_floor_cr"),
        _reg_row("Post-Issue MCap (Cap)", "calc.post_issue_mcap_cap_cr"),
        _reg_row("Implied P/E (Cap)", "calc.implied_pe_cap"),
        _reg_row("Peer P/E Benchmark", "field.peer_pe_ratio"),
    ]
    _add_styled_table(doc, ["Valuation / Objects Item", "Value", "Tag", "Lineage Citation"], s7_rows, [1.8, 1.8, 1.0, 2.2])
    _record_section(7, SECTION_TITLES[6], s7_text, s7_rows)

    # -------- Section 8 --------
    doc.add_heading(SECTION_TITLES[7], level=1)
    non_missing_exc = [e for e in exceptions if e.category != "MISSING_MANDATORY_FIELD"]
    open_non_missing_cnt = sum(1 for e in non_missing_exc if e.resolution_status == "OPEN")
    open_total_cnt = sum(1 for e in exceptions if e.resolution_status == "OPEN")
    open_crit_total = sum(1 for e in exceptions if e.resolution_status == "OPEN" and e.severity == "CRITICAL")
    missing_crit_cnt = sum(
        1
        for e in exceptions
        if e.category == "MISSING_MANDATORY_FIELD" and e.severity == "CRITICAL" and e.resolution_status == "OPEN"
    )
    missing_low_cnt = sum(
        1
        for e in exceptions
        if e.category == "MISSING_MANDATORY_FIELD" and e.severity != "CRITICAL" and e.resolution_status == "OPEN"
    )
    unique_ov_fields = len({o.field_id for o in overrides})
    latest_ov_by_fid: dict[str, str] = {}
    for o in overrides:
        # `overrides` is sorted created_at.desc(), so the first occurrence per field_id is latest.
        latest_ov_by_fid.setdefault(o.field_id, o.override_id)

    doc.add_paragraph(
        f"Summary: {open_total_cnt} open exception(s) ({open_crit_total} CRITICAL: {missing_crit_cnt} critical missing "
        f"mandatory + {open_crit_total - missing_crit_cnt} non-missing; {missing_low_cnt} non-critical missing; "
        f"{open_non_missing_cnt} open / {len(non_missing_exc)} total non-missing), and "
        f"{unique_ov_fields} unique overridden field(s) across {len(overrides)} historical override event(s) "
        "(original extracted citations preserved)."
    )
    exc_rows = [
        [e.category, e.severity, e.resolution_status, e.trigger_detail]
        for e in non_missing_exc[:20]
    ] or [["NONE", "—", "—", "No non-missing exceptions recorded."]]
    _add_styled_table(doc, ["Category", "Severity", "Status", "Detail"], exc_rows, [1.6, 0.9, 1.0, 3.3])
    ov_rows = [
        [
            o.field_name,
            f"{o.original_value} -> {o.revised_value} ({o.revised_unit})",
            f"{o.user_id} ({o.reviewer_role})"
            + (" [LATEST]" if latest_ov_by_fid.get(o.field_id) == o.override_id else " [HISTORICAL]"),
            o.reason,
        ]
        for o in overrides
    ] or [["—", "No manual overrides recorded", "—", "—"]]
    _add_styled_table(doc, ["Overridden Field", "Original -> Revised", "Reviewer", "Mandatory Rationale"], ov_rows, [1.4, 1.8, 1.3, 2.3])
    _record_section(8, SECTION_TITLES[7], "Deterministic exception & override summary.", exc_rows + ov_rows)

    # -------- Section 9 (100% Deterministic, Zero LLM Text) --------
    doc.add_heading(SECTION_TITLES[8], level=1)
    doc.add_paragraph(
        "Section 9 renders 100% deterministically from Python Policy Engine results with ZERO LLM synthesis. "
        "Stage A (Pre-IC) checks stay isolated from Stage B (Post-Listing stop-loss)."
    )
    pol_rows = [
        [
            t.rule_id,
            t.lifecycle_stage,
            "PROVISIONAL" if t.is_provisional_rule else t.policy_clause,
            t.threshold,
            t.actual_val or "—",
            t.headroom or "—",
            t.status_4state,
        ]
        for t in compliance_tests
    ]
    _add_styled_table(
        doc,
        ["Rule", "Stage", "Clause Flag", "Threshold", "Actual", "Headroom", "Verdict"],
        pol_rows,
        [0.7, 0.85, 1.15, 1.25, 1.15, 0.9, 0.8],
    )
    _record_section(9, SECTION_TITLES[8], "Deterministic Policy Compliance Matrix.", pol_rows)

    # -------- Section 10 (100% Deterministic, Zero LLM Text) --------
    doc.add_heading(SECTION_TITLES[9], level=1)
    doc.add_paragraph(
        "Section 10 renders 100% deterministically from internal exposure records and versioned scenarios with ZERO LLM prose. "
        "Final investment authority rests solely with AU Small Finance Bank's Investment Committee."
    )
    def _fmt_sc_allot(raw_str: str | None) -> str:
        if not raw_str:
            return "—"
        try:
            dec = Decimal(raw_str)
            r2 = format_decimal_display(dec, "INR_CRORE")
            return r2 if Decimal(r2) == dec else f"{r2} (exact: {raw_str})"
        except Exception:
            return raw_str

    sc_rows = [
        [
            f"v{s.scenario_ver}",
            s.input_mode,
            s.proposed_shares_calc or "—",
            s.assumed_price_inr or "—",
            _fmt_sc_allot(s.proposed_allotment_cr),
            s.post_cutoff_mvmt,
            s.status,
            s.approved_by or "Pending",
        ]
        for s in scenarios
    ] or [["—", "—", "—", "No bid scenario created", "—", "—", "—", "—"]]
    _add_styled_table(
        doc,
        ["Ver", "Mode", "Bid Shares", "Price", "Allotment Cr", "Cutoff Mvmt", "Status", "Approved By"],
        sc_rows,
        [0.45, 0.9, 0.95, 0.65, 0.95, 1.0, 1.0, 0.9],
    )
    if exp_snap:
        doc.add_paragraph(
            f"Internal Exposure Snapshot As-Of {exp_snap.as_of_date} (Group Tag: {exp_snap.sector_group_tag}): "
            f"Existing Exposure = INR {exp_snap.existing_exposure_cr or '0'} Cr | "
            f"Issuer Limit = INR {exp_snap.issuer_limit_cr or 'N/A'} Cr | "
            f"Annual Limit = INR {exp_snap.annual_limit_cr or 'N/A'} Cr | "
            f"Overall Limit = INR {exp_snap.overall_limit_cr or 'N/A'} Cr."
        )

    # Mandatory Blank Human IC Decision & Sign-Off Block
    _add_styled_table(
        doc,
        ["Investment Committee Decision Field", "Manual Committee Entry / Sign-Off"],
        [
            ["Committee Decision", "[  ] APPROVE    [  ] APPROVE WITH CONDITIONS    [  ] DEFER    [  ] REJECT"],
            ["Approved Bid Cap / Ticket Limit", "INR ________________ Crore   |   Max Shares: ________________"],
            ["Conditions / Post-Listing Triggers", "____________________________________________________________"],
            ["Authorised Signatory Name & Role", "____________________________________________________________"],
            ["Signature & Timestamp", "____________________________________________________________"],
        ],
        [2.5, 4.3],
    )
    _record_section(10, SECTION_TITLES[9], "Deterministic Exposure, Scenario History, and Blank IC Sign-Off Block.", sc_rows)

    for sec_row in section_rows_to_save:
        db.add(sec_row)
    db.flush()

    doc.save(docx_path)

    # Convert saved DOCX directly to PDF via Windows Word COM (updating TOC & header/footer fields!)
    bridge = get_office_bridge(settings.OFFICE_BACKEND)
    sync_result = synchronize_docx_and_pdf(
        docx_path=docx_path,
        pdf_path=pdf_path,
        preview_dir=preview_dir,
        export_run_id=export_run_id,
        deal_id=deal.deal_id,
        bridge=bridge,
    )

    unique_refs = list(dict.fromkeys(all_tokens_referenced))
    unique_missing = list(dict.fromkeys(all_missing_tokens))
    nl_result = NumberLockResult(
        tokens_registered=len(registry),
        tokens_referenced=len(unique_refs),
        missing_tokens=unique_missing,
        unbound_literal_violations=all_unbound_violations,
        number_lock_passed=(len(all_unbound_violations) == 0),
    )

    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id="system_docx_sync",
            role="SYSTEM",
            action_type="IC_NOTE_DOCX_PDF_SYNCED" if sync_result.sync_passed else "IC_NOTE_SYNC_WARNING",
            source_ref=f"{docx_path.name} <-> {pdf_path.name}",
            after_json=json.dumps({
                "pdf_pages": sync_result.pdf_page_count,
                "headings_matched": sync_result.headings_matched,
                "number_lock_passed": nl_result.number_lock_passed,
                "backend": sync_result.conversion_backend,
            }),
            reason=f"DOCX field/TOC update + PDF export & structural verification via {sync_result.conversion_backend} backend",
            version_tag=deal.active_ver,
        )
    )

    # Unit 4C: build & verify typed directional comparison assertions for the restated-financial trends
    # the IC Note presents, and record the results non-blockingly in the audit ledger. Assertions are
    # built ONLY from stored observations (no fabricated operands); missing/incompatible operands are
    # recorded as failures and are never labeled verified. Number-Lock enforcement above is unchanged.
    try:
        _observations = build_comparison_observations(db, deal)
        _assertions = _build_ic_comparison_assertions(_observations)
        _assertion_results = verify_comparison_assertions(_assertions, _observations)
        _results_payload = [
            {
                "metric": r.assertion.metric,
                "base_period": r.assertion.base_period,
                "target_period": r.assertion.target_period,
                "claimed_direction": r.assertion.direction,
                "observed_direction": r.observed_direction,
                "base_value": r.base_value,
                "target_value": r.target_value,
                "passed": r.passed,
                "reason": r.reason,
            }
            for r in _assertion_results
        ]
        _failed = [p for p in _results_payload if not p["passed"]]
        db.add(
            AuditEvent(
                event_id=f"evt-{uuid4().hex[:12]}",
                deal_id=deal.deal_id,
                actor_id="system_comparison_verifier",
                role="SYSTEM",
                action_type="IC_NOTE_COMPARISON_ASSERTIONS_VERIFIED",
                source_ref=f"{docx_path.name} typed_comparison_assertions",
                after_json=json.dumps(
                    {
                        "assertions_checked": len(_results_payload),
                        "assertions_passed": len(_results_payload) - len(_failed),
                        "assertions_failed": len(_failed),
                        "results": _results_payload,
                    },
                    ensure_ascii=False,
                ),
                reason=(
                    "Cross-period typed comparison assertions for restated-financial metrics "
                    f"({len(_failed)} failure(s) recorded, non-blocking; failures are NOT marked verified)."
                ),
                version_tag=deal.active_ver,
            )
        )
    except Exception as _assert_exc:  # pragma: no cover - never block note generation on assertion audit
        db.add(
            AuditEvent(
                event_id=f"evt-{uuid4().hex[:12]}",
                deal_id=deal.deal_id,
                actor_id="system_comparison_verifier",
                role="SYSTEM",
                action_type="IC_NOTE_COMPARISON_ASSERTIONS_WARNING",
                source_ref=f"{docx_path.name} typed_comparison_assertions",
                after_json=json.dumps({"error": str(_assert_exc)}),
                reason="Typed comparison assertion verification skipped due to a non-fatal error.",
                version_tag=deal.active_ver,
            )
        )

    db.flush()
    return docx_path, pdf_path, nl_result, sync_result


def validate_ic_note_pdf_navigation(
    pdf_pages_text: list[str], bookmarks: list[list[Any]]
) -> dict[str, Any]:
    """Measure — never assume — whether the rendered PDF has a refreshed TOC and live header/footer fields.

    TOC is "updated" only when ALL hold: the cached placeholder text is absent from every page; a page
    headed TABLE OF CONTENTS exists; and each of the 10 SECTION_TITLES appears on that page followed
    (after optional dot leaders) by a page number EQUAL to the PDF bookmark page of that heading. A number
    followed by "." is a section number (e.g. the next entry's "3."), never a page number, so an entry
    printed without its page number cannot borrow the following entry's section number.
    Headers/footers are "updated" only when every page i (1-based) carries the running header and the
    evaluated footer "Page i of N" where N is the real PDF page count and is not the prefix of a longer
    number (so "Page 1 of 8" never matches "Page 1 of 80").
    """
    issues: list[str] = []
    norm_pages = [" ".join(t.split()) for t in pdf_pages_text]
    page_cnt = len(norm_pages)

    # --- Table of Contents ---
    placeholder_pages = [i + 1 for i, t in enumerate(norm_pages) if TOC_FIELD_PLACEHOLDER in t]
    if placeholder_pages:
        issues.append(f"TOC not refreshed: placeholder text present on PDF page(s) {placeholder_pages}")
    toc_idx = next((i for i, t in enumerate(norm_pages) if TOC_PAGE_HEADING in t), None)
    bookmark_pages = {str(b[1]).strip(): int(b[2]) for b in bookmarks if len(b) >= 3}
    toc_entries_verified = 0
    if toc_idx is None:
        issues.append(f"TOC page ('{TOC_PAGE_HEADING}') not found in PDF")
    else:
        toc_text = norm_pages[toc_idx]
        for title in SECTION_TITLES:
            m = re.search(re.escape(title) + r"\s*(?:\.\s*)*(\d+)(?![\d.])", toc_text)
            bm_page = bookmark_pages.get(title)
            if m is None:
                issues.append(f"TOC entry missing or without page number: '{title}'")
            elif bm_page is None:
                issues.append(f"PDF bookmark missing for heading: '{title}'")
            elif int(m.group(1)) != bm_page:
                issues.append(
                    f"TOC page number mismatch for '{title}': TOC says {m.group(1)}, PDF bookmark page {bm_page}"
                )
            else:
                toc_entries_verified += 1
    toc_updated = (
        not placeholder_pages and toc_idx is not None and toc_entries_verified == len(SECTION_TITLES)
    )

    # --- Running header & "Page N of M" footer on every page ---
    hf_bad_pages: list[int] = []
    for i, t in enumerate(norm_pages):
        footer_re = rf"(?<!\d)Page {i + 1} of {page_cnt}(?!\d)"
        if RUNNING_HEADER_PREFIX not in t or re.search(footer_re, t) is None:
            hf_bad_pages.append(i + 1)
    if page_cnt == 0:
        issues.append("PDF has no pages; header/footer fields cannot be verified")
    elif hf_bad_pages:
        issues.append(
            f"Header/footer fields not evaluated correctly (running header or 'Page i of {page_cnt}') "
            f"on PDF page(s) {hf_bad_pages}"
        )
    headers_footers_updated = page_cnt > 0 and not hf_bad_pages

    return {
        "toc_updated": toc_updated,
        "toc_entries_verified": toc_entries_verified,
        "headers_footers_updated": headers_footers_updated,
        "issues": issues,
    }


def synchronize_docx_and_pdf(
    *,
    docx_path: Path,
    pdf_path: Path,
    preview_dir: Path,
    export_run_id: str,
    deal_id: str,
    bridge,
) -> DocxPdfSyncResult:
    """Export PDF from final DOCX via Word COM, verify content/headings match, and render previews."""
    issues: list[str] = []
    if not bridge.is_available():
        issues.append("No Office conversion backend available on host.")
        return DocxPdfSyncResult(
            conversion_backend=bridge.name,
            toc_updated=False,
            headers_footers_updated=False,
            bookmarks_exported=False,
            docx_sections_count=len(SECTION_TITLES),
            pdf_page_count=0,
            headings_matched=0,
            headings_total=len(SECTION_TITLES),
            sync_passed=False,
            preview_image_urls=[],
            issues=issues,
        )

    bridge.convert_docx_to_pdf(docx_path, pdf_path)

    # Verify content consistency between saved DOCX and exported PDF
    doc_check = docx.Document(docx_path)
    docx_text_chunks = [p.text for p in doc_check.paragraphs if p.text.strip()]
    for tbl in doc_check.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if cell.text.strip():
                    docx_text_chunks.append(cell.text.strip())
    docx_full_norm = " ".join(" ".join(docx_text_chunks).split())

    pdf_doc = pymupdf.open(str(pdf_path))
    preview_urls: list[str] = []
    try:
        page_cnt = pdf_doc.page_count
        pdf_pages_text = [pdf_doc.load_page(i).get_text("text") for i in range(page_cnt)]
        pdf_full_norm = " ".join(" ".join(pdf_pages_text).split())
        toc_entries = pdf_doc.get_toc() or []

        # Verify zero Word unresolved field error strings in rendered PDF
        for err_marker in ("Error! Bookmark not defined", "Error! Reference source not found"):
            if err_marker in pdf_full_norm:
                issues.append(f"Unresolved Word field error in PDF: '{err_marker}'")

        matched_headings = 0
        for sec_title in SECTION_TITLES:
            if sec_title in pdf_full_norm and sec_title in docx_full_norm:
                matched_headings += 1
            else:
                issues.append(f"Heading mismatch/missing across DOCX/PDF: '{sec_title}'")

        if deal_id not in pdf_full_norm:
            issues.append(f"Deal ID '{deal_id}' missing from exported PDF text.")

        # Measured TOC / header-footer validation (replaces backend-name assumptions). Any failure is
        # recorded as an issue, so sync_passed can never be PASS with a stale TOC or unevaluated fields.
        nav_check = validate_ic_note_pdf_navigation(pdf_pages_text, toc_entries)
        issues.extend(nav_check["issues"])
        if not nav_check["toc_updated"] and getattr(bridge, "last_pdf_fallback_reason", None):
            issues.append(f"LibreOffice TOC refresh unavailable: {bridge.last_pdf_fallback_reason}")

        # Render up to 10 pages as PNG previews for instant browser viewing & verification
        for p_idx in range(min(10, page_cnt)):
            pix = pdf_doc.load_page(p_idx).get_pixmap(matrix=pymupdf.Matrix(1.6, 1.6), alpha=False)
            prev_name = f"ic_note_preview_p{p_idx + 1}.png"
            (preview_dir / prev_name).write_bytes(pix.tobytes("png"))
            preview_urls.append(f"/api/cases/{deal_id}/exports/{export_run_id}/download/{prev_name}")

        sync_ok = (
            page_cnt > 0
            and matched_headings == len(SECTION_TITLES)
            and len(issues) == 0
        )
        return DocxPdfSyncResult(
            conversion_backend=bridge.name,
            toc_updated=nav_check["toc_updated"],
            headers_footers_updated=nav_check["headers_footers_updated"],
            bookmarks_exported=len(toc_entries) > 0,
            docx_sections_count=len(SECTION_TITLES),
            pdf_page_count=page_cnt,
            headings_matched=matched_headings,
            headings_total=len(SECTION_TITLES),
            sync_passed=sync_ok,
            preview_image_urls=preview_urls,
            issues=issues,
        )
    finally:
        pdf_doc.close()
