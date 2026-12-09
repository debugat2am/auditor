import json
import yaml
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import CONFIG_DIR
from app.db.database import Base, engine
from app.db.models import PolicyRule, UserRole


def seed_policy_rules(db: Session) -> None:
    policy_path = CONFIG_DIR / "policy_rules.yaml"
    with open(policy_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    version = data.get("policy_pack_version", "0.1-provisional")
    for r in data.get("rules", []):
        existing = db.get(PolicyRule, r["rule_id"])
        if existing is None:
            db.add(
                PolicyRule(
                    rule_id=r["rule_id"],
                    rule_version=version,
                    lifecycle_stage=r.get("lifecycle_stage", "PRE_IC"),
                    clause_ref=r.get("clause_ref", "PENDING_DAY_1_POLICY_VERIFICATION"),
                    verified=bool(r.get("clause_verified_by_human", False)),
                    config_mode_opt=json.dumps(r.get("proposed_config_options", {})),
                    threshold_expr=str(
                        r.get("threshold_inr_crore")
                        or r.get("threshold_pct")
                        or r.get("stop_loss_pct")
                        or r.get("required_consecutive_years")
                        or ""
                    ),
                    uc2_verbatim_rule=r.get("uc2_verbatim_rule", ""),
                )
            )
        elif not existing.verified:
            # Refresh unverified provisional rule wording safely when YAML updates
            new_wording = r.get("uc2_verbatim_rule", "")
            if new_wording and existing.uc2_verbatim_rule != new_wording:
                existing.uc2_verbatim_rule = new_wording


def seed_default_roles(db: Session) -> None:
    defaults = [
        ("analyst_default", "dcm_analyst", "ANALYST", "RESTRICTED_EXPOSURE"),
        ("reviewer_default", "policy_reviewer", "REVIEWER", "RESTRICTED_EXPOSURE"),
        ("viewer_masked", "demo_viewer", "MASKED_VIEWER", "PUBLIC_FILING"),
    ]
    for uid, uname, role, tier in defaults:
        if db.get(UserRole, uid) is None:
            db.add(UserRole(user_id=uid, username=uname, role=role, max_conf_tier=tier, active=True))


_PHASE2_COLUMN_MIGRATIONS: list[tuple[str, str, str]] = [
    ("documents", "source_tier", "INTEGER DEFAULT 1"),
    ("documents", "is_synthetic_doc", "BOOLEAN DEFAULT 0"),
    ("documents", "page_count", "INTEGER DEFAULT 0"),
    ("document_pages", "char_count", "INTEGER DEFAULT 0"),
    ("document_pages", "tables_json", "TEXT"),
    ("extracted_fields", "bbox_json", "TEXT"),
    ("extracted_fields", "extraction_method", "VARCHAR(64) DEFAULT 'DETERMINISTIC_TEXT'"),
    ("compliance_tests", "is_provisional_rule", "BOOLEAN DEFAULT 1"),
    ("compliance_tests", "explanation", "TEXT DEFAULT ''"),
    ("compliance_tests", "inputs_lineage_json", "TEXT DEFAULT '{}'"),
    ("scenarios", "input_mode", "VARCHAR(32) DEFAULT 'SHARES'"),
    ("scenarios", "proposed_shares_calc", "VARCHAR(64)"),
    ("scenarios", "parent_scenario_id", "VARCHAR(64)"),
    ("scenarios", "approved_by", "VARCHAR(128)"),
    ("scenarios", "approved_at", "DATETIME"),
    ("scenarios", "notes", "TEXT"),
    ("field_overrides", "field_name", "VARCHAR(128) DEFAULT ''"),
    ("field_overrides", "reviewer_role", "VARCHAR(32) DEFAULT 'REVIEWER'"),
    ("field_overrides", "original_unit", "VARCHAR(64)"),
    ("field_overrides", "normalized_revised_dec", "VARCHAR(128)"),
    # Wave 1 AUditor additive nullable migrations
    ("extracted_fields", "eps_basis", "VARCHAR(32)"),
    ("exposure_snapshots", "instrument_limit_cr", "VARCHAR(64)"),
    ("compliance_tests", "formula", "TEXT"),
    ("compliance_tests", "blocking_reason", "TEXT"),
]


def _apply_safe_column_migrations(target_engine) -> None:
    """Add new Phase 2 columns to existing SQLite tables if upgrading from Phase 1."""
    with target_engine.begin() as conn:
        for table_name, col_name, col_def in _PHASE2_COLUMN_MIGRATIONS:
            existing_cols = {
                row[1]
                for row in conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            }
            if existing_cols and col_name not in existing_cols:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"))


def init_db(target_engine=None, session_factory=None) -> None:
    eng = target_engine or engine
    Base.metadata.create_all(bind=eng)
    _apply_safe_column_migrations(eng)
    if session_factory is None:
        from app.db.database import SessionLocal
        session_factory = SessionLocal
    with session_factory() as db:
        seed_policy_rules(db)
        seed_default_roles(db)
        db.commit()
