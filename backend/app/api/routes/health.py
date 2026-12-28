"""Health, runtime capability, and governance configuration endpoints."""

from __future__ import annotations

import platform
from typing import Any

import yaml
from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.public_demo import is_public_demo_mode, redact_health_payload
from app.config import CONFIG_DIR, settings
from app.db.database import Base, get_db
from app.db.models import PolicyRule, UserRole
from app.schemas.case import HealthResponse, PolicyRuleSummary
from app.services.code_version import RUNNING_REVISION
from app.services.llm_adapter import probe_llm_adapter
from app.services.ocr_provider import probe_ocr_providers
from app.services.office_bridge import probe_office_backend

router = APIRouter(prefix="/api", tags=["health-and-config"])

REQUIRED_STORAGE_SUBDIRS = ("uploads", "pages", "crops", "exports", "cache")


def _read_yaml_safe(filename: str) -> dict[str, Any]:
    path = CONFIG_DIR / filename
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _inspect_storage() -> dict[str, Any]:
    root = settings.STORAGE_ROOT
    root.mkdir(parents=True, exist_ok=True)
    subdir_status: dict[str, bool] = {}
    for sub in REQUIRED_STORAGE_SUBDIRS:
        target = root / sub
        target.mkdir(parents=True, exist_ok=True)
        subdir_status[sub] = target.exists() and target.is_dir()
    return {
        "root": str(root),
        "writable": all(subdir_status.values()),
        "subdirectories": subdir_status,
    }


def _count_field_catalog(field_catalog: dict[str, Any]) -> int:
    domains = field_catalog.get("domains") or {}
    return sum(len((dom or {}).get("fields", [])) for dom in domains.values())


@router.get("/health", response_model=HealthResponse)
def get_health(db: Session = Depends(get_db)) -> HealthResponse:
    """Verify SQLite WAL database, every ORM table, YAML governance configs, and bridges."""
    db.execute(text("SELECT 1"))
    journal_mode = str(db.execute(text("PRAGMA journal_mode")).scalar() or "").lower()
    fk_enabled = bool(db.execute(text("PRAGMA foreign_keys")).scalar())
    table_names = [
        row[0]
        for row in db.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        ).fetchall()
    ]
    policy_count = db.execute(select(func.count()).select_from(PolicyRule).where(PolicyRule.rule_id != "PC-08_10")).scalar() or 0
    role_count = db.execute(select(func.count()).select_from(UserRole)).scalar() or 0

    field_catalog = _read_yaml_safe("field_catalog.yaml")
    sot_matrix = _read_yaml_safe("sot_matrix.yaml")
    policy_yaml = _read_yaml_safe("policy_rules.yaml")
    alloc_yaml = _read_yaml_safe("allocation_profiles.yaml")

    storage_status = _inspect_storage()
    ocr_probe = probe_ocr_providers(settings.OCR_BACKEND)
    office_probe = probe_office_backend(settings.OFFICE_BACKEND)
    llm_probe = probe_llm_adapter()

    db_ok = journal_mode == "wal" and set(Base.metadata.tables) <= set(table_names) and policy_count > 0
    overall_status = "ok" if (db_ok and storage_status["writable"]) else "degraded"

    payload = dict(
        status=overall_status,
        app_name=settings.APP_NAME,
        version="0.1.0-phase1",
        code_revision=RUNNING_REVISION,
        python_version=platform.python_version(),
        database={
            "url": settings.DATABASE_URL,
            "journal_mode": journal_mode,
            "foreign_keys_enabled": fk_enabled,
            "table_count": len(table_names),
            "tables": sorted(table_names),
            "seeded_policy_rules": policy_count,
            "seeded_roles": role_count,
        },
        configs={
            "field_catalog_count": _count_field_catalog(field_catalog),
            "field_catalog_reconciled": bool(field_catalog.get("reconciled_with_detailed_data_doc", False)),
            "sot_matrix_routes": len(sot_matrix.get("field_sot_routes", {})),
            "policy_rules_yaml_count": len(policy_yaml.get("rules", [])),
            "allocation_profiles": list((alloc_yaml.get("profiles") or {}).keys()),
        },
        storage=storage_status,
        capabilities={
            "ocr": ocr_probe,
            "office": office_probe,
            "llm": llm_probe,
        },
        public_demo_mode=is_public_demo_mode(),
    )
    if is_public_demo_mode():
        payload = redact_health_payload(payload)
    return HealthResponse(**payload)


@router.get("/config/policy-rules", response_model=list[PolicyRuleSummary])
def list_seeded_policy_rules(db: Session = Depends(get_db)) -> list[PolicyRule]:
    """Return seeded UC2 policy rules (`PC-01`..`PC-10`) from SQLite."""
    rows = db.execute(select(PolicyRule).where(PolicyRule.rule_id != "PC-08_10").order_by(PolicyRule.rule_id)).scalars().all()
    return list(rows)


@router.get("/config/overview")
def get_config_overview() -> dict[str, Any]:
    """Return non-secret governance YAML metadata for Day 1 reconciliation checks."""
    field_catalog = _read_yaml_safe("field_catalog.yaml")
    sot_matrix = _read_yaml_safe("sot_matrix.yaml")
    policy_yaml = _read_yaml_safe("policy_rules.yaml")
    alloc_yaml = _read_yaml_safe("allocation_profiles.yaml")

    return {
        "confidence_provisional_threshold": settings.CONFIDENCE_PROVISIONAL_THRESHOLD,
        "ratio_comparison_tolerance_pct": settings.RATIO_COMPARISON_TOLERANCE_PCT,
        "excel_parity_rel_tolerance": settings.EXCEL_PARITY_REL_TOLERANCE,
        "decimal_precision": settings.DECIMAL_PRECISION,
        "field_catalog": {
            "count": _count_field_catalog(field_catalog),
            "reconciled_with_detailed_data_doc": bool(
                field_catalog.get("reconciled_with_detailed_data_doc", False)
            ),
        },
        "sot_matrix": {
            "hierarchy_tiers": len(sot_matrix.get("uc2_source_hierarchy", [])),
            "routes": list((sot_matrix.get("field_sot_routes") or {}).keys()),
        },
        "policy_pack": {
            "version": policy_yaml.get("policy_pack_version", "0.1-provisional"),
            "rule_count": len(policy_yaml.get("rules", [])),
            "verification_banner": (
                "Provisional rule pack pending Day 1 reconciliation with AU Bank Investment Policy."
            ),
        },
        "allocation_profiles": list((alloc_yaml.get("profiles") or {}).keys()),
    }
