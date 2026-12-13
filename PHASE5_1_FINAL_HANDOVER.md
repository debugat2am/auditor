# AUditor (UC2) — Phase 5.1 Formal Closure & Final Handover Document

**Historical synthetic baseline** · The 9 Dec 2026 repository snapshot used the internal Phase 5.1 label (`9 / 9` Read-Only Acceptance Checks PASSED on [`exp-ef0af45431`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/)). The external schedule is Phase 4 Day 3 on 12 Dec. All acceptance results and L1–L6 figures below refer to synthetic data and the original Windows run. Real Tonbo validation remains pending.  
**Current setup** · Python 3.12 with RapidOCR ONNX, Tesseract fallback, and optional PaddleOCR. See the [current README](README.md) and [proposal corrections](PROPOSAL_CORRECTIONS.md).
**Primary Demo Workspace:** `deal-a9f4e40568` — `Synthetic Aero Optics Ltd (DEMO)` (`is_synthetic_demo = true`, `v2.0`, `BLOCKED_POLICY_FAIL`)

---

## 1. Final Architecture & Implemented Modules Across Phases 1–5.1

AUditor implements an audit-first local-first FastAPI + SQLAlchemy (SQLite WAL) + Microsoft Office COM (`pywin32`) + React/Vite decision-support workbench enforcing strict separation between document citation/extraction, deterministic Python `Decimal` math, configurable policy checks, and synchronized deliverables.

### 1.1 Backend Architecture (`backend/app/`)
- **Core & Persistence (`16` SQLite WAL tables):**
  - [`config.py`](backend/app/config.py), [`main.py`](backend/app/main.py)
  - [`db/database.py`](backend/app/db/database.py), [`db/init_db.py`](backend/app/db/init_db.py), [`db/models.py`](backend/app/db/models.py) — WAL journaling (`PRAGMA journal_mode=WAL`), FK enforcement (`PRAGMA foreign_keys=ON`), deals, documents, document pages, extraction runs, extracted fields, field overrides, exposure snapshots, calculated metrics, policy rules, compliance tests, scenarios, exceptions, audit events, comments, IC note sections, roles.
- **Day-1 Configurable Governance Packs (`backend/app/configs/`):**
  - [`field_catalog.yaml`](backend/app/configs/field_catalog.yaml) (`70` provisional catalog fields across 8 UC2 domains)
  - [`sot_matrix.yaml`](backend/app/configs/sot_matrix.yaml) (6-tier Field-SOT routing & precedence matrix)
  - [`policy_rules.yaml`](backend/app/configs/policy_rules.yaml) (`10` configurable Stage A Pre-IC & Stage B Post-Listing rules `PC-01`–`PC-10`, all marked unverified/provisional)
  - [`allocation_profiles.yaml`](backend/app/configs/allocation_profiles.yaml) (Mainboard / SME profiles)
  - Loaded via [`services/config_loader.py`](backend/app/services/config_loader.py).
- **Document Intake, OCR, Page Indexing & Cited Extraction (Phases 1–2):**
  - [`services/document_classifier.py`](backend/app/services/document_classifier.py) (`PUBLIC_FILING`, `INTERNAL_POLICY`, `RESTRICTED_EXPOSURE` isolation boundaries)
  - [`services/ocr_provider.py`](backend/app/services/ocr_provider.py) (modular `RapidOCRProvider` running on Python 3.12 with ONNX Runtime, `TesseractProvider` fallback, optional `PaddleOCRProvider`)
  - [`services/pdf_parser.py`](backend/app/services/pdf_parser.py) & [`services/page_indexer.py`](backend/app/services/page_indexer.py) (PyMuPDF + pdfplumber + 300-DPI RapidOCR fallback, SHA-256 deduplication `409`, dual PDF/printed page indexing, rendered PNGs)
  - [`services/llm_adapter.py`](backend/app/services/llm_adapter.py) (provider-agnostic `OfflineDeterministicAdapter` default + optional `GeminiAdapter` via `google-genai`; zero external LLM calls allowed for restricted docs or Phase 3–4 math/policy)
  - [`services/extractor.py`](backend/app/services/extractor.py), [`services/citation_validator.py`](backend/app/services/citation_validator.py), [`services/conflict_detector.py`](backend/app/services/conflict_detector.py), [`services/synthetic_bundle.py`](backend/app/services/synthetic_bundle.py)
