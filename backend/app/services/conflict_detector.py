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
from app.services.filing_layouts import agency_and_outlook
from app.services.rating_text import canonical_rating, rating_disagreement


# A reading that only a reviewer can turn into a value, whatever confidence threshold the run uses.
SUGGESTION = "FILING_TERMS_SUGGESTION"
# Added to the method of a year's figure whose basis the offer document does not give for that year, when only another
# document prints it and does not show that it belongs to one comparable series.
OTHER_SERIES = "_OTHER_SERIES"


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
    # 0 for the restated statement itself (or the issuer's own "Net worth" line), 1 for any other table,
    # 2 for an "Adjusted" figure, which only counts when no plain one is printed, 3 when its owner is unclear.
    authority: int = 1
    # The basis comes from the document as a whole, not from this table.
    basis_inferred: bool = False
    # The basis comes from the source note under this table, not from its title or headings.
    basis_noted: bool = False
    # Why a reviewer must confirm this reading, whatever its confidence.
    review_reason: str = ""
    # What the held reading still needs (filing_layouts.Held).
    held: Any = None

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


def sot_rank_tuple(cand: CandidateObservation) -> tuple[int, int, int, float]:
    """Lower tuple wins under Field-SOT + 6-tier precedence."""
    primary_penalty = 0 if is_sot_primary_for_field(cand.field_name, cand.domain, cand.doc_type) else 1
    addendum_bonus = 0 if cand.doc_type == "RHP_ADDENDUM" else 1
    return (primary_penalty, cand.source_tier * 10 + addendum_bonus, cand.authority, -cand.confidence)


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

    ra, rb = a.raw_value, b.raw_value
    if a.field_name in {"credit_rating_grade", "credit_rating_agency_outlook"}:
        if part := rating_disagreement(ra, rb):
            return True, f"Rating {part} divergence: {a.doc_type}='{ra}' vs {b.doc_type}='{rb}'"
        ra, rb = canonical_rating(ra), canonical_rating(rb)

    if a.field_name == "rating_scope" and rated_scope(ra) == rated_scope(rb):
        return False, ""

    # Text comparison
    ta = _norm_cmp_text(ra)
    tb = _norm_cmp_text(rb)
    if not ta or not tb or ta == tb:
        return False, ""
    if ta in tb or tb in ta:
        return False, ""
    if a.field_name == "registered_office":
        # OCR runs words together and reads "001" as "OOl"; the address is the same one.
        sa, sb = (re.sub(r"[^a-z0-9]", "", x).translate(str.maketrans("oli", "011")) for x in (ta, tb))
        if fuzz.ratio(sa, sb) >= 90:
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
    balance_dates: dict[str, str] | None = None,
) -> list[StaleFlag]:
    """Detect exposure cut-off gaps or post-cutoff filings relative to `appraisal_as_of_date`.

    `balance_dates` gives the date each exposure file states for its balances, empty if it states none. It replaces the document date.
    """
    flags: list[StaleFlag] = []
    try:
        cutoff = date.fromisoformat(deal.appraisal_as_of_date[:10])
    except ValueError:
        return flags

    for doc in active_docs:
        raw_dt = (balance_dates or {}).get(doc.doc_id, doc.version_dt or doc.retrieval_ts or "").strip()[:10]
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
    see, never silently resolved. A reading whose basis comes from the note under its table is folded in the same way
    into a reading of that basis from a titled statement.
    """
    stated: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    noted: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    for c in candidates:
        if c.acct_basis in _STATED_BASES:
            (noted if c.basis_noted else stated).setdefault((c.field_name, c.period, _value_key(c)), []).append(c)
    # Each same-value stated reading receives the reference, so whichever one is selected carries it.
    kept: list[CandidateObservation] = []
    for c in candidates:
        key = (c.field_name, c.period, _value_key(c))
        targets = (stated.get(key) or noted.get(key) if c.acct_basis == "NOT_APPLICABLE"
                   else [t for t in stated.get(key, ()) if t.acct_basis == c.acct_basis] if c.basis_noted else None)
        if targets:
            for t in targets:
                add_corroboration(t, [c.to_reference(), *c.corroborating])
        else:
            kept.append(c)
    return kept


def _is_dated_figure(c: CandidateObservation) -> bool:
    return c.domain == "financials_kpis" and c.period != "IPO_OFFER" and c.extraction_method.startswith("RESTATED_TABLE") and bool(c.norm_dec)


def drop_undated_repeats(candidates: list[CandidateObservation]) -> list[CandidateObservation]:
    """Once a document gives a figure by period, its undated table reading adds only a stray column or note number."""
    dated = {(c.doc_id, c.field_name) for c in candidates if _is_dated_figure(c)}
    return [c for c in candidates if not (c.period == "IPO_OFFER" and c.domain == "financials_kpis" and c.norm_dec
                                          and c.extraction_method == "PDFPLUMBER_TABLE" and (c.doc_id, c.field_name) in dated)]


def drop_fraction_repeats(candidates: list[CandidateObservation]) -> list[CandidateObservation]:
    """A percentage reprinted as a rounded fraction (45.08% and 0.45) is one figure: keep the percentage and cite both."""
    pct: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    for c in candidates:
        if _is_dated_figure(c) and c.norm_unit == "PERCENT":
            pct.setdefault((c.doc_id, c.field_name, c.period), []).append(c)
    dropped: set[int] = set()
    for group in pct.values():
        for small in group:
            value = Decimal(str(small.norm_dec))
            full = [c for c in group if value != 0 and abs(Decimal(str(c.norm_dec))) > abs(value) * 50
                    and abs(Decimal(str(c.norm_dec)) - value * 100) <= Decimal("0.5")]
            if full:
                dropped.add(id(small))
                for c in full:
                    add_corroboration(c, [small.to_reference()])
    return [c for c in candidates if id(c) not in dropped]


def drop_equity_for_net_worth(candidates: list[CandidateObservation]) -> list[CandidateObservation]:
    """Total equity includes minority interest: it is not net worth where the issuer prints a different "Net worth"."""
    stated = {}
    for c in candidates:
        if c.field_name == "net_worth" and c.authority == 0 and _is_dated_figure(c):
            stated.setdefault((c.doc_id, c.period), []).append(Decimal(str(c.norm_dec)))
    def differs(c: CandidateObservation) -> bool:
        printed = stated.get((c.doc_id, c.period), []) if c.field_name == "net_worth" and c.authority > 0 and _is_dated_figure(c) else []
        value = Decimal(str(c.norm_dec)) if printed else Decimal(0)
        return bool(printed) and all(abs(value - p) > max(Decimal("0.01"), abs(p) * Decimal("0.005")) for p in printed)
    return [c for c in candidates if not differs(c)]


_WITHOUT_OTHER_INCOME = re.compile(r"\W*ebitda\W{1,3}(?:excluding|excl\.?|before|net of|without)\s+other\s+income", re.I)


# A plain "EBITDA", perhaps with a note number, or one that says it includes other income. "Adjusted EBITDA" is something else.
_WITH_OTHER_INCOME = re.compile(r"\W*(ebitda(?:\s*[*#^]|\s*\(\d{1,2}\))?(?:\W{1,3}(?:including|incl\.?|with)\s+other\s+income\W?)?)"
                                r"(?=\s*(?:\([^()\d]{0,6}\bin\s[^()\d]{2,20}\)\s*)?(?:\(?[-−–]?(?:₹|rs\.?)?\s*\d))", re.I)


def keep_one_ebitda_measure(candidates: list[CandidateObservation]) -> list[CandidateObservation]:
    """A document that prints EBITDA "excluding other income" beside a plain EBITDA gives two measures, not two versions of one figure.

    The margin divides by revenue from operations, which holds no other income, so the measure without it is kept. The other
    one is named in the kept figure's note under its printed label. Only figures of one document, year and accounting basis are
    set against each other. Any other label, and a figure from another document, stays a conflict.
    """
    ebitda = [c for c in candidates if c.field_name == "ebitda" and _is_dated_figure(c)]
    kept = [c for c in ebitda if _WITHOUT_OTHER_INCOME.match(c.verbatim_quote or "")]
    dropped: set[int] = set()
    for c in ebitda:
        plain = _WITH_OTHER_INCOME.match(c.verbatim_quote or "")
        beside = [k for k in kept if c not in kept and (k.doc_id, k.period, k.acct_basis) == (c.doc_id, c.period, c.acct_basis)]
        if not beside or any(_same_figure("ebitda", Decimal(str(c.norm_dec)), Decimal(str(k.norm_dec))) for k in beside):
            continue
        if plain:
            dropped.add(id(c))
        elif c.authority <= min(k.authority for k in beside):
            continue  # raised as a conflict below, with both figures
        label = plain[1] if plain else re.match(r"[^A-Za-z]*([A-Za-z ,&/-]*)", c.verbatim_quote or "")[1]
        note = f'The document also prints "{label.strip()}" as {c.raw_value} (PDF p.{c.pdf_page_index}), which is not used.'
        for k in beside:
            if note not in (k.confidence_basis or ""):
                k.confidence_basis = f"{k.confidence_basis or ''} {note}".strip()
    return [c for c in candidates if id(c) not in dropped]


def _same_figure(name: str, a: Decimal, b: Decimal) -> bool:
    """Rounding only. A profit is never the same figure as a loss or zero: PC-03 turns on that sign."""
    if a * b < 0 or (name == "pat" and (a > 0) != (b > 0)):
        return False
    return abs(a - b) <= max(Decimal("0.01"), abs(b) * Decimal("0.005"))


def disagreements_within_documents(candidates: list[CandidateObservation]) -> dict[tuple[str, str, str], list[CandidateObservation]]:
    """Different figures for one period in one document, when no restated statement settles them.

    A reading without a stated basis is compared with the stated ones: it may be the right figure and the
    stated one may belong to another table.
    """
    by_period: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    for c in candidates:
        if _is_dated_figure(c):
            by_period.setdefault((c.doc_id, c.field_name, c.period), []).append(c)
    out: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    for (_doc, name, period), group in by_period.items():
        for basis in sorted({c.acct_basis for c in group} & _STATED_BASES) or ["NOT_APPLICABLE"]:
            rivals = [c for c in group if c.acct_basis in {basis, "NOT_APPLICABLE"}]
            best = min(c.authority for c in rivals)
            rivals = [c for c in rivals if c.authority == best]
            distinct: list[CandidateObservation] = []
            for c in rivals:
                a = Decimal(str(c.norm_dec))
                if not any(_same_figure(name, a, Decimal(str(d.norm_dec))) for d in distinct):
                    distinct.append(c)
            if len(distinct) > 1:
                for key_basis in {c.acct_basis for c in distinct}:
                    out[(name, period, key_basis)] = distinct
    return out


def rated_scope(raw: str) -> str:
    """ISSUER or FACILITY, whatever the printed words. Any other scope keeps its own words."""
    return "FACILITY" if re.search(r"facilit|bank debt|bank loan", raw, re.I) else "ISSUER" if re.search(r"\bissuer\b", raw, re.I) else raw.lower()


def _agency(c: CandidateObservation) -> str:
    """The agency that a grade or an outlook names, in plain capitals. Empty when it names none."""
    text = c.raw_value if c.field_name == "credit_rating_agency_outlook" else agency_and_outlook(c.raw_value, "") if c.field_name == "credit_rating_grade" else ""
    return re.sub(r"\W", "", text.partition(";")[0]).upper().replace("É", "E") if ";" in text else ""


def _same_rating(a: CandidateObservation, b: CandidateObservation) -> bool:
    if a.held is not None or b.held is not None:
        return False  # a current rating that was only partly read agrees with nothing
    if a.field_name == "rating_scope":
        return rated_scope(a.raw_value) == rated_scope(b.raw_value)
    if rating_disagreement(a.raw_value, b.raw_value):
        return False
    return not (_agency(a) and _agency(b)) or _agency(a) == _agency(b)


RATING_FIELDS = ("credit_rating_grade", "credit_rating_agency_outlook", "rating_scope")


def drop_earlier_ratings(candidates: list[CandidateObservation]) -> list[CandidateObservation]:
    """An earlier rating matters only while no current one was read."""
    current = {c.field_name for c in candidates if c.field_name in RATING_FIELDS and c.held is None}
    return [c for c in candidates if not (c.held is not None and c.held.earlier and c.field_name in current)]


def rating_disputes(candidates: list[CandidateObservation]) -> dict[tuple[str, str, str], list[CandidateObservation]]:
    """Different current ratings, outlooks, agencies or scopes inside one rating document, one candidate for each, in page order.

    This runs before one reading per document is kept. Otherwise the page read first would decide the policy check.
    Ratings that name their agency are compared first. One without an agency can agree with any of them, so it must not stand for them.
    """
    out: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    page_order = lambda c: (c.doc_name, c.doc_id, c.pdf_page_index)  # noqa: E731
    rated = sorted((c for c in candidates if c.field_name in RATING_FIELDS and c.doc_type == "RATING_RATIONALE" and not (c.held is not None and c.held.earlier)),
                   key=lambda c: (not _agency(c), *page_order(c)))
    for doc_id, name in dict.fromkeys((c.doc_id, c.field_name) for c in rated):
        distinct: list[CandidateObservation] = []
        for c in rated:
            if (c.doc_id, c.field_name) == (doc_id, name) and not any(_same_rating(c, d) for d in distinct):
                distinct.append(c)
        if len(distinct) > 1:
            out.setdefault((name, distinct[0].period, distinct[0].acct_basis), []).extend(sorted(distinct, key=page_order))
    return out


def _rival_peer_bases(group: list[CandidateObservation]) -> tuple[list[CandidateObservation], str]:
    """Notes that name different EPS bases for the peers' P/E, one for each basis, and why they need a reviewer.

    One document can print two such notes, so they are compared before one reading per document is kept. Two explicit
    statements are a conflict. An explicit statement against a suggestion only needs confirmation.
    """
    group = sorted(group, key=lambda c: (c.extraction_method == SUGGESTION, sot_rank_tuple(c), c.doc_name, c.pdf_page_index, c.raw_value.lower()))
    first: dict[str, CandidateObservation] = {}
    for c in group:
        first.setdefault(c.raw_value.lower(), c)
    rivals = list(first.values())
    if len(rivals) < 2:
        return [], ""
    return rivals, "The notes name different EPS bases for the peers' P/E: " + " vs ".join(
        f"{c.raw_value.lower()} ({c.doc_name}, PDF p.{c.pdf_page_index}{', a suggestion' if c.extraction_method == SUGGESTION else ''})" for c in rivals)


def _agreed(candidates: list[CandidateObservation], name: str) -> list[CandidateObservation]:
    """The readings of a count or price that need no review, when all of them state the same. Otherwise none."""
    found = [c for c in candidates if c.field_name == name and c.norm_dec and not c.review_reason and c.extraction_method != SUGGESTION]
    return found if len({Decimal(c.norm_dec) for c in found}) == 1 else []


def _one(candidates: list[CandidateObservation], name: str) -> CandidateObservation | None:
    return next(iter(_agreed(candidates, name)), None)


def _where(c: CandidateObservation) -> str:
    return f"{Decimal(c.norm_dec):,f} ({c.doc_name}, PDF p.{c.pdf_page_index})"


_AT_THE_OFFER = re.compile(r"\b(?:prior to|before|pre)\b[\s-]*(?:and after\s+)?(?:the\s+)?(?:offer|issue)\b", re.I)
_MAY_CHANGE = re.compile(r"\bconver(?:t|sion)|\bdilut|\bpreference|\bCCPS\b|\bwarrants?\b|\boptions?\b|\bESOPs?\b|\bassum", re.I)


def _opening_count(candidates: list[CandidateObservation]) -> CandidateObservation | None:
    """The count outstanding before the offer. All sources that state it are read together, so their order does not matter.

    One that needs no review must say that it is the count before the offer. If any of them, even a suggestion, ties it to a conversion or to dilution, the
    basis is open, even when the number is the same.
    """
    if any(c.field_name == "pre_post_issue_share_count" and _MAY_CHANGE.search(c.verbatim_quote) for c in candidates):
        return None
    clear = [c for c in _agreed(candidates, "pre_post_issue_share_count") if _AT_THE_OFFER.search(c.verbatim_quote)]
    return min(clear, key=lambda c: (c.doc_name, c.doc_id, c.pdf_page_index), default=None)


def settle_held(candidates: list[CandidateObservation]) -> list[CandidateObservation]:
    """Release a held share count when other cited figures give exactly the same number. Anything short of that stays held.

    - The offer size table: the printed employee discount, times the reserved shares, is the whole difference.
    - Shares after the offer: the count outstanding before the offer plus the fresh issue. Shares sold by holders are already in it.
    """
    def release(c: CandidateObservation, proof: str, sources: list[CandidateObservation]) -> None:
        c.review_reason, c.extraction_method, c.held = "", "FILING_TERMS", None
        c.confidence = min(s.confidence for s in sources)
        c.confidence_basis = f"{c.confidence_basis} Confirmed: {proof}."
        add_corroboration(c, [s.to_reference() for s in sources])

    held = [c for c in candidates if c.held is not None]
    discount, reserved = _one(candidates, "employee_discount_per_share"), _one(candidates, "employee_reserved_shares")
    for c in held:
        if c.held.gap is None or discount is None:
            continue
        off = Decimal(discount.norm_dec)
        shares = Decimal(reserved.norm_dec) if reserved else c.held.reserved * 1_000_000 / (c.held.cap - off) if c.held.reserved and off < c.held.cap else None
        if shares and abs(shares * off / 1_000_000 - c.held.gap) <= Decimal("0.02"):
            release(c, f"the employee discount of {_where(discount)} on {shares:.0f} reserved shares is the whole difference in the amount",
                    [discount, *([reserved] if reserved else [])])
    for c in held:
        if c.held is None or c.field_name != "post_issue_total_shares":
            continue
        opening, fresh = _opening_count(candidates), _one(candidates, "fresh_issue_shares")
        if opening and fresh and Decimal(opening.norm_dec) + Decimal(fresh.norm_dec) == Decimal(c.norm_dec):
            release(c, f"opening count {_where(opening)} plus fresh issue {_where(fresh)}", [opening, fresh])
    # A held reading that only repeats a stated count is its second source, not a reason to doubt it.
    kept = []
    for c in candidates:
        same = c.held is not None and next((o for o in candidates if o.field_name == c.field_name and o.held is None and not o.review_reason
                                            and o.norm_dec and Decimal(o.norm_dec) == Decimal(c.norm_dec)), None)
        if same:
            add_corroboration(same, [c.to_reference()])
        else:
            kept.append(c)
    return kept


_EXCHANGE_SIZE = re.compile(r"Issue\s*Size\s*[-–]\s*No\.?\s*of\s*Shares", re.I)


def hold_partial_offer_size(candidates: list[CandidateObservation]) -> list[CandidateObservation]:
    """Hold a total offer count that other cited figures contradict, or that may leave out the anchor shares.

    Once anchor shares are allotted, an exchange page can print the size that is left for the other bidders. Read as the whole
    offer it would understate the issue size, so it waits for a reviewer, with the figures to check beside it. A second source
    for the same count helps only when no part of the offer contradicts it.
    """
    def readings(name: str) -> list[CandidateObservation]:
        return [c for c in candidates if c.field_name == name and c.norm_dec and c.held is None and c.extraction_method != SUGGESTION]

    def stated(found: list[CandidateObservation]) -> str:
        return " or ".join(_where(o) for _, o in sorted({Decimal(o.norm_dec): o for o in found}.items()))

    def in_force(found: list[CandidateObservation]) -> list[CandidateObservation]:
        return [c for c in found if c.doc_type == "RHP_ADDENDUM"] or found  # an addendum replaces the count in the prospectus

    totals, anchors = readings("total_offer_shares"), readings("anchor_total_shares")
    ofs, fresh = _one(candidates, "ofs_shares"), _one(candidates, "fresh_issue_shares")
    sold, issued = in_force(readings("ofs_shares")), in_force(readings("fresh_issue_shares"))
    # A part that is itself in dispute gives more than one possible sum. The total needs one of them; only a single sum proves it.
    # If both parts are in dispute, the documents describe different offers, so only two counts of one document belong together.
    both_disputed = all(len({Decimal(c.norm_dec) for c in found}) > 1 for found in (sold, issued))
    sums = sorted({Decimal(a.norm_dec) + Decimal(b.norm_dec) for a in sold for b in issued if not both_disputed or a.doc_id == b.doc_id})
    parts = [("offer for sale", sold), ("fresh issue", issued), ("anchor allotment", anchors)]
    second = {id(c) for c in totals if any(o is not c and not _EXCHANGE_SIZE.search(o.verbatim_quote or "") and Decimal(o.norm_dec) == Decimal(c.norm_dec)
                                           for o in totals)}
    for c in totals:
        count = Decimal(c.norm_dec)
        larger = [(label, max(found, key=lambda o: Decimal(o.norm_dec))) for label, found in parts
                  if found and max(Decimal(o.norm_dec) for o in found) > count]
        after_anchor = bool(anchors) and bool(_EXCHANGE_SIZE.search(c.verbatim_quote or ""))
        if larger:
            why = "not the whole offer. " + " ".join(f"The {label} alone is {_where(o)}." for label, o in larger)
        elif sums and count not in sums:
            why = (f"not the sum of its parts. The offer for sale {stated(sold)} and the fresh issue {stated(issued)} "
                   f"add up to {' or '.join(f'{n:,f}' for n in sums)}{' within one document' if both_disputed else ''}.")
        elif both_disputed and not sums:
            why = f"not possible to check. Both of its parts are in dispute: the offer for sale {stated(sold)} and the fresh issue {stated(issued)}."
        elif sums == [count] or id(c) in second or not after_anchor:
            continue
        else:
            why = "possibly not the whole offer."
        if after_anchor:
            why += " An exchange page can leave out the anchor shares once they are allotted."
            if len({Decimal(a.norm_dec) for a in anchors}) == 1:
                why += f" If this one does, the total with the anchor shares {_where(anchors[0])} is {count + Decimal(anchors[0].norm_dec):,f}."
            else:
                why += f" The anchor count is itself in dispute: {' or '.join(dict.fromkeys(_where(a) for a in anchors))}."
            amount, cap = _one(candidates, "fresh_issue_amount_cr"), _one(candidates, "price_band_cap")
            if ofs and not fresh and amount and cap and Decimal(cap.norm_dec) > 0:
                check = Decimal(ofs.norm_dec) + Decimal(amount.norm_dec) * 10_000_000 / Decimal(cap.norm_dec)
                why += f" Check: the offer for sale plus the fresh issue of INR {Decimal(amount.norm_dec):,.2f} crore at the cap price is about {check:,.0f}."
        c.review_reason, c.extraction_method, c.confidence = why, SUGGESTION, min(c.confidence, 0.5)
    return candidates


def reconcile_candidates(
    candidates: list[CandidateObservation],
    catalog_specs: list[CatalogFieldSpec],
    confidence_threshold: float,
    ratio_tol_pct: Decimal,
) -> tuple[list[ResolvedFieldDecision], list[ResolvedFieldDecision]]:
    """Resolve non-conflicting multi-doc observations & emit explicit missing/conflict records."""
    spec_by_name = {s.name: s for s in catalog_specs}

    candidates = hold_partial_offer_size(settle_held(drop_earlier_ratings(candidates)))
    candidates = collapse_basis_duplicates(keep_one_ebitda_measure(drop_equity_for_net_worth(drop_fraction_repeats(drop_undated_repeats(candidates)))))
    disputed = {**disagreements_within_documents(candidates), **rating_disputes(candidates)}

    # Group candidates by (field_name, period, acct_basis) so multi-period KPIs don't conflict with each other
    grouped: dict[tuple[str, str, str], list[CandidateObservation]] = {}
    # A basis taken from the whole prospectus must not hide another document's unlabelled figure for the same year:
    # both go into one group, so a difference between them is still raised for a reviewer.
    inferred = {(c.field_name, c.period): c.acct_basis for c in candidates if c.basis_inferred}
    for cand in candidates:
        basis = inferred.get((cand.field_name, cand.period), cand.acct_basis) if cand.acct_basis == "NOT_APPLICABLE" else cand.acct_basis
        key = (cand.field_name, cand.period, basis)
        grouped.setdefault(key, []).append(cand)

    # Also detect cross-basis same-period warnings cleanly by collapsing or keeping separate records
    decisions: list[ResolvedFieldDecision] = []
    covered_catalog_fields: set[str] = set()

    for (field_name, _period, _basis), group in sorted(grouped.items()):
        covered_catalog_fields.add(field_name)
        spec = spec_by_name.get(field_name)

        # Pick highest SOT candidate as anchor for presentation, NEVER discarding others
        ranked = sorted(group, key=lambda c: (c.held is not None, sot_rank_tuple(c), field_name in RATING_FIELDS and not _agency(c)))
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

        if (rivals := disputed.get((field_name, _period, _basis))) and not conflicts:
            conflicts = list(rivals)
            conflict_notes.append(("The rating document gives different current ratings: " if field_name in RATING_FIELDS
                                   else "The document prints different figures for this period: ") + " vs ".join(
                f"{c.raw_value} (PDF p.{c.pdf_page_index})" for c in rivals))
            if field_name == "cash_and_equivalents" and len({"at the end" in c.verbatim_quote.lower() for c in rivals}) > 1:
                conflict_notes.append("The cash flow statement can deduct bank overdrafts from the balance sheet amount. "
                                      "Check its reconciliation note before choosing")

        rivals, why = _rival_peer_bases(group) if field_name == "peer_pe_basis" else ([], "")
        if rivals:
            top = rivals[0]
            if sum(c.extraction_method != SUGGESTION for c in rivals) > 1:
                conflicts, conflict_notes = rivals, [why]
            else:
                conflicts = []
                top.review_reason = why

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
                if top.confidence >= confidence_threshold and top.doc_type not in INDICATIVE_DOC_TYPES and top.extraction_method != SUGGESTION and not top.review_reason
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
