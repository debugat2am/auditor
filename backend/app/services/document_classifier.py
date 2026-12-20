"""[Proposal module M1] Document validation, sanitization, and UC2 6-tier source classification."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

ALLOWED_EXTENSIONS = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".csv", ".txt", ".xlsx", ".pptx"})
MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB safety cap per uploaded document

DOC_TYPE_TO_TIER_AND_CONF: dict[str, tuple[int, str]] = {
    "RHP": (1, "PUBLIC_FILING"),
    "RHP_ADDENDUM": (1, "PUBLIC_FILING"),
    "PRICE_BAND_AD": (2, "PUBLIC_FILING"),
    "EXCHANGE_NSE_BSE": (2, "PUBLIC_FILING"),
    "ANCHOR_LETTER": (3, "PUBLIC_FILING"),
    "RATING_RATIONALE": (2, "LICENSED_EXTERNAL"),
    "INVESTMENT_POLICY": (4, "INTERNAL_POLICY"),
    "EXPOSURE_SUMMARY": (4, "RESTRICTED_EXPOSURE"),
    "PUBLIC_SNAPSHOT": (5, "PUBLIC_FILING"),
    "SAMPLE_TEMPLATE": (6, "PUBLIC_FILING"),
}

RESTRICTED_CONFIDENTIALITY = frozenset({"INTERNAL_POLICY", "RESTRICTED_EXPOSURE"})


@dataclass(frozen=True, slots=True)
class ClassificationResult:
    doc_type: str
    source_tier: int
    confidentiality: str
    classification_basis: str


def sanitize_filename(original_name: str) -> str:
    """Strip directory traversal components and normalize unsafe characters."""
    base = Path(original_name or "uploaded_document").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    return cleaned or "uploaded_document"


def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def classify_document(
    file_name: str,
    requested_doc_type: str = "AUTO",
    requested_confidentiality: str = "AUTO",
    sample_text: str = "",
) -> ClassificationResult:
    """Classify an uploaded document into UC2 doc_type, 6-tier precedence, and sensitivity."""
    lower_name = file_name.lower()
    lower_text = (sample_text or "")[:6000].lower()
    req_type = (requested_doc_type or "AUTO").upper().strip()

    # The internal policy scan has no text layer and its filename omits "policy".
    normalized = re.sub(r"[^a-z0-9]+", "_", lower_name)
    if "equity_investments_ipo_extract" in normalized:
        inferred_type = "INVESTMENT_POLICY"
        basis = "restricted_policy_filename"
    elif lower_name.endswith(".pptx") or "capital_market_exposure" in normalized:
        inferred_type = "EXPOSURE_SUMMARY"
        basis = "restricted_exposure_input"
    elif req_type in DOC_TYPE_TO_TIER_AND_CONF:
        inferred_type = req_type
        basis = "explicit_upload_tag"
    else:
        basis = "filename_and_header_heuristic"
        if any(k in lower_name or k in lower_text for k in ("exposure", "headroom", "30-sep", "holding summary")):
            inferred_type = "EXPOSURE_SUMMARY"
        elif any(k in lower_name or k in lower_text for k in ("investment policy", "policy_extract", "stop-loss", "13-p policy", "policy")):
            inferred_type = "INVESTMENT_POLICY"
        elif any(k in lower_name or k in lower_text for k in ("anchor", "anchor allotment", "anchor book")):
            inferred_type = "ANCHOR_LETTER"
        elif any(k in lower_name or k in lower_text for k in ("price band", "price_band", "jansatta", "financial express", "fe_ad")):
            inferred_type = "PRICE_BAND_AD"
        elif any(k in lower_name or k in lower_text for k in ("rating", "crisil", "icra", "care ratings", "ind-ra")):
            inferred_type = "RATING_RATIONALE"
        elif any(k in lower_name or k in lower_text for k in ("nse", "bse", "exchange notice", "issue info")):
            inferred_type = "EXCHANGE_NSE_BSE"
        elif any(k in lower_name or k in lower_text for k in ("addendum", "corrigendum")):
            inferred_type = "RHP_ADDENDUM"
        elif any(k in lower_name or k in lower_text for k in ("chittorgarh", "investorgain", "gmp", "snapshot")):
            inferred_type = "PUBLIC_SNAPSHOT"
        elif any(k in lower_name for k in ("sample", "template")) or lower_name.endswith(".xlsx"):
            inferred_type = "SAMPLE_TEMPLATE"
        else:
            inferred_type = "RHP"

    tier, default_conf = DOC_TYPE_TO_TIER_AND_CONF[inferred_type]
    req_conf = (requested_confidentiality or "AUTO").upper().strip()
    if req_conf in {"PUBLIC_FILING", "LICENSED_EXTERNAL", "INTERNAL_POLICY", "RESTRICTED_EXPOSURE"}:
        # Strict safeguard: internal doc types can never be downgraded to external/public
        if inferred_type in {"INVESTMENT_POLICY", "EXPOSURE_SUMMARY"} and req_conf not in RESTRICTED_CONFIDENTIALITY:
            final_conf = default_conf
        else:
            final_conf = req_conf
    else:
        final_conf = default_conf

    return ClassificationResult(
        doc_type=inferred_type,
        source_tier=tier,
        confidentiality=final_conf,
        classification_basis=basis,
    )
