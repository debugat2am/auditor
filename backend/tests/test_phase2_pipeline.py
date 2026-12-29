"""Phase 2 end-to-end tests: ingestion, OCR, citations, conflicts, and confidentiality."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.database import get_db
from app.db.init_db import init_db
from app.db.models import AuditEvent, Deal, DocumentRecord, ExposureSnapshot
from app.main import create_app
from app.services.citation_validator import verify_quote_and_value_on_page
from app.services.llm_adapter import BaseLLMAdapter, LLMRequest, LLMResponse
from app.services.synthetic_bundle import generate_synthetic_demo_bundle


def _make_isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "phase2_test.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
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
    monkeypatch.setattr(settings, "STORAGE_ROOT", storage_dir)
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setattr("app.main.init_db", lambda: None)

    app = create_app()

    def _override_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    return app, eng, session_factory


def test_citation_validator_rejects_hallucinated_values_and_quotes() -> None:
    page_text = (
        "Restated Consolidated Revenue from Operations for FY26 was 3100.00 INR Million.\n"
        "Price Band: Rs. 210 to Rs. 220 per Equity Share."
    )

    ok = verify_quote_and_value_on_page(
        page_text=page_text,
        raw_value="3100.00",
        verbatim_quote="Revenue from Operations for FY26 was 3100.00 INR Million",
    )
    assert ok.passed is True

    bad_quote = verify_quote_and_value_on_page(
        page_text=page_text,
        raw_value="3100.00",
        verbatim_quote="Revenue was 3100.00 USD Billion guaranteed forever",
    )
    assert bad_quote.passed is False

    bad_value = verify_quote_and_value_on_page(
        page_text=page_text,
        raw_value="9999.99",
        verbatim_quote="Revenue from Operations for FY26 was 3100.00 INR Million",
    )
    assert bad_value.passed is False


def test_corrupted_empty_duplicate_and_superseding_uploads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, eng, session_factory = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            case_resp = client.post(
                "/api/cases",
                json={
                    "issuer_name": "Synthetic Upload Edge Issuer Ltd",
                    "segment": "MAINBOARD",
                    "offer_type": "MIXED",
                    "appraisal_as_of_date": "2026-10-15",
                    "prepared_by": "analyst_test",
                    "is_synthetic_demo": True,
                },
            )
            deal_id = case_resp.json()["deal_id"]

            # 1. Empty upload -> HTTP 400
            r_empty = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": ("empty.pdf", b"", "application/pdf")},
            )
            assert r_empty.status_code == 400

            # 2. Fake / corrupted PDF -> HTTP 400
            r_bad_pdf = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": ("corrupted.pdf", b"%PDF-1.4\n%%truncated-garbage", "application/pdf")},
            )
            assert r_bad_pdf.status_code == 400

            # 3. Unsupported extension -> HTTP 400
            r_exe = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
            )
            assert r_exe.status_code == 400

            # Verify zero failed documents persisted
            assert client.get(f"/api/cases/{deal_id}/documents").json() == []

            # 4. Valid RHP upload -> HTTP 201
            bundle = generate_synthetic_demo_bundle("Synthetic Upload Edge Issuer Ltd")
            rhp = bundle[0]
            r_ok = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": (rhp.file_name, rhp.content, "application/pdf")},
                data={"doc_type": rhp.doc_type, "confidentiality": rhp.confidentiality, "version_dt": rhp.version_dt},
            )
            assert r_ok.status_code == 201
            first_doc_id = r_ok.json()["document"]["doc_id"]

            # 5. Exact duplicate upload -> HTTP 409 + DUPLICATE_DOCUMENT_REJECTED audit event
            r_dup = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": ("copy_of_rhp.pdf", rhp.content, "application/pdf")},
            )
            assert r_dup.status_code == 409
            assert r_dup.json()["detail"]["error"] == "DUPLICATE_DOCUMENT"

            with session_factory() as db:
                dup_events = (
                    db.query(AuditEvent)
                    .filter(AuditEvent.deal_id == deal_id, AuditEvent.action_type == "DUPLICATE_DOCUMENT_REJECTED")
                    .all()
                )
                assert len(dup_events) == 1

            # 6. Upload addendum superseding first document
            addendum_bytes = bundle[2].content  # distinct valid PDF bytes
            r_sup = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": ("synthetic_rhp_addendum.pdf", addendum_bytes, "application/pdf")},
                data={"doc_type": "RHP_ADDENDUM", "supersedes_doc_id": first_doc_id},
            )
            assert r_sup.status_code == 201
            assert r_sup.json()["document"]["supersedes_doc_id"] == first_doc_id

            all_docs = client.get(f"/api/cases/{deal_id}/documents").json()
            old_doc = next(d for d in all_docs if d["doc_id"] == first_doc_id)
            assert old_doc["is_active"] is False
    finally:
        eng.dispose()


def test_multidoc_ocr_table_citations_conflicts_and_confidentiality(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, eng, session_factory = _make_isolated_client(tmp_path, monkeypatch)

    # Spy LLM adapter that would record ANY call and attempts to emit a hallucinated field
    llm_calls: list[str] = []

    class _SpyHallucinatingPublicAdapter(BaseLLMAdapter):
        provider_name = "spy_mock"

        def status(self):
            return {"provider": self.provider_name, "mode": "test_spy"}

        def generate(self, request: LLMRequest) -> LLMResponse:
            self.ensure_external_egress_allowed(request.confidentiality)
            llm_calls.append(request.confidentiality)
            # Emit one hallucinated non-cited item which citation_validator MUST drop!
            return LLMResponse(
                provider=self.provider_name,
                model="spy-v0",
                mode="test_spy",
                text='[{"field_name": "anchor_total_shares", "raw_value": "9999999", "verbatim_quote": "Fabricated quote not in PDF"}]',
            )

    monkeypatch.setattr("app.services.extractor.get_llm_adapter", lambda: _SpyHallucinatingPublicAdapter())

    try:
        with TestClient(app) as client:
            case_resp = client.post(
                "/api/cases",
                json={
                    "issuer_name": "Synthetic Aero Optics Ltd",
                    "segment": "MAINBOARD",
                    "offer_type": "MIXED",
                    "appraisal_as_of_date": "2026-10-15",
                    "prepared_by": "analyst_test",
                    "is_synthetic_demo": True,
                },
            )
            deal_id = case_resp.json()["deal_id"]

            # Load complete synthetic 5-document multi-format bundle via endpoint
            demo_resp = client.post(f"/api/cases/{deal_id}/load-synthetic-demo")
            assert demo_resp.status_code == 200
            uploaded = demo_resp.json()
            assert len(uploaded) == 5

            # Verify scanned FE price-band ad triggered RapidOCR with 0 digital pages
            scanned_doc = next(u for u in uploaded if u["document"]["doc_type"] == "PRICE_BAND_AD")
            assert scanned_doc["ocr_pages"] == 1
            assert scanned_doc["digital_pages"] == 0

            # Verify Digital RHP had 3 digital pages and pdfplumber table detected
            rhp_doc = next(u for u in uploaded if u["document"]["doc_type"] == "RHP")
            assert rhp_doc["digital_pages"] == 3
            assert rhp_doc["tables_detected"] >= 1

            # Verify Page Index Inspector returns PNG URLs + printed page F-1
            rhp_detail = client.get(f"/api/cases/{deal_id}/documents/{rhp_doc['document']['doc_id']}").json()
            assert rhp_detail["pages"][1]["printed_page_label"] == "F-1"
            assert rhp_detail["pages"][1]["png_url"].startswith(f"/api/cases/{deal_id}/artifacts/pages/")

            # Upload a Tier-6 sample template (.xlsx mock via CSV or XLSX? Use valid TXT sample template) -> blocked from SOT!
            tpl_resp = client.post(
                f"/api/cases/{deal_id}/documents",
                files={"file": ("sample_ipo_template.txt", b"Issuer Legal Name: FAKE TEMPLATE NAME TO IGNORE\n", "text/plain")},
                data={"doc_type": "SAMPLE_TEMPLATE", "confidentiality": "PUBLIC_FILING"},
            )
            assert tpl_resp.status_code == 201
            assert any("TIER_6_TEMPLATE_ONLY" in w for w in tpl_resp.json()["warnings"])

            # Run Phase 2 Extraction WITH `use_llm_if_configured=True` to test strict confidentiality barrier + anti-hallucination gate!
            ext_resp = client.post(
                f"/api/cases/{deal_id}/extract",
                json={"use_llm_if_configured": True, "actor_id": "analyst_test"},
            )
            assert ext_resp.status_code == 200
            data = ext_resp.json()

            # 1. Confidentiality boundary check: spy LLM ONLY ever saw PUBLIC_FILING, NEVER INTERNAL_POLICY or RESTRICTED_EXPOSURE!
            assert "INTERNAL_POLICY" not in llm_calls
            assert "RESTRICTED_EXPOSURE" not in llm_calls
            assert len(data["local_only_isolated_docs"]) == 2

            # Verify spy hallucinated `anchor_total_shares=9999999` was REJECTED by citation gate -> field must be MISSING_CRITICAL!
            fields = data["fields"]
            anchor_fld = next(f for f in fields if f["field_name"] == "anchor_total_shares")
            assert anchor_fld["val_status"] == "MISSING_CRITICAL"
            assert anchor_fld["raw_value"] is None

            # 2. Verify multi-period pdfplumber table extraction (FY24, FY25, FY26 Revenue INR Million -> INR_CRORE)
            rev_fields = [f for f in fields if f["field_name"] == "revenue_from_operations"]
            periods_found = {f["period"]: f for f in rev_fields}
            assert {"FY24", "FY25", "FY26"}.issubset(periods_found.keys())
            assert periods_found["FY26"]["norm_dec"] == "310.0000"  # 3100 INR Million -> 310.0000 Crore
            assert periods_found["FY26"]["norm_unit"] == "INR_CRORE"
            assert periods_found["FY26"]["acct_basis"] == "CONSOLIDATED"
            assert periods_found["FY26"]["extraction_method"] == "PDFPLUMBER_TABLE"
            assert periods_found["FY26"]["printed_page_label"] == "F-1"

            # 3. Verify RapidOCR extraction from scanned Price Band Ad + PNG crop URL works via HTTP!
            floor_fld = next(f for f in fields if f["field_name"] == "price_band_floor")
            assert floor_fld["norm_dec"] == "210"
            assert floor_fld["doc_name"] in {"synthetic_fe_price_band_scanned.pdf", "synthetic_nse_issue_info.pdf"}
            assert floor_fld["verbatim_quote"] is not None
            if floor_fld["crop_url"]:
                png_fetch = client.get(floor_fld["crop_url"])
                assert png_fetch.status_code == 200
                assert png_fetch.headers["content-type"] == "image/png"

            # Path traversal security test on artifacts route
            trav = client.get(f"/api/cases/{deal_id}/artifacts/../../config.py")
            assert trav.status_code in {403, 404}

            # 4. Verify conflicting cap price (Scanned Ad Rs. 220 vs NSE Notice Rs. 225) NEVER silently resolved!
            cap_fld = next(f for f in fields if f["field_name"] == "price_band_cap")
            assert cap_fld["val_status"] == "CONFLICTING"

            exceptions = data["exceptions"]
            conflict_exc = next(
                (e for e in exceptions if e["category"] == "CONFLICTING_SOURCE_VALUES" and "price_band_cap" in e["trigger_detail"]),
                None,
            )
            assert conflict_exc is not None
            candidate_sources = {c["doc_type"]: c["raw_value"] for c in conflict_exc["conflict_candidates"]}
            assert "PRICE_BAND_AD" in candidate_sources
            assert "EXCHANGE_NSE_BSE" in candidate_sources
            assert candidate_sources["PRICE_BAND_AD"] != candidate_sources["EXCHANGE_NSE_BSE"]

            # 5. Verify Tier-6 SAMPLE_TEMPLATE fake text NEVER leaked into `issuer_legal_name`
            issuer_fld = next(f for f in fields if f["field_name"] == "issuer_legal_name")
            assert "FAKE TEMPLATE NAME" not in (issuer_fld["raw_value"] or "")
            assert "Synthetic Aero Optics Ltd" in (issuer_fld["raw_value"] or "")

            # 6. Verify Stale/Cutoff Exposure Snapshot (2026-09-30 vs 2026-10-15) logged locally & flagged
            stale_exc = next(
                (e for e in exceptions if e["category"] == "STALE_SUPERSEDED_DATA" and "2026-09-30" in e["trigger_detail"]),
                None,
            )
            assert stale_exc is not None

            with session_factory() as db:
                snap = db.query(ExposureSnapshot).filter(ExposureSnapshot.deal_id == deal_id).first()
                assert snap is not None
                assert snap.sector_group_tag == "SYNTHETIC_DEFENCE_GROUP"
                assert snap.existing_exposure_cr == "12.50"

            # 7. Verify Coverage Integrity: 100% of populated fields carry valid page/quote citations & dictionary mapping is available
            cov = data["coverage"]
            assert cov["catalog_reconciled_with_detailed_data_doc"] is True
            assert cov["cited_pct"] == 100.0
            assert cov["missing_critical_count"] > 0
            assert cov["conflicting_fields_count"] >= 1

            ad = next(f for f in fields if f["doc_type"] == "PRICE_BAND_AD" and f["crop_url"])
            url = f"/api/cases/{deal_id}/fields/{ad['field_id']}"
            monkeypatch.setattr(settings, "OCR_BACKEND", "rapidocr")
            retry = client.post(url + "/re-ocr")
            assert retry.status_code == 200
            retry_body = retry.json()
            if retry_body["status"] == "OK":
                assert retry_body["alternate_engine"] in {"tesseract", "paddleocr"}
                assert retry_body["candidates"][0]["text"]
            else:
                assert retry_body["status"] == "NO_ALTERNATE_ENGINE"

            monkeypatch.setattr(settings, "LLM_PROVIDER", "offline")
            offline_resp = client.post(url + "/vision-fallback")
            assert offline_resp.status_code == 200
            assert offline_resp.json()["status"] == "NOT_CONFIGURED"

            sent: list[bytes] = []
            from app.services.llm_adapter import GeminiAdapter

            class _MockGemini(GeminiAdapter):
                def __init__(self) -> None:
                    super().__init__(api_key="mock")

                def generate_vision(self, prompt: str, image_png: bytes, confidentiality: str) -> str:
                    self.ensure_external_egress_allowed(confidentiality)
                    sent.append(image_png)
                    return "review suggestion"

            monkeypatch.setattr("app.services.ocr_review_service.get_llm_adapter", lambda: _MockGemini())
            monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
            monkeypatch.setattr(settings, "GEMINI_API_KEY", "mock")
            ok_resp = client.post(url + "/vision-fallback")
            assert ok_resp.status_code == 200
            assert ok_resp.json()["candidate_text"] == "review suggestion"

            for tier in ("INTERNAL_POLICY", "RESTRICTED_EXPOSURE", "LICENSED_EXTERNAL"):
                with session_factory() as db:
                    db.get(DocumentRecord, ad["doc_id"]).confidentiality = tier
                    db.commit()
                assert client.post(url + "/vision-fallback").status_code == 403
            assert sent == [client.get(ad["crop_url"]).content]
            with session_factory() as db:
                vision_actions = [
                    a.action_type
                    for a in db.query(AuditEvent).filter(AuditEvent.action_type.like("VISION_FALLBACK%")).all()
                ]
                assert len(vision_actions) == 5
    finally:
        eng.dispose()


def test_restricted_policy_scan_and_exposure_slides(tmp_path, monkeypatch):
    from io import BytesIO
    from pptx import Presentation
    from pptx.util import Inches
    from app.services.document_classifier import classify_document

    policy = classify_document("Equity_Investments_IPO_Extract.pdf", "RHP", "PUBLIC_FILING")
    assert (policy.doc_type, policy.confidentiality) == ("INVESTMENT_POLICY", "INTERNAL_POLICY")
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(5), Inches(2)).table
    table.cell(0, 0).text = "Limit"
    table.cell(1, 1).text = "Synthetic utilization"
    stream = BytesIO()
    deck.save(stream)
    app, engine, _ = _make_isolated_client(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            case = client.post("/api/cases", json={
                "issuer_name": "Slide fixture", "appraisal_as_of_date": "2026-10-15",
                "segment": "MAINBOARD", "offer_type": "MIXED", "prepared_by": "analyst",
            }).json()
            url = f"/api/cases/{case['deal_id']}/documents"
            result = client.post(url, files={"file": ("Exposure.pptx", stream.getvalue())},
                                 data={"confidentiality": "PUBLIC_FILING"})
            assert result.status_code == 201
            doc = result.json()["document"]
            assert doc["confidentiality"] == "RESTRICTED_EXPOSURE"
            page = client.get(f"{url}/{doc['doc_id']}").json()["pages"][0]
            assert page["tables_count"] == 1 and "Synthetic utilization" in page["text_preview"]
            assert client.post(url, files={"file": ("invalid.pptx", b"invalid")}).status_code == 400
    finally:
        engine.dispose()


@pytest.mark.parametrize("opening, expect_calls", [("CONFIDENTIAL - INTERNAL TREASURY MEMO.", False), ("Example Bank Ltd. - CONFIDENTIAL", False), ("Example Bank Ltd.\nPrivate & Confidential", False), ("Market Watch. Issue Information.", True)])
def test_auto_classified_internal_memo_makes_no_external_call(tmp_path, monkeypatch, opening, expect_calls) -> None:
    app, engine, _ = _make_isolated_client(tmp_path, monkeypatch)
    calls: list[str] = []

    class _Spy(BaseLLMAdapter):
        provider_name = "spy_mock"

        def status(self):
            return {"provider": self.provider_name, "mode": "test_spy"}

        def generate(self, request: LLMRequest) -> LLMResponse:
            calls.append(request.confidentiality)  # counted before any second gate, so the first gate is what is tested
            return LLMResponse(provider=self.provider_name, model="spy", mode="test_spy", text="[]")

    monkeypatch.setattr("app.services.extractor.get_llm_adapter", lambda: _Spy())
    pdf = pymupdf.open()
    pdf.new_page().insert_text((50, 80), [*opening.split("\n"), "Portfolio positions by counterparty.", "Appendix: Cumulative bid details."])
    try:
        with TestClient(app) as client:
            case = client.post("/api/cases", json={
                "issuer_name": "Memo fixture", "appraisal_as_of_date": "2026-10-15",
                "segment": "MAINBOARD", "offer_type": "MIXED", "prepared_by": "analyst",
            }).json()
            url = f"/api/cases/{case['deal_id']}"
            doc = client.post(f"{url}/documents", files={"file": ("memo.pdf", pdf.tobytes(), "application/pdf")}).json()["document"]
            assert (doc["confidentiality"] == "PUBLIC_FILING") is expect_calls
            assert client.post(f"{url}/extract", json={"use_llm_if_configured": True}).status_code < 300
            assert bool(calls) is expect_calls
    finally:
        engine.dispose()
