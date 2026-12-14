"""Re-OCR and gated Vision fallback: isolation (403), audit logging, offline behaviour."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.models import AuditEvent
from app.services.llm_adapter import GeminiAdapter
from app.services.ocr_provider import OCRResult
from test_phase2_pipeline import _make_isolated_client


def _setup_case(client: TestClient) -> tuple[str, list[dict]]:
    deal_id = client.post(
        "/api/cases",
        json={
            "issuer_name": "Synthetic Aero Optics Ltd (DEMO)",
            "segment": "MAINBOARD",
            "offer_type": "MIXED",
            "appraisal_as_of_date": "2026-10-15",
            "prepared_by": "analyst_test",
            "is_synthetic_demo": True,
        },
    ).json()["deal_id"]
    assert client.post(f"/api/cases/{deal_id}/load-synthetic-demo").status_code == 200
    assert client.post(f"/api/cases/{deal_id}/extract", json={}).status_code == 200
    data = client.get(f"/api/cases/{deal_id}/fields").json()
    fields = data if isinstance(data, list) else data.get("fields", data)
    return deal_id, fields


def _first(fields, pred):
    return next(f for f in fields if pred(f))


def _audit_actions(session_factory, deal_id: str) -> list[str]:
    with session_factory() as db:
        return [e.action_type for e in db.query(AuditEvent).filter(AuditEvent.deal_id == deal_id).all()]


def test_vision_fallback_isolation_offline_and_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, eng, session_factory = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            deal_id, fields = _setup_case(client)
            ad_field = _first(fields, lambda f: f.get("doc_type") == "PRICE_BAND_AD" and f.get("crop_url"))
            # Restricted docs are parsed locally (no extracted rows), so attach a field to each tier directly.
            from app.db.models import DocumentRecord, ExtractedField

            restricted = []
            with session_factory() as db:
                for d in db.query(DocumentRecord).filter(
                    DocumentRecord.deal_id == deal_id,
                    DocumentRecord.confidentiality.in_(["INTERNAL_POLICY", "RESTRICTED_EXPOSURE"]),
                ).all():
                    fid = f"fld-test-{d.confidentiality.lower()}"
                    db.add(ExtractedField(
                        field_id=fid, deal_id=deal_id, doc_id=d.doc_id, field_name="issuer_limit_cr",
                        domain="risks_governance", sot_domain="policy_exposure", raw_value="20.00",
                    ))
                    restricted.append({"field_id": fid, "confidentiality": d.confidentiality})
                db.commit()
            assert len(restricted) == 2
            tiers_checked = set()
            for f in restricted:
                if f["confidentiality"] in tiers_checked:
                    continue
                tiers_checked.add(f["confidentiality"])
                r = client.post(f"/api/cases/{deal_id}/fields/{f['field_id']}/vision-fallback", json={})
                assert r.status_code == 403, f["confidentiality"]
            assert _audit_actions(session_factory, deal_id).count("VISION_FALLBACK_REFUSED") == len(tiers_checked)

            # Offline mode on a permitted public ad crop -> clear "not configured" + audit row
            r = client.post(f"/api/cases/{deal_id}/fields/{ad_field['field_id']}/vision-fallback", json={})
            assert r.status_code == 200
            body = r.json()
            assert body["status"] == "NOT_CONFIGURED" and "not configured" in body["message"].lower()
            assert "VISION_FALLBACK_NOT_CONFIGURED" in _audit_actions(session_factory, deal_id)

            # Configured provider (mocked) -> allowed only on the public ad, logged as USED
            class _FakeGemini(GeminiAdapter):
                def __init__(self):
                    super().__init__(api_key="x")

                def generate_vision(self, prompt, image_png, confidentiality):
                    self.ensure_external_egress_allowed(confidentiality)
                    return "Rs. 95 to Rs. 100 per equity share"

            monkeypatch.setattr("app.services.ocr_review_service.get_llm_adapter", lambda: _FakeGemini())
            r = client.post(f"/api/cases/{deal_id}/fields/{ad_field['field_id']}/vision-fallback", json={"actor_id": "analyst_x"})
            assert r.status_code == 200 and r.json()["status"] == "OK"
            assert r.json()["numeric_guess"] == "95"
            r = client.post(f"/api/cases/{deal_id}/fields/{restricted[0]['field_id']}/vision-fallback", json={})
            assert r.status_code == 403  # still refused even when a cloud provider is configured
            actions = _audit_actions(session_factory, deal_id)
            assert "VISION_FALLBACK_USED" in actions
            # Older exports sometimes kept a full-page PNG under a crop filename.
            from app.config import settings
            from app.db.models import DocumentPage

            with session_factory() as db:
                stored = db.get(ExtractedField, ad_field["field_id"])
                page = db.get(DocumentPage, stored.page_id)
                (settings.STORAGE_ROOT / stored.crop_uri).write_bytes((settings.STORAGE_ROOT / page.png_uri).read_bytes())
            r = client.post(f"/api/cases/{deal_id}/fields/{ad_field['field_id']}/vision-fallback", json={})
            assert r.status_code == 404
            # A page render is still available locally when the field crop disappears.
            with session_factory() as db:
                stored = db.get(ExtractedField, ad_field["field_id"])
                stored.crop_uri = None
                db.commit()
            r = client.post(f"/api/cases/{deal_id}/fields/{ad_field['field_id']}/vision-fallback", json={})
            assert r.status_code == 404
            actions_after = _audit_actions(session_factory, deal_id)
            assert actions_after.count("VISION_FALLBACK_USED") == actions.count("VISION_FALLBACK_USED")
            assert actions_after.count("VISION_FALLBACK_REFUSED") == actions.count("VISION_FALLBACK_REFUSED") + 2
            # Non-ad public docs (e.g. RHP) are also outside the permitted scope
            rhp_field = _first(fields, lambda f: f.get("doc_type") == "RHP")
            assert client.post(f"/api/cases/{deal_id}/fields/{rhp_field['field_id']}/vision-fallback", json={}).status_code == 403
    finally:
        eng.dispose()


def test_re_ocr_returns_candidates_with_alternate_engine_and_audits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, eng, session_factory = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            deal_id, fields = _setup_case(client)
            ad_field = _first(fields, lambda f: f.get("doc_type") == "PRICE_BAND_AD" and f.get("crop_url"))

            class _AltEngine:
                name = "tesseract"

                def is_available(self):
                    return True

                def extract_text(self, image_bytes):
                    return OCRResult(text="Price Band Rs. 95 - Rs. 100", confidence=0.9, provider="tesseract")

            monkeypatch.setattr("app.services.ocr_review_service.get_alternate_ocr_provider", lambda cur: _AltEngine())
            r = client.post(f"/api/cases/{deal_id}/fields/{ad_field['field_id']}/re-ocr", json={})
            assert r.status_code == 200
            body = r.json()
            assert body["status"] == "OK" and body["local_only"] is True
            assert body["candidates"][0]["engine"] == "tesseract"
            assert body["candidates"][0]["numeric_guess"] == "95"
            assert "RE_OCR_RUN" in _audit_actions(session_factory, deal_id)
            assert client.post(f"/api/cases/{deal_id}/fields/nope/re-ocr", json={}).status_code == 404
    finally:
        eng.dispose()
