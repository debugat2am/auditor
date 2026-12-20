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
import re
import time
from pathlib import Path
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.services.filing_disclosures import ProspectusDisclosures, basic_cap_multiple, exchange_status
from app.services.applicability import ApplicabilityScanner
from app.services.filing_terms import peer_terms, terms
from app.services.financial_engine import ACCOUNTING_NUMBER, parse_decimal_safe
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
from app.services.citation_validator import (
    compute_composite_confidence,
    verify_quote_and_value_on_page,
)
from app.services.config_loader import (
    get_domain_to_sot_route,
    get_field_catalog,
    load_field_catalog_raw,
)
from app.services.conflict_detector import (
    INDICATIVE_DOC_TYPES,
    CandidateObservation,
    detect_stale_and_cutoff_docs,
    is_sot_primary_for_field,
    reconcile_candidates,
)
from app.services.document_classifier import RESTRICTED_CONFIDENTIALITY
from app.services.llm_adapter import LLMRequest, get_llm_adapter
from app.services.page_indexer import create_citation_crop
from app.services.restated_table_parser import (
    detect_unit,
    lines_from_pdf_page,
    lines_from_text,
    parse_financial_tables,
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


def _extract_from_tables(
    tables: list[list[list[str]]],
    doc: DocumentRecord,
    page: DocumentPage,
    page_text: str,
    spec_map: dict[str, Any],
    section_ref: str,
    page_basis: str,
    page_period: str,
) -> list[CandidateObservation]:
    """Extract cited observations from structured multi-column tables (`pdfplumber`)."""
    observations: list[CandidateObservation] = []
    for tbl in tables:
        if len(tbl) < 2:
            continue
        header = [c.strip() for c in tbl[0]]
        period_cols: list[tuple[int, str]] = []
        for idx, cell in enumerate(header[1:], start=1):
            pm = re.search(r"(9MFY\d{2}|6MFY\d{2}|Q[1-4]FY\d{2}|FY\d{2,4})", cell, re.IGNORECASE)
            if pm:
                period_cols.append((idx, pm.group(1).upper()))

        for row in tbl[1:]:
            if not row or not row[0].strip():
                continue
            label = row[0].strip()
            matched_field: tuple[str, str] | None = None
            for fname, patterns, kind in LABEL_PATTERNS:
                if any(re.search(pat, label, re.IGNORECASE) for pat in patterns):
                    matched_field = (fname, kind)
                    break
            if not matched_field:
                continue

            fname, kind = matched_field
            spec = spec_map.get(fname)
            if spec is None:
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
) -> list[CandidateObservation]:
    """Multi-period restated statements / Basis-for-Offer-Price tables (unruled, wrapped headers)."""
    if not page_text or page.ocr_used and pdf_handle is None:
        return []
    try:
        if pdf_handle is not None and not page.ocr_used:
            lines = lines_from_pdf_page(pdf_handle.load_page(page.pdf_page_index - 1))
        else:
            lines = lines_from_text(page_text)
        parsed = parse_financial_tables(lines, page_text)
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
            )
        )
    return observations


