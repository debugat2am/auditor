"""Wave 4 Unit 4D — AUditor rebranding regression suite.

Verifies the user-facing product identity is now **AUditor** across API metadata, generated
deliverables (XLSX / DOCX / PDF / Exception Report), and extraction metadata, while confirming
intentionally preserved identifiers (DB filename, module paths, package names, historical proposal
citation, synthetic OCR fixture, historical extraction records) are left untouched.
"""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

import openpyxl
import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import settings
from app.db.models import ExtractionRun
from app.services.office_bridge import get_office_bridge
from tests.test_phase4_exports import _make_isolated_env, _seed_deal_and_fields

import os

BASE_DIR = Path(__file__).resolve().parents[2]  # repo root (…/tracenote) in a normal checkout
BACKEND_DIR = Path(__file__).resolve().parents[1]  # backend root: …/tracenote/backend, or /app in Docker


def _repo_root() -> Path | None:
    """Locate the repository root holding the non-backend files (frontend/, README.md, .env.example …).

    In a normal checkout this is two levels above this file. The backend Docker image copies only the
    backend directory to /app, so repository-level files are absent there; supply them by mounting the
    repository read-only and pointing AUDITOR_REPO_ROOT at it (e.g. `-v <repo>:/repo:ro
    -e AUDITOR_REPO_ROOT=/repo`). Returns None when no candidate looks like the repository root.
    """
    candidates = [os.environ.get("AUDITOR_REPO_ROOT", "").strip(), str(BASE_DIR)]
    for cand in candidates:
        if cand and (Path(cand) / "frontend").is_dir() and (Path(cand) / "README.md").is_file():
            return Path(cand)
    return None


def _resolve_repo_file(rel: str) -> Path:
    """Map a repository-relative path to the file on disk in either a checkout or the Docker image.

    `backend/...` paths resolve against the backend root (present in both layouts); every other path
    resolves against the repository root. Raises an explicit AssertionError — never a skip — when the
    file cannot be found, so a missing input can never make the branding guards pass vacuously.
    """
    if rel.startswith("backend/"):
        path = BACKEND_DIR / rel[len("backend/"):]
    else:
        root = _repo_root()
        if root is None:
            raise AssertionError(
                f"Cannot verify {rel!r}: repository root not found (this looks like the backend-only Docker "
                "image). Mount the repository read-only and set AUDITOR_REPO_ROOT, e.g. "
                "`docker run -v <repo>:/repo:ro -e AUDITOR_REPO_ROOT=/repo ...`."
            )
        path = root / rel
    if not path.is_file():
        raise AssertionError(f"Branding guard input file missing: {rel!r} (resolved to {path})")
    return path


def _office_available() -> bool:
    try:
        return get_office_bridge(settings.OFFICE_BACKEND).is_available()
    except Exception:
        return False


# ---------------------------------------------------------------------------
# A. API metadata — /api/health app_name & OpenAPI title (no Office backend)
# ---------------------------------------------------------------------------

def test_4d_health_and_openapi_report_auditor(tmp_path, monkeypatch) -> None:
    app, eng, _sf = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            resp = client.get("/api/health")
            assert resp.status_code == 200
            assert resp.json()["app_name"] == "AUditor"
        assert app.title == "AUditor API"
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# B. Extraction metadata — fresh prefix auditor- ; historical rows preserved
# ---------------------------------------------------------------------------

def test_4d_fresh_extraction_run_uses_auditor_prefix(tmp_path, monkeypatch) -> None:
    app, eng, sf = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            c = client.post("/api/cases", json={
                "issuer_name": "Synthetic Branding Run Ltd", "segment": "MAINBOARD",
                "offer_type": "MIXED", "appraisal_as_of_date": "2026-10-15",
                "prepared_by": "wave4d_test", "is_synthetic_demo": True,
            }).json()
            did = c["deal_id"]
            assert client.post(f"/api/cases/{did}/load-synthetic-demo").status_code == 200
            assert client.post(f"/api/cases/{did}/extract", json={}).status_code == 200
        with sf() as db:
            runs = db.execute(select(ExtractionRun).where(ExtractionRun.deal_id == did)).scalars().all()
            assert runs, "no ExtractionRun created"
            assert all(r.model_name.startswith("auditor-") for r in runs)
            assert not any(r.model_name.startswith("tracenote-") for r in runs)
    finally:
        eng.dispose()


