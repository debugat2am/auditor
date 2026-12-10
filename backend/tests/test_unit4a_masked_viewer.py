"""Wave 4 Unit 4A — server-side MASKED_VIEWER / fail-closed authorization regression suite (GAP-15).

Imports create_app under an alias (`build_app`) so the autouse authorized-context fixture in conftest.py
does NOT wrap it; each test installs the precise access context it is exercising (unauthenticated /
MASKED_VIEWER / authorized ANALYST). Verifies, across the six protected route groups, that restricted
INTERNAL_POLICY / RESTRICTED_EXPOSURE data is masked or 403'd for callers without clearance, that
client-supplied role headers never grant access, and that authorized sessions still see everything.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.database import get_db
from app.db.init_db import init_db
from app.db.models import (
    AuditEvent,
    ComplianceTest,
    Deal,
    DocumentPage,
    DocumentRecord,
    ExceptionRecord,
    ExposureSnapshot,
    ExtractedField,
)
from app.main import create_app as build_app  # aliased: autouse authorized override must NOT wrap this
from app.services.access_control import AccessContext, require_access_context

SECRET_GROUP = "SYNTHETIC_DEFENCE_GROUP"
SECRET_NUMBER = "99.99"
REDACTED = "[REDACTED — CONFIDENTIALITY POLICY]"


def _ctx(role: str, tier: str, authed: bool = True):
    return lambda: AccessContext(effective_role=role, max_conf_tier=tier, authenticated=authed)


_ANALYST = _ctx("ANALYST", "RESTRICTED_EXPOSURE")
_MASKED = _ctx("MASKED_VIEWER", "PUBLIC_FILING")


def _png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), (255, 255, 255)).save(path, format="PNG")


def _make_env(tmp_path: Path, monkeypatch):
    """Build an isolated app + seeded deal with restricted & public evidence. Returns (app, override)."""
    monkeypatch.delenv("AUDITOR_PRINCIPAL_USER_ID", raising=False)  # ensure production default = fail-closed
    db_path = tmp_path / "sec.db"
    storage_dir = tmp_path / "storage"
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False}, future=True
    )

    @event.listens_for(eng, "connect")
    def _pragmas(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=eng, future=True)
    init_db(target_engine=eng, session_factory=session_factory)
    monkeypatch.setattr(settings, "STORAGE_ROOT", storage_dir)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setattr("app.main.init_db", lambda: None)

    deal_id = "deal-sec"
    # restricted & public page PNGs + a restricted crop on disk
    _png(storage_dir / "pages" / deal_id / "exp_p0.png")
    _png(storage_dir / "pages" / deal_id / "pub_p0.png")
    _png(storage_dir / "crops" / deal_id / "exp_crop.png")

    with session_factory() as db:
        db.add(Deal(deal_id=deal_id, issuer_name="SecCo", segment="MAINBOARD", offer_type="MIXED",
                    appraisal_as_of_date="2026-10-15", prepared_by="analyst_default"))
        db.flush()
        db.add(DocumentRecord(doc_id="doc-exp", deal_id=deal_id, file_name="INTERNAL_exposure_memo.pdf",
                              doc_type="EXPOSURE_SUMMARY", source_tier=4, source_owner="bank_internal_desk",
                              confidentiality="RESTRICTED_EXPOSURE", sha256="a" * 64, file_path="x", page_count=1))
        db.add(DocumentRecord(doc_id="doc-pub", deal_id=deal_id, file_name="RHP_public.pdf",
                              doc_type="RHP", source_tier=1, source_owner="sebi_filing",
                              confidentiality="PUBLIC_FILING", sha256="b" * 64, file_path="y", page_count=1))
        db.flush()
        db.add(DocumentPage(page_id="pg-exp", doc_id="doc-exp", pdf_page_index=0,
                            png_uri=f"pages/{deal_id}/exp_p0.png", text_uri=None, char_count=10))
        db.add(DocumentPage(page_id="pg-pub", doc_id="doc-pub", pdf_page_index=0,
                            png_uri=f"pages/{deal_id}/pub_p0.png", text_uri=None, char_count=10))
        db.flush()
        db.add(ExtractedField(field_id="f-exp", deal_id=deal_id, doc_id="doc-exp", page_id="pg-exp",
                              field_name="existing_exposure_cr", domain="EXPOSURE", sot_domain="EXPOSURE",
                              raw_value=SECRET_NUMBER, norm_dec=SECRET_NUMBER, verbatim_quote=f"Internal {SECRET_NUMBER}",
                              section_ref="Internal Memo p.1", crop_uri=f"crops/{deal_id}/exp_crop.png",
                              val_status="OK"))
        db.add(ExtractedField(field_id="f-pub", deal_id=deal_id, doc_id="doc-pub", page_id="pg-pub",
                              field_name="offer_price", domain="OFFER", sot_domain="OFFER",
                              raw_value="100", norm_dec="100", verbatim_quote="Price 100", val_status="OK"))
        db.add(ExposureSnapshot(snapshot_id="snap-1", deal_id=deal_id, as_of_date="2026-10-15",
                                sector_group_tag=SECRET_GROUP, existing_exposure_cr="12.5", issuer_limit_cr="25"))
        db.add(ComplianceTest(test_id="ct-pc05", deal_id=deal_id, rule_id="PC-05", lifecycle_stage="PRE_IC",
                              threshold="25", actual_val="12.5", headroom="12.5", status_4state="CONDITIONAL",
                              explanation=f"Exposure for {SECRET_GROUP} within limit",
                              inputs_lineage_json=f'{{"sector_group_tag": "{SECRET_GROUP}", "existing": "12.5"}}'))
        db.add(ComplianceTest(test_id="ct-pc02", deal_id=deal_id, rule_id="PC-02", lifecycle_stage="PRE_IC",
                              threshold="2000", actual_val="96", status_4state="FAIL",
                              explanation="Market cap below floor", inputs_lineage_json='{"mcap": "96"}'))
        db.add(ExceptionRecord(exception_id="exc-pc07", deal_id=deal_id, category="POLICY_BREACH_OR_AMBIGUITY",
                               severity="CRITICAL", linked_entity_type="POLICY_RULE", linked_entity_id="PC-07",
                               trigger_detail=f"PC-07 breach vs {SECRET_GROUP} exposure {SECRET_NUMBER}",
                               resolution_status="OPEN"))
        db.add(ExceptionRecord(exception_id="exc-miss", deal_id=deal_id, category="MISSING_MANDATORY_FIELD",
                               severity="HIGH", linked_entity_type="FIELD", linked_entity_id="offer_price",
                               trigger_detail="Missing public field", resolution_status="OPEN"))
        db.add(AuditEvent(event_id="evt-1", deal_id=deal_id, actor_id="analyst_default", role="ANALYST",
                          action_type="CASE_CREATED", source_ref=f"internal://{SECRET_GROUP}",
                          before_json=None, after_json=f'{{"exposure": "{SECRET_NUMBER}"}}',
                          reason=f"Seeded {SECRET_GROUP}"))
        db.commit()

    app = build_app()

    def _override_db():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    return app, eng, deal_id


def _assert_no_leak(text: str) -> None:
    assert SECRET_GROUP not in text, f"restricted group tag leaked: {text[:200]}"
    assert SECRET_NUMBER not in text, f"restricted exposure number leaked: {text[:200]}"


# ---------------------------------------------------------------------------
# (i) Unauthenticated / header-spoof — MUST fail closed
# ---------------------------------------------------------------------------

def test_4a_unauthenticated_fail_closed_and_header_spoof_ignored(tmp_path, monkeypatch) -> None:
    app, eng, deal_id = _make_env(tmp_path, monkeypatch)  # no require_access_context override -> real default
    try:
        with TestClient(app) as c:
            spoof = {"X-AUditor-Role": "ANALYST", "X-AUditor-Role ": "REVIEWER"}
            # documents: restricted masked, public visible — even WITH a spoofed role header
            docs = c.get(f"/api/cases/{deal_id}/documents", headers=spoof).json()
            by_id = {d["doc_id"]: d for d in docs}
            assert by_id["doc-exp"]["file_name"] == REDACTED
            assert by_id["doc-exp"]["source_owner"] == REDACTED
            assert by_id["doc-pub"]["file_name"] == "RHP_public.pdf"
            # document detail text/pngs stripped
            det = c.get(f"/api/cases/{deal_id}/documents/doc-exp", headers=spoof).json()
            assert all(p["png_url"] is None for p in det["pages"])
            # artifacts: restricted 403, public 200
            assert c.get(f"/api/cases/{deal_id}/artifacts/pages/{deal_id}/exp_p0.png").status_code == 403
            assert c.get(f"/api/cases/{deal_id}/artifacts/crops/{deal_id}/exp_crop.png").status_code == 403
            assert c.get(f"/api/cases/{deal_id}/artifacts/pages/{deal_id}/pub_p0.png").status_code == 200
            # fields: restricted value masked, public visible
            fields = {f["field_id"]: f for f in c.get(f"/api/cases/{deal_id}/fields").json()["fields"]}
            assert fields["f-exp"]["raw_value"] == REDACTED and fields["f-exp"]["crop_url"] is None
            assert fields["f-pub"]["raw_value"] == "100"
            # exceptions: policy-breach detail masked, public missing-field visible
            excs = {e["exception_id"]: e for e in c.get(f"/api/cases/{deal_id}/exceptions").json()}
            assert excs["exc-pc07"]["trigger_detail"] == REDACTED
            assert excs["exc-miss"]["trigger_detail"] == "Missing public field"
            # phase3: PC-05 exposure payload masked, PC-02 public verdict intact
            ph = c.get(f"/api/cases/{deal_id}/phase3").json()
            tests = {t["rule_id"]: t for t in ph["compliance_tests"]}
            assert tests["PC-05"]["actual_val"] == REDACTED and tests["PC-05"]["inputs_lineage"] == {}
            assert tests["PC-02"]["status_4state"] == "FAIL"
            # audit: sensitive payload masked
            ae = c.get(f"/api/cases/{deal_id}/audit-events").json()
            assert ae[0]["source_ref"] == REDACTED and ae[0]["reason"] == REDACTED
            # writes & exports fail closed
            assert c.post(f"/api/cases/{deal_id}/evaluate", json={}).status_code == 403
            assert c.post("/api/cases", json={"issuer_name": "XCo", "segment": "MAINBOARD",
                          "offer_type": "FRESH", "appraisal_as_of_date": "2026-01-01",
                          "prepared_by": "analyst"}).status_code == 403
            assert c.post(f"/api/cases/{deal_id}/exports/generate", json={}).status_code == 403
            assert c.get(f"/api/cases/{deal_id}/exports/latest").status_code == 403
            # zero-leak sweep across all masked read payloads
            for url in (f"/api/cases/{deal_id}/documents", f"/api/cases/{deal_id}/documents/doc-exp",
                        f"/api/cases/{deal_id}/fields", f"/api/cases/{deal_id}/exceptions",
                        f"/api/cases/{deal_id}/phase3", f"/api/cases/{deal_id}/audit-events"):
                _assert_no_leak(c.get(url, headers=spoof).text)
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# (ii) Authenticated MASKED_VIEWER — same confidentiality masking; writes denied
# ---------------------------------------------------------------------------

def test_4a_masked_viewer_masks_restricted_and_blocks_writes(tmp_path, monkeypatch) -> None:
    app, eng, deal_id = _make_env(tmp_path, monkeypatch)
    app.dependency_overrides[require_access_context] = _MASKED
    try:
        with TestClient(app) as c:
            docs = {d["doc_id"]: d for d in c.get(f"/api/cases/{deal_id}/documents").json()}
            assert docs["doc-exp"]["file_name"] == REDACTED
            assert c.get(f"/api/cases/{deal_id}/artifacts/pages/{deal_id}/exp_p0.png").status_code == 403
            assert c.get(f"/api/cases/{deal_id}/artifacts/pages/{deal_id}/pub_p0.png").status_code == 200
            fields = {f["field_id"]: f for f in c.get(f"/api/cases/{deal_id}/fields").json()["fields"]}
            assert fields["f-exp"]["raw_value"] == REDACTED
            assert c.post(f"/api/cases/{deal_id}/evaluate", json={}).status_code == 403
            assert c.post(f"/api/cases/{deal_id}/exports/generate", json={}).status_code == 403
            assert c.get(f"/api/cases/{deal_id}/exports/latest").status_code == 403
            _assert_no_leak(c.get(f"/api/cases/{deal_id}/phase3").text)
            _assert_no_leak(c.get(f"/api/cases/{deal_id}/audit-events").text)
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# (iii) Authorized ANALYST — full visibility and write access
# ---------------------------------------------------------------------------

def test_4a_authorized_analyst_sees_everything_and_can_write(tmp_path, monkeypatch) -> None:
    app, eng, deal_id = _make_env(tmp_path, monkeypatch)
    app.dependency_overrides[require_access_context] = _ANALYST
    try:
        with TestClient(app) as c:
            docs = {d["doc_id"]: d for d in c.get(f"/api/cases/{deal_id}/documents").json()}
            assert docs["doc-exp"]["file_name"] == "INTERNAL_exposure_memo.pdf"
            assert docs["doc-exp"]["source_owner"] == "bank_internal_desk"
            assert c.get(f"/api/cases/{deal_id}/artifacts/pages/{deal_id}/exp_p0.png").status_code == 200
            assert c.get(f"/api/cases/{deal_id}/artifacts/crops/{deal_id}/exp_crop.png").status_code == 200
            fields = {f["field_id"]: f for f in c.get(f"/api/cases/{deal_id}/fields").json()["fields"]}
            assert fields["f-exp"]["raw_value"] == SECRET_NUMBER
            assert fields["f-exp"]["crop_url"] is not None
            excs = {e["exception_id"]: e for e in c.get(f"/api/cases/{deal_id}/exceptions").json()}
            assert SECRET_GROUP in excs["exc-pc07"]["trigger_detail"]
            tests = {t["rule_id"]: t for t in c.get(f"/api/cases/{deal_id}/phase3").json()["compliance_tests"]}
            assert tests["PC-05"]["actual_val"] == "12.5"
            assert tests["PC-05"]["inputs_lineage"].get("sector_group_tag") == SECRET_GROUP
            ae = c.get(f"/api/cases/{deal_id}/audit-events").json()
            assert ae[0]["reason"] == f"Seeded {SECRET_GROUP}"
            # authorized write succeeds (and exports manifest lookup is permitted -> 200)
            created = c.post("/api/cases", json={"issuer_name": "NewCo", "segment": "MAINBOARD",
                             "offer_type": "FRESH", "appraisal_as_of_date": "2026-01-01", "prepared_by": "analyst"})
            assert created.status_code == 201
            assert c.get(f"/api/cases/{deal_id}/exports/latest").status_code == 200
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# Server-side principal resolution (NEVER from client headers)
# ---------------------------------------------------------------------------

def test_4a_env_principal_resolves_server_side_only(tmp_path, monkeypatch) -> None:
    """A server-configured AUDITOR_PRINCIPAL_USER_ID maps to the seeded MASKED_VIEWER role (PUBLIC_FILING);
    client role headers remain ignored. Default (unset) stays fail-closed."""
    app, eng, deal_id = _make_env(tmp_path, monkeypatch)  # real require_access_context
    monkeypatch.setenv("AUDITOR_PRINCIPAL_USER_ID", "viewer_masked")  # seeded MASKED_VIEWER / PUBLIC_FILING
    try:
        with TestClient(app) as c:
            docs = {d["doc_id"]: d for d in c.get(
                f"/api/cases/{deal_id}/documents", headers={"X-AUditor-Role": "ANALYST"}).json()}
            assert docs["doc-exp"]["file_name"] == REDACTED  # masked despite ANALYST header spoof
    finally:
        eng.dispose()