def _filing_terms(doc, page, text, specs, section, tables, disclosures, anchor_state=None):
    observations = [(name, raw, quote, norm, "IPO_OFFER") for name, raw, quote, norm in terms(doc.doc_type, text)]
    if doc.doc_type in {"RHP", "RHP_ADDENDUM"}:
        observations.extend(peer_terms(text))
        observations.extend(disclosures.scan(text, page.pdf_page_index))
    if doc.doc_type == "EXCHANGE_NSE_BSE":
        observations.extend(exchange_status(text))
    if doc.doc_type == "PRICE_BAND_AD":
        observations.extend(basic_cap_multiple(text))
    if doc.doc_type == "ANCHOR_LETTER":
        # The allocation table runs across pages without repeating its header; follow it by its serial numbers
        # until its Total row, and never read the later mutual-fund or insurer sub-tables as allocations.
        state = anchor_state if anchor_state is not None else {}
        for table in tables:
            header = " ".join(" ".join(c or "" for c in row) for row in table[:10]).lower()
            if "name of the anchor investor" in header and "scheme" not in header:
                state.update(open=True, last=0)
            elif "name of" in header or not state.get("open"):
                state["open"] = False
                continue
            for row in table:
                row = [c or "" for c in row]
                if any(c.strip().lower() == "total" for c in row):
                    state["open"] = False
                    break
                if len(row) < 4 or not re.fullmatch(r"\d+\.?", row[0]) or not re.fullmatch(r"[\d,]+", row[2]):
                    continue
                if int(row[0].rstrip(".")) != state.get("last", 0) + 1:
                    state["open"] = False
                    break
                state["last"] = int(row[0].rstrip("."))
                key = "ALLOCATION_" + row[0].rstrip(".").zfill(4)
                quote = " | ".join(row)
                observations.extend([
                    ("anchor_investor_names", row[1], quote, None, key),
                    ("anchor_per_investor_shares", row[2], quote, row[2].replace(",", ""), key),
                ])
    for name, raw, quote, norm, period in observations:
        spec = specs.get(name)
        if not spec or not verify_quote_and_value_on_page(text, raw, quote).passed:
            continue
        primary = is_sot_primary_for_field(name, spec.domain, doc.doc_type)
        confidence, basis = compute_composite_confidence(
            quote_matched=True, format_valid=True, ocr_used=page.ocr_used,
            ocr_conf=page.ocr_conf, is_sot_primary=primary,
        )
        crop, bbox = create_citation_crop(doc.deal_id, doc, page, raw[:48], f"{name}_{period}")
        raw_unit = "INR" if name == "anchor_amount_inr" else spec.unit
        if name == "contingent_liabilities_cr" and "million" in quote.lower():
            raw_unit = "INR_MILLION"
        yield CandidateObservation(
            field_name=name, domain=spec.domain, sot_domain=get_domain_to_sot_route(spec.domain),
            is_mandatory=spec.mandatory, missing_severity=spec.severity, doc_id=doc.doc_id,
            doc_name=doc.file_name, doc_type=doc.doc_type, source_tier=doc.source_tier,
            confidentiality=doc.confidentiality, page_id=page.page_id, pdf_page_index=page.pdf_page_index,
            printed_page_label=page.printed_page_label, section_ref=section, raw_value=raw,
            raw_unit=raw_unit,
            norm_dec=norm, norm_unit=spec.unit, period=period, acct_basis="NOT_APPLICABLE",
            verbatim_quote=quote, extraction_method="FILING_TERMS", confidence=confidence,
            confidence_basis=basis, crop_uri=crop, bbox_json=json.dumps(bbox) if bbox else None,
        )


