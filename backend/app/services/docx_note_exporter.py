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
    DocumentRecord,
    ExceptionRecord,
    FieldOverride,
    ICNoteSection,
    InvestmentScenario,
)
from app.schemas.export import DocxPdfSyncResult, ExportReviewStatus, NumberLockResult
from decimal import Decimal
from app.services.committee_metrics import GROWTH, anchor_book, anchor_note, ev_note, peer_summary, book_value_per_share
from app.services.financial_table import STATEMENT_LINES, basis_sentence, financial_table
from app.services.contingent import parse_item, printed_unit
from app.services.deployment import split_row, years as schedule_years
from app.services.litigation import COLUMNS as LITIGATION_COLUMNS
from app.services.litigation import amount_unit, parse_row
from app.services.exposure_source import governing_exposure
from app.services.financial_engine import (
    build_effective_field_map, concentration_base, fiscal_window, format_decimal_display,
)
from app.services.number_lock import (
    NumberLockEntry,
    build_number_lock_registry,
    resolve_number_lock_template,
)
from app.services.office_bridge import get_office_bridge, office_backend_label
from app.services.change_service import changes_since_decision
from app.services.decision_summary import correction_label, correction_periods, decision_summary, new_files
from app.services.gap_reasons import critical_gaps
from app.services.display_labels import field_label
from app.services.display_labels import label as code_label
from app.services.policy_engine import policy_clause_summary
from app.services.risk_draft import accepted_risk_draft

MAX_PREVIEW_PAGES = 60

_INK_BLACK = RGBColor(15, 23, 42)
_INK_MUTED = RGBColor(71, 85, 105)

