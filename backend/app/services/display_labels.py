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
