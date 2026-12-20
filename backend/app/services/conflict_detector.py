"""[Proposal module M5] UC2 6-Tier + Field-SOT conflict detector, missing-field marker, and freshness checker."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from rapidfuzz import fuzz

from app.db.models import Deal, DocumentRecord
from app.services.config_loader import CatalogFieldSpec, get_domain_to_sot_route


@dataclass(slots=True)
class CandidateObservation:
    field_name: str
    domain: str
    sot_domain: str
    is_mandatory: bool
    missing_severity: str
    doc_id: str
    doc_name: str
    doc_type: str
    source_tier: int
    confidentiality: str
    page_id: str
    pdf_page_index: int
    printed_page_label: str | None
    section_ref: str | None
    raw_value: str
    raw_unit: str
    norm_dec: str | None
    norm_unit: str
    period: str
    acct_basis: str
    verbatim_quote: str
    extraction_method: str
    confidence: float
    confidence_basis: str
    crop_uri: str | None = None
    bbox_json: str | None = None
    # Same-value readings folded into this one (e.g. a basis-less summary table repeating the
    # restated consolidated figure). Kept as evidence; never counted as separate field rows.
    corroborating: list[dict[str, Any]] = field(default_factory=list)

    def to_reference(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "doc_name": self.doc_name,
            "page_id": self.page_id,
            "pdf_page_index": self.pdf_page_index,
            "printed_page_label": self.printed_page_label,
            "section_ref": self.section_ref,
            "acct_basis": self.acct_basis,
            "raw_value": self.raw_value,
            "norm_dec": self.norm_dec,
            "verbatim_quote": self.verbatim_quote,
            "extraction_method": self.extraction_method,
        }

    def to_candidate_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "doc_name": self.doc_name,
            "doc_type": self.doc_type,
            "source_tier": self.source_tier,
            "pdf_page_index": self.pdf_page_index,
            "printed_page_label": self.printed_page_label,
            "raw_value": self.raw_value,
            "raw_unit": self.raw_unit,
            "norm_dec": self.norm_dec,
            "norm_unit": self.norm_unit,
            "period": self.period,
            "acct_basis": self.acct_basis,
            "verbatim_quote": self.verbatim_quote,
            "extraction_method": self.extraction_method,
            "confidence": self.confidence,
            "crop_uri": self.crop_uri,
        }


@dataclass(slots=True)
class ResolvedFieldDecision:
    selected: CandidateObservation | None
    spec: CatalogFieldSpec | None
    val_status: str
    conflicting_candidates: list[CandidateObservation] = field(default_factory=list)
    conflict_detail: str = ""


@dataclass(slots=True)
class StaleFlag:
    doc_id: str
    doc_name: str
    severity: str
    detail: str


_EXACT_UNITS = frozenset({"SHARES", "INTEGER", "ENUM", "DATE", "BOOLEAN"})


def _parse_dec(val: str | None) -> Decimal | None:
    if not val:
        return None
    try:
        return Decimal(str(val))
    except InvalidOperation:
        return None


def _norm_cmp_text(val: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-zA-Z0-9.%/-]+", " ", val)).strip().lower()


# Tier-5 sources the SOT matrix labels "indicative": never final on their own.
INDICATIVE_DOC_TYPES = frozenset({"PUBLIC_SNAPSHOT"})


def is_sot_primary_for_field(field_name: str, domain: str, doc_type: str) -> bool:
    """Return True if `doc_type` matches the primary Field-SOT route in `sot_matrix.yaml`."""
    if field_name in {"price_band_floor", "price_band_cap", "lot_size_shares", "bid_open_date", "bid_close_date"}:
        return doc_type in {"PRICE_BAND_AD", "EXCHANGE_NSE_BSE"}
    if domain == "anchor_book":
        return doc_type in {"ANCHOR_LETTER", "EXCHANGE_NSE_BSE"}
    if field_name in {"credit_rating_grade", "credit_rating_agency_outlook"}:
        return doc_type in {"RATING_RATIONALE", "RHP", "RHP_ADDENDUM"}
    if domain == "market_liquidity":
        return doc_type in {"EXCHANGE_NSE_BSE", "PUBLIC_SNAPSHOT"}
    return doc_type in {"RHP", "RHP_ADDENDUM"}


def sot_rank_tuple(cand: CandidateObservation) -> tuple[int, int, float]:
    """Lower tuple wins under Field-SOT + 6-tier precedence."""
    primary_penalty = 0 if is_sot_primary_for_field(cand.field_name, cand.domain, cand.doc_type) else 1
    addendum_bonus = 0 if cand.doc_type == "RHP_ADDENDUM" else 1
    return (primary_penalty, cand.source_tier * 10 + addendum_bonus, -cand.confidence)


def check_pair_conflict(
    a: CandidateObservation,
    b: CandidateObservation,
    ratio_tol_pct: Decimal = Decimal("0.05"),
) -> tuple[bool, str]:
    """Compare two comparable candidates strictly without silent resolution."""
    # Never treat a Tier-6 template or indicative-only GMP vs official exchange blindly as same unit
    dec_a = _parse_dec(a.norm_dec)
    dec_b = _parse_dec(b.norm_dec)

    if dec_a is not None and dec_b is not None:
        if a.norm_unit in _EXACT_UNITS or b.norm_unit in _EXACT_UNITS or a.field_name in {
            "price_band_floor",
            "price_band_cap",
            "face_value_per_share",
            "anchor_issue_price",
            "total_offer_shares",
            "fresh_issue_shares",
            "ofs_shares",
            "post_issue_total_shares",
            "lot_size_shares",
        }:
            if dec_a != dec_b:
                return (
                    True,
                    f"Exact divergence ({a.norm_unit}): {a.doc_type}='{dec_a}' vs {b.doc_type}='{dec_b}'",
                )
            return False, ""

        # Derived metrics/ratios/crore financials use configurable tolerance (default 0.05%)
        if dec_a == 0 and dec_b == 0:
            return False, ""
        denom = max(abs(dec_a), abs(dec_b), Decimal("1e-9"))
        diff_pct = (abs(dec_a - dec_b) / denom) * Decimal("100")
        if diff_pct > ratio_tol_pct:
            return (
                True,
                f"Numeric divergence ({diff_pct:.3f}% > {ratio_tol_pct}% tol): {a.doc_type}={dec_a} vs {b.doc_type}={dec_b}",
            )
        return False, ""

    # Calendar dates compare as dates, whatever the printed format.
    da, db = _date_key(a.raw_value), _date_key(b.raw_value)
    if da and db:
        if da != db:
            return True, f"Date divergence: {a.doc_type}='{a.raw_value}' vs {b.doc_type}='{b.raw_value}'"
        return False, ""

    # Text comparison
    ta = _norm_cmp_text(a.raw_value)
    tb = _norm_cmp_text(b.raw_value)
    if not ta or not tb or ta == tb:
        return False, ""
    if ta in tb or tb in ta:
        return False, ""
    sim = fuzz.token_set_ratio(ta, tb)
    if sim < 88:
        return (
            True,
            f"Text divergence ({a.doc_type}='{a.raw_value}' vs {b.doc_type}='{b.raw_value}', sim={sim:.0f}%)",
        )
    return False, ""


def detect_stale_and_cutoff_docs(
    deal: Deal,
    active_docs: list[DocumentRecord],
) -> list[StaleFlag]:
    """Detect exposure cut-off gaps or post-cutoff filings relative to `appraisal_as_of_date`."""
    flags: list[StaleFlag] = []
    try:
        cutoff = date.fromisoformat(deal.appraisal_as_of_date[:10])
    except ValueError:
        return flags

    for doc in active_docs:
        raw_dt = (doc.version_dt or doc.retrieval_ts or "").strip()[:10]
        if not raw_dt:
            if doc.doc_type in {"EXPOSURE_SUMMARY", "PUBLIC_SNAPSHOT"}:
                flags.append(
                    StaleFlag(
                        doc_id=doc.doc_id,
                        doc_name=doc.file_name,
                        severity="HIGH",
                        detail=(
                            f"{doc.doc_type} '{doc.file_name}' lacks an observation/version date "
                            f"to align with deal appraisal_as_of_date ({cutoff.isoformat()})."
                        ),
                    )
                )
            continue
        try:
            doc_dt = date.fromisoformat(raw_dt)
        except ValueError:
            continue

        if doc.doc_type == "EXPOSURE_SUMMARY" and doc_dt < cutoff:
            gap_days = (cutoff - doc_dt).days
            flags.append(
                StaleFlag(
                    doc_id=doc.doc_id,
                    doc_name=doc.file_name,
                    severity="HIGH",
                    detail=(
                        f"{doc.doc_type} '{doc.file_name}' dated {doc_dt.isoformat()} precedes "
                        f"deal appraisal_as_of_date {cutoff.isoformat()} by {gap_days} days; "
                        "post-cutoff exposure movements require reviewer sign-off."
                    ),
                )
            )
        elif doc.doc_type == "RATING_RATIONALE" and (cutoff - doc_dt).days > 365:
            flags.append(
                StaleFlag(
                    doc_id=doc.doc_id,
                    doc_name=doc.file_name,
                    severity="MEDIUM",
                    detail=(
                        f"{doc.doc_type} '{doc.file_name}' dated {doc_dt.isoformat()} is over 12 months older than "
                        f"deal appraisal_as_of_date {cutoff.isoformat()}; verify active rating validity."
                    ),
                )
            )
        elif doc_dt > cutoff:
            flags.append(
                StaleFlag(
                    doc_id=doc.doc_id,
                    doc_name=doc.file_name,
                    severity="HIGH",
                    detail=(
                        f"{doc.doc_type} '{doc.file_name}' dated {doc_dt.isoformat()} is AFTER "
                        f"deal appraisal_as_of_date {cutoff.isoformat()} (post-cutoff excluded unless cutoff advanced)."
                    ),
                )
            )
    return flags


_STATED_BASES = {"CONSOLIDATED", "STANDALONE"}


_MONTHS3 = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _date_key(raw: str) -> str | None:
    """'December 16, 2026', 'Dec 16, 2026', '16-Dec-2026' and '16 December 2026' are one calendar date."""
    t = " ".join(str(raw or "").split())
    m = re.fullmatch(r"(?:[A-Za-z]+,? )?([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})", t)
    if m:
        mon, day, year = m[1], m[2], m[3]
    elif m := re.fullmatch(r"(\d{1,2})[- ]([A-Za-z]{3,9})\.?[- ,]+(\d{4})", t):
        day, mon, year = m[1], m[2], m[3]
    else:
        return None
    month = _MONTHS3.get(mon[:3].lower())
    return f"DT:{year}-{month:02d}-{int(day):02d}" if month else None


def _value_key(cand: CandidateObservation) -> str:
    if (date := _date_key(cand.raw_value)) is not None:
        return date
    if cand.norm_dec is not None:
        try:
            return f"D:{Decimal(str(cand.norm_dec)).normalize()}"
        except (InvalidOperation, ValueError):
            pass
    return "T:" + " ".join(str(cand.raw_value or "").split()).lower()


def _ref_key(ref: dict[str, Any]) -> tuple:
    """One reference per document page, basis and value ("2,301.30" and "2301.30" are the same reading)."""
    value = _date_key(ref.get("raw_value")) or " ".join(str(ref.get("raw_value") or "").split()).lower()
    if ref.get("norm_dec") is not None:
        try:
            value = f"D:{Decimal(str(ref['norm_dec'])).normalize()}"
        except (InvalidOperation, ValueError):
            pass
    return (ref.get("doc_id"), ref.get("pdf_page_index"), ref.get("acct_basis"), value)


def add_corroboration(target: CandidateObservation, refs: list[dict[str, Any]]) -> None:
    """Attach references to `target`, skipping duplicates and the target's own citation."""
    seen = {_ref_key(r) for r in target.corroborating} | {_ref_key(target.to_reference())}
    for ref in refs:
        key = _ref_key(ref)
        if key not in seen:
            seen.add(key)
            target.corroborating.append(ref)


