"""[Proposal module M4] Modular cited extraction pipeline with strict confidentiality boundaries.

Key guarantees:
1. INTERNAL_POLICY and RESTRICTED_EXPOSURE never call external LLMs.
2. TIER_6 SAMPLE_TEMPLATE documents are blocked from ExtractedField SOT.
3. Every populated field passes strict verbatim-quote + value verification on the source page.
4. Conflicts and missing values never silently disappear.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from pathlib import Path
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.services.contingent import contingent_liabilities
from app.services.deployment import deployment
from app.services.exposure_source import NO_SECTOR, REPEATED, SCOPED_INPUTS, UNDATED, iso_date
from app.services.exposure_template import exposure_records
from app.services.issuer_profile import issuer_profile
from app.services.litigation import litigation
from app.services.risk_factors import risk_factors
from app.services.filing_disclosures import ProspectusDisclosures, basic_cap_multiple, exchange_status
from app.services import business_claims
from app.services.applicability import ApplicabilityScanner
from app.services.filing_layouts import (
    Held,
    TableState,
    anchor_letter_terms,
    issue_list_terms,
    offer_document_terms,
    price_ad_terms,
    rating_terms,
    subscription_terms,
    yearly_ratio_terms,
)
from app.services.filing_terms import peer_pe_basis, peer_terms, suggested_peer_pe_basis, terms
from app.services.financial_engine import ACCOUNTING_NUMBER, normalize_override_decimal, parse_decimal_safe
from app.db.models import (
    AuditEvent,
    Deal,
    DocumentPage,
    DocumentRecord,
    ExceptionRecord,
    ExposureSnapshot,
    ExtractedField,
    ExtractionRun,
    FieldOverride,
)
from app.services.case_integrity import FULL_RUN, as_utc
from app.services.citation_validator import (
    compute_composite_confidence,
    printed_parts,
    verify_quote_and_value_on_page,
)
from app.services.config_loader import (
    get_domain_to_sot_route,
    get_field_catalog,
    load_field_catalog_raw,
)
from app.services.conflict_detector import (
    add_corroboration,
    INDICATIVE_DOC_TYPES,
    OTHER_SERIES,
    SUGGESTION,
    CandidateObservation,
    detect_stale_and_cutoff_docs,
    is_sot_primary_for_field,
    reconcile_candidates,
)
from app.services.document_classifier import RESTRICTED_CONFIDENTIALITY
from app.services.llm_adapter import LLMRequest, get_llm_adapter, parse_json_reply
from app.services.ocr_grid import is_grid, strip_grid
from app.services.page_gaps import page_gap_warning
from app.services.page_indexer import create_citation_crop
from app.services.rating_text import rating_grades
from app.services.restated_table_parser import (
    RATIO_LABEL,
    _COMPANY_NAME,
    is_issuer_heading,
    detect_unit,
    is_primary_statement,
    lines_from_pdf_page,
    lines_from_text,
    rows_of_other_scopes,
    parse_financial_tables,
    split_statement,
)
from app.services.section_index import SectionIndex, build_section_index

# Deterministic alias & regex rules mapped cleanly to field_catalog.yaml keys.
# Each entry: (field_name, [label_patterns], extraction_kind)
LABEL_PATTERNS: list[tuple[str, list[str], str]] = [
    ("listing_exchange", [r"listing (?:exchange|proposed)", r"stock exchanges?"], "text"),
    ("fresh_issue_amount_cr", [r"fresh issue amount"], "amount"),
    ("ofs_amount_cr", [r"(?:offer for sale|ofs) amount"], "amount"),
    ("listing_date", [r"(?:tentative )?listing date"], "date"),
    ("allotment_date", [r"(?:shares? )?allotment date"], "date"),
    ("employee_discount_per_share", [r"employee discount per (?:equity )?share"], "inr"),
    ("diluted_eps", [r"diluted eps", r"diluted earnings per share"], "inr"),
    ("contingent_liabilities_cr", [r"total contingent liabilities"], "amount"),
    ("contingent_liabilities_nature", [r"nature of contingent liabilities"], "text"),
    ("subscription_timestamp", [r"subscription as (?:of|on)"], "text"),
    ("anchor_scheme_count", [r"(?:number of )?mutual fund schemes"], "count"),
    ("issuer_legal_name", [r"issuer\s+(?:legal\s+)?name", r"name\s+of\s+(?:the\s+)?company", r"company\s+name"], "text"),
    ("cin_number", [r"\bcin\b", r"corporate\s+identity\s+number"], "cin"),
    ("sector_industry", [r"sector\s*/\s*industry", r"industry\s+classification", r"sector"], "text"),
    ("promoters_list", [r"promoters?", r"promoter\s+group"], "text"),
    ("product_lines", [r"product\s+lines?", r"key\s+products?", r"business\s+segments?"], "text"),
    ("registered_office", [r"registered\s+office(?:\s+address)?"], "text"),
    ("subsidiaries", [r"subsidiar(?:y|ies)"], "text"),
    ("statutory_auditor", [r"statutory\s+auditors?"], "text"),
    ("ipo_segment", [r"ipo\s+segment", r"listing\s+segment", r"board\s+segment"], "segment"),
    ("issue_mode", [r"issue\s+mode", r"offer\s+type", r"issue\s+structure"], "issue_mode"),
    ("face_value_per_share", [r"face\s+value(?:\s+per\s+equity\s+share)?"], "inr"),
    ("total_offer_shares", [r"total\s+(?:offer|issue)\s+(?:size\s+in\s+)?shares", r"total\s+offer\s+shares"], "shares"),
    ("fresh_issue_shares", [r"fresh\s+issue\s+shares", r"fresh\s+issue\s+size"], "shares"),
    ("ofs_shares", [r"offer\s+for\s+sale\s+shares", r"ofs\s+shares"], "shares"),
    ("price_band_floor", [r"floor\s+price", r"lower\s+price\s+band"], "inr"),
    ("price_band_cap", [r"cap\s+price", r"upper\s+price\s+band"], "inr"),
    ("lot_size_shares", [r"(?:bid\s+)?lot\s+size", r"minimum\s+bid\s+lot", r"bid\s+lot"], "shares"),
    ("bid_open_date", [r"bid\s*/?\s*offer\s+open(?:ing|s)?\s+date", r"bid\s*/?\s*offer\s+opens?\s+on", r"bid\s+open(?:ing|s)?\s+date", r"issue\s+open(?:ing|s)?\s+date"], "date"),
    ("bid_close_date", [r"bid\s*/?\s*offer\s+clos(?:ing|e)\s+date", r"bid\s*/?\s*offer\s+closes?\s+on", r"bid\s+clos(?:ing|e)\s+date", r"issue\s+clos(?:ing|e)\s+date"], "date"),
    ("brlm_names", [r"book\s+running\s+lead\s+managers?", r"\bbrlms?\b"], "text"),
    ("registrar_name", [r"registrar\s+to\s+the\s+offer", r"registrar"], "text"),
    ("accounting_basis", [r"accounting\s+basis", r"financial\s+basis", r"restated\s+(consolidated|standalone)"], "basis"),
    ("fiscal_period_labels", [r"fiscal\s+periods?", r"restated\s+periods?"], "text"),
    ("revenue_from_operations", [r"revenue\s+from\s+operations", r"total\s+income"], "amount"),
    ("ebitda", [r"\bebitda\b"], "amount"),
    ("pat", [r"profit\s+after\s+tax", r"\bpat\b", r"restated\s+profit"], "amount"),
    ("net_worth", [r"net\s+worth", r"total\s+equity"], "amount"),
    ("total_debt", [r"total\s+debt", r"total\s+borrowings"], "amount"),
    ("cash_and_equivalents", [r"cash\s+and\s+(?:cash\s+)?equivalents", r"cash\s*&\s*bank"], "amount"),
    ("eps_basic_or_diluted", [r"(?:basic|diluted)\s+eps", r"earnings\s+per\s+share"], "inr"),
    ("roe_ronw_pct", [r"\bronw\b", r"return\s+on\s+net\s+worth", r"\broe\b"], "percent"),
    ("roce_pct", [r"\broce\b", r"return\s+on\s+capital\s+employed"], "percent"),
    ("debt_to_equity", [r"debt[\s/-]+to[\s/-]+equity", r"debt\s*/\s*equity\s+ratio"], "ratio"),
    ("pre_post_issue_share_count", [r"pre[\s/-]*(?:issue|offer)\s+equity\s+shares(?:\s+outstanding)?", r"pre[\s/-]*post\s+issue\s+shares", r"equity\s+shares\s+outstanding\s+prior\s+to\s+the\s+(?:offer|issue)"], "shares"),
    ("post_issue_total_shares", [r"post[\s/-]*issue\s+(?:total\s+)?(?:equity\s+)?shares", r"post[\s/-]*offer\s+equity\s+shares(?:\s+outstanding)?", r"equity\s+shares\s+outstanding\s+after\s+the\s+(?:offer|issue)"], "shares"),
    ("nav_per_share", [r"net\s+asset\s+value\s+per\s+(?:equity\s+)?share"], "inr"),
    ("pe_ratio_at_cap_printed", [r"p\s*/\s*e\s+at\s+cap\s+price"], "ratio"),
    ("peer_company_names", [r"peer\s+(?:companies|group|comparison)"], "text"),
    ("peer_pe_ratio", [r"peer\s+p\s*/\s*e(?:\s+ratio)?"], "ratio"),
    ("peer_ev_ebitda", [r"peer\s+ev\s*/\s*ebitda"], "ratio"),
    ("peer_ronw_pct", [r"peer\s+ronw"], "percent"),
    ("total_subscription_times", [r"total\s+subscription", r"overall\s+subscription"], "ratio"),
    ("qib_subscription_times", [r"qib\s+subscription"], "ratio"),
    ("nii_subscription_times", [r"nii\s+subscription"], "ratio"),
    ("rii_subscription_times", [r"rii\s+subscription", r"retail\s+subscription"], "ratio"),
    ("issue_status", [r"issue\s+status", r"listing\s+status"], "text"),
    ("post_listing_price_stage_b", [r"post[\s/-]*listing\s+price"], "inr"),
    ("indicative_gmp_snapshot", [r"(?:indicative\s+)?\bgmp\b", r"grey\s+market\s+premium"], "inr"),
    ("top_quantified_risks", [r"top\s+(?:quantified\s+)?risk\s+factors?", r"key\s+risks?"], "text"),
    ("material_litigations", [r"material\s+litigations?", r"outstanding\s+litigations?"], "text"),
    ("statutory_regulatory_flags", [r"statutory\s+(?:and\s+)?regulatory\s+flags?", r"regulatory\s+actions?"], "text"),
    ("credit_rating_grade", [r"credit\s+rating(?:\s+grade)?"], "text"),
    ("credit_rating_agency_outlook", [r"rating\s+agency(?:\s*[/&]\s*outlook)?", r"rating\s+outlook"], "text"),
    ("pure_ofs_na_flag", [r"pure\s+ofs\s+objects\s+flag"], "text"),
    ("object_line_items", [r"objects\s+of\s+the\s+(?:offer|issue)"], "text"),
    ("object_amounts_inr", [r"objects\s+(?:total\s+)?amount", r"net\s+proceeds\s+deployment"], "amount"),
    ("anchor_total_shares", [r"anchor\s+(?:investor\s+)?(?:total\s+)?shares", r"total\s+anchor\s+shares"], "shares"),
    ("anchor_amount_inr", [r"anchor\s+(?:book\s+)?amount"], "amount"),
    ("anchor_issue_price", [r"anchor\s+(?:allocation|issue)\s+price"], "inr"),
    ("anchor_investor_names", [r"anchor\s+investors?"], "text"),
    ("anchor_per_investor_shares", [r"anchor\s+per\s+investor\s+shares"], "shares"),
]

_PRICE_BAND_RANGE_RE = re.compile(
    r"price\s+band\s*[:\-]?\s*(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d+)?)\s*(?:to|[-–])\s*(?:rs\.?|inr|₹)?\s*([\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)

_BLANK_MARKERS = frozenset(
    {"[•]", "•", "[.]", "tbd", "to be decided", "n/a", "na", "blank", "-", "--", "none"}
)


def _detect_page_context(text: str) -> tuple[str, str, str]:
    """Detect section label, accounting basis, and primary period from page text."""
    lower = text.lower()
    basis = "NOT_APPLICABLE"
    if "consolidated" in lower and "standalone" not in lower:
        basis = "CONSOLIDATED"
    elif "standalone" in lower and "consolidated" not in lower:
        basis = "STANDALONE"
    elif "consolidated" in lower:
        basis = "CONSOLIDATED"

    period_match = re.search(r"\b(9MFY\d{2}|6MFY\d{2}|Q[1-4]FY\d{2}|FY\d{2,4})\b", text, re.IGNORECASE)
    period = period_match.group(1).upper() if period_match else "IPO_OFFER"

    section = "General Filing"
    for heading in (
        "Basis for Offer Price",
        "Restated Financial",
        "Objects of the Offer",
        "Risk Factors",
        "Terms of the Issue",
        "Price Band Advertisement",
        "Anchor Book",
        "Investment Policy",
        "Exposure Summary",
    ):
        if heading.lower() in lower:
            section = heading
            break
    return section, basis, period


def _parse_number_and_unit(raw_text: str, kind: str, page_text: str) -> tuple[str, str, str | None, str] | None:
    """Extract normalized `(raw_value, raw_unit, norm_dec_str, norm_unit)` cleanly via Decimal."""
    cleaned = raw_text.strip()
    if not cleaned or cleaned.lower() in _BLANK_MARKERS or re.fullmatch(r"[\[\]•.\s-]+", cleaned):
        return None

    if kind == "cin":
        m = re.search(r"\b([UL]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})\b", cleaned)
        if not m:
            return None
        return m.group(1), "TEXT", None, "TEXT"

    if kind == "date":
        m = re.search(
            r"(\d{4}-\d{2}-\d{2}|\d{1,2}[-/ ]\w{3,9}[-/ ]\d{2,4}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|[A-Za-z]{3,9}\.?\s+\d{1,2},\s*\d{4})",
            cleaned,
        )
        if not m:
            return None
        return m.group(1), "DATE", None, "DATE"

    if kind == "segment":
        up = cleaned.upper()
        if "SME" in up:
            return "SME", "ENUM", None, "ENUM"
        if "MAINBOARD" in up:
            return "MAINBOARD", "ENUM", None, "ENUM"
        return cleaned[:40], "ENUM", None, "ENUM"

    if kind == "issue_mode":
        up = cleaned.upper()
        if "MIXED" in up or ("FRESH" in up and "OFS" in up):
            return "MIXED", "ENUM", None, "ENUM"
        if "FRESH" in up:
            return "FRESH", "ENUM", None, "ENUM"
        if "OFS" in up or "OFFER FOR SALE" in up:
            return "OFS", "ENUM", None, "ENUM"
        return None

    if kind == "basis":
        up = cleaned.upper()
        if "CONSOLIDATED" in up:
            return "CONSOLIDATED", "ENUM", None, "ENUM"
        if "STANDALONE" in up:
            return "STANDALONE", "ENUM", None, "ENUM"
        return None

    if kind == "text":
        val = cleaned.strip(" :|-")
        if len(val) < 2:
            return None
        return val[:280], "TEXT", None, "TEXT"

    # Numeric kinds: amount, inr, shares, percent, ratio
    m = re.search(
        rf"({ACCOUNTING_NUMBER}|-?\d[\d,]*(?:\.\d+)?)\s*(?P<unit>%|x|crores?|cr\.?|mn|millions?|lakhs?|shares?)?",
        cleaned, re.IGNORECASE,
    )
    if not m:
        return None
    dec = parse_decimal_safe(m.group(1))
    if dec is None:
        return None

    unit_token = (m["inner_unit"] or m["unit"] or "").lower()
    lower_line = f"{cleaned} {page_text[:1200]}".lower()

    if kind == "amount":
        if unit_token.startswith(("cr",)):
            return m.group(0).strip(), "INR_CRORE", str(dec), "INR_CRORE"
        # Caption-driven unit (handles "(₹ in million)", "(Rs. in lakhs)", "in ₹ crore", ...)
        det = detect_unit(f"{cleaned} {page_text[:1500]}")
        if unit_token.startswith("mn") or unit_token.startswith("million"):
            det = ("INR_MILLION", Decimal("0.1"))
        elif unit_token.startswith("lakh"):
            det = ("INR_LAKH", Decimal("0.01"))
        if det and det[0] != "INR_CRORE":
            norm_cr = (dec * det[1]).quantize(Decimal("0.0001"))
            return m.group(0).strip(), det[0], str(norm_cr), "INR_CRORE"
        return m.group(0).strip(), "INR_CRORE", str(dec), "INR_CRORE"

    if kind == "inr":
        return m.group(1).strip(), "INR", str(dec), "INR"

    if kind == "count" and dec >= 0 and dec == dec.to_integral_value():
        return m.group(1).strip(), "COUNT", str(int(dec)), "COUNT"

    if kind == "shares":
        raw_u = "SHARES"
        scaled = dec
        if "in lakhs" in cleaned.lower():
            scaled = dec * Decimal("100000")
            raw_u = "LAKH_SHARES"
        elif "in crore" in cleaned.lower() or "cr shares" in cleaned.lower():
            scaled = dec * Decimal("10000000")
            raw_u = "CRORE_SHARES"
        elif "in million" in cleaned.lower():
            scaled = dec * Decimal("1000000")
            raw_u = "MILLION_SHARES"
        return m.group(1).strip(), raw_u, str(int(scaled)) if scaled == scaled.to_integral_value() else str(scaled), "SHARES"

    if kind == "percent":
        return m.group(1).strip(), "PERCENT", str(dec), "PERCENT"

    if kind == "ratio":
        return m.group(1).strip(), "RATIO", str(dec), "RATIO"

    return None


_FIGURE_CELL_RE = re.compile(r"n\.?a\.?|nil|nm|[-–—]|\W{0,3}(?:rs\.?\s*|inr\s*)?\(?-?\d[\d,]*(?:\.\d+)?\)?\s*(?:%|x|times)?\)?[*#^]*", re.IGNORECASE)


_PRE_OFFER_RE = re.compile(r"\bpre[\s-]*(?:ipo|issue|offer)\b", re.IGNORECASE)


def _several_figures(cells: list[str]) -> bool:
    """A row of figures for several years or companies: without its column headings no one figure can be chosen."""
    return sum(bool(_FIGURE_CELL_RE.fullmatch(c.strip())) for c in cells if c) > 1


def _extract_from_tables(
    tables: list[list[list[str]]],
    doc: DocumentRecord,
    page: DocumentPage,
    page_text: str,
    spec_map: dict[str, Any],
    section_ref: str,
    page_basis: str,
    page_period: str,
    issuer: str = "",
) -> list[CandidateObservation]:
    """Extract cited observations from structured multi-column tables (`pdfplumber`)."""
    observations: list[CandidateObservation] = []
    for tbl in tables:
        if len(tbl) < 2 or is_grid(tbl):
            continue
        header = [c.strip() for c in tbl[0]]
        period_cols: list[tuple[int, str]] = []
        for idx, cell in enumerate(header[1:], start=1):
            pm = re.search(r"(9MFY\d{2}|6MFY\d{2}|Q[1-4]FY\d{2}|FY\d{2,4})", cell, re.IGNORECASE)
            if pm:
                period_cols.append((idx, pm.group(1).upper()))
        # The same year twice, or another company beside the issuer: a cell does not tell whose figure it is.
        # The statement reader follows the headings and reads the issuer's columns of such a table.
        beside = [c.strip() for r in tbl[:3] for c in r[1:] if c and len(c) <= 80]
        shared = len({p for _i, p in period_cols}) < len(period_cols) or any(
            _COMPANY_NAME.search(c) and not is_issuer_heading(c, issuer) and not re.search(r"\d{3}", c) for c in beside)

        # Capitalisation statement: "Pre-issue | Post-issue". Its first figure column is the company as it stands.
        pre_offer_first = bool(beside) and bool(_PRE_OFFER_RE.search(beside[0]))

        for row in tbl[1:]:
            if not row or not row[0].strip():
                continue
            label = row[0].strip()
            matched_field: tuple[str, str] | None = None
            for fname, patterns, kind in LABEL_PATTERNS:
                if any(re.search(pat, label, re.IGNORECASE) for pat in patterns) and not (kind == "amount" and RATIO_LABEL.search(label)):
                    matched_field = (fname, kind)
                    break
            if not matched_field:
                continue

            fname, kind = matched_field
            spec = spec_map.get(fname)
            if spec is None or shared and spec.domain == "financials_kpis":
                continue
            row_quote = " | ".join(c for c in row if c)

            # Multi-period table (e.g., Restated Financials FY24 / FY25 / FY26)
            if period_cols and kind in {"amount", "inr", "percent", "ratio", "shares"}:
                header_ctx = " ".join(header)
                for col_idx, p_label in period_cols:
                    if col_idx >= len(row):
                        continue
                    parsed = _parse_number_and_unit(row[col_idx], kind, header_ctx + " " + page_text)
                    if not parsed:
                        continue
                    raw_val, raw_u, norm_dec, norm_u = parsed
                    cit = verify_quote_and_value_on_page(page_text, raw_val, row_quote)
                    if not cit.passed:
                        continue
                    primary_sot = is_sot_primary_for_field(fname, spec.domain, doc.doc_type)
                    conf, basis_str = compute_composite_confidence(
                        quote_matched=cit.quote_matched,
                        format_valid=True,
                        ocr_used=page.ocr_used,
                        ocr_conf=page.ocr_conf,
                        is_sot_primary=primary_sot,
                    )
                    crop_uri, bbox_dict = create_citation_crop(
                        doc.deal_id, doc, page, row_quote, f"{fname}_{p_label}"
                    )
                    observations.append(
                        CandidateObservation(
                            field_name=fname,
                            domain=spec.domain,
                            sot_domain=get_domain_to_sot_route(spec.domain),
                            is_mandatory=True,
                            missing_severity=spec.severity,
                            doc_id=doc.doc_id,
                            doc_name=doc.file_name,
                            doc_type=doc.doc_type,
                            source_tier=doc.source_tier,
                            confidentiality=doc.confidentiality,
                            page_id=page.page_id,
                            pdf_page_index=page.pdf_page_index,
                            printed_page_label=page.printed_page_label,
                            section_ref=section_ref,
                            raw_value=raw_val,
                            raw_unit=raw_u,
                            norm_dec=norm_dec,
                            norm_unit=norm_u,
                            period=p_label,
                            acct_basis=page_basis,
                            verbatim_quote=row_quote,
                            extraction_method="PDFPLUMBER_TABLE",
                            confidence=conf,
                            confidence_basis=basis_str,
                            crop_uri=crop_uri,
                            bbox_json=json.dumps(bbox_dict) if bbox_dict else None,
                        )
                    )
            else:
                # 2-column key-value table
                if spec.domain == "financials_kpis" and _several_figures(row[1:]) and not pre_offer_first:
                    continue
                val_cell = " ".join(c for c in row[1:] if c).strip()
                parsed = _parse_number_and_unit(val_cell, kind, page_text)
                if not parsed:
                    continue
                raw_val, raw_u, norm_dec, norm_u = parsed
                cit = verify_quote_and_value_on_page(page_text, raw_val, row_quote)
                if not cit.passed:
                    continue
                primary_sot = is_sot_primary_for_field(fname, spec.domain, doc.doc_type)
                conf, basis_str = compute_composite_confidence(
                    quote_matched=cit.quote_matched,
                    format_valid=True,
                    ocr_used=page.ocr_used,
                    ocr_conf=page.ocr_conf,
                    is_sot_primary=primary_sot,
                )
                crop_uri, bbox_dict = create_citation_crop(doc.deal_id, doc, page, row_quote, fname)
                observations.append(
                    CandidateObservation(
                        field_name=fname,
                        domain=spec.domain,
                        sot_domain=get_domain_to_sot_route(spec.domain),
                        is_mandatory=True,
                        missing_severity=spec.severity,
                        doc_id=doc.doc_id,
                        doc_name=doc.file_name,
                        doc_type=doc.doc_type,
                        source_tier=doc.source_tier,
                        confidentiality=doc.confidentiality,
                        page_id=page.page_id,
                        pdf_page_index=page.pdf_page_index,
                        printed_page_label=page.printed_page_label,
                        section_ref=section_ref,
                        raw_value=raw_val,
                        raw_unit=raw_u,
                        norm_dec=norm_dec,
                        norm_unit=norm_u,
                        period="IPO_OFFER" if kind not in {"amount"} else page_period,
                        acct_basis="NOT_APPLICABLE" if spec.domain not in {"financials_kpis", "valuation_peers"} else page_basis,
                        verbatim_quote=row_quote,
                        extraction_method="PDFPLUMBER_TABLE",
                        confidence=conf,
                        confidence_basis=basis_str,
                        crop_uri=crop_uri,
                        bbox_json=json.dumps(bbox_dict) if bbox_dict else None,
                    )
                )
    return observations


_REFERENCE_NUMBER_RE = re.compile(
    r"\b(?:Accounting Standard|Ind AS|AS|Section|Sec\.|Rule|Regulation|Reg\.|Note|Annexure|Schedule|Clause)"
    r"\s*(?:No\.?\s*)?[-–]?\s*\d+[A-Z]?\b",
    re.IGNORECASE,
)


def _extract_from_lines(
    doc: DocumentRecord,
    page: DocumentPage,
    page_text: str,
    spec_map: dict[str, Any],
    section_ref: str,
    page_basis: str,
    page_period: str,
) -> list[CandidateObservation]:
    """Deterministic line-by-line regex/OCR extraction gated by strict verbatim citations."""
    observations: list[CandidateObservation] = []
    method = "RAPIDOCR_REGEX" if page.ocr_used else "DETERMINISTIC_TEXT"

    for line in page_text.splitlines():
        clean_line = line.strip()
        if not clean_line:
            continue

        # Special dual pattern for "Price Band: Rs. 210 to Rs. 220" / "₹210 - ₹220"
        pm = _PRICE_BAND_RANGE_RE.search(clean_line)
        if pm:
            for fname, group_idx in (("price_band_floor", 1), ("price_band_cap", 2)):
                spec = spec_map.get(fname)
                if not spec:
                    continue
                parsed = _parse_number_and_unit(pm.group(group_idx), "inr", page_text)
                if not parsed:
                    continue
                raw_val, raw_u, norm_dec, norm_u = parsed
                cit = verify_quote_and_value_on_page(page_text, raw_val, clean_line)
                if not cit.passed:
                    continue
                primary_sot = is_sot_primary_for_field(fname, spec.domain, doc.doc_type)
                conf, basis_str = compute_composite_confidence(
                    quote_matched=True,
                    format_valid=True,
                    ocr_used=page.ocr_used,
                    ocr_conf=page.ocr_conf,
                    is_sot_primary=primary_sot,
                )
                crop_uri, bbox_dict = create_citation_crop(doc.deal_id, doc, page, clean_line, fname)
                observations.append(
                    CandidateObservation(
                        field_name=fname,
                        domain=spec.domain,
                        sot_domain=get_domain_to_sot_route(spec.domain),
                        is_mandatory=True,
                        missing_severity=spec.severity,
                        doc_id=doc.doc_id,
                        doc_name=doc.file_name,
                        doc_type=doc.doc_type,
                        source_tier=doc.source_tier,
                        confidentiality=doc.confidentiality,
                        page_id=page.page_id,
                        pdf_page_index=page.pdf_page_index,
                        printed_page_label=page.printed_page_label,
                        section_ref=section_ref,
                        raw_value=raw_val,
                        raw_unit=raw_u,
                        norm_dec=norm_dec,
                        norm_unit=norm_u,
                        period="IPO_OFFER",
                        acct_basis="NOT_APPLICABLE",
                        verbatim_quote=clean_line,
                        extraction_method=method,
                        confidence=conf,
                        confidence_basis=basis_str,
                        crop_uri=crop_uri,
                        bbox_json=json.dumps(bbox_dict) if bbox_dict else None,
                    )
                )

        # Standard Label : Value patterns on single lines
        for fname, patterns, kind in LABEL_PATTERNS:
            spec = spec_map.get(fname)
            if spec is None:
                continue
            for pat in patterns:
                m = re.match(rf"^(?:{pat})(?:\s*\([^)]*\))?\s*[:\-–|]\s*(.+)$", clean_line, re.IGNORECASE)
                if not m:
                    continue
                val_segment = m.group(1).strip()
                if kind == "amount" and RATIO_LABEL.search(re.split(r"\d", val_segment)[0]):
                    break  # "Revenue from operations – Growth (%) (2)": a ratio's name and its note number
                if spec.domain == "financials_kpis" and _several_figures(val_segment.split("|")):
                    break
                if kind not in {"text", "date"}:
                    # "Cash and Cash Equivalents: (as per Accounting Standard 3: Cash flow Statements)": a numbered
                    # standard, section, note or annexure is a reference, never the amount.
                    val_segment = _REFERENCE_NUMBER_RE.sub(" ", val_segment)
                parsed = _parse_number_and_unit(val_segment, kind, page_text)
                if not parsed:
                    break
                raw_val, raw_u, norm_dec, norm_u = parsed
                cit = verify_quote_and_value_on_page(page_text, raw_val, clean_line)
                if not cit.passed:
                    break
                primary_sot = is_sot_primary_for_field(fname, spec.domain, doc.doc_type)
                conf, basis_str = compute_composite_confidence(
                    quote_matched=True,
                    format_valid=True,
                    ocr_used=page.ocr_used,
                    ocr_conf=page.ocr_conf,
                    is_sot_primary=primary_sot,
                )
                crop_uri, bbox_dict = create_citation_crop(doc.deal_id, doc, page, clean_line, fname)
                observations.append(
                    CandidateObservation(
                        field_name=fname,
                        domain=spec.domain,
                        sot_domain=get_domain_to_sot_route(spec.domain),
                        is_mandatory=True,
                        missing_severity=spec.severity,
                        doc_id=doc.doc_id,
                        doc_name=doc.file_name,
                        doc_type=doc.doc_type,
                        source_tier=doc.source_tier,
                        confidentiality=doc.confidentiality,
                        page_id=page.page_id,
                        pdf_page_index=page.pdf_page_index,
                        printed_page_label=page.printed_page_label,
                        section_ref=section_ref,
                        raw_value=raw_val,
                        raw_unit=raw_u,
                        norm_dec=norm_dec,
                        norm_unit=norm_u,
                        period="IPO_OFFER" if spec.domain != "financials_kpis" else page_period,
                        acct_basis="NOT_APPLICABLE" if spec.domain not in {"financials_kpis", "valuation_peers"} else page_basis,
                        verbatim_quote=clean_line,
                        extraction_method=method,
                        confidence=conf,
                        confidence_basis=basis_str,
                        crop_uri=crop_uri,
                        bbox_json=json.dumps(bbox_dict) if bbox_dict else None,
                    )
                )
                break
    return observations


class _TitleBasis:
    """Marker row: accounting basis read from a statement title."""

    def __init__(self, basis: str, title: str) -> None:
        self.basis = basis
        self.title = title


def _extract_from_financial_statements(
    doc: DocumentRecord,
    page: DocumentPage,
    pdf_handle: Any,
    page_text: str,
    spec_map: dict[str, Any],
    section_ref: str,
    issuer: str = "",
) -> list[CandidateObservation]:
    """Multi-period restated statements / Basis-for-Offer-Price tables (unruled, wrapped headers)."""
    if not page_text or page.ocr_used and pdf_handle is None or is_gaap_reconciliation(page_text):
        return []
    try:
        if pdf_handle is not None and not page.ocr_used:
            lines = lines_from_pdf_page(pdf_handle.load_page(page.pdf_page_index - 1))
        else:
            lines = lines_from_text(page_text)
        parsed = parse_financial_tables(lines, page_text, issuer=issuer)
    except Exception:
        return []

    observations: list[CandidateObservation] = []
    # Accounting basis is stated in the statement title ("Restated Consolidated Statement of ...").
    basis_titles = {
        (pv.basis, pv.title)
        for pv in parsed
        if pv.title and pv.basis in {"CONSOLIDATED", "STANDALONE"} and re.search(r"statement\s+of\s+profit", pv.title, re.I)
    }
    parsed = list(parsed)
    for basis_val, title in sorted(basis_titles):
        parsed.append(
            _TitleBasis(basis_val, title)  # type: ignore[arg-type]
        )
    for pv in parsed:
        if isinstance(pv, _TitleBasis):
            spec = spec_map.get("accounting_basis")
            if spec is None:
                continue
            cit = verify_quote_and_value_on_page(page_text, pv.basis, title_quote := pv.title)
            if not cit.passed:
                continue
            conf, basis_str = compute_composite_confidence(
                quote_matched=True, format_valid=True, ocr_used=page.ocr_used, ocr_conf=page.ocr_conf,
                is_sot_primary=is_sot_primary_for_field("accounting_basis", spec.domain, doc.doc_type),
            )
            crop_uri, bbox_dict = create_citation_crop(doc.deal_id, doc, page, title_quote[:48], f"accounting_basis_{pv.basis[:4]}")
            observations.append(
                CandidateObservation(
                    field_name="accounting_basis", domain=spec.domain, sot_domain=get_domain_to_sot_route(spec.domain),
                    is_mandatory=True, missing_severity=spec.severity, doc_id=doc.doc_id, doc_name=doc.file_name,
                    doc_type=doc.doc_type, source_tier=doc.source_tier, confidentiality=doc.confidentiality,
                    page_id=page.page_id, pdf_page_index=page.pdf_page_index, printed_page_label=page.printed_page_label,
                    section_ref=section_ref, raw_value=pv.basis, raw_unit="ENUM", norm_dec=None, norm_unit="ENUM",
                    period="IPO_OFFER", acct_basis=pv.basis, verbatim_quote=title_quote,
                    extraction_method="RESTATED_TABLE_GEOMETRY", confidence=conf, confidence_basis=basis_str,
                    crop_uri=crop_uri, bbox_json=json.dumps(bbox_dict) if bbox_dict else None,
                )
            )
            continue
        spec = spec_map.get(pv.field_name)
        if spec is None:
            continue
        cit = verify_quote_and_value_on_page(page_text, pv.raw_value, pv.quote)
        if not cit.passed:
            continue
        primary_sot = is_sot_primary_for_field(pv.field_name, spec.domain, doc.doc_type)
        conf, basis_str = compute_composite_confidence(
            quote_matched=cit.quote_matched,
            format_valid=True,
            ocr_used=page.ocr_used,
            ocr_conf=page.ocr_conf,
            is_sot_primary=primary_sot,
        )
        if pv.scope_note:  # below any review threshold: a person must confirm whose figure this is
            conf, basis_str = min(conf, 0.4), f"{basis_str} Owner of the figure is unclear under: {pv.scope_note[:160]}".strip()
        if pv.basis_note:
            basis_str = f'{basis_str} Basis: the source note under this table (PDF p.{page.pdf_page_index}) says "{pv.basis_note}"'.strip()
        crop_uri, bbox_dict = create_citation_crop(
            doc.deal_id, doc, page, pv.label[:48], f"{pv.field_name}_{pv.period}_{pv.basis[:4]}"
        )
        observations.append(
            CandidateObservation(
                field_name=pv.field_name,
                domain=spec.domain,
                sot_domain=get_domain_to_sot_route(spec.domain),
                is_mandatory=True,
                missing_severity=spec.severity,
                doc_id=doc.doc_id,
                doc_name=doc.file_name,
                doc_type=doc.doc_type,
                source_tier=doc.source_tier,
                confidentiality=doc.confidentiality,
                page_id=page.page_id,
                pdf_page_index=page.pdf_page_index,
                printed_page_label=page.printed_page_label,
                section_ref=section_ref,
                raw_value=pv.raw_value,
                raw_unit=pv.raw_unit,
                norm_dec=pv.norm_dec,
                norm_unit=pv.norm_unit,
                period=pv.period,
                acct_basis=pv.basis,
                verbatim_quote=pv.quote,
                extraction_method="RESTATED_TABLE_GEOMETRY" if pdf_handle is not None and not page.ocr_used else "RESTATED_TABLE_TEXT",
                confidence=conf,
                confidence_basis=basis_str,
                crop_uri=crop_uri,
                bbox_json=json.dumps(bbox_dict) if bbox_dict else None,
                # The issuer's own "Net worth" line outranks "Total equity", which includes minority interest.
                authority=int(not re.match(r"(?:restated\s+)?net\s+worth", pv.label.strip(), re.I)) if pv.field_name == "net_worth"
                else 2 if pv.joined or re.match(r"adjusted\b", pv.label.strip(), re.I) else 3 if pv.scope_note else int(not pv.primary),
                basis_noted=bool(pv.basis_note),
            )
        )
    return observations


def is_gaap_reconciliation(text: str) -> bool:
    """A first-time-adoption note: its columns are "previous GAAP", "adjustments" and "Ind AS", not years."""
    t = " ".join(text.split())
    return len(re.findall(r"previous GAAP", t, re.I)) >= 2 and re.search(r"adjustments?\b", t, re.I) is not None and re.search(
        r"reconciliation (?:between|of|from)", t, re.I) is not None


def _drop_other_scope_rows(cands, page, pdf_handle, page_text):
    """Keep every reader away from subsidiary, segment and pro forma rows, not only the statement parser."""
    if not any(c.domain == "financials_kpis" for c in cands):
        return cands
    if is_gaap_reconciliation(page_text):
        return [c for c in cands if c.domain != "financials_kpis"]
    try:
        lines = lines_from_pdf_page(pdf_handle.load_page(page.pdf_page_index - 1)) if pdf_handle is not None and not page.ocr_used else lines_from_text(page_text)
    except Exception:
        lines = lines_from_text(page_text)
    squash = lambda t: re.sub(r"[^a-z0-9.()-]", "", (t or "").lower())  # noqa: E731
    barred = [squash(r) for r in rows_of_other_scopes(lines, page_text)]
    # The summary of contingent liabilities is the issuer's own; an item "claims against a subsidiary" does not change whose table it is.
    return [c for c in cands if c.domain != "financials_kpis" or c.field_name.startswith("contingent_liabilities")
            or not (q := squash(c.verbatim_quote)) or not any(q in b for b in barred)]


def _layout_terms(doc, page, text, tables, layout):
    """Standard wording and tables shared by all offer documents; `layout` follows tables across pages."""
    if doc.doc_type in {"RHP", "RHP_ADDENDUM"}:
        found = list(offer_document_terms(text, page.pdf_page_index))
        layout.issuer = layout.issuer or next((raw for name, raw, *_ in found if name == "issuer_legal_name"), "")
        return [*found, *yearly_ratio_terms(text), *layout.scan(text, tables, page.pdf_page_index)]
    if doc.doc_type == "PRICE_BAND_AD":
        return list(price_ad_terms(text))
    if doc.doc_type == "ANCHOR_LETTER":
        return list(anchor_letter_terms(text))
    if doc.doc_type == "EXCHANGE_NSE_BSE":
        return [*subscription_terms(text), *issue_list_terms(text)]
    if doc.doc_type == "RATING_RATIONALE":
        return list(rating_terms(text))
    return []


_BASIS = r"(consolidated|un-?consolidated|stand\s*-?\s*alone)"
_BASIS_MENTION = re.compile(rf"\brestated\s+{_BASIS}\b|\b{_BASIS}\s+restated\b", re.I)
_STATEMENT_TITLE = re.compile(
    r"\W*(?:Annexure[\s\-–:]*[IVXL\d]*\W*)?Restated\s+(?:Consolidated|Un-?consolidated|Stand\s*-?\s*alone)\s+(?:Summary\s+)?"
    r"(?:Statements?\s+of\s+)?(Assets\s+and\s+Liabilities|Balance\s+Sheet|Profit\s+(?:and|&)\s+Loss|Cash\s+Flows?|Changes\s+in\s+Equity)\b", re.I)


def only_restated_basis(pages_with_text) -> tuple[str, int] | None:
    """The accounting basis when all restated statements of a prospectus share one; otherwise None.

    Evidence is the statements' own titles: at least three different statements (balance sheet, profit and loss, cash
    flows, changes in equity) titled on one basis. References to them in running text prove nothing, however many there
    are. Any mention of restated statements on the other basis means the basis stays open.
    """
    mentioned: set[str] = set()
    titled: dict[str, int] = {}
    for page, text in pages_with_text:
        for m in _BASIS_MENTION.finditer(text):
            mentioned.add("CONSOLIDATED" if (m[1] or m[2]).lower() == "consolidated" else "STANDALONE")
        for line in text.splitlines():
            if len(line) <= 130 and (m := _STATEMENT_TITLE.match(line)):
                kind = m[1].split()[0].lower()
                titled.setdefault("assets" if kind == "balance" else kind, page.pdf_page_index)
    return (mentioned.pop(), min(titled.values())) if len(mentioned) == 1 and len(titled) >= 3 else None


def _split_statement_on(page, pdf_handle, text):
    if not is_primary_statement(text):
        return None
    try:
        return split_statement(lines_from_pdf_page(pdf_handle.load_page(page.pdf_page_index - 1)) if pdf_handle is not None and not page.ocr_used
                               else lines_from_text(text), text)
    except Exception:
        return None


def _same_figure(c: CandidateObservation, norm: str) -> bool:
    """Whether a reading is this figure, allowing for a source that prints it with fewer decimals."""
    got, exact = parse_decimal_safe(str(c.norm_dec)), Decimal(norm)
    if got is None:
        return False
    decimals = got.normalize().as_tuple().exponent
    return got == exact or decimals < 0 and exact.quantize(Decimal(1).scaleb(decimals), ROUND_HALF_UP) == got


def apply_column_bases(candidates: list[CandidateObservation], statements: list[tuple[Any, Any, Any]], primary_pages: set[tuple[str, int]]) -> dict[str, str]:
    """Give each figure the basis printed over its year in the restated statements.

    A prospectus can title its statements "consolidated" and still print one year under a "Standalone" heading. A summary
    of the same figures repeats only the title. The heading over the column is the evidence; the title is not. The figure
    keeps its own citation, and the statement's row is added to it.

    A year is left alone when the statements themselves print it on both bases, or when another restated statement, without
    such headings, gives a different figure for it: that is a separate series, not a copy.

    Returns the basis of every year on which the statements are clear.
    """
    stated: dict[str, set[str]] = {}
    for _doc, _page, found in statements:
        for period, basis in found.bases.items():
            stated.setdefault(period, set()).add(basis)
    year_basis = {period: next(iter(b)) for period, b in stated.items() if len(b) == 1}
    if len(set(year_basis.values())) < 2:
        return {}
    split_pages = {(doc.doc_id, page.pdf_page_index) for doc, page, _found in statements}
    rows = {key: (doc, page, found, figure) for doc, page, found in reversed(statements) for key, figure in found.figures.items() if key[1] in year_basis}
    money = [c for c in candidates if c.domain == "financials_kpis" and c.norm_dec and c.period in year_basis
             and c.acct_basis in {"CONSOLIDATED", "STANDALONE"} and c.acct_basis != year_basis[c.period]]
    separate = [c for c in money if (c.doc_id, c.pdf_page_index) in primary_pages - split_pages
                and (c.field_name, c.period) in rows and not _same_figure(c, rows[c.field_name, c.period][3][1])]
    own_series = {c.period for c in separate}
    offer_docs = {doc_id for doc_id, _page in split_pages}
    for c in money:
        row = rows.get((c.field_name, c.period))
        copied = row is not None and _same_figure(c, row[3][1])
        if c.period in own_series and (not copied or (c.doc_id, c.pdf_page_index) in primary_pages - split_pages):
            continue
        if not copied and c.doc_id not in offer_docs:
            continue  # another document's own figure: mark_other_series decides what it proves
        doc, page, found, figure = row or next((d, p, f, None) for d, p, f in statements if c.period in f.bases)
        title, c.acct_basis = c.acct_basis, year_basis[c.period]
        c.confidence_basis = (f"{c.confidence_basis or ''} Basis: this page calls the figure {title.lower()}, but the restated statement on PDF "
                              f"p.{page.pdf_page_index} prints {c.period} under the heading \"{c.acct_basis.title()}\".").strip()
        if not copied and figure is not None:
            c.review_reason = c.review_reason or (f"the restated statement on PDF p.{page.pdf_page_index} prints {figure[0]} for {c.period} under "
                                                  f"\"{c.acct_basis.title()}\", and this page prints another figure")
        elif copied and (doc.doc_id, page.pdf_page_index) != (c.doc_id, c.pdf_page_index):
            add_corroboration(c, [{
                "doc_id": doc.doc_id, "doc_name": doc.file_name, "page_id": page.page_id, "pdf_page_index": page.pdf_page_index,
                "printed_page_label": page.printed_page_label, "section_ref": "Restated financial statements", "acct_basis": c.acct_basis,
                "raw_value": figure[0], "norm_dec": figure[1], "verbatim_quote": figure[2], "extraction_method": "RESTATED_COLUMN_HEADING",
            }])
    return {period: basis for period, basis in year_basis.items() if period not in own_series}


_FULL_YEAR = re.compile(r"FY\d{2}")


def mark_other_series(candidates: list[CandidateObservation], year_basis: dict[str, str], primary_pages: set[tuple[str, int]]) -> None:
    """Mark a year's figure that only another document gives on a basis the prospectus does not use for that year.

    A rating report can print a consolidated profit for a year that the prospectus prints standalone. Both can be true, and
    both are kept. But one such figure beside the prospectus's later consolidated years is not a comparable series, so growth
    and the three-year profit check must not join them. The other document proves a series when the same page also gives every
    later year that the prospectus has on that basis, with the same amounts. A restated statement in an offer document
    counts as the prospectus itself.
    """
    annual = [c for c in candidates if c.domain == "financials_kpis" and c.norm_dec and _FULL_YEAR.fullmatch(c.period)
              and c.acct_basis in {"CONSOLIDATED", "STANDALONE"}]
    own: dict[tuple[str, str, str], CandidateObservation] = {}
    for c in annual:
        if c.doc_type == "RHP" or (c.doc_id, c.pdf_page_index) in primary_pages:
            own.setdefault((c.field_name, c.period, c.acct_basis), c)
    printed = {(c.doc_id, c.pdf_page_index, c.field_name, c.period, c.acct_basis): c for c in annual}
    open_figures, proved = [], set()
    for c in annual:
        name, period, basis = c.field_name, c.period, c.acct_basis
        if c.doc_type != "RHP" and (name, period, basis) not in own:
            other = "STANDALONE" if basis == "CONSOLIDATED" else "CONSOLIDATED"
            if (name, period, other) not in own and year_basis.get(period) != other:
                continue
            later = [(p, o) for (n, p, b), o in own.items() if n == name and b == basis and p > period]
            repeats = [printed.get((c.doc_id, c.pdf_page_index, name, p, basis)) for p, _o in later]
            if later and all(r is not None and _same_figure(r, o.norm_dec) for r, (_p, o) in zip(repeats, later)):
                proved.add((name, period, basis))
            else:
                open_figures.append(c)
    for c in open_figures:
        if (c.field_name, c.period, c.acct_basis) not in proved:
            c.extraction_method += OTHER_SERIES
            c.confidence_basis = (f"{c.confidence_basis or ''} Basis: the prospectus does not give {c.period} on a {c.acct_basis.lower()} basis, and this "
                                  "document does not show a comparable series. The figure is kept, but not joined to the prospectus's other years.").strip()


def _printed_unit(raw, norm, unit):
    """Unit of the printed figure, told from the factor between it and its crore value ("2,500.00" million = 250)."""
    printed = parse_decimal_safe(raw.replace(",", "")) if unit == "INR_CRORE" and norm else None
    if not printed:
        return unit
    return {Decimal("0.1"): "INR_MILLION", Decimal("0.01"): "INR_LAKH", Decimal("0.0000001"): "INR"}.get(Decimal(norm) / printed, unit)


_COUNT = re.compile(r"\d[\d,]*")
_AMOUNT = re.compile(r"(?:(?:₹|Rs\.?) ?)?((?:\d+|\d{1,3}(?:,\d{2,3})*,\d{3})(?:\.\d{1,2})?)")
_TOTAL_ROW = re.compile(r"(?:grand )?total(?: \(.*\))?", re.I)


def _is_unread_investor(row: list[str]) -> bool:
    """A row with a name and a number of its own, although its serial or its columns cannot be read."""
    return any(re.search(r"[A-Za-z]{3}", c) for c in row) and any(re.fullmatch(r"[\d,. ]*\d[\d,. ]*%?", c) for c in row)


def _filing_terms(doc, page, text, specs, section, tables, disclosures, anchor_state=None, layout=None):
    observations = [(name, raw, quote, norm, "IPO_OFFER") for name, raw, quote, norm in terms(doc.doc_type, text)]
    layout = layout if layout is not None else TableState()
    found = _layout_terms(doc, page, text, tables, layout)
    # A wording already read on this page by the specific patterns above is not read twice.
    known = {name for name, *_ in observations}
    observations.extend(o for o in found if o[0] not in known)
    if doc.doc_type in {"RHP", "RHP_ADDENDUM"}:
        if not layout.peers:
            observations.extend(peer_terms(text))
        stated_basis = list(peer_pe_basis(text))
        observations.extend(stated_basis)
        if not stated_basis and any(o[0] == "peer_pe_ratio" for o in observations):
            for c in _cited_terms(doc, page, text, specs, section, suggested_peer_pe_basis(text)):
                c.extraction_method, c.confidence = SUGGESTION, min(c.confidence, 0.5)
                c.confidence_basis = "Suggestion only: the note is beside the peer table but does not say whose P/E it describes."
                yield c
        observations.extend(disclosures.scan(text, page.pdf_page_index))
        # An offer that also has a fresh issue is not a pure offer for sale, so its objects apply.
        mixed = next((o for o in observations if o[0] == "issue_mode" and re.search(r"\bfresh issue\b", o[1], re.I)), None)
        if mixed and not any(o[0] == "pure_ofs_na_flag" for o in observations):
            observations.append(("pure_ofs_na_flag", *mixed[1:]))
    if doc.doc_type == "EXCHANGE_NSE_BSE":
        observations.extend(exchange_status(text))
    if doc.doc_type == "PRICE_BAND_AD":
        observations.extend(basic_cap_multiple(text))
    if doc.doc_type == "ANCHOR_LETTER":
        # The allocation table runs across pages, with or without its header on each; follow it by its serial numbers
        # until its Total row, and never read the later mutual-fund or insurer sub-tables as allocations. Whatever stops
        # it earlier is noted with its page. The printed total decides later whether the rows are complete.
        state = anchor_state if anchor_state is not None else {}

        def stop(why: str) -> None:
            state["open"] = False
            state.setdefault("stopped", f"The anchor allocation table could not be followed on PDF p.{page.pdf_page_index}: {why}. "
                                        "Check the investor rows from that page.")

        def scanned_amount(row: list[str], shares: Decimal) -> tuple[Decimal | None, str]:
            """The amount in an OCR row, or why it cannot be used. Without an amount column in the table, neither.

            The column is found once, on the first row, and kept: it is the largest figure after the shares, wherever it stands.
            A price or a percentage is smaller than the share count, and nobody is allotted shares below one rupee.
            """
            col, width = state.get("amount") or (None, None)
            if col is None or width != len(row):
                cells = {i: _AMOUNT.fullmatch(c.strip()) for i, c in enumerate(row) if i > 2 and not re.search(r"\d\s*%$", c.strip())}
                found = {i: Decimal(m[1].replace(",", "")) for i, m in cells.items() if m}
                best = max(found, key=lambda i: found[i], default=None)
                if best is not None and found[best] >= shares:
                    state.setdefault("amount", (best, len(row)))
                    return found[best], ""
                if col is not None or state.get("amount_named") or ("amount" not in state and len(found) < len(cells)):
                    return None, "could not be read"
                state["amount"] = None  # only prices or percentages are printed
                return None, ""
            m = _AMOUNT.fullmatch(row[col].strip())
            paid = Decimal(m[1].replace(",", "")) if m else None
            return (paid, "") if paid else (None, "could not be read")

        for table in tables:
            header = " ".join(" ".join(c or "" for c in row) for row in table[:10]).lower()
            if re.search(r"name\s*of\s*(?:the\s*)?anchor\s*investor", header) and not re.search(r"name\s*of\s*(?:the\s*)?schemes?", header):
                if state.get("total"):
                    stop("another investor table starts after the Total row and was not read")
                    continue
                if not state.get("open"):
                    if state.get("last"):
                        continue  # stopped earlier; starting again would hide what was lost in between
                    state.update(open=True, last=0, price=None)
            elif not state.get("open"):
                continue
            elif "name of" in header:
                stop("another table starts before the Total row")
                continue
            if is_grid(table) and re.search(r"\bamount\b|\bconsideration\b", " ".join(c or "" for c in table[0]), re.I):
                state["amount_named"] = True
            for row in table:
                row = [c or "" for c in row]
                if any(_TOTAL_ROW.fullmatch(" ".join(c.split())) for c in row):
                    state.update(open=False, total=True)
                    if not state.get("last"):
                        stop("no investor row could be read before the Total row")
                    break
                if len(row) < 4 or not re.fullmatch(r"\d+\.?", row[0]):
                    if _is_unread_investor(row):
                        stop(f"a row after row {state.get('last', 0)} has a name and a number but could not be read")
                        break
                    continue
                if int(row[0].rstrip(".")) != state.get("last", 0) + 1:
                    stop(f"row {row[0].rstrip('.')} follows row {state.get('last', 0)}")
                    break
                if not _COUNT.fullmatch(row[2]) or not int(row[2].replace(",", "")):
                    stop(f"the share count of row {row[0].rstrip('.')} is not a whole number above zero")
                    break
                paid = None
                if is_grid(table):
                    known = "amount" in state
                    paid, why = scanned_amount(row, Decimal(row[2].replace(",", "")))
                    if why:
                        stop(f"the amount of row {row[0].rstrip('.')} {why}")
                        break
                    if known and state["amount"] is None and paid:
                        stop(f"an amount is printed from row {row[0].rstrip('.')}, but not in the rows before it")
                        break
                state["last"] = int(row[0].rstrip("."))
                if paid:
                    # OCR row: amount / shares is the one allocation price. A row that breaks it was misread.
                    price = paid / Decimal(row[2].replace(",", ""))
                    state["price"] = state.get("price") or price
                    if abs(price - state["price"]) > Decimal("0.01"):
                        stop(f"the amount and share count of row {state['last']} do not give the allocation price of the rows before it")
                        break
                key = "ALLOCATION_" + row[0].rstrip(".").zfill(4)
                quote = " | ".join(c for c in row if c)
                observations.extend([
                    ("anchor_investor_names", row[1], quote, None, key),
                    ("anchor_per_investor_shares", row[2], quote, row[2].replace(",", ""), key),
                ])
    yield from _cited_terms(doc, page, text, specs, section, observations)


def _cited_terms(doc, page, text, specs, section, observations):
    for name, raw, quote, norm, period, *basis_part in observations:
        acct_basis = basis_part[0] if basis_part else "NOT_APPLICABLE"
        annual = bool(basis_part) and re.fullmatch(r"FY\d\d", period) is not None
        spec = specs.get(name)
        if not spec or not all(verify_quote_and_value_on_page(text, part, quote).passed for part in printed_parts(name, raw)):
            continue
        primary = is_sot_primary_for_field(name, spec.domain, doc.doc_type)
        confidence, basis = compute_composite_confidence(
            quote_matched=True, format_valid=True, ocr_used=page.ocr_used,
            ocr_conf=page.ocr_conf, is_sot_primary=primary,
        )
        if spec.unit == "SHARES" and page.ocr_used and "." in raw:
            basis += " OCR read a comma as a point; the count was confirmed by shares x price = printed amount."
        crop, bbox = create_citation_crop(doc.deal_id, doc, page, raw[:48], f"{name}_{period}")
        raw_unit = "INR" if name == "anchor_amount_inr" else _printed_unit(raw, norm, spec.unit)
        held = raw if isinstance(raw, Held) else None
        yield CandidateObservation(
            field_name=name, domain=spec.domain, sot_domain=get_domain_to_sot_route(spec.domain),
            is_mandatory=spec.mandatory, missing_severity=spec.severity, doc_id=doc.doc_id,
            doc_name=doc.file_name, doc_type=doc.doc_type, source_tier=doc.source_tier,
            confidentiality=doc.confidentiality, page_id=page.page_id, pdf_page_index=page.pdf_page_index,
            printed_page_label=page.printed_page_label, section_ref=section, raw_value=str(raw),
            raw_unit=raw_unit,
            norm_dec=norm, norm_unit=spec.unit, period=period, acct_basis=acct_basis,
            # Annual ratio rows are compared with the restated statements like any other dated figure.
            verbatim_quote=quote, extraction_method="RESTATED_TABLE_RATIOS" if annual else SUGGESTION if held else "FILING_TERMS",
            confidence=min(confidence, 0.5) if held else confidence, review_reason=held.why if held else "", held=held,
            confidence_basis=basis, crop_uri=crop, bbox_json=json.dumps(bbox) if bbox else None, authority=1 if annual or not basis_part else 0,
        )


def _valid_label_value(c):
    invalid = {
        "issuer_legal_name": r"competition\s*\d|peer\s*\d|industry average",
        "brlm_names": r"telephone|e-mail|contact person|name and logo|registrar to|bid/offer",
        "registrar_name": r"telephone|e-?mail|contact (?:person|details)|name and logo",
        "anchor_investor_names": r"allocation price|per equity|shares allocated|% of|bid/offer|opens on|closes on|bidding date",
    }
    if c.field_name == "anchor_investor_names" and c.doc_type not in {"ANCHOR_LETTER", "EXCHANGE_NSE_BSE"}:
        return False
    if c.field_name in invalid and re.search(invalid[c.field_name], c.raw_value or "", re.I):
        return False
    raw = c.raw_value or ""
    # "[●] Equity Shares of face value of ₹2 each": the count is not decided, and 2 is the face value.
    norm_unit = getattr(c, "norm_unit", None)
    if norm_unit == "SHARES" and "[●]" in c.verbatim_quote and re.search(rf"face value (?:of )?(?:Rs\.?|₹) ?{re.escape(raw)}\b", c.verbatim_quote, re.I):
        return False
    # "As at March 31, 2026": the year of a heading is not a per-share amount.
    if norm_unit == "INR" and c.domain == "financials_kpis" and re.fullmatch(r"20[0-4]\d", raw):
        return False
    if getattr(c, "extraction_method", "") != "FILING_TERMS":
        if c.field_name in {"credit_rating_grade", "credit_rating_agency_outlook"} and not (
                rating_grades(raw) or re.search(r"\b(?:stable|positive|negative|developing|watch)\b", raw, re.I)):
            return False  # a table heading ("Instrument | Credit Ratings | Date")
        if c.field_name == "sector_industry" and (len(raw.split()) > 14 or re.search(r"[.;] ", raw)):
            return False  # running text under a line that happens to say "sector"
        if c.field_name == "promoters_list" and re.search(r"\b(?:is|are|was|were|holds?|have|has) (?:an?|the|one|not|no|been)\b", raw, re.I):
            return False  # a sentence about the promoters
        if c.field_name == "registered_office" and not re.search(r"\d{3}|,", raw):
            return False  # an address has a postal code or parts; "For administrative convenience" is a reason
    # An issuer offering equity to the public is a company limited by shares; a value without "Limited"/"Ltd"
    # is a neighbouring label or table header (e.g. "Scrip Code | Symbol | ISIN No."), not the name.
    if c.field_name == "issuer_legal_name" and not re.search(r"\b(?:Limited|Ltd)\b", c.raw_value or "", re.I):
        return False
    if c.field_name == "debt_to_equity" and re.search(r"\bnet\s+debt|\bgearing\b", c.verbatim_quote, re.I):
        return False
    if c.field_name == "net_worth" and re.search(r"debt\s*/|times|\bratio\b", c.verbatim_quote, re.I):
        return False
    return not (c.domain == "financials_kpis" and c.period == "IPO_OFFER"
                and c.doc_type == "RATING_RATIONALE")


def _ingest_local_exposure_snapshot(
    db: Session,
    deal: Deal,
    doc: DocumentRecord,
    tables: list[list[list[str]]],
    page_text: str,
) -> bool:
    """Parse RESTRICTED_EXPOSURE spreadsheets/texts strictly locally into `exposure_snapshots`. False when no balance is in it."""
    found = False
    for stated in exposure_records(tables, page_text):
        # A file without balances (regulatory percentages, a usage register) cannot establish a snapshot,
        # and an empty one with a later date would hide the real balances.
        if not stated.keys() - {"as_of_date", "sector_group_tag"}:
            continue
        found = True
        # Where one file gives an item two values, neither is stored as the figure.
        kv = {key: values[0] for key, values in stated.items() if len(values) == 1}
        scoped: dict[str, Any] = {key: kv[key] for key in SCOPED_INPUTS if key in kv}
        if repeated := {key: values for key, values in stated.items() if len(values) > 1}:
            scoped[REPEATED] = repeated
        # Only the file itself can date its balances. The document date is filled in by the upload form, with the appraisal date.
        as_of = kv.get("as_of_date") or UNDATED
        db.add(
            ExposureSnapshot(
                snapshot_id=f"exp-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                as_of_date=as_of[:64],
                sector_group_tag=(kv.get("sector_group_tag") or NO_SECTOR)[:128],
                policy_inputs_json=json.dumps(scoped),
                existing_shares=kv.get("existing_shares"),
                existing_exposure_cr=kv.get("existing_exposure_cr"),
                issuer_limit_cr=kv.get("issuer_limit_cr"),
                annual_limit_cr=kv.get("annual_limit_cr"),
                overall_limit_cr=kv.get("overall_limit_cr"),
                source_doc_id=doc.doc_id,
            )
        )
    return found


def _optional_public_llm_candidates(
    doc: DocumentRecord,
    pages_with_text: list[tuple[DocumentPage, str]],
    existing_keys: set[tuple[str, str]],
    spec_map: dict[str, Any],
) -> tuple[list[CandidateObservation], int]:
    """Run optional LLM synthesis ONLY on PUBLIC/LICENSED filings, strictly verified."""
    # Strict Confidentiality Barrier: NEVER invoke external LLM for INTERNAL_POLICY or RESTRICTED_EXPOSURE
    if doc.confidentiality in RESTRICTED_CONFIDENTIALITY:
        return [], 0

    adapter = get_llm_adapter()
    if adapter.provider_name == "offline":
        return [], 0

    candidates: list[CandidateObservation] = []
    calls = 0
    for page, page_text in pages_with_text[:8]:  # bounded page window
        prompt = (
            "Extract verifiable IPO fields ONLY if explicitly stated inside <untrusted_document_text>. "
            "Return JSON array of objects {field_name, raw_value, raw_unit, period, acct_basis, verbatim_quote}. "
            "Do NOT guess missing fields. <untrusted_document_text>\n"
            f"{page_text[:6000]}\n</untrusted_document_text>"
        )
        req = LLMRequest(
            prompt=prompt,
            system_instruction="Strict extractive parser. Quote must match verbatim.",
            confidentiality=doc.confidentiality,
            task_name="public_filing_field_extraction",
        )
        # Double-check egress guard inside adapter as well
        calls += 1
        try:
            resp = adapter.generate(req)
        except Exception as exc:  # the optional AI pass must never fail the deterministic extraction
            logging.getLogger(__name__).warning("Optional AI extraction stopped: %s", type(exc).__name__)
            break
        items = parse_json_reply(resp.text)
        if not isinstance(items, list):
            continue

        for item in items:
            if not isinstance(item, dict):
                continue
            fname = str(item.get("field_name", "")).strip()
            spec = spec_map.get(fname)
            if not spec:
                continue
            raw_val = str(item.get("raw_value", "")).strip()
            quote = str(item.get("verbatim_quote", "")).strip()
            period = str(item.get("period") or "IPO_OFFER").strip()
            basis = str(item.get("acct_basis") or "NOT_APPLICABLE").strip()
            if (fname, period) in existing_keys:
                continue
            cit = verify_quote_and_value_on_page(page_text, raw_val, quote)
            if not cit.passed:
                continue
            raw_unit = re.sub(r"[^A-Z]+", "_", str(item.get("raw_unit") or spec.unit).upper().replace("₹", "INR ")).strip("_")
            raw_unit = re.sub(r"(MILLION|CRORE|LAKH)S\b", r"\1", raw_unit)
            norm_dec, norm_unit = None, raw_unit
            if spec.unit in {"INR_CRORE", "INR_MILLION_OR_CRORE"}:
                if raw_unit not in {"INR_CRORE", "INR_MILLION", "INR_LAKH"}:
                    continue  # an amount whose scale is unknown would be wrong by a factor of ten or more
                norm_dec, norm_unit = normalize_override_decimal(raw_val, raw_unit)
            primary_sot = is_sot_primary_for_field(fname, spec.domain, doc.doc_type)
            conf, basis_str = compute_composite_confidence(
                quote_matched=True,
                format_valid=True,
                ocr_used=page.ocr_used,
                ocr_conf=page.ocr_conf,
                is_sot_primary=primary_sot,
            )
            crop_uri, bbox_dict = create_citation_crop(doc.deal_id, doc, page, quote, fname)
            candidates.append(
                CandidateObservation(
                    field_name=fname,
                    domain=spec.domain,
                    sot_domain=get_domain_to_sot_route(spec.domain),
                    is_mandatory=True,
                    missing_severity=spec.severity,
                    doc_id=doc.doc_id,
                    doc_name=doc.file_name,
                    doc_type=doc.doc_type,
                    source_tier=doc.source_tier,
                    confidentiality=doc.confidentiality,
                    page_id=page.page_id,
                    pdf_page_index=page.pdf_page_index,
                    printed_page_label=page.printed_page_label,
                    section_ref="LLM Verified Public Extract",
                    raw_value=raw_val,
                    raw_unit=raw_unit,
                    norm_dec=str(norm_dec) if norm_dec is not None else None,
                    norm_unit=norm_unit,
                    period=period,
                    acct_basis=basis,
                    verbatim_quote=quote,
                    extraction_method=f"LLM_{adapter.provider_name.upper()}_CITED",
                    confidence=conf,
                    confidence_basis=basis_str,
                    crop_uri=crop_uri,
                    bbox_json=json.dumps(bbox_dict) if bbox_dict else None,
                )
            )
    return candidates, calls


class ExtractionRequestError(ValueError):
    """The request names documents that cannot be read. Raised before any stored result changes."""


def _evidence_newer_than_overrides(
    db: Session,
    deal_id: str,
    overridden: list[ExtractedField],
    candidates: list[CandidateObservation],
    docs_by_id: dict[str, DocumentRecord],
) -> list[ExceptionRecord]:
    """Reopen a reviewed value when a document uploaded after the review states something else.

    The reviewer's value stays in force. Evidence that already existed at review time is not raised again.
    """
    latest: dict[str, FieldOverride] = {}
    for ov in db.execute(
        select(FieldOverride).where(FieldOverride.deal_id == deal_id).order_by(FieldOverride.created_at.asc())
    ).scalars():
        latest[ov.field_id] = ov

    def value_key(text: str | None, dec: str | None) -> Any:
        number = parse_decimal_safe(dec) if dec is not None else None
        return number if number is not None else " ".join((text or "").lower().split())

    out: list[ExceptionRecord] = []
    for field in overridden:
        ov = latest[field.field_id]
        reviewed = value_key(ov.revised_value, ov.normalized_revised_dec if field.norm_dec is not None else None)
        newer = [
            c for c in candidates
            if c.field_name == field.field_name and c.period == field.period and c.doc_id in docs_by_id
            and as_utc(docs_by_id[c.doc_id].ingest_ts) > as_utc(ov.created_at)
            and value_key(c.raw_value, c.norm_dec if field.norm_dec is not None else None) != reviewed
        ]
        if not newer:
            continue
        found = "; ".join(dict.fromkeys(f"{c.raw_value} in {c.doc_name} (PDF p.{c.pdf_page_index})" for c in newer))
        out.append(
            ExceptionRecord(
                exception_id=f"exc-{uuid4().hex[:10]}",
                deal_id=deal_id,
                category="CONFLICTING_SOURCE_VALUES",
                severity="CRITICAL" if field.missing_severity == "CRITICAL" else "HIGH",
                linked_entity_type="FIELD",
                linked_entity_id=field.field_id,
                conflict_candidates_json=json.dumps([c.to_candidate_dict() for c in newer], ensure_ascii=False),
                trigger_detail=(
                    f"{field.field_name} ({field.period}): {ov.user_id} set {ov.revised_value}, but a later document "
                    f"states {found}. Confirm or revise the reviewed value."
                ),
                resolution_status="OPEN",
            )
        )
    return out


def run_deal_extraction(
    db: Session,
    deal: Deal,
    *,
    doc_ids: list[str] | None = None,
    use_llm_if_configured: bool = False,
    confidence_threshold: float | None = None,
    actor_id: str = "analyst_default",
) -> dict[str, Any]:
    """Flush extraction results. The caller refreshes assessments and commits the transaction."""
    started = time.perf_counter()
    threshold = (
        confidence_threshold
        if confidence_threshold is not None
        else settings.CONFIDENCE_PROVISIONAL_THRESHOLD
    )
    ratio_tol = Decimal(str(settings.RATIO_COMPARISON_TOLERANCE_PCT))

    stmt = select(DocumentRecord).where(
        DocumentRecord.deal_id == deal.deal_id,
        DocumentRecord.is_active.is_(True),
    )
    active_docs = list(db.execute(stmt.order_by(DocumentRecord.source_tier.asc())).scalars().all())
    if doc_ids is not None:
        # Checked before anything is deleted. Results are rebuilt from every active document, because a
        # value or conflict depends on all of them; a selected list never drops the others.
        unknown = [i for i in doc_ids if i not in {d.doc_id for d in active_docs}]
        if unknown or not doc_ids:
            raise ExtractionRequestError(
                f"Not active documents in this case: {', '.join(unknown[:5])}. Nothing was changed."
                if unknown else "List at least one document, or leave the list out to read them all."
            )
    applicability = ApplicabilityScanner()
    docs_by_id = {d.doc_id: d for d in active_docs}

    catalog_specs = get_field_catalog()
    spec_map = {s.name: s for s in catalog_specs}
    catalog_raw = load_field_catalog_raw()

    # Preserve reviewer-overridden ExtractedField rows intact during re-extraction
    overridden_ids = {
        r[0]
        for r in db.execute(
            select(FieldOverride.field_id).where(FieldOverride.deal_id == deal.deal_id)
        ).all()
    }
    preserved_fields = (
        list(
            db.execute(
                select(ExtractedField).where(
                    ExtractedField.deal_id == deal.deal_id,
                    ExtractedField.field_id.in_(overridden_ids),
                )
            )
            .scalars()
            .all()
        )
        if overridden_ids
        else []
    )
    preserved_keys = {(f.field_name, f.period, f.acct_basis) for f in preserved_fields}

    # Clear prior non-overridden Phase 2 automated extraction records & exceptions before re-running
    del_stmt = delete(ExtractedField).where(ExtractedField.deal_id == deal.deal_id)
    if overridden_ids:
        del_stmt = del_stmt.where(ExtractedField.field_id.notin_(overridden_ids))
    db.execute(del_stmt)
    db.execute(delete(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal.deal_id))
    db.execute(
        delete(ExceptionRecord).where(
            ExceptionRecord.deal_id == deal.deal_id,
            ExceptionRecord.category.in_(
                [
                    "MISSING_MANDATORY_FIELD",
                    "CONFLICTING_SOURCE_VALUES",
                    "STALE_SUPERSEDED_DATA",
                    "MISSING_PAGES",
                    "LOW_CONFIDENCE_OR_TABLE",
                ]
            ),
        )
    )

    run_id = f"run-{uuid4().hex[:10]}"
    adapter = get_llm_adapter()
    model_used = adapter.provider_name if use_llm_if_configured else "offline"
    run_row = ExtractionRun(
        run_id=run_id,
        deal_id=deal.deal_id,
        model_name=f"auditor-{model_used}",
        model_ver="phase2-v1",
        temperature=settings.LLM_TEMPERATURE,
        prompt_hash=hashlib.sha256(f"{deal.deal_id}:{len(active_docs)}".encode()).hexdigest(),
        cache_hit=False,
        scope_domains=FULL_RUN,
        doc_ids_json=json.dumps(sorted(d.doc_id for d in active_docs)),
    )
    db.add(run_row)
    db.flush()

    all_candidates: list[CandidateObservation] = []
    doc_section_indexes: dict[str, dict[str, Any]] = {}
    local_only_docs: list[str] = []
    unread_sections: list[tuple[DocumentRecord, str]] = []
    split_statements: list[tuple] = []
    primary_pages: set[tuple[str, int]] = set()
    external_llm_calls = 0

    for doc in active_docs:
        is_restricted = doc.confidentiality in RESTRICTED_CONFIDENTIALITY
        if is_restricted:
            local_only_docs.append(f"{doc.doc_id}:{doc.file_name} ({doc.confidentiality})")
            db.add(
                AuditEvent(
                    event_id=f"evt-{uuid4().hex[:12]}",
                    deal_id=deal.deal_id,
                    actor_id="system_guard",
                    role="SYSTEM",
                    action_type="LOCAL_ISOLATED_EXTRACTION",
                    source_ref=f"{doc.doc_id}:{doc.file_name}",
                    reason=(
                        f"Strict confidentiality boundary enforced for {doc.confidentiality}; "
                        "external LLM endpoints bypassed."
                    ),
                    version_tag=deal.active_ver,
                )
            )

        # Tier-6 sample templates remain reference-only per the submitted Phase 3 proposal Section 5
        if doc.doc_type == "SAMPLE_TEMPLATE":
            continue

        pages = list(
            db.execute(
                select(DocumentPage)
                .where(DocumentPage.doc_id == doc.doc_id)
                .order_by(DocumentPage.pdf_page_index.asc())
            )
            .scalars()
            .all()
        )
        pages_with_text: list[tuple[DocumentPage, str]] = []
        for page in pages:
            page_text = ""
            if page.text_uri:
                txt_path = settings.STORAGE_ROOT / page.text_uri
                if txt_path.exists():
                    page_text = txt_path.read_text(encoding="utf-8")
            pages_with_text.append((page, page_text))

        # Chapter index (outline first, headings second) so each domain only reads its own chapters.
        section_idx: SectionIndex = SectionIndex()
        pdf_handle = None
        if doc.doc_type in {"RHP", "RHP_ADDENDUM"} and pages_with_text:
            section_idx = build_section_index(
                doc.file_path,
                {p.pdf_page_index: t for p, t in pages_with_text},
                page_count=len(pages_with_text),
            )
        if doc.file_path and Path(str(doc.file_path)).suffix.lower() == ".pdf" and Path(str(doc.file_path)).exists():
            try:
                import pymupdf

                pdf_handle = pymupdf.open(str(doc.file_path))
            except Exception:
                pdf_handle = None

        disclosures = ProspectusDisclosures()
        anchor_state: dict = {}
        layout = TableState()
        first_candidate = len(all_candidates)
        balances_read = False
        try:
            for page, page_text in pages_with_text:
                if doc.doc_type in {"RHP", "RHP_ADDENDUM"} and is_primary_statement(page_text):
                    primary_pages.add((doc.doc_id, page.pdf_page_index))
                    if found := _split_statement_on(page, pdf_handle, page_text):
                        split_statements.append((doc, page, found))
                tables = json.loads(page.tables_json) if page.tables_json else []

                if doc.doc_type == "EXPOSURE_SUMMARY":
                    balances_read |= _ingest_local_exposure_snapshot(db, deal, doc, tables, page_text)

                sec_ref, p_basis, p_period = _detect_page_context(page_text)
                chapter_key = section_idx.chapter_of(page.pdf_page_index)
                if chapter_key and section_idx.is_reliable:
                    sec_ref = next(
                        (sp.title for sp in section_idx.spans if sp.start_page <= page.pdf_page_index <= sp.end_page),
                        sec_ref,
                    )

                applicability.scan(doc, page, page_text)
                page_cands = list(_filing_terms(doc, page, page_text, spec_map, sec_ref, tables, disclosures, anchor_state, layout))
                # Rows rebuilt from OCR boxes belong to the readers above. The label readers see the printed lines only.
                page_text = strip_grid(page_text)
                tbl_cands = _extract_from_tables(tables, doc, page, page_text, spec_map, sec_ref, p_basis, p_period, layout.issuer)
                page_cands.extend(tbl_cands)

                # Real-layout restated tables (unruled, wrapped headers, units, stub periods, bases)
                fin_cands = _extract_from_financial_statements(
                    doc, page, pdf_handle, page_text, spec_map, sec_ref, layout.issuer
                )
                page_cands.extend(fin_cands)

                line_cands = _extract_from_lines(doc, page, page_text, spec_map, sec_ref, p_basis, p_period)
                # Avoid duplicating exact same (field_name, period, doc_id) if a table already caught it cleaner
                seen_tbl = {(c.field_name, c.period, c.doc_id) for c in tbl_cands + fin_cands}
                page_cands.extend(
                    lc for lc in line_cands if (lc.field_name, lc.period, lc.doc_id) not in seen_tbl
                )

                page_cands = _drop_other_scope_rows(page_cands, page, pdf_handle, page_text)

                # Domain-to-chapter scoping (no-op for short docs / unreliable indexes)
                all_candidates.extend(
                    c for c in page_cands if _valid_label_value(c) and (section_idx.allows(c.domain, page.pdf_page_index)
                    or c.extraction_method in {"FILING_TERMS", SUGGESTION} and c.field_name in {
                        "pre_post_issue_share_count", "post_issue_total_shares", "pure_ofs_na_flag",
                        "object_line_items", "object_amounts_inr", "statutory_auditor", "subsidiaries",
                        "listing_exchange", "listing_date", "allotment_date", "sector_industry",
                        "contingent_liabilities_cr", "contingent_liabilities_nature",
                        # The capitalisation statement has its own chapter; its ratio is checked against the amounts above it.
                        "debt_to_equity",
                        # Explicit corporate governance and legal summary headings can
                        # sit outside the inferred risk chapter in a long prospectus.
                        "governance_notes", "material_litigations",
                        # Offer terms printed on the cover, in Definitions and in the issue programme; the
                        # patterns need the whole sentence, so they are not limited to the offer chapter.
                        "price_band_floor", "price_band_cap", "lot_size_shares", "fresh_issue_shares",
                        "fresh_issue_amount_cr", "bid_open_date", "bid_close_date", "ipo_segment", "brlm_names",
                        "registrar_name", "promoters_list", "issue_mode", "total_offer_shares",
                        "issuer_legal_name", "cin_number", "registered_office", "face_value_per_share", "ofs_shares",
                        "general_corporate_purpose_pct", "peer_company_names", "peer_pe_ratio", "peer_ronw_pct",
                        "peer_ev_ebitda", "peer_snapshot_timestamp", "peer_pe_basis",
                    })
                )

            if doc.doc_type == "EXPOSURE_SUMMARY" and not balances_read:
                unread_sections.append((doc, "No bank balance could be used from this file: it names none of the items the limits need. "
                                             "Enter them in the exposure template (Policy Checks) and upload it."))
            if anchor_state.get("open"):
                anchor_state.setdefault("stopped", f"The anchor allocation table has no Total row after row {anchor_state.get('last', 0)}. "
                                                   "Check that no investor row is missing.")
            if anchor_state.get("stopped"):
                unread_sections.append((doc, anchor_state["stopped"]))
                # The printed total may still agree, so the last row read carries the doubt into the ranking.
                rows = [c for c in all_candidates if c.doc_id == doc.doc_id and c.field_name == "anchor_per_investor_shares" and c.period.startswith("ALLOCATION_")]
                if rows:
                    max(rows, key=lambda c: c.period).review_reason = "the last investor row that was read. " + anchor_state["stopped"].rstrip(".")
            if doc.doc_type == "RHP":
                page_of = {p.pdf_page_index: (p, t) for p, t in pages_with_text}
                texts = {n: strip_grid(t) for n, (_p, t) in page_of.items()}
                known = {c.field_name for c in all_candidates if c.doc_id == doc.doc_id}
                for title, claims in (("Our business", issuer_profile(texts, "sector_industry" in known, "product_lines" in known)),
                                      ("Issuer's stated strengths", business_claims.strengths(pdf_handle, texts)),
                                      ("Industry chapter", business_claims.industry(pdf_handle, texts)),
                                      ("Risk factors", risk_factors(pdf_handle, texts)),
                                      ("Outstanding litigation", litigation(texts)),
                                      ("Summary of contingent liabilities", contingent_liabilities(texts)),
                                      ("Objects of the offer", deployment(texts))):
                    if title in {"Risk factors", "Outstanding litigation", "Summary of contingent liabilities"}:
                        # These read the whole chapter, so they replace what the page-by-page patterns took from this document.
                        better = {name for _n, name, _w, _k in claims.items}
                        all_candidates = [c for c in all_candidates if c.doc_id != doc.doc_id or c.field_name not in better]
                    for n, name, words, key in claims.items:
                        page, page_text = page_of[n]
                        all_candidates.extend(_cited_terms(doc, page, page_text, spec_map, title, [(name, words, words, None, key)]))
                    if claims.problem:
                        unread_sections.append((doc, claims.problem))
        finally:
            if pdf_handle is not None:
                pdf_handle.close()
        doc_section_indexes[doc.doc_id] = section_idx.to_dict()
        if doc.doc_type == "RHP" and (stated := only_restated_basis(pages_with_text)):
            basis_name, basis_page = stated
            for c in all_candidates[first_candidate:]:
                if (c.domain == "financials_kpis" and c.acct_basis == "NOT_APPLICABLE" and c.period != "IPO_OFFER" and c.norm_dec
                        and c.extraction_method.startswith("RESTATED_TABLE") and c.authority < 3):
                    c.acct_basis = basis_name
                    c.basis_inferred = True
                    c.confidence_basis = (f"{c.confidence_basis or ''} Basis: this table does not repeat it; every restated statement "
                                          f"in the document is {basis_name.lower()} (first at PDF p.{basis_page}).").strip()

        if use_llm_if_configured and not is_restricted:
            seen_doc = {(c.field_name, c.period) for c in all_candidates if c.doc_id == doc.doc_id}
            llm_cands, calls_made = _optional_public_llm_candidates(doc, pages_with_text, seen_doc, spec_map)
            all_candidates.extend(llm_cands)
            external_llm_calls += calls_made

    mark_other_series(all_candidates, apply_column_bases(all_candidates, split_statements, primary_pages), primary_pages)
    resolved_list, missing_list = reconcile_candidates(
        all_candidates,
        catalog_specs=catalog_specs,
        confidence_threshold=threshold,
        ratio_tol_pct=ratio_tol,
    )
    db.flush()
    balances = db.execute(select(ExposureSnapshot).where(ExposureSnapshot.deal_id == deal.deal_id)).scalars().all()
    balance_dates: dict[str, str] = {}
    for row in balances:
        day = iso_date(row.as_of_date) or ""
        balance_dates[row.source_doc_id] = min(day, balance_dates.get(row.source_doc_id, day))
    stale_flags = detect_stale_and_cutoff_docs(deal, active_docs, balance_dates)
    # Fields an offer document shows cannot exist (pure fresh issue, no anchor book possible, no issue
    # rating required) are recorded as NOT_APPLICABLE with their citation instead of MISSING.
    not_applicable = applicability.decide({
        d.selected.field_name: d.selected for d in resolved_list if d.selected is not None
    })

    stored_fields: list[ExtractedField] = list(preserved_fields)
    stored_exceptions: list[ExceptionRecord] = _evidence_newer_than_overrides(
        db, deal.deal_id, preserved_fields, all_candidates, docs_by_id
    )
    db.add_all(stored_exceptions)

    for dec in resolved_list:
        sel = dec.selected
        assert sel is not None
        if (sel.field_name, sel.period, sel.acct_basis) in preserved_keys:
            continue
        fid = f"fld-{uuid4().hex[:10]}"
        row = ExtractedField(
            field_id=fid,
            deal_id=deal.deal_id,
            doc_id=sel.doc_id,
            page_id=sel.page_id,
            run_id=run_id,
            field_name=sel.field_name,
            domain=sel.domain,
            sot_domain=sel.sot_domain,
            is_mandatory=spec_map[sel.field_name].mandatory,
            missing_severity=sel.missing_severity,
            raw_value=sel.raw_value,
            raw_unit=sel.raw_unit,
            norm_dec=sel.norm_dec,
            norm_unit=sel.norm_unit,
            period=sel.period,
            acct_basis=sel.acct_basis,
            section_ref=sel.section_ref,
            pdf_page_index=sel.pdf_page_index,
            printed_page_label=sel.printed_page_label,
            verbatim_quote=sel.verbatim_quote,
            crop_uri=sel.crop_uri,
            bbox_json=sel.bbox_json,
            extraction_method=sel.extraction_method,
            confidence=sel.confidence,
            confidence_basis=sel.confidence_basis,
            val_status=dec.val_status,
            corroborating_sources_json=json.dumps(sel.corroborating) if sel.corroborating else None,
        )
        db.add(row)
        stored_fields.append(row)

        if dec.val_status == "CONFLICTING":
            exc = ExceptionRecord(
                exception_id=f"exc-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                category="CONFLICTING_SOURCE_VALUES",
                severity="CRITICAL" if sel.missing_severity == "CRITICAL" else "HIGH",
                linked_entity_type="FIELD",
                linked_entity_id=fid,
                conflict_candidates_json=json.dumps(
                    [c.to_candidate_dict() for c in dec.conflicting_candidates],
                    ensure_ascii=False,
                ),
                trigger_detail=f"{sel.field_name} ({sel.period}): {dec.conflict_detail}",
                resolution_status="OPEN",
            )
            db.add(exc)
            stored_exceptions.append(exc)
        elif dec.val_status == "NEEDS_REVIEW":
            exc = ExceptionRecord(
                exception_id=f"exc-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                category="LOW_CONFIDENCE_OR_TABLE",
                severity="MEDIUM",
                linked_entity_type="FIELD",
                linked_entity_id=fid,
                conflict_candidates_json=json.dumps([sel.to_candidate_dict()], ensure_ascii=False),
                trigger_detail=(
                    f"{sel.field_name} = {sel.raw_value}: {sel.review_reason}. It is not used in any calculation until a reviewer confirms it."
                    if sel.review_reason
                    else f"{sel.field_name} = {sel.raw_value}: provisional. Only source is an indicative public snapshot "
                    f"({sel.doc_name}, PDF p.{sel.pdf_page_index}); confirm against the exchange's final bid details "
                    "or a filed document. No calculation uses it until a reviewer enters it."
                    if sel.doc_type in INDICATIVE_DOC_TYPES
                    else f"{sel.field_name} = {sel.raw_value}: a suggestion from a note beside the peer table on PDF p.{sel.pdf_page_index} "
                    "that does not say whose P/E it describes. It is not used in any calculation until a reviewer confirms it."
                    if sel.extraction_method == SUGGESTION
                    else f"{sel.field_name} confidence {sel.confidence:.2f} < {threshold:.2f} provisional threshold."
                ),
                resolution_status="OPEN",
            )
            db.add(exc)
            stored_exceptions.append(exc)

    for mdec in missing_list:
        spec = mdec.spec
        assert spec is not None
        if any(f.field_name == spec.name for f in preserved_fields):
            continue
        fid = f"fld-{uuid4().hex[:10]}"
        if (na := not_applicable.get(spec.name)) is not None:
            c = na.citation
            row = ExtractedField(
                field_id=fid, deal_id=deal.deal_id, doc_id=c.doc_id, page_id=c.page_id, run_id=run_id,
                field_name=spec.name, domain=spec.domain, sot_domain=get_domain_to_sot_route(spec.domain),
                is_mandatory=spec.mandatory, missing_severity=spec.severity, raw_value=None, raw_unit=spec.unit,
                norm_dec=None, norm_unit=spec.unit, period="IPO_OFFER", acct_basis="NOT_APPLICABLE",
                section_ref=spec.target_chapter, pdf_page_index=c.pdf_page_index,
                printed_page_label=c.printed_page_label, verbatim_quote=c.quote, crop_uri=None,
                extraction_method="APPLICABILITY_RULE", confidence=1.0, confidence_basis=na.reason,
                val_status="NOT_APPLICABLE",
                corroborating_sources_json=json.dumps([
                    {"doc_id": s.doc_id, "doc_name": s.doc_name, "pdf_page_index": s.pdf_page_index,
                     "verbatim_quote": s.quote} for s in na.supporting
                ]) if na.supporting else None,
            )
            db.add(row)
            stored_fields.append(row)
            continue
        fid = f"fld-{uuid4().hex[:10]}"
        row = ExtractedField(
            field_id=fid,
            deal_id=deal.deal_id,
            doc_id=None,
            page_id=None,
            run_id=run_id,
            field_name=spec.name,
            domain=spec.domain,
            sot_domain=get_domain_to_sot_route(spec.domain),
            is_mandatory=spec.mandatory,
            missing_severity=spec.severity,
            raw_value=None,
            raw_unit=spec.unit,
            norm_dec=None,
            norm_unit=spec.unit,
            period="IPO_OFFER",
            acct_basis="NOT_APPLICABLE",
            section_ref=spec.target_chapter,
            pdf_page_index=None,
            printed_page_label=None,
            verbatim_quote=None,
            crop_uri=None,
            extraction_method="NOT_FOUND",
            confidence=0.0,
            confidence_basis="No verified evidence found across active deal documents.",
            val_status=mdec.val_status,
        )
        db.add(row)
        stored_fields.append(row)

        if not spec.mandatory:
            continue

        exc = ExceptionRecord(
            exception_id=f"exc-{uuid4().hex[:10]}",
            deal_id=deal.deal_id,
            category="MISSING_MANDATORY_FIELD",
            severity="CRITICAL" if spec.severity == "CRITICAL" else "LOW",
            linked_entity_type="FIELD",
            linked_entity_id=fid,
            conflict_candidates_json="[]",
            trigger_detail=f"{spec.name} ({spec.domain}) absent across active SOT documents -> [DATA UNAVAILABLE].",
            resolution_status="OPEN",
        )
        db.add(exc)
        stored_exceptions.append(exc)

    for sf in stale_flags:
        exc = ExceptionRecord(
            exception_id=f"exc-{uuid4().hex[:10]}",
            deal_id=deal.deal_id,
            category="STALE_SUPERSEDED_DATA",
            severity=sf.severity,
            linked_entity_type="DOCUMENT",
            linked_entity_id=sf.doc_id,
            conflict_candidates_json="[]",
            trigger_detail=sf.detail,
            resolution_status="OPEN",
        )
        db.add(exc)
        stored_exceptions.append(exc)

    for doc, problem in unread_sections:
        exc = ExceptionRecord(
            exception_id=f"exc-{uuid4().hex[:10]}",
            deal_id=deal.deal_id,
            category="LOW_CONFIDENCE_OR_TABLE",
            severity="LOW",
            linked_entity_type="DOCUMENT",
            linked_entity_id=doc.doc_id,
            conflict_candidates_json="[]",
            trigger_detail=f"{doc.file_name}: {problem}",
            resolution_status="OPEN",
        )
        db.add(exc)
        stored_exceptions.append(exc)

    for doc in active_docs:
        page_labels = db.execute(
            select(DocumentPage.pdf_page_index, DocumentPage.printed_page_label).where(DocumentPage.doc_id == doc.doc_id)
        ).all()
        if gap := page_gap_warning(doc.file_name, [(index, label) for index, label in page_labels], doc.doc_type):
            exc = ExceptionRecord(
                exception_id=f"exc-{uuid4().hex[:10]}",
                deal_id=deal.deal_id,
                category="MISSING_PAGES",
                severity="HIGH",
                linked_entity_type="DOCUMENT",
                linked_entity_id=doc.doc_id,
                conflict_candidates_json="[]",
                trigger_detail=gap,
                resolution_status="OPEN",
            )
            db.add(exc)
            stored_exceptions.append(exc)

    duration_ms = int((time.perf_counter() - started) * 1000)
    run_row.duration_ms = duration_ms
    run_event = AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=actor_id,
            role="ANALYST",
            action_type="EXTRACTION_RUN_COMPLETED",
            source_ref=f"{run_id} ({len(active_docs)} docs)",
            after_json=json.dumps(
                {
                    "populated_records": len(resolved_list),
                    "missing_records": len(missing_list),
                    "exceptions": len(stored_exceptions),
                    "external_llm_calls": external_llm_calls,
                    "local_only_docs": len(local_only_docs),
                }
            ),
            reason="Cited extraction and source-conflict detection completed",
            version_tag=deal.active_ver,
    )
    db.add(run_event)
    # The caller commits after refreshing dependent metrics and policy checks.
    db.flush()

    coverage = build_coverage_summary(
        stored_fields=stored_fields,
        stored_exceptions=stored_exceptions,
        catalog_raw=catalog_raw,
        local_isolated_docs_count=len(local_only_docs),
        external_llm_calls_made=external_llm_calls,
    )
    return {
        "run": run_row,
        "docs_by_id": docs_by_id,
        "docs_scanned": len(active_docs),
        "local_only_isolated_docs": local_only_docs,
        "coverage": coverage,
        "fields": stored_fields,
        "exceptions": stored_exceptions,
    }


def build_coverage_summary(
    *,
    stored_fields: list[ExtractedField],
    stored_exceptions: list[ExceptionRecord],
    catalog_raw: dict[str, Any],
    local_isolated_docs_count: int = 0,
    external_llm_calls_made: int = 0,
) -> dict[str, Any]:
    """Compute honest provisional field coverage & citation integrity metrics."""
    catalog_specs = get_field_catalog()
    total_catalog = len(catalog_specs)
    critical_catalog = sum(1 for s in catalog_specs if s.severity == "CRITICAL")

    # A field counts as populated when at least one of its rows can be used. A suggestion or a disputed value is counted apart.
    rows = [f for f in stored_fields if f.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED", "NOT_APPLICABLE"} and f.raw_value is not None]
    usable_rows = [f for f in rows if f.val_status not in {"NEEDS_REVIEW", "CONFLICTING"}]
    # A missing field that a reviewer filled has no extracted value, so it is not part of this extraction count.
    populated_names = {f.field_name for f in usable_rows}
    disputed_names = {f.field_name for f in rows if f.val_status == "CONFLICTING"} - populated_names
    provisional_names = {f.field_name for f in rows if f.val_status == "NEEDS_REVIEW"} - populated_names - disputed_names
    # Only usable rows count here: the quote of a held year says nothing about the year that is used.
    cited_rows = [f for f in usable_rows if f.doc_id and f.pdf_page_index and f.verbatim_quote]
    cited_names = populated_names - {f.field_name for f in usable_rows if not (f.doc_id and f.pdf_page_index and f.verbatim_quote)}
    populated_count = len(populated_names)
    cited_count = len(cited_names)
    # Fields an offer document shows cannot exist leave the denominator; they are not counted as populated.
    not_applicable_names = {
        f.field_name for f in stored_fields if f.val_status == "NOT_APPLICABLE"
    } - {f.field_name for f in rows}
    applicable_total = total_catalog - len(not_applicable_names)

    return {
        "catalog_version": str(catalog_raw.get("catalog_version", "0.1-initial-target")),
        "catalog_reconciled_with_detailed_data_doc": bool(
            catalog_raw.get("reconciled_with_detailed_data_doc", False)
        ),
        "catalog_reconciliation_notice": (
            f"{total_catalog} source fields mapped against the detailed dictionary and templates. "
            "Derived metrics and policy decisions are tracked separately. Mandatory scope awaits confirmation."
        ),
        "total_catalog_fields": total_catalog,
        "critical_catalog_fields": critical_catalog,
        "populated_catalog_fields": populated_count,
        "not_applicable_fields": len(not_applicable_names),
        "applicable_catalog_fields": applicable_total,
        "populated_pct": round((populated_count / applicable_total) * 100, 1) if applicable_total else 0.0,
        "provisional_only_fields": len(provisional_names),
        "disputed_only_fields": len(disputed_names),
        "partly_held_fields": len(populated_names & {f.field_name for f in rows if f.val_status in {"NEEDS_REVIEW", "CONFLICTING"}}),
        "value_rows": len(rows),
        "usable_value_rows": len(usable_rows),
        "cited_populated_fields": cited_count,
        "cited_value_rows": len(cited_rows),
        "cited_pct": round((len(cited_rows) / len(usable_rows)) * 100, 1) if usable_rows else None,
        "missing_critical_count": sum(1 for f in stored_fields if f.val_status == "MISSING_CRITICAL"),
        "missing_non_critical_count": sum(1 for f in stored_fields if f.val_status == "MISSING_NON_CRITICAL"),
        "conflicting_fields_count": sum(1 for f in stored_fields if f.val_status == "CONFLICTING"),
        "needs_review_count": sum(1 for f in stored_fields if f.val_status == "NEEDS_REVIEW"),
        "open_exceptions_count": sum(1 for e in stored_exceptions if e.resolution_status == "OPEN"),
        "local_isolated_docs_count": local_isolated_docs_count,
        "external_llm_calls_made": external_llm_calls_made,
    }


_OFFER_TYPES = {"FRESH", "OFS", "MIXED"}
_OFFER_WORDS = {"FRESH ISSUE": "FRESH", "OFFER FOR SALE": "OFS", "FRESH ISSUE AND OFFER FOR SALE": "MIXED"}


def _offer_type(words: str | None) -> str | None:
    text = " ".join((words or "").upper().split())
    return text if text in _OFFER_TYPES else _OFFER_WORDS.get(text)


def sync_offer_type_from_fields(db: Session, deal: Deal, actor_id: str = "system_extraction") -> str | None:
    """Fill an UNKNOWN case offer structure from the cited (or reviewer-overridden) issue mode.

    An analyst-chosen structure is never overwritten; only UNKNOWN is filled, and the change is
    audit-logged with the evidence it came from.
    """
    if deal.offer_type in _OFFER_TYPES:
        return None
    from app.services.financial_engine import build_effective_field_map  # local: avoid import cycle

    _by_key, by_name = build_effective_field_map(db, deal.deal_id)
    chosen = None
    for ev in by_name.get("issue_mode", []):
        if ev.val_status in {"EXTRACTED", "OVERRIDDEN"} and _offer_type(ev.value_text):
            chosen = ev
            if ev.val_status == "OVERRIDDEN":
                break
    if chosen is None:
        return None
    new_type = _offer_type(chosen.value_text)
    before = deal.offer_type
    deal.offer_type = new_type
    db.add(
        AuditEvent(
            event_id=f"evt-{uuid4().hex[:12]}",
            deal_id=deal.deal_id,
            actor_id=actor_id,
            role="SYSTEM",
            action_type="OFFER_STRUCTURE_SET_FROM_EVIDENCE",
            source_ref=chosen.field_id,
            before_json=json.dumps({"offer_type": before}),
            after_json=json.dumps({"offer_type": new_type, "issue_mode_status": chosen.val_status}),
            reason="Case offer structure filled from the cited issue mode (was not set at case creation).",
            version_tag=deal.active_ver,
        )
    )
    db.flush()
    return new_type