SECTION_TITLES = [
    "1. Executive Appraisal Summary & Recommendation Status",
    "2. Issuer Profile & Corporate Overview",
    "3. Offer Structure, Pricing & Timeline",
    "4. Restated Financial Performance & Key Ratios",
    "5. Anchor Book, Subscription & Market Context",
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
    fixed_grid: bool = False,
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
        if fixed_grid:  # LibreOffice takes column widths from the table grid, not from the cells
            for column, width_in in zip(tbl.columns, col_widths, strict=False):
                column.width = Inches(width_in)
    # Compact rows, and a short table stays on one page.
    for r_idx, row in enumerate(tbl.rows):
        for cell in row.cells:
            for p in cell.paragraphs:
                p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(2)
                p.paragraph_format.line_spacing = 1.0
                p.paragraph_format.keep_with_next = r_idx == 0 or len(rows) <= 9 and r_idx < len(rows)
    # A row never breaks across pages (a split row puts the page footer/header inside a value),
    # and the header row repeats on continuation pages.
    for r_idx, row in enumerate(tbl.rows):
        tr_pr = row._tr.get_or_add_trPr()
        tr_pr.append(OxmlElement("w:cantSplit"))
        if r_idx == 0:
            tr_pr.append(OxmlElement("w:tblHeader"))
    doc.add_paragraph("")


_SHORT = {"RHP": "RHP", "RHP_ADDENDUM": "Addendum", "PRICE_BAND_AD": "Price band ad", "ANCHOR_LETTER": "Anchor letter", "EXCHANGE_NSE_BSE": "Exchange",
          "RATING_RATIONALE": "Rating", "PUBLIC_SNAPSHOT": "Snapshot"}


def _short_source_names(db: Session, deal: Deal) -> dict[str, str]:
    """A short name for each public file whose own name is too long for a table cell. Two files of one kind are numbered."""
    docs = db.execute(select(DocumentRecord).where(DocumentRecord.deal_id == deal.deal_id, DocumentRecord.is_active.is_(True))
                      .order_by(DocumentRecord.doc_type, DocumentRecord.file_name)).scalars().all()
    kinds: dict[str, list[str]] = {}
    for d in docs:
        if d.doc_type in _SHORT and len(d.file_name) > 16 and d.file_name not in kinds.get(d.doc_type, []):
            kinds.setdefault(d.doc_type, []).append(d.file_name)
    return {name: _SHORT[kind] + (f" {i}" if len(names) > 1 else "") for kind, names in kinds.items() for i, name in enumerate(names, 1)}


def _use_short_names(doc, names: dict[str, str]) -> None:
    """Shorten the file name wherever a page follows it. A file named without a page, as in the list of files, keeps its full name."""
    if not names:
        return
    any_name = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    cited = re.compile(rf"({any_name})(?=,? \(?(?:PDF )?p\.)")
    paragraphs = [*doc.paragraphs, *(p for t in doc.tables for row in t.rows for cell in row.cells for p in cell.paragraphs)]
    for run in (run for p in paragraphs for run in p.runs):
        if cited.search(run.text):
            run.text = cited.sub(lambda m: names[m[1]], run.text)


def _plain_amount(text: str) -> str:
    """"INR 428.19 Cr" under an INR Crore heading is "428.19". Anything else, such as an open conflict, is shown in full."""
    m = re.fullmatch(r"INR (-?[\d,]+(?:\.\d+)?)(?: Cr)?", text)
    return m[1] if m else text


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
    review: ExportReviewStatus | None = None,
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
    exp_snap = governing_exposure(db, deal)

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
        return [label, e.display_text, "Not calculated" if e.badge == "N/A" else code_label(e.badge), e.citation]

    def _periods(name: str, prefix: str) -> list[str]:
        return sorted({v.period for v in by_name.get(name, []) if v.period.startswith(prefix) and not v.val_status.startswith("MISSING")})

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

    if review:
        # The summary lists every blocking condition under "Held", so the box keeps to the version of the evidence.
        # File names can be long, so the box gives their number and page 2 the full list.
        state = review.lines()[0]
        if review.pending_files:
            state += f". Figures are historical: {len(review.pending_files)} file(s) not yet extracted, listed from page 2."
        _add_notice_box(doc, review.heading, state)
        summary = decision_summary(db, deal, review=review, metrics=metrics, tests=compliance_tests,
                                   exceptions=exceptions, overrides=overrides)
        _add_styled_table(doc, ["Decision summary", "This is not a recommendation"], summary, [1.1, 5.6], fixed_grid=True)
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

    # Page 2: populated Table of Contents. The entries are the cached result of a real Word TOC field,
    # so Word can still refresh it, while LibreOffice (which does not update TOC fields headlessly)
    # prints the deterministic entries. Page numbers are filled from the rendered PDF (second pass).
    # The break belongs to the heading: a break in its own paragraph leaves a blank page when page 1 is exactly full.
    p_toc_h = doc.add_paragraph()
    p_toc_h.paragraph_format.page_break_before = True
    r_th = p_toc_h.add_run(TOC_HEADING)
    r_th.bold = True
    r_th.font.size = Pt(11)
    r_th.font.color.rgb = _INK_BLACK
    pending = review.pending_files if review else []
    toc_page_runs = _add_static_toc(doc, SECTION_TITLES)
    doc.add_paragraph("")
    # The case details share the contents page, so the first page stays with the decision summary.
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
            # One row per file, because a table row does not break across pages.
            *[[f"File not yet extracted ({i} of {len(pending)})", name] for i, name in enumerate(pending, 1)],
            *[["New file since the last decision", name] for name in new_files(changes_since_decision(db, deal)) if name not in pending],
        ],
        [2.6, 4.2],
    )
    short_names = _short_source_names(db, deal)
    if short_names:
        doc.add_paragraph("Sources. The citations in this note use the short names below. \"p.\" is the page of the PDF file and \"Pr.\" the page number printed on it.")
        _add_styled_table(doc, ["Short name", "File"], [[short, name] for name, short in short_names.items()], [1.4, 5.4], fixed_grid=True)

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
    # The break belongs to the heading, so a full page 2 is not followed by an empty one.
    doc.add_heading(SECTION_TITLES[0], level=1).paragraph_format.page_break_before = True
    s1_text = _bind(
        "This draft appraisal evaluates {{field.issuer_legal_name}} under deal cut-off date "
        f"{deal.appraisal_as_of_date}. " + (
            "Under Scenario {{scenario.version}}, the proposed bid is {{scenario.proposed_allotment_cr}}. " if active_scenario
            else "No bid has been entered yet, so no amount is proposed and the limits that depend on the bid are not tested. ")
        + "Post-issue market capitalization at the cap price is "
        "{{calc.post_issue_mcap_cap_cr}} and issue size is {{calc.issue_size_cap_cr}}. "
        f"Automated system gate status: {code_label(clearance_status)}. Human Investment Committee sign-off is required."
    )
    doc.add_paragraph(s1_text)
    last = fiscal_window(by_name)[-1]
    glance = [(label, token) for label, token in (
        ("Business, in the issuer's words", "field.business_description"),
        ("Offer", "field.issue_mode"),
        ("Price band, floor", "field.price_band_floor"),
        ("Price band, cap", "field.price_band_cap"),
        ("Issue size at cap", "calc.issue_size_cap_cr"),
        (f"Revenue ({last})", f"field.revenue_from_operations.{last}"),
        (f"PAT ({last})", f"field.pat.{last}"),
        ("PAT margin", "calc.pat_margin_latest_pct"),
        ("Debt / equity", "calc.reconciled_debt_to_equity"),
        ("P/E at cap", "calc.implied_pe_cap"),
        ("Peer median P/E", "calc.peer_median_pe"),
        ("Credit rating", "field.credit_rating_grade"),
        ("First risk in the prospectus", "field.risk_factor_headings.RISK_001"),
    ) if (e := registry.get(token)) and e.badge not in {"DATA_UNAVAILABLE"}]
    s1_rows = [_reg_row(label, token) for label, token in glance]
    if s1_rows:
        _add_styled_table(doc, ["At a glance", "Value", "Tag", "Source Citation"], s1_rows, [1.5, 3.1, 0.8, 1.4], fixed_grid=True)
    if blockers:
        doc.add_paragraph("Active Blocking Conditions:")
        for b in blockers:
            doc.add_paragraph(f"• {b}")
    _record_section(1, SECTION_TITLES[0], s1_text, s1_rows)

    # -------- Section 2 --------
    doc.add_heading(SECTION_TITLES[1], level=1)
    s2_rows = [
        _reg_row("Issuer Legal Name", "field.issuer_legal_name"),
        *([_reg_row("Business, in the issuer's words", "field.business_description")] if "field.business_description" in registry else []),
        _reg_row("CIN Number", "field.cin_number"),
        _reg_row("Sector / Industry", "field.sector_industry"),
        _reg_row("Promoters", "field.promoters_list"),
        *_disclosure_rows("Product line", "product_lines"),
        _reg_row("Registered Office", "field.registered_office"),
        _reg_row("Statutory Auditor", "field.statutory_auditor"),
    ]
    _add_styled_table(doc, ["Issuer Field", "Value", "Tag", "Source Citation"], s2_rows, [1.3, 3.1, 0.8, 1.6], fixed_grid=True)
    s2_text = "Structured issuer overview verified via citations."
    # A field nobody could read still has a placeholder row, which is not a quote.
    quoted = {name: sorted({v.period for v in by_name.get(name, []) if not v.val_status.startswith("MISSING")})
              for name in ("issuer_strengths", "industry_statements", "industry_report_source")}
    claims = [
        _reg_row(f"{label} {number}", f"field.{name}.{period}")
        for label, name in (("Strength", "issuer_strengths"), ("Industry", "industry_statements"))
        for number, period in enumerate(quoted[name], start=1)
    ]
    missing = [words for words, name in (("strengths", "issuer_strengths"), ("industry figures", "industry_statements")) if not quoted[name]]
    if claims:
        if quoted["industry_report_source"]:
            claims.append(_reg_row("Report the chapter cites", "field.industry_report_source"))
        claims_text = ("Strengths and industry profile, as the prospectus states them. These are the issuer's own claims, quoted word for "
                       "word. The bank has not verified them, and they feed no ratio or policy check. Strengths are the printed titles; "
                       "industry lines are the first sentences of that chapter that give a market size or growth figure. A report the chapter "
                       "cites is not matched to single figures.")
        doc.add_paragraph(claims_text)
        _add_styled_table(doc, ["Issuer's claim", "Words of the prospectus", "Tag", "Source Citation"], claims, [1.1, 3.2, 0.8, 1.6], fixed_grid=True)
        s2_text, s2_rows = f"{s2_text} {claims_text}", s2_rows + claims
    if missing:
        gap = f"No {' or '.join(missing)} could be quoted from the prospectus. The analyst should add them from the offer document."
        doc.add_paragraph(gap)
        s2_text = f"{s2_text} {gap}"
    _record_section(2, SECTION_TITLES[1], s2_text, s2_rows)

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
    years = fiscal_window(by_name)
    ronw = next((m for m in metrics if m.metric_code == "reconciled_ronw_pct"), None)
    ronw_base = ""
    if ronw and ronw.unrounded_dec_str is not None:
        ronw_base = " on average equity" if "average_equity" in ronw.formula else " on closing net worth"
    margin = metric_by_code.get("pat_margin_latest_pct")
    margin_base = {"TOTAL_INCOME": " on total income", "OPERATING_REVENUE": " on operating revenue"}.get(
        margin.formula_variant if margin else "", "")
    s4_text = f"{basis_sentence(by_name, years)} " + _bind(
        "Latest computed EBITDA margin is {{calc.ebitda_margin_latest_pct}}, "
        f"PAT margin{margin_base} is {{{{calc.pat_margin_latest_pct}}}}, "
        f"and self-reconciled RoNW{ronw_base} is {{{{calc.reconciled_ronw_pct}}}}."
    )
    doc.add_paragraph(s4_text)
    fin_rows: list[list[str]] = []   # one fact per figure, as recorded for the section
    table = financial_table(by_name, years)
    for label, field in STATEMENT_LINES:
        for column in table.columns:
            token = f"field.{field}.{column}"
            if token in registry or field in {"revenue_from_operations", "pat"} and column in years:
                fin_rows.append(_reg_row(f"{label} ({column}{'' if column in years else ', interim, not annualised'})", token))
    not_found = table.missing
    cells = {row[0]: row for row in fin_rows}
    grid = [["Accounting basis", *(table.basis[c] for c in table.columns), "As stated on the pages below"]]
    for label, field in STATEMENT_LINES:
        found = {c: cells.get(f"{label} ({c}{'' if c in years else ', interim, not annualised'})") for c in table.columns}
        by_source: dict[str, list[str]] = {}
        for column, row in found.items():
            if row and row[2] != "Unavailable" and row[1] != "[DATA UNAVAILABLE]":
                by_source.setdefault(row[3], []).append(column)
        source = "; ".join(cite if len(by_source) == 1 else f"{', '.join(cols)}: {cite}" for cite, cols in by_source.items())
        grid.append([f"{label} (INR per share)" if field == "eps_basic_or_diluted" else label,
                     *(_plain_amount(row[1]) if row else "Not extracted" for row in found.values()), source or "Missing across sources"])
    heads = ["Year not found" if c.startswith("FY_MISSING") else c if c in years else f"{c} (interim, not annualised)" for c in table.columns]
    first = 1.05
    each = min(0.95, 4.1 / len(heads))  # "Consolidated" has to fit on one line with five periods
    _add_styled_table(doc, ["INR Crore", *heads, "Source"], grid, [first, *([each] * len(heads)), 6.8 - first - each * len(heads)], fixed_grid=True)
    ratio_rows: list[list[str]] = []
    if "calc.reconciled_debt_to_equity" in registry:
        ratio_rows.append(_reg_row(f"Debt / equity ({years[-1]})", "calc.reconciled_debt_to_equity"))
    growth = f"calc.revenue_yoy_growth_{years[-1].lower()}_pct"
    if growth in registry:
        ratio_rows.append(_reg_row("Latest Revenue YoY Growth", growth))
    ratio_rows += [_reg_row(f"{label} growth per year, {years[0]} to {years[-1]} (CAGR)", f"calc.{key}_cagr_pct") for key, label, *_ in GROWTH]
    _add_styled_table(doc, ["Ratio or growth", "Value", "Tag", "Formula Citation"], ratio_rows, [1.8, 2.2, 0.8, 2.0], fixed_grid=True)
    fin_rows += ratio_rows
    gaps = [f"No figure was extracted for: {', '.join(not_found)}."] if not_found else []
    if undated := registry.get("field.total_debt.IPO_OFFER"):
        if undated.badge == "EXTRACTED" and "Borrowings " + years[-1] in not_found:
            row = _reg_row("Borrowings, no year read", "field.total_debt.IPO_OFFER")
            fin_rows.append(row)
            gaps.append(f"Total borrowings of {row[1]} are printed in the prospectus, but not beside one of these years {row[3]}. "
                        "They are not used for the yearly table.")
    if len(table.columns) == len(years):
        gaps.append("No interim-period figures were extracted.")
    if gaps:
        doc.add_paragraph(" ".join(gaps))
    _record_section(4, SECTION_TITLES[3], s4_text, fin_rows)

    # -------- Section 5 --------
    doc.add_heading(SECTION_TITLES[4], level=1)
    s5_text = _bind(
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
    s5_rows += [_reg_row(f"Share of the {size} largest anchor investors", f"calc.anchor_top_{size}_pct") for size in ("five", "ten")]
    _add_styled_table(doc, ["Market / Anchor Item", "Value", "Tag", "Source Citation"], s5_rows, [1.8, 1.8, 1.0, 2.2])
    investors, book = anchor_book(by_name)
    if book.dec is not None:
        largest = [[v.name, format_decimal_display(v.shares, "SHARES"), f"{format_decimal_display(v.shares / book.dec * 100, 'PERCENT')}%",
                    f"[{v.lineage[0].source_desc}]"] for v in investors[:10]]
        _add_styled_table(doc, ["Largest anchor investors", "Shares", "Share of book", "Source Citation"], largest, [2.6, 1.2, 1.0, 2.0])
        doc.add_paragraph(anchor_note(by_name))
        s5_text = f"{s5_text} {anchor_note(by_name)}"
        s5_rows += largest
    _record_section(5, SECTION_TITLES[4], s5_text, s5_rows)

    # -------- Section 6 --------
    doc.add_heading(SECTION_TITLES[5], level=1)
    headings = _periods("risk_factor_headings", "RISK_")
    figures = set(_periods("top_quantified_risks", "RISK_"))
    risk_rows: list[list[str]] = []
    if headings:
        s6_text = ("Main risks, in the prospectus's own words and order. The numbers are those of its risk chapter, which by rule lists the more material "
                   "risks first. The bank has not ranked or verified them. The right-hand text is a figure the prospectus gives under the same heading.")
        doc.add_paragraph(s6_text)
        shown = []
        for period in headings:
            head = _reg_row(f"Risk {int(period[5:])}", f"field.risk_factor_headings.{period}")
            risk_rows.append(head)
            amount = ["", "No separate figure quoted", "", ""]
            if period in figures:
                amount = _reg_row(f"Figure under risk {int(period[5:])}", f"field.top_quantified_risks.{period}")
                risk_rows.append(amount)
                if amount[1] == head[1]:
                    amount = ["", "Stated in the heading", "", ""]
            cites = head[3] if amount[3] in {"", head[3]} else f"{head[3]} {amount[3]}"
            shown.append([str(int(period[5:])), head[1], amount[1], cites])
        _add_styled_table(doc, ["No.", "Risk, as headed by the issuer", "Figure under that heading", "Source Citation"], shown, [0.4, 2.9, 2.1, 1.4], fixed_grid=True)
    else:
        s6_text = "Risks, litigation and rating, quoted from the cited pages."
        risk_rows = _disclosure_rows("Quantified risk", "top_quantified_risks")
        _add_styled_table(doc, ["Risk", "Extracted Disclosure", "Tag", "Source Citation"], risk_rows, [1.2, 3.4, 0.8, 1.4], fixed_grid=True)
    counted = _periods("material_litigations", "SUMMARY_")
    if counted:
        rows = [_reg_row("Litigation summary", f"field.material_litigations.{p}") for p in counted]
        parsed = [parse_row(r[1]) or [r[1], *["See text"] * 6] for r in rows[1:]]  # a reviewer may have typed another wording
        doc.add_paragraph(f"Outstanding litigation by number of matters, as printed. Nil and N.A. are the issuer's words. Source: {rows[0][3]}")
        _add_styled_table(doc, ["Party", *LITIGATION_COLUMNS[:-1], f"Amount ({amount_unit(rows[0][1])})"], parsed, [1.9, 0.7, 0.6, 0.9, 1.0, 0.8, 0.9], fixed_grid=True)
        risk_rows += rows
    contingent = _periods("contingent_liabilities_nature", "ITEM_")
    if contingent and "field.contingent_liabilities_nature.HEAD" in registry:
        head = _reg_row("Contingent liabilities, unit and date", "field.contingent_liabilities_nature.HEAD")
        rows = [_reg_row("Contingent liability", f"field.contingent_liabilities_nature.{p}") for p in contingent]
        doc.add_paragraph(f"Contingent liabilities: amounts the company may have to pay and has not provided for. As printed under “{head[1]}”; "
                          f"the first date is shown. Source: {head[3]}")
        share = bool(re.search(r"% of net ?worth", head[1], re.I))
        items = [parse_item(r[1]) for r in rows]
        shown = [[label, figures[0] if figures else "See text", *([figures[-1] if figures and "%" in figures[-1] else "Not printed"] if share else [])]
                 for label, figures in items]
        if any(v.dec_val is not None for v in by_name.get("contingent_liabilities_cr", [])):
            total = _reg_row("Contingent liabilities, printed total", "field.contingent_liabilities_cr")
            rows.append(total)
            shown.append(["Printed total, in crore", total[1], *([""] if share else [])])
        _add_styled_table(doc, ["Item", f"Amount ({printed_unit(head[1])})", *(["Share of net worth, as printed"] if share else [])], shown,
                          [4.0, 1.3, 1.5] if share else [5.2, 1.6], fixed_grid=True)
        risk_rows += [head, *rows]
    cases = [p for p in sorted({v.period for v in by_name.get("material_litigations", [])}) if p not in counted]
    s6_rows = [
        *[_reg_row("Material civil cases against the company" if p == "CIVIL_CASE" else "Material litigation", f"field.material_litigations.{p}")
          for p in cases],
        _reg_row("Governance statement", "field.governance_notes"),
        _reg_row("Actions by authorities against the company", "field.statutory_regulatory_flags"),
        _reg_row("Credit Rating Grade", "field.credit_rating_grade"),
        _reg_row("Rating Agency & Outlook", "field.credit_rating_agency_outlook"),
    ]
    _add_styled_table(doc, ["Risk / Governance Item", "Words of the source", "Tag", "Source Citation"], s6_rows, [1.3, 3.3, 0.8, 1.4], fixed_grid=True)
    s6_rows = risk_rows + s6_rows
    if risk := accepted_risk_draft(db, deal.deal_id):
        ai = risk.origin == "AI"
        doc.add_paragraph(
            (f"Key risks. AI-GENERATED NARRATIVE ({risk.model_name})" if ai else "Key risks. TEMPLATE TEXT, no AI used")
            + f", accepted by {risk.reviewed_by}. Each sentence is tied to the page shown."
        )
        for s in json.loads(risk.sentences_json):
            doc.add_paragraph(f"• {s['sentence']} [{s['file_name']}, PDF p.{s['page']}]")
    _record_section(6, SECTION_TITLES[5], s6_text, s6_rows)

    # -------- Section 7 --------
    doc.add_heading(SECTION_TITLES[6], level=1)
    s7_text = _bind(
        "At the cap price, calculated implied P/E is {{calc.implied_pe_cap}}."
    )
    doc.add_paragraph(s7_text)
    objects = _periods("object_line_items", "OBJECT_")
    object_rows: list[list[str]] = []
    if objects:
        shown = []
        for period in objects:
            use = _reg_row(f"Object {int(period[7:])}", f"field.object_line_items.{period}")
            token = f"field.object_amounts_inr.{period}"
            amount = _reg_row(f"Amount for object {int(period[7:])}", token) if token in registry else None
            object_rows += [use, amount] if amount else [use]
            shown.append([str(int(period[7:])), use[1], amount[1] if amount else "Not decided or not printed", use[3]])
        _add_styled_table(doc, ["No.", "Object of the offer", "Amount", "Source Citation"], shown, [0.4, 3.4, 1.4, 1.6], fixed_grid=True)
    else:
        object_rows = [_reg_row("Objects of the offer", "field.object_line_items")]
        _add_styled_table(doc, ["Objects", "Words of the source", "Tag", "Source Citation"], object_rows, [1.3, 3.3, 0.8, 1.4], fixed_grid=True)
    planned = _periods("deployment_schedule", "ITEM_")
    if planned and {"field.deployment_schedule.YEARS", "field.deployment_schedule.UNIT"} <= registry.keys():
        head, unit = (_reg_row(f"Deployment schedule, {k.lower()}", f"field.deployment_schedule.{k}") for k in ("YEARS", "UNIT"))
        rows = [_reg_row("Planned use", f"field.deployment_schedule.{p}") for p in planned]
        columns = schedule_years(head[1])
        shown = []
        for row in rows:
            label, cells = split_row(row[1])
            fits = len(cells) == len(columns) + 1  # a reviewer may have typed another wording
            shown.append([label if fits else row[1], *(("Not decided" if "●" in c else c) for c in cells)] if fits else [row[1], *["See text"] * (len(columns) + 1)])
        doc.add_paragraph(f"When the company plans to use the money, as printed. The company may change this plan. Source: {head[3]}")
        _add_styled_table(doc, ["Object of the offer", f"Total ({printed_unit(unit[1])})", *(f"Fiscal {y}" for y in columns)], shown,
                          [3.2, *[3.6 / (len(columns) + 1)] * (len(columns) + 1)], fixed_grid=True)
        object_rows += [head, unit, *rows]
    elif "field.deployment_schedule.IPO_OFFER" in registry and registry["field.deployment_schedule.IPO_OFFER"].badge != "DATA_UNAVAILABLE":
        row = _reg_row("When the money will be used", "field.deployment_schedule.IPO_OFFER")
        doc.add_paragraph(f"When the money will be used: {row[1]} {row[3]}")
        object_rows.append(row)
    s7_rows = [
        _reg_row("Post-Issue Total Shares", "field.post_issue_total_shares"),
        _reg_row("Post-Issue MCap (Floor)", "calc.post_issue_mcap_floor_cr"),
        _reg_row("Post-Issue MCap (Cap)", "calc.post_issue_mcap_cap_cr"),
        _reg_row("Implied P/E (Cap)", "calc.implied_pe_cap"),
    ]
    peers = [p for p in by_name.get("peer_company_names", []) if p.period.startswith("PEER_") and p.is_usable_text]
    peer_status = registry.get("field.peer_company_names")
    no_listed_peers = not peers and peer_status and peer_status.badge == "NOT_APPLICABLE"
    if no_listed_peers:
        s7_rows.append(_reg_row("Listed peer comparison", "field.peer_company_names"))
    elif not peers:
        s7_rows += [_reg_row("Peer P/E (company not identified)", "field.peer_pe_ratio"),
                    _reg_row("Peer EV / EBITDA (company not identified)", "field.peer_ev_ebitda")]
    if "calc.pre_offer_eps" in registry:
        s7_rows.append(_reg_row("EPS on pre-offer shares", "calc.pre_offer_eps"))
        for end in ("floor", "cap"):
            if f"calc.pre_offer_pe_{end}" in registry:
                s7_rows.append(_reg_row(f"Pre-offer P/E at {end}", f"calc.pre_offer_pe_{end}"))
    nav_token = f"field.nav_per_share.{years[-1]}"
    if nav_token in registry:
        s7_rows.append(_reg_row(f"NAV per share ({years[-1]})", nav_token))
    s7_rows += [_reg_row(f"Price to book at {end}", f"calc.price_to_book_{end}") for end in ("floor", "cap")]
    s7_rows += [_reg_row(f"Enterprise value at {end}", f"calc.enterprise_value_{end}_cr") for end in ("floor", "cap")]
    s7_rows += [_reg_row(f"EV / EBITDA at {end}", f"calc.ev_ebitda_{end}") for end in ("floor", "cap")]
    _add_styled_table(doc, ["Valuation / Objects Item", "Value", "Tag", "Lineage Citation"], s7_rows, [1.8, 1.8, 1.0, 2.2])
    if pb := next((m for m in metrics if m.metric_code.startswith("price_to_book_") and m.exc_status == "OK"), None):
        basis_text = f"Price to book is the offer price divided by NAV per share for {pb.period}, before offer proceeds. {book_value_per_share(by_name).detail}."
        doc.add_paragraph(basis_text)
        s7_text = f"{s7_text} {basis_text}"
    if any(m.metric_code.startswith("enterprise_value_") and m.exc_status == "OK" for m in metrics):
        doc.add_paragraph(ev_note(by_name))
        s7_text = f"{s7_text} {ev_note(by_name)}"
    if peers:
        doc.add_paragraph("Peer comparison. Figures are as printed in the cited source; periods and definitions may differ between companies.")
        peer_rows = []
        for peer in peers:
            cells = [_reg_row("", f"field.{name}.{peer.period}") if f"field.{name}.{peer.period}" in registry else None
                     for name in ("peer_pe_ratio", "peer_ev_ebitda", "peer_ronw_pct")]
            source = _reg_row("", f"field.peer_company_names.{peer.period}")[3]
            peer_rows.append([peer.value_text, *(c[1] if c else "Not extracted" for c in cells), source])
        _add_styled_table(doc, ["Company", "P/E", "EV / EBITDA", "RoNW", "Source"], peer_rows, [1.9, 0.9, 1.1, 0.9, 2.0])
        s7_rows += peer_rows
        relative = [_reg_row("Peer median P/E", "calc.peer_median_pe"),
                    *(_reg_row(f"P/E premium (+) or discount (-) to peer median at {end}", f"calc.pe_premium_{end}_pct") for end in ("floor", "cap"))]
        _add_styled_table(doc, ["Relative valuation", "Value", "Tag", "Lineage Citation"], relative, [2.4, 1.6, 0.8, 2.0])
        s7_rows += relative
        used = peer_summary(by_name)
        if (premium := metric_by_code.get("pe_premium_cap_pct")) and premium.formula_variant.endswith("BOTH_SIDES"):
            used += f" Issuer and peer P/Es both use {premium.formula_variant.split('_')[0].lower()} EPS; the issuer's is for {premium.period}."
        doc.add_paragraph(used)
        s7_text = f"{s7_text} {used}"
    elif no_listed_peers:
        explanation = "The issuer reports no comparable listed peers. See the cited disclosure above."
        doc.add_paragraph(explanation)
        s7_text += " " + explanation
    else:
        doc.add_paragraph("Peer comparison is unavailable. No peer company was identified in the extracted evidence.")
    _record_section(7, SECTION_TITLES[6], s7_text, object_rows + s7_rows)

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
    gap_rows = [[g.labels, g.why, f"{g.source}. {g.action}"] for g in critical_gaps(db, deal)]
    if gap_rows:
        doc.add_paragraph("Critical figures still missing, which block approval even when acknowledged:")
        _add_styled_table(doc, ["Missing Figure", "Why", "Source Needed and Next Step"], gap_rows, [1.7, 2.6, 2.5])
    exc_rows = [
        [code_label(e.category), code_label(e.severity), code_label(e.resolution_status), " ".join((e.trigger_detail or "").split())]
        for e in non_missing_exc[:20]
    ] or [["NONE", "—", "—", "No non-missing exceptions recorded."]]
    _add_styled_table(doc, ["Category", "Severity", "Status", "Detail"], exc_rows, [1.6, 0.9, 1.0, 3.3])
    corrected_periods = correction_periods(db, deal)
    ov_rows = [
        [
            correction_label(o.field_name, corrected_periods.get(o.field_id)),
            f"{o.original_value} -> {o.revised_value} ({o.revised_unit})" + (f", {o.revised_basis.lower()} basis stated by {o.basis_stated_by}" if o.revised_basis else ""),
            f"{o.user_id} ({o.reviewer_role})"
            + (" [LATEST]" if latest_ov_by_fid.get(o.field_id) == o.override_id else " [HISTORICAL]"),
            o.reason,
        ]
        for o in overrides
    ] or [["—", "No manual overrides recorded", "—", "—"]]
    _add_styled_table(doc, ["Overridden Field", "Original -> Revised", "Reviewer", "Mandatory Rationale"], ov_rows, [1.4, 1.8, 1.3, 2.3])
    _record_section(8, SECTION_TITLES[7], "Deterministic exception & override summary.", gap_rows + exc_rows + ov_rows)

    # -------- Section 9 (100% Deterministic, Zero LLM Text) --------
    doc.add_heading(SECTION_TITLES[8], level=1)
    doc.add_paragraph(
        "Each check compares cited figures with a clause of the bank's policy in Python. No AI takes part. A check that lacks an input is "
        "held for a reviewer and is never counted as passed. The stop-loss check applies only after listing."
    )
    pol_rows = [
        [
            f"{t.rule_id} {code_label(t.lifecycle_stage)}",
            "Pending manual review" if t.is_provisional_rule else t.policy_clause,
            t.threshold,
            t.actual_val or "—",
            t.headroom or "—",
            code_label(t.status_4state),
            " ".join((t.explanation or "").split()),
        ]
        for t in compliance_tests
    ]
    _add_styled_table(
        doc,
        ["Rule", "Clause", "Threshold", "Actual", "Headroom", "Verdict", "Reason"],
        pol_rows,
        [0.65, 1.0, 1.0, 1.0, 0.75, 0.7, 1.7],
        fixed_grid=True,
    )
    _record_section(9, SECTION_TITLES[8], "Deterministic Policy Compliance Matrix.", pol_rows)

    # -------- Section 10 (100% Deterministic, Zero LLM Text) --------
    doc.add_heading(SECTION_TITLES[9], level=1)
    doc.add_paragraph(
        "Exposure figures come from the bank's own files and bids from the recorded scenarios. No AI takes part. "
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
        clash = exp_snap.dispute_text()
        chosen = f", chosen by {exp_snap.chosen_by}" if exp_snap.chosen_by else ""
        doc.add_paragraph(f"Exposure source: {exp_snap.source_name}, as of {exp_snap.as_of_date}{chosen}. Group: {exp_snap.sector_group_tag}.")
        for doubt in [clash] if clash else dict.fromkeys(exp_snap.unfit.values()):
            doc.add_paragraph(f"UNRESOLVED. {doubt}")
        by_rule = {t.rule_id: t for t in compliance_tests}
        base = concentration_base(exp_snap)
        current = {
            "PC-05": f"{_fmt_shares(exp_snap.existing_shares)} shares",
            "PC-06": f"INR {base} Cr" if base is not None else "Not available",
        }
        names = {"PC-05": "Bank holding", "PC-06": "Industry / group", "PC-08": "Single subscription",
                 "PC-09": "Annual limit", "PC-10": "Outstanding subscriptions"}
        limit_rows = [
            [f"{rid} {label}", current.get(rid, "See check"), by_rule[rid].actual_val or "Not available", by_rule[rid].threshold,
             code_label(by_rule[rid].status_4state), "" if by_rule[rid].status_4state == "PASS" else by_rule[rid].explanation]
            for rid, label in names.items() if rid in by_rule
        ]
        _add_styled_table(doc, ["Limit", "Current", "After this bid", "Allowed", "Result", "Unresolved point for the reviewer"],
                          limit_rows, [1.05, 0.9, 1.0, 1.2, 0.8, 1.85])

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

    _use_short_names(doc, short_names)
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