def collapse_basis_duplicates(candidates: list[CandidateObservation]) -> list[CandidateObservation]:
    """Fold a basis-less (NOT_APPLICABLE) reading that repeats a stated-basis reading of the same value.

    Long RHPs print the same figure in a summary table without a basis label and in the restated
    consolidated statements. Keeping both produced two identical rows (FY26 · CONSOLIDATED and
    FY26 · NOT_APPLICABLE). The basis-less reading is not discarded: it is attached to the
    stated-basis reading as a corroborating reference (document, page, quote, basis). A basis-less
    reading with a *different* value stays a separate row: that is a real ambiguity a reviewer must
    see, never silently resolved.
    """
    stated: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    for c in candidates:
        if c.acct_basis in _STATED_BASES:
            stated.setdefault((c.field_name, c.period, _value_key(c)), []).append(c)
    # Each same-value stated reading receives the reference, so whichever one is selected carries it.
    kept: list[CandidateObservation] = []
    for c in candidates:
        targets = stated.get((c.field_name, c.period, _value_key(c))) if c.acct_basis == "NOT_APPLICABLE" else None
        if targets:
            for t in targets:
                add_corroboration(t, [c.to_reference(), *c.corroborating])
        else:
            kept.append(c)
    return kept


def reconcile_candidates(
    candidates: list[CandidateObservation],
    catalog_specs: list[CatalogFieldSpec],
    confidence_threshold: float,
    ratio_tol_pct: Decimal,
) -> tuple[list[ResolvedFieldDecision], list[ResolvedFieldDecision]]:
    """Resolve non-conflicting multi-doc observations & emit explicit missing/conflict records."""
    spec_by_name = {s.name: s for s in catalog_specs}

    candidates = collapse_basis_duplicates(candidates)

    # Group candidates by (field_name, period, acct_basis) so multi-period KPIs don't conflict with each other
    grouped: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    for cand in candidates:
        key = (cand.field_name, cand.period, cand.acct_basis)
        grouped.setdefault(key, []).append(cand)

    # Also detect cross-basis same-period warnings cleanly by collapsing or keeping separate records
    decisions: list[ResolvedFieldDecision] = []
    covered_catalog_fields: set[str] = set()

    for (field_name, _period, _basis), group in sorted(grouped.items()):
        covered_catalog_fields.add(field_name)
        spec = spec_by_name.get(field_name)

        # Pick highest SOT candidate as anchor for presentation, NEVER discarding others
        ranked = sorted(group, key=sot_rank_tuple)
        top = ranked[0]

        conflicts: list[CandidateObservation] = []
        conflict_notes: list[str] = []
        # Deduplicate per doc_id: take highest confidence observation from each document
        best_per_doc: dict[str, CandidateObservation] = {}
        for item in ranked:
            if item.doc_id not in best_per_doc or item.confidence > best_per_doc[item.doc_id].confidence:
                best_per_doc[item.doc_id] = item
        unique_doc_cands = sorted(best_per_doc.values(), key=sot_rank_tuple)

        if len(unique_doc_cands) > 1:
            anchor = unique_doc_cands[0]
            for other in unique_doc_cands[1:]:
                is_conf, reason = check_pair_conflict(anchor, other, ratio_tol_pct=ratio_tol_pct)
                if is_conf:
                    if anchor not in conflicts:
                        conflicts.append(anchor)
                    conflicts.append(other)
                    conflict_notes.append(reason)

        if conflicts:
            decisions.append(
                ResolvedFieldDecision(
                    selected=top,
                    spec=spec,
                    val_status="CONFLICTING",
                    conflicting_candidates=conflicts,
                    conflict_detail="; ".join(conflict_notes),
                )
            )
        else:
            # Other documents that agree (for example the exchange anchor notice and the issuer's anchor letter)
            # stay visible as corroborating evidence instead of being dropped.
            add_corroboration(top, [o.to_reference() for o in unique_doc_cands if o.doc_id != top.doc_id])
            # A value whose best source is an indicative public snapshot (tier 5, e.g. a news article) is
            # provisional: it stays usable but is flagged for a reviewer until an exchange or filing confirms it.
            val_status = (
                "EXTRACTED"
                if top.confidence >= confidence_threshold and top.doc_type not in INDICATIVE_DOC_TYPES
                else "NEEDS_REVIEW"
            )
            decisions.append(
                ResolvedFieldDecision(
                    selected=top,
                    spec=spec,
                    val_status=val_status,
                )
            )

    missing_decisions: list[ResolvedFieldDecision] = []
    for spec in catalog_specs:
        if spec.name in covered_catalog_fields:
            continue
        missing_status = "MISSING_CRITICAL" if spec.severity == "CRITICAL" else "MISSING_NON_CRITICAL"
        missing_decisions.append(
            ResolvedFieldDecision(
                selected=None,
                spec=spec,
                val_status=missing_status,
            )
        )

    return decisions, missing_decisions