- **Financial Engine, Policy Gates, Scenarios & Overrides (Phase 3):**
  - [`services/financial_engine.py`](backend/app/services/financial_engine.py) (`prec=28` Python `Decimal`, `ROUND_HALF_UP` display, Div/0, negative-EPS, cross-basis `STANDALONE` vs `CONSOLIDATED`, and stub period guards + `input_lineage_json`)
  - [`services/policy_engine.py`](backend/app/services/policy_engine.py) (`PC-01`–`PC-10` 4-state outputs: `PASS` / `FAIL` / `CONDITIONAL` / `MANUAL_REVIEW` + deal-level clearance gates)
  - [`services/scenario_service.py`](backend/app/services/scenario_service.py) (share-quantized bid scenarios, non-destructive versioned forking, approval blocker enforcement)
  - [`services/override_service.py`](backend/app/services/override_service.py) (immutable overrides preserving original values & citations, exception resolution, review comments, clause verification)
- **Synchronized Deliverable Generation & Office Integration (Phases 4 & 5.1):**
  - [`services/office_bridge.py`](backend/app/services/office_bridge.py) (native Windows Word & Excel COM via `pywin32`, optional LibreOffice fallback)
  - [`services/number_lock.py`](backend/app/services/number_lock.py) (placeholder token registry & unbound-literal blocker)
  - [`services/xlsx_exporter.py`](backend/app/services/xlsx_exporter.py) (proposed 10-tab workbook, explicit `=IF(...)` N/A guards, COM `CalculateFullRebuild`, decimal read-back parity, finalized post-parity Control/Exceptions sync)
  - [`services/docx_note_exporter.py`](backend/app/services/docx_note_exporter.py) (proposed 10-section IC Note DOCX, Word COM TOC/header/footer/bookmark PDF export, structural sync verification, page PNG previews)
  - [`services/bundle_exporter.py`](backend/app/services/bundle_exporter.py) (synchronized XLSX, DOCX, PDF, Exception Report `.xlsx`/`.pdf`, Audit Trail `.csv`/`.json`, and `manifest.json` orchestrator)
- **API Routers (`backend/app/api/routes/`) & Schemas (`backend/app/schemas/`):**
  - [`health.py`](backend/app/api/routes/health.py), [`cases.py`](backend/app/api/routes/cases.py), [`documents.py`](backend/app/api/routes/documents.py), [`extraction.py`](backend/app/api/routes/extraction.py), [`phase3.py`](backend/app/api/routes/phase3.py), [`exports.py`](backend/app/api/routes/exports.py)
  - Pydantic schemas: [`case.py`](backend/app/schemas/case.py), [`document.py`](backend/app/schemas/document.py), [`extraction.py`](backend/app/schemas/extraction.py), [`phase3.py`](backend/app/schemas/phase3.py), [`export.py`](backend/app/schemas/export.py)

### 1.2 Frontend Architecture (`frontend/src/`)
Monochrome grayscale React 18 + TypeScript + Vite 6 application:
- Core: [`App.tsx`](frontend/src/App.tsx), [`main.tsx`](frontend/src/main.tsx), [`index.css`](frontend/src/index.css), [`api/client.ts`](frontend/src/api/client.ts), [`types/auditor.ts`](frontend/src/types/auditor.ts), [`components/Layout.tsx`](frontend/src/components/Layout.tsx)
- Pages: [`Dashboard.tsx`](frontend/src/pages/Dashboard.tsx), [`CreateCase.tsx`](frontend/src/pages/CreateCase.tsx), [`CaseDetail.tsx`](frontend/src/pages/CaseDetail.tsx)
- Views & Panels: [`FinancialAnalysisView.tsx`](frontend/src/components/FinancialAnalysisView.tsx), [`PolicyReviewView.tsx`](frontend/src/components/PolicyReviewView.tsx), [`ScenariosView.tsx`](frontend/src/components/ScenariosView.tsx), [`ReviewAuditView.tsx`](frontend/src/components/ReviewAuditView.tsx), [`Phase3Panel.tsx`](frontend/src/components/Phase3Panel.tsx), [`Phase4Panel.tsx`](frontend/src/components/Phase4Panel.tsx)

