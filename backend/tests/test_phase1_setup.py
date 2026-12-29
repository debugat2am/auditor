"""Phase 1 setup verification tests for AUditor."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.database import get_db
from app.db.init_db import init_db
from app.db.models import AuditEvent, Deal, PolicyRule, UserRole
from app.main import create_app
from app.services.llm_adapter import (
    ConfidentialityViolationError,
    GeminiAdapter,
    LLMRequest,
    OfflineDeterministicAdapter,
    get_llm_adapter,
)
from app.services.ocr_provider import RapidOCRProvider, probe_ocr_providers
from app.services.office_bridge import probe_office_backend

EXPECTED_TABLES = {
    "annual_limit_reviews",
    "narrative_drafts",
    "deals",
    "documents",
    "document_pages",
    "extraction_runs",
    "exposure_snapshots",
    "extracted_fields",
    "calculated_metrics",
    "policy_rules",
    "compliance_tests",
    "exceptions",
    "ic_note_sections",
    "scenarios",
    "comments",
    "field_overrides",
    "roles",
    "audit_events",
}


def _make_test_session_factory(db_path: Path):
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(eng, "connect")
    def _set_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.close()

    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=eng, future=True)
    init_db(target_engine=eng, session_factory=session_factory)
    return eng, session_factory


def test_sqlite_wal_and_all_tables_seeded(tmp_path: Path) -> None:
    db_path = tmp_path / "phase1_test.db"
    eng, session_factory = _make_test_session_factory(db_path)
    try:
        with session_factory() as db:
            journal = str(db.execute(text("PRAGMA journal_mode")).scalar()).lower()
            fk = db.execute(text("PRAGMA foreign_keys")).scalar()
            tables = {
                r[0]
                for r in db.execute(
                    text("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                ).fetchall()
            }
            rules = db.query(PolicyRule).all()
            roles = db.query(UserRole).all()

        assert journal == "wal"
        assert fk == 1
        assert tables == EXPECTED_TABLES
        assert len(rules) == 10
        assert {r.rule_id for r in rules if not r.verified} == {"PC-09"}
        assert {r.role for r in roles} == {"ANALYST", "REVIEWER", "MASKED_VIEWER"}
    finally:
        eng.dispose()


def test_llm_offline_determinism_and_confidentiality_guard() -> None:
    offline = get_llm_adapter(provider="offline")
    assert isinstance(offline, OfflineDeterministicAdapter)
    resp = offline.generate(
        LLMRequest(prompt="Summarize IPO offer structure", confidentiality="PUBLIC_FILING")
    )
    assert resp.mode == "offline_deterministic"
    assert "offline_deterministic" in resp.text

    gemini = GeminiAdapter(api_key="dummy-key-no-network")
    with pytest.raises(ConfidentialityViolationError):
        gemini.generate(
            LLMRequest(
                prompt="Internal bank exposure limits",
                confidentiality="INTERNAL_POLICY",
            )
        )
    with pytest.raises(ConfidentialityViolationError):
        gemini.generate(
            LLMRequest(
                prompt="Existing bank holding in issuer",
                confidentiality="RESTRICTED_EXPOSURE",
            )
        )


def test_ocr_and_office_capabilities_probe() -> None:
    ocr_probe = probe_ocr_providers("auto")
    assert "python_version" in ocr_probe
    assert "providers" in ocr_probe

    rapid = RapidOCRProvider()
    if rapid.is_available():
        img = Image.new("RGB", (320, 80), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.text((20, 28), "AUditor IPO 2026", fill=(0, 0, 0))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        res = rapid.extract_text(buf.getvalue())
        assert res.provider == "rapidocr"
        assert isinstance(res.text, str)

    office_probe = probe_office_backend("auto")
    assert "selected" in office_probe
    assert "com" in office_probe


def test_fastapi_health_config_and_cases_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "api_test.db"
    storage_dir = tmp_path / "storage"
    eng, session_factory = _make_test_session_factory(db_path)
    monkeypatch.setattr(settings, "STORAGE_ROOT", storage_dir)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_path.as_posix()}")

    # Disable real startup init_db side effects on main workspace DB while keeping lifespan dirs
    monkeypatch.setattr("app.main.init_db", lambda: None)

    app = create_app()

    def _override_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db

    try:
        with TestClient(app) as client:
            health_resp = client.get("/api/health")
            assert health_resp.status_code == 200
            h = health_resp.json()
            assert h["status"] == "ok"
            assert h["database"]["table_count"] == 18
            assert h["database"]["journal_mode"] == "wal"
            assert h["configs"]["field_catalog_count"] >= 60
            assert h["configs"]["field_catalog_reconciled"] is True

            rules_resp = client.get("/api/config/policy-rules")
            assert rules_resp.status_code == 200
            rules_data = rules_resp.json()
            assert any(r["rule_id"] == "PC-01" for r in rules_data)

            list_empty = client.get("/api/cases")
            assert list_empty.status_code == 200
            assert list_empty.json() == []

            create_resp = client.post(
                "/api/cases",
                json={
                    "issuer_name": "Synthetic Demo Issuer Ltd",
                    "segment": "MAINBOARD",
                    "offer_type": "MIXED",
                    "appraisal_as_of_date": "2026-12-08",
                    "prepared_by": "analyst_default",
                    "is_synthetic_demo": True,
                },
            )
            assert create_resp.status_code == 201
            created = create_resp.json()
            assert created["issuer_name"] == "Synthetic Demo Issuer Ltd"
            assert created["is_synthetic_demo"] is True

            deal_id = created["deal_id"]
            detail_resp = client.get(f"/api/cases/{deal_id}")
            assert detail_resp.status_code == 200
            detail = detail_resp.json()
            assert detail["deal_id"] == deal_id
            assert detail["seeded_policy_rules_count"] == 10
            assert len(detail["recent_audit_events"]) == 1
            assert detail["recent_audit_events"][0]["action_type"] == "CASE_CREATED"

            list_after = client.get("/api/cases")
            assert list_after.status_code == 200
            assert len(list_after.json()) == 1
    finally:
        eng.dispose()


def test_storage_root_selects_database_and_preserves_legacy(tmp_path, monkeypatch):
    from app.config import Settings

    for key in ("DATABASE_URL", "DB_FILENAME", "RAILWAY_VOLUME_MOUNT_PATH"):
        monkeypatch.delenv(key, raising=False)
    kwargs = {"STORAGE_ROOT": tmp_path, "_env_file": None}
    assert Settings(**kwargs).DATABASE_URL == f"sqlite:///{tmp_path}/auditor.db"
    (tmp_path / "tracenote.db").touch()
    assert Settings(**kwargs).DATABASE_URL == f"sqlite:///{tmp_path}/tracenote.db"
    assert Settings(**kwargs, DATABASE_URL="sqlite://").DATABASE_URL == "sqlite://"
