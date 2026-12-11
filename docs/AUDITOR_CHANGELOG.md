# AUditor — Migration Changelog

Branch: `feat/auditor-migration`, pushed to the private repository `debugat2am/auditor`
(remote name `auditor`; `main` there is the TraceNote baseline `3c2126b` and is unchanged).
Baseline before migration: `main` Phase 5.1 frozen handover.

All commit hashes, scopes and file counts below are taken directly from `git log` / `git show`
on this branch — no commit history is invented. Test results are from the suites actually run at
each unit; the authoritative fresh snapshot is in
[`AUDITOR_TEST_REPORT.md`](AUDITOR_TEST_REPORT.md).

> **Synthetic-only disclaimer.** Every passing test below exercises clearly labeled synthetic data
> (`Synthetic Aero Optics Ltd (DEMO)`) and/or Windows Excel/Word COM. None constitutes real Tonbo
> Imaging extraction accuracy or verified AU Bank policy compliance. See
> [`AUDITOR_OPEN_QUESTIONS.md`](AUDITOR_OPEN_QUESTIONS.md).

---

## Documentation — README, handover, deployment guide, test report refresh
- **Commit:** the documentation commit directly after `f3e904c` (see `git log`).
- **Scope:** Rewrote `README.md` for new team members; added `docs/AUDITOR_TEAM_HANDOVER.md` and
  `docs/AUDITOR_DEPLOYMENT.md`; refreshed `docs/AUDITOR_TEST_REPORT.md` (current suites, export validation,
  live Railway checks); removed links to planning documents that are not in the repository; marked the
  Phase 5.1 handover as historical. No code or test changes.

## Unit 5C — LibreOffice TOC refresh, measured PDF navigation validation, deployment
- **Commit:** `f3e904c` — `fix: harden LibreOffice PDF export and navigation validation`
- **Files changed:** 9 — `backend/Dockerfile`, `backend/app/services/office_bridge.py`,
  `backend/app/services/docx_note_exporter.py`, new `backend/app/services/libreoffice_uno.py`,
  `backend/tests/test_phase4_exports.py`, `backend/tests/test_phase5_1_regression.py`,
  `backend/tests/test_unit4d_branding.py`, new `backend/tests/test_libreoffice_uno.py`, new
  `backend/tests/test_ic_note_navigation_validator.py`.
- **Scope:**
  - Root cause: `soffice --convert-to pdf` never rebuilds the IC Note TOC field, so LibreOffice PDFs showed
    the placeholder "Table of Contents updated on Word export." Fixed by exporting over UNO (`python3-uno`):
    update all indexes and refresh fields twice, then `writer_pdf_Export`; `--convert-to` kept as fallback.
  - UNO export runs in its own process group with an in-script watchdog (100 s) and a caller timeout
    (120 s); the whole `soffice` tree is killed on timeout (guaranteed on POSIX; best-effort on Windows).
  - `toc_updated` / `headers_footers_updated` are now measured from the PDF (10 TOC entries vs bookmark
    pages; running header and exact `Page i of N` on every page) instead of assumed from the backend name;
    failures make `sync_passed` false.
  - Tests: Linux-safe COM skip, wrap-tolerant cell-reference matching for LibreOffice PDFs, running-header
    normalization, branding guards that resolve repository files inside Docker (and fail instead of skipping).
- **Verified tests:** Windows 126 passed / 4 skipped; Linux Docker 129 passed / 1 skipped; frontend 15/15 and
  build. Deployed to a new Railway project `auditor` (see `AUDITOR_DEPLOYMENT.md`).

## Unit 5A — Page 9 Worked Example & Table 9.1 Weighted Scorecard
- **Commit:** `7da0f4c641e9fa83485dbb57590f15e7b93f99eb`
- **Files changed:** 4 — `backend/tests/test_auditor_proposal_alignment.py`,
  `backend/scripts/run_phase5_evaluation.py`, `backend/tests/test_phase4_exports.py`,
  `backend/tests/test_unit5a_scorecard.py`.
- **Scope:** Added the dedicated isolated **Page 9 Worked Example** (band ₹80–₹100, 25 Cr shares,
  ₹42 Cr existing group exposure, issuer limit raised to ₹60 Cr in-test to isolate PC-06):
  v1 (₹10 Cr) → `PC-02 PASS`, `PC-06 FAIL` (−2.00); v2 (₹6 Cr, forked) → v1 preserved in history,
  `PC-06 PASS` (+2.00); conflicting `post_issue_total_shares` → `PC-02 MANUAL_REVIEW`.
  Added the seven-criterion **Table 9.1 weighted scorecard** helper in `run_phase5_evaluation.py`
  (weights 20/20/15/15/10/10/10 = 100) + 6 COM-free regression tests. Added an environment-aware
  **LibreOffice** recalc/parity/sync companion test (skips when `soffice` absent).
- **Verified tests:** Page 9 worked example (1); scorecard regression (6); `test_phase4_exports.py`
  (3, incl. 1 LibreOffice skip). Full suite at this unit: **115 passed, 2 skipped**.