### 1.3 Benchmarks, Evaluation & Governance Documentation
- Incomplete Tonbo Golden Benchmark Scaffold: [`benchmarks/tonbo_golden_benchmark_INCOMPLETE.json`](benchmarks/tonbo_golden_benchmark_INCOMPLETE.json) (`0/70` fields populated, `BLOCKED`) and [`benchmarks/tonbo_golden_benchmark_INCOMPLETE.json`](benchmarks/tonbo_golden_benchmark_INCOMPLETE.json)
- L1–L6 Evaluation Harness: [`backend/scripts/run_phase5_evaluation.py`](backend/scripts/run_phase5_evaluation.py) & [`backend/storage/cache/phase5_synthetic_scorecard.json`](backend/storage/cache/phase5_synthetic_scorecard.json)
- Audit & Reconciliation Reports: [`SOURCE_DATA_RECONCILIATION_REPORT.md`](SOURCE_DATA_RECONCILIATION_REPORT.md), [`SOURCE_DATA_REQUEST_CHECKLIST.md`](SOURCE_DATA_REQUEST_CHECKLIST.md), [`PHASE5_DELIVERABLE_RECONCILIATION_AUDIT.md`](PHASE5_DELIVERABLE_RECONCILIATION_AUDIT.md), [`PHASE5_1_BUGFIX_AND_REGRESSION_REPORT.md`](PHASE5_1_BUGFIX_AND_REGRESSION_REPORT.md), [`PHASE5_1_FINAL_ACCEPTANCE_REPORT.md`](PHASE5_1_FINAL_ACCEPTANCE_REPORT.md)

---

## 2. Confirmed Features & Phase 5.1 Bug Fixes

### Core Verified Features (Phases 1–5)
- Local confidentiality firewall blocking `INTERNAL_POLICY` and `RESTRICTED_EXPOSURE` documents from external LLM calls (`external_llm_calls_made = 0`).
- Deterministic 28-digit Python `Decimal` math (`5.000006` Cr quantized scenario allotment across `227,273` shares @ `₹220`) matched cleanly by Excel COM formulas (`16/16` cells verified).
- Configurable 4-state Pre-IC vs. Stage B Post-Listing policy gates with mandatory `PROVISIONAL` labeling until verified against AU Bank's 13-page Investment Policy.
- Number-Lock token binding (`190` registered tokens, `0` unbound literal violations) and Word COM TOC/header/footer/bookmark synchronization across `.docx` and `.pdf`.
- Immutable audit ledger (`AuditEvent` + `FieldOverride`) preserving original extracted values, page citations, cropped PNGs, and mandatory reviewer rationale.

