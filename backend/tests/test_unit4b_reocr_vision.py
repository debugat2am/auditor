"""Wave 4 Unit 4B — Exhibit A Re-OCR, guarded Vision fallback, reviewer-note PATCH & Decimal stop-loss.

Imports create_app under an alias (`build_app`) so the autouse authorized-context fixture in conftest.py
does NOT wrap it; each test installs the exact access context it exercises. Verifies:
  * Local/offline Re-OCR updates the field, preserves the original value in the audit ledger, and honors
    Unit 4A write + confidentiality gates.
  * Vision fallback is disabled by default (no external call) and, even when an external provider is
    enabled, is strictly restricted to PUBLIC_FILING PRICE_BAND_AD documents — ineligible docs
    (RHP / RESTRICTED_EXPOSURE / non-ad) 403 BEFORE the provider is ever invoked.
  * The reviewer-note PATCH endpoint requires write access and logs an audit event.
  * ScenarioView surfaces the backend Decimal stop-loss (no JS float recompute) without touching exports.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.database import get_db
from app.db.init_db import init_db
from app.db.models import (
    AuditEvent,
    CalculatedMetric,
    ComplianceTest,
    Deal,
    DocumentPage,
    DocumentRecord,
    ExtractedField,
    InvestmentScenario,
)
from app.main import create_app as build_app  # aliased so the autouse authorized override does NOT wrap it
from app.services.access_control import AccessContext, require_access_context
from app.services.ocr_provider import OCRResult

ORIGINAL_AD_VALUE = "ORIGINAL-AD-VALUE"
REOCR_TEXT = "RE-OCR-LOCAL-TEXT"
VISION_TEXT = "VISION-EXTRACTED-TEXT"


def _ctx(role: str, tier: str, authed: bool = True):
    return lambda: AccessContext(effective_role=role, max_conf_tier=tier, authenticated=authed)


_ANALYST = _ctx("ANALYST", "RESTRICTED_EXPOSURE")
_MASKED = _ctx("MASKED_VIEWER", "PUBLIC_FILING")


def _png(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (16, 16), (255, 255, 255)).save(path, format="PNG")


class _FakeLocalOCR:
    """Deterministic local OCR stand-in (no network) used to assert the Re-OCR endpoint path."""

    name = "rapidocr_fake"

    def __init__(self) -> None:
        self.called = 0

    def extract_text(self, image_bytes: bytes) -> OCRResult:
        self.called += 1
        return OCRResult(text=REOCR_TEXT, confidence=0.91, lines=[], provider=self.name)


class _MockVision:
    """Mock external Vision provider; records whether an outbound call was attempted."""

    name = "vision_mock"

    def __init__(self, enabled: bool) -> None:
        self._enabled = enabled
        self.calls = 0

    def is_enabled(self) -> bool:
        return self._enabled

    def run_vision_ocr(self, image_bytes: bytes, *, mime: str = "image/png") -> OCRResult:
        self.calls += 1
        return OCRResult(text=VISION_TEXT, confidence=0.88, lines=[], provider=self.name)


def _make_env(tmp_path: Path, monkeypatch):
    """Build an isolated app + a deal seeded with public-ad, RHP, and restricted docs (each with a crop)."""
    monkeypatch.delenv("AUDITOR_PRINCIPAL_USER_ID", raising=False)
    db_path = tmp_path / "u4b.db"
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
    # Default offline posture for vision unless a test opts in.
    monkeypatch.setattr(settings, "LLM_PROVIDER", "offline")
    monkeypatch.setattr(settings, "VISION_FALLBACK_ENABLED", False)

    deal_id = "deal-4b"
    _png(storage_dir / "crops" / deal_id / "ad_crop.png")
    _png(storage_dir / "crops" / deal_id / "rhp_crop.png")
    _png(storage_dir / "crops" / deal_id / "exp_crop.png")

    with session_factory() as db:
        db.add(Deal(deal_id=deal_id, issuer_name="AdCo", segment="MAINBOARD", offer_type="MIXED",
                    appraisal_as_of_date="2026-10-15", prepared_by="analyst_default"))
        db.flush()
        db.add(DocumentRecord(doc_id="doc-ad", deal_id=deal_id, file_name="price_band_ad.pdf",
                              doc_type="PRICE_BAND_AD", source_tier=2, source_owner="exchange_public",
                              confidentiality="PUBLIC_FILING", sha256="a" * 64, file_path="x", page_count=1))
        db.add(DocumentRecord(doc_id="doc-rhp", deal_id=deal_id, file_name="rhp.pdf",
                              doc_type="RHP", source_tier=1, source_owner="sebi_filing",
                              confidentiality="PUBLIC_FILING", sha256="b" * 64, file_path="y", page_count=1))
        db.add(DocumentRecord(doc_id="doc-exp", deal_id=deal_id, file_name="INTERNAL_exposure.pdf",
                              doc_type="EXPOSURE_SUMMARY", source_tier=4, source_owner="bank_internal_desk",
                              confidentiality="RESTRICTED_EXPOSURE", sha256="c" * 64, file_path="z", page_count=1))
        db.flush()
        db.add(ExtractedField(field_id="f-ad", deal_id=deal_id, doc_id="doc-ad",
                              field_name="price_band_high", domain="OFFER", sot_domain="OFFER",
                              raw_value=ORIGINAL_AD_VALUE, norm_dec=None, verbatim_quote="Ad quote",
                              crop_uri=f"crops/{deal_id}/ad_crop.png", extraction_method="DETERMINISTIC_TEXT",
                              confidence=0.4, val_status="OK"))
        db.add(ExtractedField(field_id="f-rhp", deal_id=deal_id, doc_id="doc-rhp",
                              field_name="offer_size_cr", domain="OFFER", sot_domain="OFFER",
                              raw_value="500", verbatim_quote="RHP quote",
                              crop_uri=f"crops/{deal_id}/rhp_crop.png", val_status="OK"))
        db.add(ExtractedField(field_id="f-exp", deal_id=deal_id, doc_id="doc-exp",
                              field_name="existing_exposure_cr", domain="EXPOSURE", sot_domain="EXPOSURE",
                              raw_value="99.99", verbatim_quote="Internal 99.99",
                              crop_uri=f"crops/{deal_id}/exp_crop.png", val_status="OK"))
        db.add(ComplianceTest(test_id="ct-pc01", deal_id=deal_id, rule_id="PC-01", lifecycle_stage="PRE_IC",
                              threshold="BBB-", actual_val="BBB+", status_4state="PASS",
                              explanation="Rating eligibility", inputs_lineage_json='{"rating": "BBB+"}'))
        # Scenario + stored Decimal stop-loss metric for the surfacing test.
        db.add(InvestmentScenario(scenario_id="sc-1", deal_id=deal_id, input_mode="ALLOTMENT_CR",
                                  lots_or_shares="5.00", assumed_price_inr="220", scenario_ver=1, status="ACTIVE"))
        db.flush()
        db.add(CalculatedMetric(calc_id="calc-sl", deal_id=deal_id, scenario_id="sc-1",
                                metric_code="scenario_stop_loss_trigger_inr",
                                formula="assumed_price_inr * 0.95",
                                unrounded_dec_str="209.00", rounded_display_str="209.00", unit="INR"))
        db.commit()

    app = build_app()

    def _override_db():
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    return app, eng, session_factory, deal_id


# ---------------------------------------------------------------------------
# Re-OCR (local / offline)
# ---------------------------------------------------------------------------

def test_4b_reocr_local_authorized_updates_and_preserves_original(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    fake = _FakeLocalOCR()
    monkeypatch.setattr("app.api.routes.extraction.get_ocr_provider", lambda *_a, **_k: fake)
    app.dependency_overrides[require_access_context] = _ANALYST
    try:
        with TestClient(app) as c:
            r = c.post(f"/api/cases/{deal_id}/fields/f-ad/re-ocr")
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["raw_value"] == REOCR_TEXT
            assert body["extraction_method"] == "OCR_REOCR"
            assert fake.called == 1
        # audit event logged with the ORIGINAL value preserved in before_json
        with session_factory() as db:
            evt = db.execute(
                select(AuditEvent).where(AuditEvent.action_type == "FIELD_REOCR_CROP")
            ).scalars().first()
            assert evt is not None
            assert ORIGINAL_AD_VALUE in (evt.before_json or "")
            fld = db.get(ExtractedField, "f-ad")
            assert fld.raw_value == REOCR_TEXT
    finally:
        app.dependency_overrides.clear()


def test_4b_reocr_restricted_crop_blocked_without_clearance(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    fake = _FakeLocalOCR()
    monkeypatch.setattr("app.api.routes.extraction.get_ocr_provider", lambda *_a, **_k: fake)
    app.dependency_overrides[require_access_context] = _MASKED  # PUBLIC_FILING clearance only
    try:
        with TestClient(app) as c:
            r = c.post(f"/api/cases/{deal_id}/fields/f-exp/re-ocr")
            assert r.status_code == 403, r.text
            assert fake.called == 0
        with session_factory() as db:
            assert db.get(ExtractedField, "f-exp").raw_value == "99.99"  # unchanged
    finally:
        app.dependency_overrides.clear()


def test_4b_reocr_write_guard_unauthenticated(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    fake = _FakeLocalOCR()
    monkeypatch.setattr("app.api.routes.extraction.get_ocr_provider", lambda *_a, **_k: fake)
    # no require_access_context override -> real fail-closed default
    try:
        with TestClient(app) as c:
            r = c.post(f"/api/cases/{deal_id}/fields/f-ad/re-ocr")
            assert r.status_code == 403, r.text
            assert fake.called == 0
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Vision fallback (guarded external)
# ---------------------------------------------------------------------------

def test_4b_vision_disabled_offline_makes_no_external_call(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    mock = _MockVision(enabled=False)  # mirrors real offline is_enabled()==False
    monkeypatch.setattr("app.api.routes.extraction.get_vision_provider", lambda: mock)
    app.dependency_overrides[require_access_context] = _ANALYST
    try:
        with TestClient(app) as c:
            r = c.post(f"/api/cases/{deal_id}/fields/f-ad/vision-fallback")  # eligible public ad
            assert r.status_code == 409, r.text  # disabled diagnostic
            assert "No external call" in r.json()["detail"]
            assert mock.calls == 0
    finally:
        app.dependency_overrides.clear()


def test_4b_vision_ineligible_docs_403_before_provider_even_when_enabled(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    mock = _MockVision(enabled=True)  # provider fully enabled
    monkeypatch.setattr("app.api.routes.extraction.get_vision_provider", lambda: mock)
    app.dependency_overrides[require_access_context] = _ANALYST
    try:
        with TestClient(app) as c:
            # RHP is PUBLIC_FILING but NOT a price-band ad -> must 403 and never call the provider
            r_rhp = c.post(f"/api/cases/{deal_id}/fields/f-rhp/vision-fallback")
            assert r_rhp.status_code == 403, r_rhp.text
            # RESTRICTED_EXPOSURE document -> must 403 and never call the provider
            r_exp = c.post(f"/api/cases/{deal_id}/fields/f-exp/vision-fallback")
            assert r_exp.status_code == 403, r_exp.text
            assert mock.calls == 0  # no external transmission for ineligible documents
    finally:
        app.dependency_overrides.clear()


def test_4b_vision_eligible_public_ad_succeeds_when_enabled(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    mock = _MockVision(enabled=True)
    monkeypatch.setattr("app.api.routes.extraction.get_vision_provider", lambda: mock)
    app.dependency_overrides[require_access_context] = _ANALYST
    try:
        with TestClient(app) as c:
            r = c.post(f"/api/cases/{deal_id}/fields/f-ad/vision-fallback")
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["raw_value"] == VISION_TEXT
            assert body["extraction_method"] == "VISION_FALLBACK"
            assert mock.calls == 1
        with session_factory() as db:
            evt = db.execute(
                select(AuditEvent).where(AuditEvent.action_type == "VISION_FALLBACK_CROP")
            ).scalars().first()
            assert evt is not None
            assert ORIGINAL_AD_VALUE in (evt.before_json or "")
    finally:
        app.dependency_overrides.clear()


def test_4b_vision_write_guard_unauthenticated(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    mock = _MockVision(enabled=True)
    monkeypatch.setattr("app.api.routes.extraction.get_vision_provider", lambda: mock)
    try:
        with TestClient(app) as c:
            r = c.post(f"/api/cases/{deal_id}/fields/f-ad/vision-fallback")
            assert r.status_code == 403, r.text
            assert mock.calls == 0
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Reviewer-note PATCH
# ---------------------------------------------------------------------------

def test_4b_compliance_note_persist_and_audit_authorized(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    app.dependency_overrides[require_access_context] = _ANALYST
    try:
        with TestClient(app) as c:
            r = c.patch(
                f"/api/cases/{deal_id}/compliance/ct-pc01/note",
                json={"reviewer_note": "Checked rating basis against RHP.", "reviewer_id": "reviewer_x"},
            )
            assert r.status_code == 200, r.text
            assert r.json()["reviewer_note"] == "Checked rating basis against RHP."
        with session_factory() as db:
            assert db.get(ComplianceTest, "ct-pc01").reviewer_note == "Checked rating basis against RHP."
            evt = db.execute(
                select(AuditEvent).where(AuditEvent.action_type == "COMPLIANCE_NOTE_UPDATED")
            ).scalars().first()
            assert evt is not None
    finally:
        app.dependency_overrides.clear()


def test_4b_compliance_note_write_guard_unauthenticated(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as c:
            r = c.patch(
                f"/api/cases/{deal_id}/compliance/ct-pc01/note",
                json={"reviewer_note": "unauthorized attempt"},
            )
            assert r.status_code == 403, r.text
        with session_factory() as db:
            assert db.get(ComplianceTest, "ct-pc01").reviewer_note is None
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Decimal stop-loss surfacing
# ---------------------------------------------------------------------------

def test_4b_stop_loss_decimal_surfaced_from_backend_metric(tmp_path, monkeypatch) -> None:
    app, eng, session_factory, deal_id = _make_env(tmp_path, monkeypatch)
    app.dependency_overrides[require_access_context] = _ANALYST
    try:
        with TestClient(app) as c:
            summary = c.get(f"/api/cases/{deal_id}/phase3").json()
            scen = {s["scenario_id"]: s for s in summary["scenarios"]}
            assert scen["sc-1"]["stop_loss_trigger_inr"] == "209.00"
            assert summary["active_scenario"]["stop_loss_trigger_inr"] == "209.00"
    finally:
        app.dependency_overrides.clear()