def test_4d_historical_extraction_record_preserved(tmp_path, monkeypatch) -> None:
    """A pre-existing `tracenote-` record is never rewritten by the rebrand."""
    app, eng, sf = _make_isolated_env(tmp_path, monkeypatch)
    try:
        from app.db.models import Deal
        with sf() as db:
            db.add(Deal(deal_id="deal-hist4d", issuer_name="HistCo", segment="MAINBOARD",
                        offer_type="MIXED", appraisal_as_of_date="2026-10-15", prepared_by="x"))
            db.flush()
            db.add(ExtractionRun(run_id="run-hist4d", deal_id="deal-hist4d",
                                 model_name="tracenote-offline", model_ver="phase2-v1",
                                 prompt_hash="deadbeef", cache_hit=False))
            db.commit()
        with sf() as db:
            r = db.get(ExtractionRun, "run-hist4d")
            assert r is not None and r.model_name == "tracenote-offline"
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# C. Generated deliverables carry AUditor branding (Office-backend-gated)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _office_available(), reason="No Office backend (COM/LibreOffice) available in this environment")
def test_4d_generated_deliverables_contain_auditor_branding(tmp_path, monkeypatch) -> None:
    app, eng, sf = _make_isolated_env(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            with sf() as db:
                deal, _ = _seed_deal_and_fields(
                    db, issuer_name="AUditor Branding Co", floor_price="95", cap_price="100",
                    existing_exp_cr="42.00", cap_conflict=False,
                )
                did = deal.deal_id
            sc = client.post(f"/api/cases/{did}/scenarios", json={
                "input_mode": "ALLOTMENT_CR", "lots_or_shares": "6.00", "assumed_price_inr": "100",
                "post_cutoff_mvmt": "CONFIRMED_ZERO", "author": "analyst_4d",
            })
            assert sc.status_code == 201
            exp = client.post(f"/api/cases/{did}/exports/generate", json={"actor_id": "analyst_4d"})
            assert exp.status_code == 200, exp.text
            by_key = {a["key"]: a for a in exp.json()["artifacts"]}

            # XLSX IPO working — 00_Control title
            xlsx_bytes = client.get(by_key["ipo_working_xlsx"]["download_url"]).content
            wb = openpyxl.load_workbook(BytesIO(xlsx_bytes))
            ctrl_vals = [str(c.value) for row in wb["00_Control"].iter_rows() for c in row if c.value is not None]
            assert any("AUditor — IPO Investment Working Control Sheet" in v for v in ctrl_vals)
            assert not any("TraceNote" in v for v in ctrl_vals)
            wb.close()

            # Exception Report XLSX title + PDF banner
            exc_xlsx = client.get(by_key["exception_report_xlsx"]["download_url"]).content
            wbx = openpyxl.load_workbook(BytesIO(exc_xlsx))
            assert wbx["01_Exception_Summary"].cell(1, 1).value == "AUditor — UC2 Unified Exception Report"
            wbx.close()
            exc_pdf = client.get(by_key["exception_report_pdf"]["download_url"]).content
            pdf = pymupdf.open(stream=exc_pdf, filetype="pdf")
            pdf_txt = "".join(p.get_text() for p in pdf)
            pdf.close()
            # The banner's em-dash is extracted as a substitute glyph by pymupdf's base font,
            # so assert the dash-independent branding tokens (faithful to "banner contains AUditor").
            assert "AUditor" in pdf_txt and "UC2 Exception Report" in pdf_txt
            assert "TraceNote" not in pdf_txt

            # DOCX IC Note header
            docx_bytes = client.get(by_key["ic_note_docx"]["download_url"]).content
            with zipfile.ZipFile(BytesIO(docx_bytes)) as z:
                header_xml = "".join(
                    z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.startswith("word/header")
                )
            assert "AUditor IC Note Draft" in header_xml
            assert "TraceNote" not in header_xml
    finally:
        eng.dispose()


# ---------------------------------------------------------------------------
# D. Scoped branding guard — approved locations rebranded; preserved identifiers intact
# ---------------------------------------------------------------------------

# For each approved file: substrings that MUST be gone, and substrings that MUST now be present.
_APPROVED_LOCATIONS: dict[str, dict[str, list[str]]] = {
    "backend/app/config.py": {
        "forbidden": ['APP_NAME: str = "TraceNote"'],
        "required": ['APP_NAME: str = "AUditor"'],
    },
    "backend/app/main.py": {
        "forbidden": ['title="TraceNote API"', '"TraceNote — AI-Powered IPO Note'],
        "required": ['title="AUditor API"', '"AUditor — AI-Powered IPO Note'],
    },
    "backend/pyproject.toml": {
        "forbidden": ['description = "TraceNote'],
        "required": ['description = "AUditor'],
    },
    ".env.example": {
        "forbidden": ['APP_NAME=TraceNote', '# TraceNote — Environment Configuration'],
        "required": ['APP_NAME=AUditor', '# AUditor — Environment Configuration'],
    },
    "backend/app/services/xlsx_exporter.py": {
        "forbidden": ['"TraceNote — IPO Investment Working Control Sheet"'],
        "required": ['"AUditor — IPO Investment Working Control Sheet"'],
    },
    "backend/app/services/bundle_exporter.py": {
        "forbidden": ['"TraceNote — UC2 Unified Exception Report"', '"TraceNote — UC2 Exception Report"'],
        "required": ['"AUditor — UC2 Unified Exception Report"', '"AUditor — UC2 Exception Report"'],
    },
    "backend/app/services/docx_note_exporter.py": {
        "forbidden": ['f"TraceNote IC Note Draft'],
        "required": ['f"AUditor IC Note Draft'],
    },
    "backend/app/services/pdf_parser.py": {
        "forbidden": ['TraceNote Local Text View'],
        "required": ['AUditor Local Text View'],
    },
    "backend/app/services/extractor.py": {
        "forbidden": ['f"tracenote-{model_used}"'],
        "required": ['f"auditor-{model_used}"'],
    },
    "frontend/index.html": {
        "forbidden": ['<title>TraceNote'],
        "required": ['<title>AUditor'],
    },
    "frontend/src/components/Layout.tsx": {
        "forbidden": ['<span>TraceNote</span>', 'TRACENOTE · UC2 DECISION-SUPPORT WORKBENCH'],
        "required": ['<span>AUditor</span>', 'AUDITOR · UC2 DECISION-SUPPORT WORKBENCH'],
    },
    "frontend/src/pages/Dashboard.tsx": {
        "forbidden": ['TraceNote UC2 Decision-Support Workbench'],
        "required": ['AUditor UC2 Decision-Support Workbench'],
    },
    "frontend/src/components/PolicyReviewView.tsx": {
        "forbidden": ['TraceNote never makes or executes'],
        "required": ['AUditor never makes or executes'],
    },
    "README.md": {
        "forbidden": ['# TraceNote — AI-Powered', 'TraceNote deploys cleanly', '| `TraceNote` |'],
        "required": ['# AUditor — AI-Powered', 'AUditor deploys cleanly', '| `AUditor` |'],
    },
}

# Preserved identifiers / historical references that MUST remain (proves no over-rewrite).
_PRESERVED: dict[str, list[str]] = {
    "backend/app/config.py": ["tracenote.db"],                         # DB filename compatibility
    ".env.example": ["tracenote.db"],                                  # DB URI compatibility
    "backend/pyproject.toml": ["tracenote-backend"],                   # package identifier
    "frontend/package.json": ["tracenote-frontend"],                   # package identifier
    "frontend/src/components/Layout.tsx": ["TraceNote Phase 3 Final Proposal"],  # historical citation
    "backend/tests/test_phase1_setup.py": ["TRACENOTE IPO 2026"],      # synthetic OCR fixture
    "benchmarks/tonbo_golden_benchmark_schema.json": ["tracenote.local"],  # schema $id URI
    "frontend/src/api/client.ts": ['types/tracenote"'],                # module path identifier
}


def test_4d_branding_guard_approved_locations_rebranded() -> None:
    problems: list[str] = []
    for rel, spec in _APPROVED_LOCATIONS.items():
        text = _resolve_repo_file(rel).read_text(encoding="utf-8")
        for bad in spec["forbidden"]:
            if bad in text:
                problems.append(f"{rel}: still contains forbidden user-facing string: {bad!r}")
        for good in spec["required"]:
            if good not in text:
                problems.append(f"{rel}: missing required AUditor string: {good!r}")
    assert not problems, "Branding guard failures:\n" + "\n".join(problems)


def test_4d_branding_guard_preserves_intentional_identifiers() -> None:
    problems: list[str] = []
    for rel, must_keep in _PRESERVED.items():
        # Every preserved-identifier file must be present: a missing file fails loudly instead of being
        # skipped, so this guard can never pass vacuously (e.g. inside the backend-only Docker image).
        text = _resolve_repo_file(rel).read_text(encoding="utf-8")
        for token in must_keep:
            if token not in text:
                problems.append(f"{rel}: intentionally preserved identifier was removed: {token!r}")
    assert not problems, "Preserved-identifier regressions:\n" + "\n".join(problems)