### Phase 5.1 Bug Fixes Verified Closed (on [`exp-ef0af45431`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431))
1. **Finalized Exception Ordering (`bundle_exporter.py`, `xlsx_exporter.py`):** Syncs `00_Control` (`B9`, `B13`, `D13`) and `09_Exceptions` after Excel COM parity resolves prior `WORKBOOK` parity exceptions (`exc-8028caaa32`), and recomputes `compute_clearance_summary()` before generating `IC_Note` and `Exception_Report`. (`00_Control!B13 = 28`, `IC_Note` Sec. 1 = `12 open CRITICAL`, Sec. 8 = `28 open`, `Exception_Report` = `29 Total | 28 Open | 1 Resolved/Ack`).
2. **Latest Override Selection & Unique vs. Event Counts (`xlsx_exporter.py`, `docx_note_exporter.py`, `phase3.py`, `bundle_exporter.py`):** Switched `xlsx_exporter` `FieldOverride` query to `created_at ASC` so `ov_by_fid` picks the latest override (`ovr-83abdd0a6f`); preserved all historical overrides cleanly (`1 field(s) / 2 event(s)` in `00_Control!B12`, `[LATEST]` / `[HISTORICAL]` in `IC_Note` Sec. 8, `2` `FIELD_OVERRIDDEN` rows in `Audit_Trail` CSV/JSON).
3. **IC Note Cell Citations (`financial_engine.py`, `xlsx_exporter.py`):** All `6/6` `Sheet!Cell` citations inside `IC_Note` (`01_Offer_Summary!C14/C15`, `02_Valuation_&_Peers!C10/C11/C13`, `03_Restated_Financials!E16`) now point directly to live evaluated formula cells.
4. **Exception Report Severity Breakdown & Word Wrapping (`bundle_exporter.py`):** Added `Total | Open | Resolved/Ack` + severity breakdown (`CRITICAL=12, HIGH=1, MEDIUM=0, LOW=15`) in PDF/XLSX summaries and clean word-wrapping (`_wrap_text`).
5. **IC Note Section 8 Full Text & Section 3 Bid Dates (`docx_note_exporter.py`):** Removed mid-word slices (`[:180]`, `[:140]`) on exception details and rationales; split Section 3 into explicit `Bid Open Date` (`2026-10-12`) and `Bid Close Date` (`2026-10-14`).
6. **`PC-01` Rating Token Parsing (`policy_engine.py`):** Fixed `_parse_rating_grade` boundary lookarounds so `BBB+`, `BBB-`, `AA+`, `AA-`, `A+`, `BB+`, and `BB-` retain `+`/`-` suffixes without changing eligibility criteria (`SYNTHETIC BBB+` -> `+2 notch(es) above BBB-`, `Rating BBB+`).

---

## 3. Test & Evaluation Results

- **Complete Backend Test Suite (`.\.venv\Scripts\python.exe -m pytest -v`):**
  - **Result:** **`31 passed` in `219.39s` (`0:03:39`)**, `0` failed, `0` skipped across all 7 test modules (`test_phase1_setup.py`, `test_phase2_pipeline.py`, `test_phase3_engine.py`, `test_phase4_exports.py`, `test_phase5_evaluation.py`, `test_phase5_1_regression.py` [14 tests], and `test_phase6_workflow.py`).
- **Phase 5 L1–L6 Synthetic Evaluation (`.\.venv\Scripts\python.exe scripts\run_phase5_evaluation.py`):**
  - **Result:** Exit **`0`** in **`48.02s`** (Phase 5.1 baseline prior to `PC-08..10` split): `L1_ocr_status = PASS (RapidOCR extracted scanned FE ad on Python 3.12)`, `L2 = 43/70 populated fields (100.0% cited, reconciled_with_detailed_data_doc: false)`, `L3 = 16/16 COM parity cells checked (0 errors, all_parity_passed: true)`, `L4 = 8 policy gates executed` (now `10` after splitting `PC-08/09/10`), `L5 = number_lock_passed: true, 0 unbound literals, docx_pdf_sync_passed: true (10/10 headings matched), 2 local-only docs, 0 external LLM calls`.
- **Read-Only Acceptance Verification (`exp-ef0af45431`):** **`9 / 9` checks PASSED** ([`PHASE5_1_FINAL_ACCEPTANCE_REPORT.md`](PHASE5_1_FINAL_ACCEPTANCE_REPORT.md)).
- **Frontend Production Build (`npm run build`):** Built cleanly with `0` TypeScript/Vite errors (`1587 modules transformed`, `13.09s`) prior to Phase 5.1 backend-only fixes; no frontend files were modified in Phase 5.1.

---

## 4. Fresh Export Bundle Inventory & Location

