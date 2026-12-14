"""Cached loader for AUditor Day-1 configurable YAML rule & field catalogs."""

from __future__ import annotations

from decimal import Decimal
from dataclasses import dataclass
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
    mandatory: bool = True
    derived_metric: str | None = None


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
                    mandatory=bool(item.get("mandatory", True)),
                    derived_metric=item.get("derived_metric"),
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


def stop_loss_factor() -> Decimal:
    rule = next(r for r in get_policy_rules_yaml()["rules"] if r["rule_id"] == "PC-07")
    pct = Decimal(str(rule["stop_loss_pct"]))
    if not 0 < pct <= 100:
        raise ValueError("PC-07 stop_loss_pct must be in (0, 100]")
    return ((Decimal("100") - pct) / Decimal("100")).normalize()
