"""[Proposal module M4] Strict citation verification and deterministic composite confidence scoring."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CitationCheckResult:
    passed: bool
    quote_matched: bool
    value_in_quote: bool
    reason: str


def _norm(text: str) -> str:
    cleaned = text.replace("\u20b9", "rs ").replace("Rs.", "rs ").replace("₹", "rs ")
    cleaned = re.sub(r"[^a-zA-Z0-9.%/-]+", " ", cleaned).lower().strip()
    return re.sub(r"\s+", " ", cleaned)


def _norm_numeric_tokens(val: str) -> list[str]:
    no_commas = val.replace(",", "")
    nums = re.findall(r"-?\d+(?:\.\d+)?", no_commas)
    tokens: list[str] = []
    for n in nums:
        tokens.append(n)
        if "." in n:
            stripped = n.rstrip("0").rstrip(".")
            if stripped:
                tokens.append(stripped)
    return tokens


def printed_parts(field_name: str, raw_value: str | None) -> list[str]:
    """The agency and the outlook ("CARE; Stable") stand on both sides of the grade, so each is looked for by itself."""
    return raw_value.split("; ") if raw_value and field_name == "credit_rating_agency_outlook" else [raw_value or ""]


def verify_quote_and_value_on_page(
    page_text: str,
    raw_value: str | None,
    verbatim_quote: str | None,
) -> CitationCheckResult:
    """Verify that `verbatim_quote` exists on `page_text` AND contains `raw_value`."""
    if not verbatim_quote or not verbatim_quote.strip():
        return CitationCheckResult(
            passed=False,
            quote_matched=False,
            value_in_quote=False,
            reason="Missing verbatim supporting quote.",
        )
    if not raw_value or not str(raw_value).strip():
        return CitationCheckResult(
            passed=False,
            quote_matched=False,
            value_in_quote=False,
            reason="Empty raw_value cannot be cited.",
        )

    norm_page = _norm(page_text)
    norm_quote = _norm(verbatim_quote)
    quote_matched = bool(norm_quote and (norm_quote in norm_page or verbatim_quote.strip() in page_text))
    if not quote_matched and len(norm_quote) >= 24:
        # Handle slight line-wrap / OCR punctuation drift by checking token subsequence
        q_words = [w for w in norm_quote.split() if len(w) >= 2]
        if q_words:
            hits = sum(1 for w in q_words if w in norm_page)
            quote_matched = (hits / len(q_words)) >= 0.90

    if not quote_matched:
        return CitationCheckResult(
            passed=False,
            quote_matched=False,
            value_in_quote=False,
            reason="Supporting quote was not found verbatim on the cited PDF page.",
        )

    norm_val = _norm(str(raw_value))
    value_in_quote = bool(norm_val and norm_val in norm_quote)
    if not value_in_quote:
        num_tokens = _norm_numeric_tokens(str(raw_value))
        quote_no_comma = _norm(verbatim_quote.replace(",", ""))
        if num_tokens and all(tok in quote_no_comma for tok in num_tokens):
            value_in_quote = True

    if not value_in_quote:
        return CitationCheckResult(
            passed=False,
            quote_matched=True,
            value_in_quote=False,
            reason="Extracted value is not supported inside the cited quote.",
        )

    return CitationCheckResult(
        passed=True,
        quote_matched=True,
        value_in_quote=True,
        reason="Verified verbatim quote and value match on source page.",
    )


def compute_composite_confidence(
    *,
    quote_matched: bool,
    format_valid: bool,
    ocr_used: bool,
    ocr_conf: float | None,
    is_sot_primary: bool,
    table_ambiguous: bool = False,
) -> tuple[float, str]:
    """Heuristic (non-calibrated) composite confidence score for Phase 2 review routing."""
    score = 0.0
    parts: list[str] = []

    if quote_matched:
        score += 0.40
        parts.append("quote=0.40")
    if format_valid:
        score += 0.25
        parts.append("schema=0.25")

    if not ocr_used:
        score += 0.25
        parts.append("digital_text=0.25")
    else:
        conf_val = max(0.0, min(1.0, float(ocr_conf if ocr_conf is not None else 0.70)))
        ocr_contrib = round(0.25 * conf_val, 4)
        score += ocr_contrib
        parts.append(f"ocr({conf_val:.2f})={ocr_contrib:.2f}")

    if is_sot_primary:
        score += 0.10
        parts.append("sot_primary=0.10")
    else:
        score += 0.04
        parts.append("sot_cross_check=0.04")

    if table_ambiguous:
        score = max(0.0, score - 0.15)
        parts.append("table_ambiguous=-0.15")

    final_score = round(min(1.0, max(0.0, score)), 4)
    basis = (
        "heuristic_non_calibrated (" + ", ".join(parts) + "; provisional_threshold=0.85)"
    )
    return final_score, basis
