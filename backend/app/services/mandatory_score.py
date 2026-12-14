"""Field-level offline evaluation. Source availability requires an explicit review."""

from dataclasses import dataclass
from collections.abc import Iterable, Mapping

from app.db.models import ExtractedField
from app.services.config_loader import get_field_catalog


@dataclass(frozen=True)
class FieldReview:
    status: str  # MATCH, MISMATCH, ABSENT, NOT_APPLICABLE or DERIVED_ONLY
    evidence: str


def score_mandatory(fields: Iterable[ExtractedField], review: Mapping[str, FieldReview]) -> dict:
    """Score a complete reviewed catalog, counting each series once.

    MATCH requires the reviewer to check all expected values and periods.
    Never infer an exclusion from a missing prediction. Report unsupported
    predictions separately, even when the expected value is unavailable.
    """
    mandatory = {s.name for s in get_field_catalog() if s.mandatory}
    if mandatory != review.keys():
        raise ValueError(f"Review differs from mandatory catalog: {sorted(mandatory ^ review.keys())}")
    predictions = {name: [] for name in mandatory}
    for field in fields:
        if field.field_name in predictions:
            predictions[field.field_name].append(field)
    misses, excluded, unsupported = [], [], []
    for name, item in sorted(review.items()):
        rows = predictions[name]
        if not item.evidence.strip():
            raise ValueError(f"Missing review evidence for {name}")
        if item.status in {"ABSENT", "NOT_APPLICABLE", "DERIVED_ONLY"}:
            excluded.append(name)
            if any(r.raw_value is not None or r.norm_dec is not None for r in rows):
                unsupported.append(name)
        elif item.status in {"MATCH", "MISMATCH"}:
            if item.status == "MISMATCH" or not rows or not all(
                r.val_status == "EXTRACTED" and r.raw_value and r.doc_id
                and r.pdf_page_index and r.verbatim_quote for r in rows
            ):
                misses.append(name)
        else:
            raise ValueError(f"Invalid review status for {name}")
    eligible = len(mandatory) - len(excluded)
    correct = eligible - len(misses)
    return dict(correct=correct, eligible=eligible, misses=misses, excluded=excluded,
                unsupported=unsupported, accuracy_pct=100 * correct / eligible if eligible else None)