## Unit 4D — AUditor Product Rebranding
- **Commit:** `d964594cf33d24bc49c780391974bfed0c1f8f9c`
- **Files changed:** 15.
- **Scope:** User-facing product identity changed **TraceNote → AUditor** across backend metadata
  (`APP_NAME`, OpenAPI title/description, `pyproject.toml` description, `.env.example`), generated
  deliverables (XLSX Control-Sheet title, Exception Report XLSX title + PDF banner, DOCX IC-note
  header, PDF preview label), extraction `model_name` prefix (`tracenote-` → `auditor-` for new
  rows only), frontend (tab title, sidebar brand, workbench pill, dashboard description, policy
  disclaimer) and `README.md`. **Preserved** internal identifiers (`tracenote.db`, `DATABASE_URL`,
  `types/tracenote` module + imports, package names, benchmark `$id`), the historical proposal
  citation in `Layout.tsx`, the `TRACENOTE IPO 2026` synthetic OCR fixture, and all historical
  audit/export records.
- **Verified tests:** new `backend/tests/test_unit4d_branding.py` (6: health/OpenAPI = AUditor,
  fresh `ExtractionRun` uses `auditor-`, historical `tracenote-` preserved, generated-deliverable
  branding, scoped branding guard, preserved-identifier guard); full suite **108 passed, 1 skipped**.

## Unit 4C — Synchronized M9 Deliverables & Backend Parity
- **Commit:** `c3e89ac64ac59eb337305b41f603f350a44cac44`
- **Files changed:** 3 — `backend/app/services/docx_note_exporter.py`,
  `backend/app/services/xlsx_exporter.py`, `backend/tests/test_unit4c_m9_deliverables.py`.
- **Scope:** Populated `calculated_facts_json` from real `CalculatedMetric` data for
  calculation-bearing IC-note sections (narrative-only sections legitimately retain `{}` — no
  fabrication); integrated non-blocking `TypedComparisonAssertion` with an audit event; replaced
  hardcoded Windows-COM audit reasons with backend-derived strings (`bridge.name` /
  `conversion_backend`); enforced exact **SHARES** zero-delta parity (`1e-9` retained for non-share
  metrics); added a conditional `=IF`-guarded **Price-Sensitivity** grid (10 tabs preserved);
  verified the six-category Exception Report incl. live Category 4 & 6.
- **Verified tests:** `backend/tests/test_unit4c_m9_deliverables.py` (6 passed + 1 LibreOffice skip);
  `test_phase4_exports.py` (3). Full suite **102 passed, 1 skipped**.

## Unit 4B — Guarded Re-OCR, Vision Fallback & UI Fixes
- **Commit:** `716212344a98544f81807f8d0bbd2cedeacdf003`
- **Files changed:** 12 (backend + frontend).
- **Scope:** Local/offline **Re-OCR** endpoint (write-guarded; 403 on restricted crop; preserves
  original `raw_value` in audit); **Vision fallback disabled by default** and permitted only for an
  explicitly enabled `PUBLIC_FILING` `PRICE_BAND_AD` (409 when offline/disabled; restricted/RHP docs
  never transmitted) — **the external Vision provider SDK is not fully wired**; compliance
  **reviewer-note** PATCH endpoint (write-auth + audit); removed the misleading
  "acknowledge provisional clauses" checkbox from `ScenariosView.tsx` and `Phase3Panel.tsx` without
  weakening backend provisional-policy restrictions; `CaseDetail.tsx` `apiUrl` preview fix; stop-loss
  Decimal display.
- **Verified tests:** `backend/tests/test_unit4b_reocr_vision.py` (10); frontend `npm run build`
  verified. Full suite **96 passed** at this unit.

## Unit 4A — Fail-Closed MASKED_VIEWER Access Control
- **Commit:** `9b6c60a348637e55a2b7689cc7b5788227dd92a0`
- **Files changed:** 8.
- **Scope:** Fail-closed `require_access_context` / `require_write_access` /
  `can_view_confidentiality`; confidentiality masking (`REDACTED`) across APIs/artifacts;
  `AccessContext`, `MASKED_VIEWER` role, server-side `AUDITOR_PRINCIPAL_USER_ID` clamp to
  `PUBLIC_FILING`; test-only authorized dependency override in `conftest.py`.
  **This is an authorization layer only — NOT production authentication/SSO** (see
  [`AUDITOR_OPEN_QUESTIONS.md`](AUDITOR_OPEN_QUESTIONS.md) OQ-15).
- **Verified tests:** `backend/tests/test_unit4a_masked_viewer.py` (4: unauthenticated fail-closed +
  header-spoof ignored, masked-viewer masks restricted & blocks writes, authorized analyst full
  access, env-principal server-side resolution); full suite green at this unit.

---

_Earlier waves (Wave 1 schema, Wave 2 extraction/QC, Wave 3 math/policy/exceptions) precede this
changelog window; their alignment coverage lives in
[`backend/tests/test_auditor_proposal_alignment.py`](../backend/tests/test_auditor_proposal_alignment.py)
and the historical `PHASE5_1_*` reports._
