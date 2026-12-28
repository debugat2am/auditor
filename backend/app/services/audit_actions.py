"""Shared classification of audit actions.

Export freshness is fail-closed: any audit event after a pack was generated marks it stale
unless the action is listed here as unable to change what the pack contains. A new action
type therefore marks packs stale until someone decides otherwise.
"""

from __future__ import annotations

import json

from app.db.models import AuditEvent

# Actions that cannot change the inputs, verdicts, exceptions or decisions an export pack carries.
EXPORT_NEUTRAL_ACTIONS = frozenset({
    "EXPORT_BUNDLE_GENERATED",            # the export itself
    "EXCEL_PARITY_VERIFIED",              # written while the pack is built
    "IC_NOTE_DOCX_PDF_SYNCED",            # written while the pack is built
    "DUPLICATE_DOCUMENT_REJECTED",        # upload refused; nothing stored
    "REVIEW_COMMENT_ADDED",               # comments are not part of the pack
    "LOCAL_ISOLATED_EXTRACTION",          # paired with EXTRACTION_RUN_COMPLETED, which is not neutral
    "EXTRACTION_EXCEPTIONS_RECOUNTED",    # counts after a run or reassessment that is itself recorded
    "NARRATIVE_DRAFTED",                  # an unreviewed draft is never exported
    "RE_OCR_RUN",                         # proposes a reading; the field changes only by override
    "VISION_FALLBACK_USED",
    "VISION_FALLBACK_REFUSED",
    "VISION_FALLBACK_NOT_CONFIGURED",
})


def changes_export_content(event: AuditEvent) -> bool:
    """True when an event recorded after an export could make that export out of date."""
    if event.action_type in EXPORT_NEUTRAL_ACTIONS:
        return False
    if event.action_type == "POLICY_RE_EVALUATED":
        # A re-run that changed no verdict and kept the strict setting leaves the pack accurate.
        try:
            before = json.loads(event.before_json or "{}")
            after = json.loads(event.after_json or "{}")
        except ValueError:
            return True
        if "changed" not in after:
            return True  # outcome not recorded: assume it mattered
        return bool(after.get("changed")) or before.get("strict_clause_verification") != after.get(
            "strict_clause_verification"
        )
    return True