def _valid_label_value(c):
    invalid = {
        "issuer_legal_name": r"competition\s*\d|peer\s*\d|industry average",
        "brlm_names": r"telephone|e-mail|contact person|name and logo|registrar to|bid/offer",
        "anchor_investor_names": r"allocation price|per equity|shares allocated|% of|bid/offer|opens on|closes on|bidding date",
    }
    if c.field_name == "anchor_investor_names" and c.doc_type not in {"ANCHOR_LETTER", "EXCHANGE_NSE_BSE"}:
        return False
    if c.field_name in invalid and re.search(invalid[c.field_name], c.raw_value or "", re.I):
        return False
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
) -> None:
    """Parse RESTRICTED_EXPOSURE spreadsheets/texts strictly locally into `exposure_snapshots`."""
    kv: dict[str, str] = {}
    for tbl in tables:
        if len(tbl) >= 2:
            # Handle header row + values row (CSV table) or 2-col key/val table
            if len(tbl[0]) >= 3 and "as_of_date" in [c.lower() for c in tbl[0]]:
                headers = [c.strip().lower() for c in tbl[0]]
                row = tbl[1]
                for idx, h in enumerate(headers):
                    if idx < len(row):
                        kv[h] = row[idx].strip()
            else:
                for row in tbl:
                    if len(row) >= 2:
                        kv[row[0].strip().lower()] = row[1].strip()

    for line in page_text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            kv.setdefault(k.strip().lower(), v.strip())

    kv = {key: value for key, value in kv.items() if value and value.strip()}
    scoped = {key: kv[key] for key in (
        "previous_audited_net_worth_cr", "application_cr", "outstanding_subscriptions_cr",
        "eligible_float_shares", "tech_led", "track_record_years", "subscription_segment",
        "industry_allotment_cr", "group_allotment_cr",
    ) if key in kv}
    # A slide of regulatory percentages cannot establish rupee balances or a snapshot date.
    if doc.file_name.lower().endswith(".pptx") and not scoped and not any(
        kv.get(key) for key in ("existing_shares", "existing_exposure_cr", "issuer_limit_cr", "annual_limit_cr", "overall_limit_cr")
    ):
        return
    as_of = kv.get("as_of_date") or doc.version_dt or deal.appraisal_as_of_date
    sector = kv.get("sector_group_tag") or kv.get("sector") or "UNSPECIFIED"

    db.add(
        ExposureSnapshot(
            snapshot_id=f"exp-{uuid4().hex[:10]}",
            deal_id=deal.deal_id,
            as_of_date=as_of[:64],
            sector_group_tag=sector[:128],
            policy_inputs_json=json.dumps(scoped),
            existing_shares=kv.get("existing_shares"),
            existing_exposure_cr=kv.get("existing_exposure_cr"),
            issuer_limit_cr=kv.get("issuer_limit_cr"),
            annual_limit_cr=kv.get("annual_limit_cr"),
            overall_limit_cr=kv.get("overall_limit_cr"),
            source_doc_id=doc.doc_id,
        )
    )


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
        resp = adapter.generate(req)
        calls += 1
        try:
            items = json.loads(resp.text)
            if not isinstance(items, list):
                continue
        except Exception:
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
                    raw_unit=str(item.get("raw_unit") or spec.unit),
                    norm_dec=None,
                    norm_unit=str(item.get("raw_unit") or spec.unit),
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
    if doc_ids:
        stmt = stmt.where(DocumentRecord.doc_id.in_(doc_ids))
    active_docs = list(db.execute(stmt.order_by(DocumentRecord.source_tier.asc())).scalars().all())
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
        scope_domains="ALL",
    )
    db.add(run_row)
    db.flush()

    all_candidates: list[CandidateObservation] = []
    doc_section_indexes: dict[str, dict[str, Any]] = {}
    local_only_docs: list[str] = []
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
        try:
            for page, page_text in pages_with_text:
                tables = json.loads(page.tables_json) if page.tables_json else []

                if doc.doc_type == "EXPOSURE_SUMMARY":
                    _ingest_local_exposure_snapshot(db, deal, doc, tables, page_text)

                sec_ref, p_basis, p_period = _detect_page_context(page_text)
                chapter_key = section_idx.chapter_of(page.pdf_page_index)
                if chapter_key and section_idx.is_reliable:
                    sec_ref = next(
                        (sp.title for sp in section_idx.spans if sp.start_page <= page.pdf_page_index <= sp.end_page),
                        sec_ref,
                    )

                applicability.scan(doc, page, page_text)
                page_cands = list(_filing_terms(doc, page, page_text, spec_map, sec_ref, tables, disclosures, anchor_state))
                tbl_cands = _extract_from_tables(tables, doc, page, page_text, spec_map, sec_ref, p_basis, p_period)
                page_cands.extend(tbl_cands)

                # Real-layout restated tables (unruled, wrapped headers, units, stub periods, bases)
                fin_cands = _extract_from_financial_statements(
                    doc, page, pdf_handle, page_text, spec_map, sec_ref
                )
                page_cands.extend(fin_cands)

                line_cands = _extract_from_lines(doc, page, page_text, spec_map, sec_ref, p_basis, p_period)
                # Avoid duplicating exact same (field_name, period, doc_id) if a table already caught it cleaner
                seen_tbl = {(c.field_name, c.period, c.doc_id) for c in tbl_cands + fin_cands}
                page_cands.extend(
                    lc for lc in line_cands if (lc.field_name, lc.period, lc.doc_id) not in seen_tbl
                )

                # Domain-to-chapter scoping (no-op for short docs / unreliable indexes)
                all_candidates.extend(
                    c for c in page_cands if _valid_label_value(c) and (section_idx.allows(c.domain, page.pdf_page_index)
                    or c.extraction_method == "FILING_TERMS" and c.field_name in {
                        "pre_post_issue_share_count", "post_issue_total_shares", "pure_ofs_na_flag",
                        "object_line_items", "object_amounts_inr", "statutory_auditor", "subsidiaries",
                        "listing_exchange", "listing_date", "allotment_date", "sector_industry",
                        "contingent_liabilities_cr", "contingent_liabilities_nature",
                        # Explicit corporate governance and legal summary headings can
                        # sit outside the inferred risk chapter in a long prospectus.
                        "governance_notes", "material_litigations",
                        # Offer terms printed on the cover, in Definitions and in the issue programme; the
                        # patterns need the whole sentence, so they are not limited to the offer chapter.
                        "price_band_floor", "price_band_cap", "lot_size_shares", "fresh_issue_shares",
                        "fresh_issue_amount_cr", "bid_open_date", "bid_close_date", "ipo_segment", "brlm_names",
                        "registrar_name", "promoters_list", "issue_mode", "total_offer_shares",
                    })
                )
        finally:
            if pdf_handle is not None:
                pdf_handle.close()
        doc_section_indexes[doc.doc_id] = section_idx.to_dict()

        if use_llm_if_configured and not is_restricted:
            seen_doc = {(c.field_name, c.period) for c in all_candidates if c.doc_id == doc.doc_id}
            llm_cands, calls_made = _optional_public_llm_candidates(doc, pages_with_text, seen_doc, spec_map)
            all_candidates.extend(llm_cands)
            external_llm_calls += calls_made

    resolved_list, missing_list = reconcile_candidates(
        all_candidates,
        catalog_specs=catalog_specs,
        confidence_threshold=threshold,
        ratio_tol_pct=ratio_tol,
    )
    stale_flags = detect_stale_and_cutoff_docs(deal, active_docs)
    # Fields an offer document shows cannot exist (pure fresh issue, no anchor book possible, no issue
    # rating required) are recorded as NOT_APPLICABLE with their citation instead of MISSING.
    not_applicable = applicability.decide({
        d.selected.field_name: d.selected for d in resolved_list if d.selected is not None
    })

    stored_fields: list[ExtractedField] = list(preserved_fields)
    stored_exceptions: list[ExceptionRecord] = []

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
                    f"{sel.field_name} = {sel.raw_value}: provisional. Only source is an indicative public snapshot "
                    f"({sel.doc_name}, PDF p.{sel.pdf_page_index}); confirm against the exchange's final bid details "
                    "or a filed document."
                    if sel.doc_type in INDICATIVE_DOC_TYPES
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

    populated_names = {
        f.field_name
        for f in stored_fields
        if f.val_status not in {"MISSING_CRITICAL", "MISSING_NON_CRITICAL", "DERIVED"} and f.raw_value is not None
    }
    cited_names = {
        f.field_name
        for f in stored_fields
        if f.field_name in populated_names and f.doc_id and f.pdf_page_index and f.verbatim_quote
    }
    populated_count = len(populated_names)
    cited_count = len(cited_names)
    # Fields an offer document shows cannot exist leave the denominator; they are not counted as populated.
    not_applicable_names = {
        f.field_name for f in stored_fields if f.val_status == "NOT_APPLICABLE"
    } - populated_names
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
        "cited_populated_fields": cited_count,
        "cited_pct": round((cited_count / populated_count) * 100, 1) if populated_count else 100.0,
        "missing_critical_count": sum(1 for f in stored_fields if f.val_status == "MISSING_CRITICAL"),
        "missing_non_critical_count": sum(1 for f in stored_fields if f.val_status == "MISSING_NON_CRITICAL"),
        "conflicting_fields_count": sum(1 for f in stored_fields if f.val_status == "CONFLICTING"),
        "needs_review_count": sum(1 for f in stored_fields if f.val_status == "NEEDS_REVIEW"),
        "open_exceptions_count": sum(1 for e in stored_exceptions if e.resolution_status == "OPEN"),
        "local_isolated_docs_count": local_isolated_docs_count,
        "external_llm_calls_made": external_llm_calls_made,
    }


_OFFER_TYPES = {"FRESH", "OFS", "MIXED"}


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
        if ev.val_status in {"EXTRACTED", "OVERRIDDEN"} and (ev.value_text or "").strip().upper() in _OFFER_TYPES:
            chosen = ev
            if ev.val_status == "OVERRIDDEN":
                break
    if chosen is None:
        return None
    new_type = chosen.value_text.strip().upper()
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
