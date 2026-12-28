"""Banker-facing labels for internal enum codes (IC Note / reports). Codes stay in DB, JSON and CSV."""

from __future__ import annotations

_LABELS: dict[str, str] = {
    # Clearance gate
    "BLOCKED_POLICY_FAIL": "Blocked — policy check failed",
    "BLOCKED_EXCEPTIONS_OR_MANUAL_REVIEW": "Blocked — open exceptions or manual review",
    "BLOCKED_PROVISIONAL_CLAUSES": "Blocked — policy clauses pending verification",
    "READY_WITH_CONDITIONS": "Ready for IC — with conditions",
    "READY_FOR_IC_APPROVAL": "Ready for IC approval",
    "NOT_EVALUATED": "Not evaluated",
    # Policy verdicts and stages
    "PASS": "Pass",
    "FAIL": "Fail",
    "CONDITIONAL": "Conditional",
    "MANUAL_REVIEW": "Manual review",
    "PRE_IC": "Pre-IC",
    "POST_LISTING": "Post-listing",
    # Scenarios
    "ALLOTMENT_CR": "Allotment (INR Cr)",
    "SHARES": "Shares",
    "LOTS": "Lots",
    "CONFIRMED_ZERO": "Confirmed nil",
    "NOT_APPLICABLE": "Not applicable",
    "QUANTIFIED": "Quantified",
    "UNKNOWN": "Not confirmed",
    "ACTIVE": "Active",
    "SUPERSEDED": "Superseded",
    "APPROVED": "Approved",
    "AWAITING_ASSESSMENT": "Awaiting assessment",
    # Exceptions
    "CONFLICTING_SOURCE_VALUES": "Conflicting sources",
    "MISSING_MANDATORY_FIELD": "Missing mandatory field",
    "STALE_SUPERSEDED_DATA": "Stale or superseded data",
    "MISSING_PAGES": "Possible missing pages",
    "LOW_CONFIDENCE_OR_TABLE": "Low-confidence reading",
    "POLICY_BREACH_OR_AMBIGUITY": "Policy breach or ambiguity",
    "UNSUPPORTED_CALCULATION": "Calculation does not reconcile",
    "CRITICAL": "Critical",
    "HIGH": "High",
    "MEDIUM": "Medium",
    "LOW": "Low",
    "OPEN": "Open",
    "RESOLVED": "Resolved",
    "ACKNOWLEDGED": "Acknowledged",
    # Offer structure
    "FRESH": "Fresh issue",
    "OFS": "Offer for sale",
    "MIXED": "Fresh issue + offer for sale",
    "MAINBOARD": "Mainboard",
    "SME": "SME",
}


def label(code: str | None) -> str:
    if not code:
        return "—"
    if code in _LABELS:
        return _LABELS[code]
    text = code.replace("_", " ").strip().lower()
    return text[:1].upper() + text[1:]


def with_unit(number: str, unit: str | None) -> str:
    """Render a formatted number with a banker-readable unit (INR 852.18 Cr, 14.54%, 76.17x, 21 shares).

    Display only: the unit code stays in the Number-Lock registry, workbook and JSON/CSV exports.
    """
    u = (unit or "").upper()
    if u == "INR_CRORE":
        return f"INR {number} Cr"
    if u == "INR_LAKH":
        return f"INR {number} lakh"
    if u == "INR":
        return f"INR {number}"
    if u == "PERCENT":
        return f"{number}%"
    if u in {"RATIO", "X", "TIMES"}:
        return f"{number}x"
    if u == "SHARES":
        return f"{number} shares"
    if not u or u in {"TEXT", "DATE", "VERSION"}:
        return number
    return f"{number} {label(unit).lower()}"


_ACRONYMS = frozenset({"ipo", "rhp", "pat", "eps", "ebitda", "pe", "nav", "cin", "qib", "nii", "rii", "ofs", "brlm",
                       "ev", "kpi", "ronw", "roe", "inr", "nse", "bse", "sme", "isin", "fy"})


def field_label(name: str | None) -> str:
    """"anchor_amount_inr" -> "Anchor amount INR" (mirrors the frontend's fieldLabel)."""
    if not name:
        return "—"
    text = " ".join(w.upper() if w in _ACRONYMS else w for w in name.split("_") if w)
    return text[:1].upper() + text[1:]
