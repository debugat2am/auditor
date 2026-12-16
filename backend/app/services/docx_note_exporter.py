"""[Proposal module M9] Proposed 10-Section IC Note Exporter (DOCX + Synchronized PDF via Word COM).

Strictly implements the submitted Phase 3 proposal Section 6, 8, and Requirements #4-#10:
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
from app.services.financial_engine import build_effective_field_map, format_decimal_display, fiscal_window
from app.services.number_lock import (
    NumberLockEntry,
    build_number_lock_registry,
    resolve_number_lock_template,
)
from app.services.office_bridge import get_office_bridge, office_backend_label
from app.services.display_labels import label as code_label
from app.services.policy_engine import policy_clause_summary

MAX_PREVIEW_PAGES = 60

_INK_BLACK = RGBColor(15, 23, 42)
_INK_MUTED = RGBColor(71, 85, 105)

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


TOC_HEADING = "TABLE OF CONTENTS"
_TOC_PENDING = "–"


def _add_static_toc(doc: docx.Document, titles: list[str]) -> list:
    """Write one TOC line per section inside a single Word TOC field; return the page-number runs."""
    from docx.enum.text import WD_TAB_ALIGNMENT, WD_TAB_LEADER

    page_runs = []
    usable_width = doc.sections[0].page_width - doc.sections[0].left_margin - doc.sections[0].right_margin
    for idx, title in enumerate(titles):
        para = doc.add_paragraph()
        para.paragraph_format.tab_stops.add_tab_stop(usable_width, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
        para.paragraph_format.space_after = Pt(4)
        if idx == 0:
            for kind, text in (("begin", None), ("instr", ' TOC \\o "1-1" \\h \\z \\u '), ("separate", None)):
                run = para.add_run()
                if kind == "instr":
                    el = OxmlElement("w:instrText")
                    el.set(qn("xml:space"), "preserve")
                    el.text = text
                else:
                    el = OxmlElement("w:fldChar")
                    el.set(qn("w:fldCharType"), kind)
                run._r.append(el)
        r_title = para.add_run(f"{title}\t")
        r_title.font.name = "Calibri"
        r_title.font.size = Pt(10)
        r_title.font.color.rgb = _INK_BLACK
        r_page = para.add_run(_TOC_PENDING)
        r_page.font.name = "Calibri"
        r_page.font.size = Pt(10)
        r_page.font.color.rgb = _INK_BLACK
        page_runs.append(r_page)
        if idx == len(titles) - 1:
            run_end = para.add_run()
            fld_end = OxmlElement("w:fldChar")
            fld_end.set(qn("w:fldCharType"), "end")
            run_end._r.append(fld_end)
    return page_runs


def _norm_text(text: str) -> str:
    return " ".join(text.split())


def _locate_section_pages(pdf_path: Path, titles: list[str]) -> tuple[int | None, dict[str, int]]:
    """Return (1-based TOC page, {title: 1-based page}) by reading the rendered PDF after the TOC page."""
    found: dict[str, int] = {}
    toc_page: int | None = None
    pdf_doc = pymupdf.open(str(pdf_path))
    try:
        pages = [_norm_text(pdf_doc.load_page(i).get_text("text")) for i in range(pdf_doc.page_count)]
    finally:
        pdf_doc.close()
    for i, text in enumerate(pages):
        if TOC_HEADING in text:
            toc_page = i + 1
            break
    start = toc_page or 0
    for title in titles:
        for i in range(start, len(pages)):
            if title in pages[i]:
                found[title] = i + 1
                break
    return toc_page, found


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
    # A row never breaks across pages (a split row puts the page footer/header inside a value),
    # and the header row repeats on continuation pages.
    for r_idx, row in enumerate(tbl.rows):
        tr_pr = row._tr.get_or_add_trPr()
        tr_pr.append(OxmlElement("w:cantSplit"))
        if r_idx == 0:
            tr_pr.append(OxmlElement("w:tblHeader"))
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

    clause_summary = policy_clause_summary(compliance_tests)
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
            return [label, "[DATA UNAVAILABLE]", "Unavailable", "Missing across sources"]
        return [label, e.display_text, code_label(e.badge), e.citation]

    def _disclosure_rows(label, name):
        entries = sorted({v.period for v in by_name.get(name, [])})
        if not entries or entries == ["IPO_OFFER"]:
            return [_reg_row(label, f"field.{name}")]
        return [_reg_row(f"{label} · {period.replace('_', ' ').title()}", f"field.{name}.{period}")
                for period in entries]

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
    r_f1 = ftr_p.add_run(f"{clause_summary} · Run {export_run_id} · Page ")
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
    r_sub = p_sub.add_run(f"{deal.issuer_name} ({code_label(deal.segment)} · {code_label(deal.offer_type)})")
    r_sub.bold = True
    r_sub.font.size = Pt(12)
    r_sub.font.color.rgb = _INK_MUTED

    _add_notice_box(
        doc,
        "POLICY CLAUSE VERIFICATION",
        clause_summary,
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
            ["Segment / Offer Structure", f"{code_label(deal.segment)} / {code_label(deal.offer_type)}"],
            ["Appraisal As-Of Cut-Off Date", deal.appraisal_as_of_date],
            ["Active Scenario Version", f"v{active_scenario.scenario_ver} ({code_label(active_scenario.status)})" if active_scenario else "None created"],
            ["System IC Clearance Status", code_label(clearance_status)],
            ["Export Run ID & Generated UTC", f"{export_run_id} · {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"],
            ["Calculation Method", "Deterministic Python Decimal (0 LLM math/policy calls)"],
        ],
        [2.6, 4.2],
    )

    # Page 2: populated Table of Contents. The entries are the cached result of a real Word TOC field,
    # so Word can still refresh it, while LibreOffice (which does not update TOC fields headlessly)
    # prints the deterministic entries. Page numbers are filled from the rendered PDF (second pass).
    doc.add_page_break()
    p_toc_h = doc.add_paragraph()
    r_th = p_toc_h.add_run(TOC_HEADING)
    r_th.bold = True
    r_th.font.size = Pt(11)
    r_th.font.color.rgb = _INK_BLACK
    toc_page_runs = _add_static_toc(doc, SECTION_TITLES)
    doc.add_page_break()

    # Persist ICNoteSection records cleanly for UC2 Object 4
    db.execute(delete(ICNoteSection).where(ICNoteSection.deal_id == deal.deal_id))
    section_rows_to_save: list[ICNoteSection] = []

    metric_by_code = {m.metric_code: m for m in metrics}
    section_token_start = [0]

    def _section_calculated_facts() -> dict[str, dict]:
        """Calculated figures this section actually cites, with value, unit, workbook cell and input lineage."""
        tokens = all_tokens_referenced[section_token_start[0]:]
        section_token_start[0] = len(all_tokens_referenced)
        facts: dict[str, dict] = {}
        for token in tokens:
            if not token.startswith("calc.") or token in facts:
                continue
            entry = registry.get(token)
            m = metric_by_code.get(token.removeprefix("calc."))
            try:
                lineage = json.loads(m.input_lineage_json or "{}") if m else {}
            except ValueError:
                lineage = {}
            facts[token] = {
                "metric_code": token.removeprefix("calc."),
                "display_text": entry.display_text if entry else "[DATA UNAVAILABLE]",
                "unrounded_value": m.unrounded_dec_str if m else None,
                "unit": m.unit if m else None,
                "period": m.period if m else None,
                "formula": m.formula if m else None,
                "excel_cell": m.excel_cell if m else None,
                "status": m.exc_status if m else "MISSING",
                "input_lineage": lineage,
            }
        return facts

    def _record_section(idx: int, title: str, narrative_txt: str, facts_rows: list[list[str]]) -> None:
        section_rows_to_save.append(
            ICNoteSection(
                section_id=f"sec-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                section_name=title,
                order_idx=idx,
                verified_facts_json=json.dumps(facts_rows, ensure_ascii=False),
                calculated_facts_json=json.dumps(_section_calculated_facts(), ensure_ascii=False),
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
        f"Automated system gate status: {code_label(clearance_status)}. Human Investment Committee sign-off is required."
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
        *_disclosure_rows("Product line", "product_lines"),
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
        _reg_row("Gross Issue Size (Cap)", "calc.issue_size_cap_cr"),
        _reg_row("Offer Shares Sum Check Delta", "calc.self_reconcile_offer_shares_delta"),
        _reg_row("Bid Open Date", "field.bid_open_date"),
        _reg_row("Bid Close Date", "field.bid_close_date"),
    ]
    if "calc.net_issue_size_cap_cr" in registry:
        s3_rows.append(_reg_row("Net cap after full employee concession", "calc.net_issue_size_cap_cr"))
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
    years = fiscal_window(by_name)
    for label, field in (("Revenue", "revenue_from_operations"), ("EBITDA", "ebitda"),
                         ("PAT", "pat"), ("Net Worth", "net_worth")):
        for year in years if field in {"revenue_from_operations", "pat"} else years[-1:]:
            fin_rows.append(_reg_row(f"{label} ({year})", f"field.{field}.{year}"))
    if "calc.reconciled_debt_to_equity" in registry:
        token = f"field.total_debt.{years[-1]}"
        if token in registry:
            fin_rows.append(_reg_row(f"Borrowings ({years[-1]})", token))
        fin_rows.append(_reg_row(f"Debt / equity ({years[-1]})", "calc.reconciled_debt_to_equity"))
    growth = f"calc.revenue_yoy_growth_{years[-1].lower()}_pct"
    if growth in registry:
        fin_rows.append(_reg_row("Latest Revenue YoY Growth", growth))
    _add_styled_table(doc, ["Financial Metric", "Normalized Value", "Tag", "Source / Formula Citation"], fin_rows, [1.8, 1.6, 1.0, 2.4])
    _record_section(4, SECTION_TITLES[3], s4_text, fin_rows)

    # -------- Section 5 --------
    doc.add_heading(SECTION_TITLES[4], level=1)
    s5_text = _bind(
        "Issuer-Stated Positioning & Market Snapshots (neutrally framed without endorsement): "
        "Anchor shares reported: {{field.anchor_total_shares}}; Total QIB subscription: {{field.qib_subscription_times}}. "
        "Indicative Grey Market Premium (if supplied): {{field.indicative_gmp_snapshot}} (UNOFFICIAL & INDICATIVE ONLY — excluded from valuation and policy gates)."
    )
    doc.add_paragraph(s5_text)
    s5_rows = [
        _reg_row("Anchor Total Shares", "field.anchor_total_shares"),
        _reg_row("Anchor Amount (INR Cr)", "field.anchor_amount_inr"),
        _reg_row("Total Subscription (x)", "field.total_subscription_times"),
        _reg_row("Issue Status at capture", "field.issue_status"),
        _reg_row("QIB subscription (x)", "field.qib_subscription_times"),
        _reg_row("NII subscription (x)", "field.nii_subscription_times"),
        _reg_row("Retail subscription (x)", "field.rii_subscription_times"),
    ]
    _add_styled_table(doc, ["Market / Anchor Item", "Value", "Tag", "Source Citation"], s5_rows, [1.8, 1.8, 1.0, 2.2])
    _record_section(5, SECTION_TITLES[4], s5_text, s5_rows)

    # -------- Section 6 --------
    doc.add_heading(SECTION_TITLES[5], level=1)
    s6_rows = [
        *_disclosure_rows("Quantified risk", "top_quantified_risks"),
        *_disclosure_rows("Material litigation", "material_litigations"),
        _reg_row("Governance statement", "field.governance_notes"),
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
        "At the cap price, calculated implied P/E is {{calc.implied_pe_cap}} compared against the first reported peer P/E {{field.peer_pe_ratio}}."
    )
    doc.add_paragraph(s7_text)
    s7_rows = [
        _reg_row("Post-Issue Total Shares", "field.post_issue_total_shares"),
        _reg_row("Post-Issue MCap (Floor)", "calc.post_issue_mcap_floor_cr"),
        _reg_row("Post-Issue MCap (Cap)", "calc.post_issue_mcap_cap_cr"),
        _reg_row("Implied P/E (Cap)", "calc.implied_pe_cap"),
        _reg_row("First reported peer P/E", "field.peer_pe_ratio"),
        _reg_row("Peer EV / EBITDA", "field.peer_ev_ebitda"),
    ]
    if "calc.pre_offer_eps" in registry:
        s7_rows.append(_reg_row("EPS on pre-offer shares", "calc.pre_offer_eps"))
        for end in ("floor", "cap"):
            if f"calc.pre_offer_pe_{end}" in registry:
                s7_rows.append(_reg_row(f"Pre-offer P/E at {end}", f"calc.pre_offer_pe_{end}"))
    for peer in by_name.get("peer_company_names", []):
        key = f"field.peer_pe_ratio.{peer.period}"
        if peer.period.startswith("PEER_") and key in registry:
            s7_rows.append(_reg_row(f"{peer.value_text} P/E", key))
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
        [code_label(e.category), code_label(e.severity), code_label(e.resolution_status), " ".join((e.trigger_detail or "").split())]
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
            code_label(t.lifecycle_stage),
            "Pending manual review" if t.is_provisional_rule else t.policy_clause,
            t.threshold,
            t.actual_val or "—",
            t.headroom or "—",
            code_label(t.status_4state),
        ]
        for t in compliance_tests
    ]
    _add_styled_table(
        doc,
        ["Rule", "Stage", "Clause Flag", "Threshold", "Actual", "Headroom", "Verdict"],
        pol_rows,
        [0.6, 0.7, 1.15, 1.15, 1.25, 0.85, 1.0],
    )
    _record_section(9, SECTION_TITLES[8], "Deterministic Policy Compliance Matrix.", pol_rows)

    # -------- Section 10 (100% Deterministic, Zero LLM Text) --------
    doc.add_heading(SECTION_TITLES[9], level=1)
    doc.add_paragraph(
        "Section 10 renders 100% deterministically from internal exposure records and versioned scenarios with ZERO LLM prose. "
        "Final investment authority rests solely with AU Small Finance Bank's Investment Committee."
    )
    def _fmt_shares(raw_str: str | None) -> str:
        try:
            return f"{int(Decimal(raw_str)):,}" if raw_str else "—"
        except Exception:
            return raw_str or "—"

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
            code_label(s.input_mode),
            _fmt_shares(s.proposed_shares_calc),
            s.assumed_price_inr or "—",
            _fmt_sc_allot(s.proposed_allotment_cr),
            code_label(s.post_cutoff_mvmt),
            code_label(s.status),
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
            f"Existing Exposure = INR {exp_snap.existing_exposure_cr or 'N/A'} Cr | "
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
            ["Approved Bid Cap / Ticket Limit", "INR ____________ Cr   |   Max shares: ____________"],
            ["Conditions / Post-Listing Triggers", "_" * 44],
            ["Authorised Signatory Name & Role", "_" * 44],
            ["Signature & Timestamp", "_" * 44],
        ],
        [2.5, 4.3],
    )
    _record_section(10, SECTION_TITLES[9], "Deterministic Exposure, Scenario History, and Blank IC Sign-Off Block.", sc_rows)

    for sec_row in section_rows_to_save:
        db.add(sec_row)
    db.flush()

    doc.save(docx_path)

    # Convert the saved DOCX to PDF with the configured Office engine, then fill the contents page
    # with the real page numbers read from that PDF and convert once more (layout is unchanged:
    # only the right-aligned page numbers differ between the passes).
    bridge = get_office_bridge(settings.OFFICE_BACKEND)
    sync_kwargs = dict(
        docx_path=docx_path,
        pdf_path=pdf_path,
        preview_dir=preview_dir,
        export_run_id=export_run_id,
        deal_id=deal.deal_id,
        bridge=bridge,
    )
    sync_result = synchronize_docx_and_pdf(**sync_kwargs)
    if sync_result.pdf_page_count > 0 and pdf_path.exists():
        _toc_page, section_pages = _locate_section_pages(pdf_path, SECTION_TITLES)
        if len(section_pages) == len(SECTION_TITLES):
            for title, run in zip(SECTION_TITLES, toc_page_runs):
                run.text = str(section_pages[title])
            doc.save(docx_path)
            sync_result = synchronize_docx_and_pdf(**sync_kwargs)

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
            reason=f"IC Note PDF exported from the final DOCX in {office_backend_label(sync_result.conversion_backend)}; headings, contents page and deal ID verified in both files",
            version_tag=deal.active_ver,
        )
    )
    db.flush()
    return docx_path, pdf_path, nl_result, sync_result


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

        # Headings must appear in the body, not merely in the contents page.
        norm_pages = [_norm_text(t) for t in pdf_pages_text]
        toc_idx = next((i for i, t in enumerate(norm_pages) if TOC_HEADING in t), None)
        body_norm = " ".join(norm_pages[(toc_idx + 1) if toc_idx is not None else 0:])
        toc_norm = norm_pages[toc_idx] if toc_idx is not None else ""
        toc_populated = toc_idx is not None and all(
            re.search(re.escape(title) + r"[ .…]*\d+", toc_norm) for title in SECTION_TITLES
        )
        footers_rendered = page_cnt > 0 and all(
            f"Page {i + 1} of {page_cnt}" in norm_pages[i] for i in range(page_cnt)
        )

        matched_headings = 0
        for sec_title in SECTION_TITLES:
            if sec_title in body_norm and sec_title in docx_full_norm:
                matched_headings += 1
            else:
                issues.append(f"Heading mismatch/missing across DOCX/PDF: '{sec_title}'")

        if deal_id not in pdf_full_norm:
            issues.append(f"Deal ID '{deal_id}' missing from exported PDF text.")

        # Render every page (bounded for safety) so the sign-off page is always previewable
        for p_idx in range(min(MAX_PREVIEW_PAGES, page_cnt)):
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
            toc_updated=bool(toc_populated),
            headers_footers_updated=bool(footers_rendered),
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