**Frozen Acceptance Bundle Path:** [`backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431) (`16` files, generated `2026-12-08T20:15:53.535478Z`):

| Artifact / File | Format | Size (Bytes) | Key Verification |
| :--- | :---: | :---: | :--- |
| [`IPO_Working_deal-a9f4e40568_v2_0.xlsx`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IPO_Working_deal-a9f4e40568_v2_0.xlsx) | XLSX | `31,029` | 10-tab formula workbook; `00_Control!B6=exp-ef0af45431`, `B12="1 field(s) / 2 event(s)"`, `B13=28`, `B14=PASS (16 cells via com)` |
| [`IC_Note_deal-a9f4e40568_v2_0.docx`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IC_Note_deal-a9f4e40568_v2_0.docx) | DOCX | `46,624` | 10-section Number-Lock template; Word field TOC/footers (`Run exp-ef0af45431`) |
| [`IC_Note_deal-a9f4e40568_v2_0.pdf`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IC_Note_deal-a9f4e40568_v2_0.pdf) | PDF | `335,219` | `8` pages, `10/10` headings synced, Sec. 1 `12 open CRITICAL`, Sec. 8 `28 open`, `PC-01` `BBB+`, `PC-02 FAIL` |
| [`Exception_Report_deal-a9f4e40568.xlsx`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Exception_Report_deal-a9f4e40568.xlsx) | XLSX | `8,308` | `01_Exception_Summary` TOTAL = `[29, 28, 1, 12, 1, 15]`; `exc-8028caaa32 = RESOLVED` |
| [`Exception_Report_deal-a9f4e40568.pdf`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Exception_Report_deal-a9f4e40568.pdf) | PDF | `18,367` | `2` pages; `29 Total \| 28 Open \| 1 Resolved/Ack`, severity breakdown included |
| [`Audit_Trail_deal-a9f4e40568.csv`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Audit_Trail_deal-a9f4e40568.csv) | CSV | `11,758` | `34` rows; preserves both `FIELD_OVERRIDDEN` events & final `exp-ef0af45431` run |
| [`Audit_Trail_deal-a9f4e40568.json`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Audit_Trail_deal-a9f4e40568.json) | JSON | `21,605` | `unique_overridden_fields=1`, `override_events_count=2`, `field_overrides=2`, `scenarios=2` |
| [`manifest.json`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/manifest.json) | JSON | `8,680` | `clearance_status="BLOCKED_POLICY_FAIL"`, `number_lock_passed=true`, `all_parity_passed=true`, `sync_passed=true` |
| `ic_note_preview_p1.png`–`p8.png` | PNG (`8`x) | `40,915`–`176,929` | 1.6x rendered preview images of all `8` IC Note pages |

*Preserved Historical Artifact:* [`exp-caaeff3bdf/`](backend/storage/exports/deal-a9f4e40568/exp-caaeff3bdf) remains untouched on disk with all `15` original files (`generated_at = 2026-12-08T18:09:50.893984Z`).

---

## 5. Known Limitations & Unresolved Dependencies

1. **Missing Real Data Room (`16 of 17` UC2 Section 3 Sources Missing):** `554`-page Tonbo RHP (plus conditional addenda), FE & *Jansatta* scanned newspaper ads, Anchor Letter, NSE files, Rating Rationale, `13`-page scanned Investment Policy, `30-Sep-2026` Capital Market Exposure Summary, `Detailed Data Document`, `Read Me`, `Sample IPO Working Excel`, and `Sample IC Note Word` are unavailable ([`SOURCE_DATA_RECONCILIATION_REPORT.md`](SOURCE_DATA_RECONCILIATION_REPORT.md)).
2. **Unreconciled Provisional Configurations:** The provisional field catalog (`70` initial baseline slots + `2` Basis-for-Offer-Price self-reconciliation additions), `10` policy rules (`PC-01`–`PC-10`, `verified=0`), `10`-tab Excel template, and `10`-section IC Note remain provisional until AU Bank Day-1 templates and policy clauses are supplied.
3. **Frontend / Workflow Diagnostic Items Logged Outside Phase 5.1 Scope:** As documented in [`PHASE5_1_BUGFIX_AND_REGRESSION_REPORT.md`](PHASE5_1_BUGFIX_AND_REGRESSION_REPORT.md) and our earlier UI Extraction & Evidence audit, UI enhancements (displaying `43/70` catalog vs `55/82` observation rows cleanly, rendering override rationale/selected source inside Evidence Inspector, `selectedField` reload syncing, stale export warning banner, and disallowing `Resolve / Ack` on `MISSING_CRITICAL` exceptions without a field value) remain queued outside the frozen Phase 5.1 scope.
4. **Deferred Feature Scope & Runtime Dependencies:** Devanagari OCR tuning (*Jansatta*), Maximum-Bid Calculator, Price-Sensitivity Grid, cryptographic hash chaining (`prev_hash`), SSO/RBAC authentication, and live Chrome DevTools E2E automation (`DevToolsActivePort` inactive in environment) remain deferred/unverified. Native COM parity & TOC PDF sync require Windows Microsoft Word/Excel.

---

## 6. Synthetic-Data Disclaimer

> **STRICT NOTICE — SYNTHETIC TEST DATA ONLY:**  
> All active database cases (`deal-a9f4e40568` — `Synthetic Aero Optics Ltd (DEMO)`), extracted values, financial ratios, policy evaluations, scenarios, and exported bundles (`exp-ef0af45431`, `exp-caaeff3bdf`, etc.) run exclusively on **hypothetical synthetic test fixtures** generated by [`synthetic_bundle.py`](backend/app/services/synthetic_bundle.py). [`benchmarks/tonbo_golden_benchmark_INCOMPLETE.json`](benchmarks/tonbo_golden_benchmark_INCOMPLETE.json) deliberately holds **`0 / 70`** ground-truth fields (`BLOCKED`). **No real Tonbo Imaging financials, IPO metrics, or verified AU Small Finance Bank policy clauses are present or claimed.**

---

## 7. Exact Steps to Run Backend & Frontend Locally (Windows PowerShell)

```powershell
# Terminal 1 — Start FastAPI Backend (http://127.0.0.1:8000)
cd C:\Users\ayush\OneDrive\Documents\AUreka\auditor\backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2 — Start React + Vite Frontend (http://127.0.0.1:5173)
cd C:\Users\ayush\OneDrive\Documents\AUreka\auditor\frontend
npm install
npm run dev
```

Open **`http://127.0.0.1:5173`** in a browser (Vite proxies `/api` to `http://127.0.0.1:8000`).  
To re-run verification suites read-only against temporary isolated sandboxes without modifying `auditor.db` or existing exports:

```powershell
cd C:\Users\ayush\OneDrive\Documents\AUreka\auditor\backend
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe scripts\run_phase5_evaluation.py
```

---

## 8. Recommended Next Milestone: Real-Data Readiness & Benchmark Preparation

Once the AU Bank / hackathon organizer data-room package is released (per [`SOURCE_DATA_REQUEST_CHECKLIST.md`](SOURCE_DATA_REQUEST_CHECKLIST.md)):

1. **Day-1 Template & Policy Reconciliation:** Preserve original `.xlsx`/`.docx` sample templates, map the proposed `10`-tab workbook and `10`-section IC Note 1:1 against AU Bank samples, reconcile `field_catalog.yaml` against `Detailed Data Document`, and verify each `PC-01`–`PC-10` threshold against the scanned 13-page Investment Policy (`verified = true` only with cited clause reference).
2. **Populate Tonbo Golden Benchmark:** Annotate verified page/table/quote ground truth from the 554-page RHP, FE & *Jansatta* ads, Anchor Letter, NSE notices, and Rating Rationale into [`benchmarks/tonbo_golden_benchmark_INCOMPLETE.json`](benchmarks/tonbo_golden_benchmark_INCOMPLETE.json) (validated against [`benchmarks/tonbo_golden_benchmark_schema.json`](benchmarks/tonbo_golden_benchmark_schema.json)) after source-provenance sign-off.
3. **Measure Real-Data Gate Targets:** Run L1–L6 evaluation (including Devanagari OCR verification for *Jansatta* and real 554-page latency benchmark) to verify `>= 95%` critical field extraction accuracy, `100%` citation coverage, and `100%` Excel COM numerical parity before any UI/Phase 6 polish release.
