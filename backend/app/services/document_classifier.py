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


_PUBLIC_KEYWORDS = (
    ("ANCHOR_LETTER", ("anchor",)),
    ("PRICE_BAND_AD", ("price band", "price_band", "jansatta", "financial express", "fe_ad")),
    ("RATING_RATIONALE", ("rating", "crisil", "icra", "care ratings", "ind-ra")),
    ("EXCHANGE_NSE_BSE", ("nse", "bse", "exchange notice", "issue info")),
    ("RHP_ADDENDUM", ("addendum", "corrigendum")),
    ("PUBLIC_SNAPSHOT", ("chittorgarh", "investorgain", "gmp", "snapshot")),
)

# Matched on letters and digits only, because OCR and web prints drop spaces ("ANCHORINVESTORALLOCATIONPRICE").
_INTERNAL_MARKERS = re.compile(
    r"capitalmarketexposure|exposure(?:summary|statement|register|limit|headroom)|existing(?:shares|exposure)|holdingsummary|"
    r"(?:available|remaining)headroom|headroom(?:available|remaining)|for(?:our)?internaluse|internaluseonly|strictlyconfidential|"
    r"issuerlimit|sanctionedlimit|(?:groupwise|sectorwise|sectorgroup)(?:exposure|tag)")
# A document that opens by calling itself confidential or an internal memo stays local, whatever public wording it quotes
# later. Only the opening counts: a public filing may discuss confidentiality or internal notes in its text.
_INTERNAL_HEADING = re.compile(
    r"^(?:strictly|private|privateand|bank)*confidential(?!ity)|not(?:for|to)external(?:circulation|distribution|use)|"
    r"(?:internal(?:treasury|credit|risk|investment|bank|office|committee|team|research)*|interoffice|treasury|creditrisk|investmentcommittee)"
    r"(?:memo|note|circular|communication|correspondence|workingpaper|positionstatement)")
# The marking may follow a logo, a bank name or an address, on the same line or the next. In capitals it is a stamp
# wherever it stands in the opening; in other lettering it must be a line's own segment or its last word.
_STAMP = re.compile(r"CONFIDENTIAL(?!ITY|INFORMATION)|INTERNALUSE")
_MARKED_SEGMENT = re.compile(
    r"(?:(?:strictly|highly|private|and|bank|company|&)\s+)*confidential(?:\s+(?:document|report|note|memo(?:randum)?|draft|copy))?|"
    r"(?:strictly\s+)?(?:internal|restricted)(?:\s+(?:use|circulation|document))?(?:\s+only)?|"
    r"internal\s+(?:\w+\s+){0,2}(?:memo(?:randum)?|note|circular)", re.I)


def _opening_marked_internal(text: str) -> bool:
    opening = re.sub(r"\b(?:non[- ]?|not )confidential\b", "", text[:600], flags=re.I)
    if _STAMP.search(re.sub(r"\s", "", opening)):
        return True
    for line in [ln.strip() for ln in opening.splitlines() if ln.strip()][:12]:
        if len(line) <= 90 and re.search(r"\bconfidential\W*$", line, re.I):
            return True
        if any(_MARKED_SEGMENT.fullmatch(part.strip(" *_[]()\"'")) for part in re.split(r"[-–—|:.,;/•·]+", line)):
            return True
    return False


_POLICY_MARKERS = re.compile(r"(?:equity|bank|treasury)?investmentpolicy|policyextract|13ppolicy")
_RATING_ACTION = re.compile(r"upgraded|downgraded|affirmed|reaffirmed|assigned|withdrawn|ratingaction")
_RATING_SUBJECT = re.compile(r"bankloan(?:facilities|rating)|detailsofinstruments|longtermrating|facilitiesrated|ratedfacilities|issuerrating")
_RATING_AGENCY = re.compile(r"crisil|icra|careratings|careedge|indiaratings|indra|acuite|brickwork|infomerics")


def _structural_type(text: str) -> tuple[str, str] | None:
    """Identify a document by its own title and layout, not by a word it happens to mention.

    Internal markers are tested first: an exposure note that quotes a rating must stay internal.
    """
    s = re.sub(r"[^a-z0-9]", "", text.lower())
    head = s[:1200]
    has = lambda *words: all(w in s for w in words)  # noqa: E731
    if _INTERNAL_MARKERS.search(s):
        return "EXPOSURE_SUMMARY", "internal_exposure_layout"
    if _POLICY_MARKERS.search(head):
        return "INVESTMENT_POLICY", "internal_policy_layout"
    if _INTERNAL_HEADING.search(s[:200]) or _opening_marked_internal(text):
        return "EXPOSURE_SUMMARY", "internal_document_heading"
    if (has("notforrelease", "publication") and re.search(r"tobelistedon|priceband|publicannouncement", s)) or (
            re.search(r"tobelistedonthe(?:mainboard|smeplatform)", s) and "readsection" not in head):
        return "PRICE_BAND_AD", "offer_advertisement_layout"
    if re.search(r"(?:addendum|corrigendum)(?:cum\w{0,12})?to(?:the)?(?:draft)?redherringprospectus", head):
        return "RHP_ADDENDUM", "addendum_title"
    if "prospectus" in head and re.search(r"readsection(?:26|32|26and32)ofthecompaniesact|corporateidentitynumber", s) and re.search(
            r"bookbuilt(?:offer|issue)|fixedpriceissue|detailsofthe(?:offer|issue)", s):
        return "RHP", "offer_document_cover"
    if "ratingrationale" in head or (_RATING_AGENCY.search(head) and _RATING_ACTION.search(s) and _RATING_SUBJECT.search(s)):
        return "RATING_RATIONALE", "rating_release_layout"
    if has("anchorinvestor") and re.search(r"allocationtoanchorinvestors|anchorinvestorallocationprice|"
                                           r"(?:finali[sz]ed|approved)(?:the)?allocation", s) and re.search(
            r"listing(?:department|operations)|deptoflisting|departmentoflisting|noticeno", s):
        return "ANCHOR_LETTER", "anchor_allocation_letter"
    if re.search(r"demandschedule|securityparameters|cumulativebiddetails", s) or (
            "marketwatch" in s and re.search(r"issueinformation|biddetails|issueperiod|issuestartdate|pricerange", s)):
        return "EXCHANGE_NSE_BSE", "exchange_issue_page"
    return None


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
    elif not lower_name.endswith(".xlsx") and (found := _structural_type((sample_text or "")[:9000])) and not (
        # A file named as an internal record stays internal whatever its text says.
        found[0] not in {"EXPOSURE_SUMMARY", "INVESTMENT_POLICY"}
        and re.search(r"exposure|headroom|holding_summary|investment_policy|policy_extract", normalized)
    ):
        inferred_type, basis = found
    else:
        basis = "filename_and_header_heuristic"
        if any(k in lower_name or k in lower_text for k in ("exposure", "headroom", "30-sep", "holding summary")):
            inferred_type = "EXPOSURE_SUMMARY"
        elif any(k in lower_name or k in lower_text for k in ("investment policy", "policy_extract", "stop-loss", "13-p policy", "policy")):
            inferred_type = "INVESTMENT_POLICY"
        # The file's own name is checked before words in its text: an advertisement also mentions anchor investors.
        elif (named := next((t for where in (lower_name, lower_text) for t, keys in _PUBLIC_KEYWORDS
                             if any(k in where for k in keys)), None)):
            inferred_type = named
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
