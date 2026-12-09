"""Cached loader for TraceNote Day-1 configurable YAML rule & field catalogs."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any

import yaml

from app.config import CONFIG_DIR


@dataclass(frozen=True, slots=True)
class CatalogFieldSpec:
    name: str
    domain: str
    severity: str
    unit: str
    target_chapter: str
    indicative_only: bool = False


def _load_yaml(filename: str) -> dict[str, Any]:
    path = CONFIG_DIR / filename
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@lru_cache(maxsize=1)
def load_field_catalog_raw() -> dict[str, Any]:
    return _load_yaml("field_catalog.yaml")


@lru_cache(maxsize=1)
def get_field_catalog() -> list[CatalogFieldSpec]:
    raw = load_field_catalog_raw()
    domains = raw.get("domains") or {}
    specs: list[CatalogFieldSpec] = []
    for domain_key, dom_val in domains.items():
        chapter = str((dom_val or {}).get("target_chapter", ""))
        for item in (dom_val or {}).get("fields", []):
            specs.append(
                CatalogFieldSpec(
                    name=str(item["name"]),
                    domain=str(domain_key),
                    severity=str(item.get("severity", "CRITICAL")),
                    unit=str(item.get("unit", "TEXT")),
                    target_chapter=chapter,
                    indicative_only=bool(item.get("indicative_only", False)),
                )
            )
    return specs


@lru_cache(maxsize=1)
def get_sot_matrix() -> dict[str, Any]:
    return _load_yaml("sot_matrix.yaml")


@lru_cache(maxsize=1)
def get_policy_rules_yaml() -> dict[str, Any]:
    return _load_yaml("policy_rules.yaml")


@lru_cache(maxsize=1)
def get_allocation_profiles_yaml() -> dict[str, Any]:
    return _load_yaml("allocation_profiles.yaml")


def get_domain_to_sot_route(domain: str) -> str:
    """Map an extraction domain key cleanly onto UC2 Field-SOT routing category."""
    mapping = {
        "issuer_profile": "issuer_business_financials_ofs_objects",
        "offer_structure": "price_band_dates_lot_size",
        "financials_kpis": "issuer_business_financials_ofs_objects",
        "valuation_peers": "issuer_business_financials_ofs_objects",
        "market_liquidity": "exchange_and_indicative_portals",
        "risks_governance": "credit_rating",
        "objects_of_issue": "issuer_business_financials_ofs_objects",
        "anchor_book": "anchor_allotment",
    }
    return mapping.get(domain, "issuer_business_financials_ofs_objects")


def _parse_pct(val: Any) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(val).strip().rstrip("%").strip())
    except (InvalidOperation, AttributeError):
        return None


def validate_allocation_buckets(segment: str, buckets: dict[str, Any]) -> dict[str, Any]:
    """Validate extracted allocation-bucket percentages against the MAINBOARD/SME profile (GAP-08).

    `buckets` maps allocation category -> percentage (string/number). Sub-components (categories
    whose name contains "SUB_OF", e.g. ANCHOR_SUB_OF_QIB) are NOT added to the 100% Net-Offer sum.
    Behavior (never normalises, redistributes, or fabricates missing percentages; never marks the
    profile verified):
      * Unknown segment or any additive expected category missing/unparseable -> status
        ALLOCATION_RULE_VERIFY, flagged for review (incomplete -> never silently passes).
      * All additive categories present but the sum != exactly 100.00 -> ALLOCATION_RULE_VERIFY.
      * Sum exactly 100.00 -> PASS, but the profile stays provisional
        (`SUBJECT_TO_RHP_AND_SEBI_ICDR_VERIFICATION`).
    """
    profiles = (get_allocation_profiles_yaml() or {}).get("profiles", {})
    profile = profiles.get(segment)
    required = Decimal("100.00")
    if profile is None:
        return {
            "segment": segment,
            "status": "ALLOCATION_RULE_VERIFY",
            "flag": "ALLOCATION_RULE_VERIFY",
            "requires_review": True,
            "verification_status": "SUBJECT_TO_RHP_AND_SEBI_ICDR_VERIFICATION",
            "expected_sum_pct": "100.00",
            "actual_sum_pct": None,
            "reason": f"No allocation profile configured for segment '{segment}'.",
        }

    expected = [str(c) for c in profile.get("expected_categories", [])]
    additive = [c for c in expected if "SUB_OF" not in c.upper()]
    present = {k: _parse_pct(v) for k, v in (buckets or {}).items()}

    missing = [c for c in additive if present.get(c) is None]
    base = {
        "segment": segment,
        "flag": str(profile.get("flag_on_mismatch", "ALLOCATION_RULE_VERIFY")),
        "verification_status": str(profile.get("verification_status", "SUBJECT_TO_RHP_AND_SEBI_ICDR_VERIFICATION")),
        "expected_categories": expected,
        "additive_categories": additive,
        "expected_sum_pct": str(required),
    }
    if missing:
        return {
            **base,
            "status": "ALLOCATION_RULE_VERIFY",
            "requires_review": True,
            "actual_sum_pct": None,
            "reason": (
                f"Incomplete allocation data for {segment}: missing/unparseable buckets {missing}. "
                "Not normalised or fabricated; held for review."
            ),
        }

    actual = sum((present[c] for c in additive), Decimal("0"))
    if actual != required:
        return {
            **base,
            "status": "ALLOCATION_RULE_VERIFY",
            "requires_review": True,
            "actual_sum_pct": str(actual),
            "reason": f"Allocation buckets sum to {actual}% != required {required}% for {segment}.",
        }
    return {
        **base,
        "status": "PASS",
        "requires_review": False,
        "actual_sum_pct": str(actual),
        "reason": (
            f"Allocation buckets sum to exactly {required}% for {segment} "
            "(profile remains provisional, subject to RHP & SEBI ICDR verification)."
        ),
    }
