"""PUBLIC_DEMO_MODE hardening: read-only API, synthetic-only scope, redacted health.

Hermetic: temp SQLite DB + temp storage; the live workspace DB/storage is never touched.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.api.public_demo import SAFE_METHODS, is_blocked_write
from app.api.routes.cases import ensure_synthetic_demo_case
from app.config import settings
from app.db.database import get_db
from app.db.init_db import init_db
from app.db.models import AuditEvent, Deal, DocumentRecord, PolicyRule
from app.main import create_app, ensure_storage_directories

REAL_DEAL = "deal-realcase01"
TAINTED_DEAL = "deal-tainted001"


def _engine(db_path: Path):
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    return eng


def _seed_non_public_cases(session_factory) -> None:
    """A normal (non-synthetic) case and a synthetic-flagged case holding a non-synthetic document."""
    with session_factory() as s:
        s.add(Deal(deal_id=REAL_DEAL, issuer_name="Analyst Working Case Ltd", appraisal_as_of_date="2026-12-01"))
        s.add(
            Deal(
                deal_id=TAINTED_DEAL,
                issuer_name="Flagged Synthetic But Mixed Ltd",
                appraisal_as_of_date="2026-12-01",
                is_synthetic_demo=True,
            )
        )
        s.flush()
        s.add(
            DocumentRecord(
                doc_id="doc-realupload01",
                deal_id=TAINTED_DEAL,
                file_name="uploaded.pdf",
                doc_type="RHP",
                source_owner="analyst_default",
                confidentiality="PUBLIC_FILING",
                sha256="0" * 64,
                is_synthetic_doc=False,
                file_path="/private/should/never/leak/uploaded.pdf",
            )
        )
        s.commit()


@pytest.fixture(scope="module")
def demo_env(tmp_path_factory: pytest.TempPathFactory):
    tmp = tmp_path_factory.mktemp("public_demo")
    storage = tmp / "storage"
    storage.mkdir()
    db_path = tmp / "public_demo.db"
    eng = _engine(db_path)
    session_factory = sessionmaker(bind=eng, autocommit=False, autoflush=False, future=True)
    init_db(target_engine=eng, session_factory=session_factory)
    _seed_non_public_cases(session_factory)

    def _override_db():
        with session_factory() as session:
            yield session

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(settings, "STORAGE_ROOT", storage)
        mp.setattr(settings, "DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
        mp.setattr(settings, "LLM_PROVIDER", "offline")
        mp.setattr(settings, "PUBLIC_DEMO_MODE", True)
        mp.setattr("app.main.init_db", lambda: None)
        # Operator-side, in-process seed (what scripts/seed_public_demo.py does); never over HTTP.
        ensure_storage_directories()
        with session_factory() as s:
            demo = ensure_synthetic_demo_case(s).model_dump()
        assert demo["is_synthetic_demo"] is True
        app = create_app()
        app.dependency_overrides[get_db] = _override_db
        with TestClient(app) as client:
            yield {
                "client": client,
                "app": app,
                "demo_id": demo["deal_id"],
                "session_factory": session_factory,
                "tmp": tmp,
            }
        eng.dispose()


def _no_internal_paths(text: str, tmp: Path) -> None:
    for needle in {str(tmp), tmp.as_posix(), "/private/should/never/leak"}:
        assert needle not in text, f"internal path leaked: {needle}"


def _fill_path(path: str, demo_id: str) -> str:
    path = path.replace("{deal_id}", demo_id)
    return re.sub(r"\{[^}]+\}", "x", path)


# ---------------------------------------------------------------- blocked writes


def test_every_registered_write_route_is_blocked(demo_env) -> None:
    client, app, demo_id = demo_env["client"], demo_env["app"], demo_env["demo_id"]
    # Enumerate via the OpenAPI schema (docs URLs are disabled, but the schema is still buildable),
    # so any endpoint added later is automatically covered regardless of FastAPI router internals.
    paths = app.openapi()["paths"]
    checked = 0
    for path, ops in paths.items():
        for method in {m.upper() for m in ops} - SAFE_METHODS:
            resp = client.request(method, _fill_path(path, demo_id), json={})
            assert resp.status_code == 403, f"{method} {path} -> {resp.status_code}"
            assert resp.json()["detail"]["error"] == "PUBLIC_DEMO_READ_ONLY"
            checked += 1
    # 15 write endpoints today (create case, demo ensure, upload, load-synthetic, extract, re-OCR,
    # vision, evaluate, scenarios, approve, overrides, resolve, comments, policy verify, export generate).
    assert checked >= 15


@pytest.mark.parametrize(
    "method,path_tpl,kwargs",
    [
        ("POST", "/api/cases", {"json": {"issuer_name": "X Ltd", "appraisal_as_of_date": "2026-12-01"}}),
        ("POST", "/api/cases/demo/ensure", {}),
        ("POST", "/api/cases/{d}/documents", {"files": {"file": ("a.pdf", b"%PDF-1.4 fake", "application/pdf")}}),
        ("POST", "/api/cases/{d}/load-synthetic-demo", {}),
        ("POST", "/api/cases/{d}/extract", {"json": {}}),
        ("POST", "/api/cases/{d}/fields/f1/re-ocr", {"json": {}}),
        ("POST", "/api/cases/{d}/fields/f1/vision-fallback", {"json": {}}),
        ("POST", "/api/cases/{d}/evaluate", {"json": {}}),
        ("POST", "/api/cases/{d}/scenarios", {"json": {}}),
        ("POST", "/api/cases/{d}/scenarios/s1/approve", {"json": {}}),
        ("POST", "/api/cases/{d}/overrides", {"json": {}}),
        ("POST", "/api/cases/{d}/exceptions/e1/resolve", {"json": {}}),
        ("POST", "/api/cases/{d}/comments", {"json": {}}),
        ("PATCH", "/api/config/policy-rules/PC-01/verify", {"json": {}}),
        ("POST", "/api/cases/{d}/exports/generate", {"json": {}}),
        ("DELETE", "/api/cases/{d}", {}),
        ("PUT", "/api/cases/{d}", {"json": {}}),
    ],
)
def test_named_sensitive_writes_are_blocked(demo_env, method, path_tpl, kwargs) -> None:
    client = demo_env["client"]
    resp = client.request(method, path_tpl.format(d=demo_env["demo_id"]), **kwargs)
    assert resp.status_code == 403
    assert resp.json()["detail"]["error"] == "PUBLIC_DEMO_READ_ONLY"


def test_blocked_writes_leave_state_and_safeguards_untouched(demo_env) -> None:
    client, sf, demo_id = demo_env["client"], demo_env["session_factory"], demo_env["demo_id"]
    with sf() as s:
        before = (
            s.execute(select(func.count()).select_from(Deal)).scalar(),
            s.execute(select(func.count()).select_from(DocumentRecord)).scalar(),
            s.execute(select(func.count()).select_from(AuditEvent)).scalar(),
        )
    client.post("/api/cases", json={"issuer_name": "X Ltd", "appraisal_as_of_date": "2026-12-01"})
    client.post(f"/api/cases/{demo_id}/documents", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")})
    client.patch("/api/config/policy-rules/PC-01/verify", json={"clause_ref": "x", "verified_by": "anon"})
    with sf() as s:
        after = (
            s.execute(select(func.count()).select_from(Deal)).scalar(),
            s.execute(select(func.count()).select_from(DocumentRecord)).scalar(),
            s.execute(select(func.count()).select_from(AuditEvent)).scalar(),
        )
        assert after == before
        # Human-verification safeguard stays intact.
        assert {r.rule_id for r in s.execute(select(PolicyRule)).scalars() if not r.verified} == {"PC-09"}


def test_cors_headers_present_on_read_only_rejection(demo_env) -> None:
    origin = settings.cors_origin_list[0]
    resp = demo_env["client"].post("/api/cases", json={}, headers={"Origin": origin})
    assert resp.status_code == 403
    assert resp.headers.get("access-control-allow-origin") == origin


# ---------------------------------------------------------------- allowed reads


def test_allowed_reads_on_synthetic_demo_case(demo_env) -> None:
    client, demo_id, tmp = demo_env["client"], demo_env["demo_id"], demo_env["tmp"]
    paths = [
        "/api/config/policy-rules",
        "/api/config/overview",
        f"/api/cases/{demo_id}",
        f"/api/cases/{demo_id}/documents",
        f"/api/cases/{demo_id}/fields",
        f"/api/cases/{demo_id}/exceptions",
        f"/api/cases/{demo_id}/phase3",
        f"/api/cases/{demo_id}/audit-events",
        f"/api/cases/{demo_id}/binding-constraints",
        f"/api/cases/{demo_id}/exports/latest",
    ]
    for p in paths:
        resp = client.get(p)
        assert resp.status_code == 200, f"{p} -> {resp.status_code}: {resp.text[:200]}"
        _no_internal_paths(resp.text, tmp)

    docs = client.get(f"/api/cases/{demo_id}/documents").json()
    assert docs and all(d["is_synthetic_doc"] for d in docs)
    detail = client.get(f"/api/cases/{demo_id}/documents/{docs[0]['doc_id']}")
    assert detail.status_code == 200
    _no_internal_paths(detail.text, tmp)
    png = next((pg["png_url"] for d in docs for pg in client.get(f"/api/cases/{demo_id}/documents/{d['doc_id']}").json()["pages"] if pg["png_url"]), None)
    if png:
        img = client.get(png)
        assert img.status_code == 200 and img.headers["content-type"] == "image/png"


def test_case_list_only_exposes_clean_synthetic_cases(demo_env) -> None:
    ids = {c["deal_id"] for c in demo_env["client"].get("/api/cases").json()}
    assert ids == {demo_env["demo_id"]}


@pytest.mark.parametrize("deal_id", [REAL_DEAL, TAINTED_DEAL, "deal-doesnotexist"])
@pytest.mark.parametrize(
    "suffix", ["", "/documents", "/documents/doc-realupload01", "/fields", "/phase3", "/audit-events", "/exports/latest", "/artifacts/pages/x/y.png"]
)
def test_non_synthetic_cases_are_hidden(demo_env, deal_id, suffix) -> None:
    resp = demo_env["client"].get(f"/api/cases/{deal_id}{suffix}")
    assert resp.status_code == 404
    assert "/private/should/never/leak" not in resp.text


def test_health_is_redacted_but_keeps_ui_shape(demo_env) -> None:
    resp = demo_env["client"].get("/api/health")
    assert resp.status_code == 200
    h = resp.json()
    assert h["public_demo_mode"] is True
    assert h["database"]["url"].startswith("[redacted")
    assert h["database"]["tables"] == []
    assert h["storage"]["root"].startswith("[redacted")
    assert h["python_version"].startswith("[redacted")
    assert set(h["capabilities"]) == {"ocr", "office", "llm"}
    assert "binary" not in resp.text
    # Fields the frontend renders are still present.
    assert h["database"]["journal_mode"] == "wal"
    assert h["database"]["table_count"] == 16
    assert "selected" in h["capabilities"]["office"]
    assert "restricted_tiers_blocked_externally" in h["capabilities"]["llm"]
    _no_internal_paths(resp.text, demo_env["tmp"])


def test_api_docs_disabled(demo_env) -> None:
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert demo_env["client"].get(p).status_code == 404


# ---------------------------------------------------------------- default mode unchanged


def test_default_mode_keeps_full_local_behaviour(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "local.db"
    eng = _engine(db_path)
    sf = sessionmaker(bind=eng, autocommit=False, autoflush=False, future=True)
    init_db(target_engine=eng, session_factory=sf)
    _seed_non_public_cases(sf)
    monkeypatch.setattr(settings, "STORAGE_ROOT", tmp_path / "storage")
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setattr(settings, "PUBLIC_DEMO_MODE", False)
    monkeypatch.setattr("app.main.init_db", lambda: None)
    app = create_app()

    def _override_db():
        with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as client:
            h = client.get("/api/health").json()
            assert h["public_demo_mode"] is False
            assert not h["database"]["url"].startswith("[redacted")
            assert client.get("/openapi.json").status_code == 200
            assert {c["deal_id"] for c in client.get("/api/cases").json()} == {REAL_DEAL, TAINTED_DEAL}
            assert client.get(f"/api/cases/{REAL_DEAL}").status_code == 200
            created = client.post("/api/cases", json={"issuer_name": "Local Case Ltd", "appraisal_as_of_date": "2026-12-01"})
            assert created.status_code == 201
    finally:
        app.dependency_overrides.clear()
        eng.dispose()


def test_is_blocked_write_unit() -> None:
    assert is_blocked_write("POST", "/api/cases") is True
    assert is_blocked_write("PATCH", "/api/config/policy-rules/PC-01/verify") is True
    assert is_blocked_write("POST", "/api/cases/demo/ensure") is True
    assert is_blocked_write("POST", "/api/cases/demo/ensure/") is True
    assert is_blocked_write("GET", "/api/cases") is False
    assert is_blocked_write("OPTIONS", "/api/cases") is False
    assert is_blocked_write("POST", "/not-api") is False
