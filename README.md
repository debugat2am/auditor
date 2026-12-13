# AUditor — AI-Powered IPO Note and Investment Working Automation

Prototype repository for **AUreka Hackathon 2026 (UC2 — AU Small Finance Bank, DCM Team)**, aligned with the submitted UC2 Phase 3 Solution Design proposal (see also [`PROPOSAL_CORRECTIONS.md`](PROPOSAL_CORRECTIONS.md)).

> **Phase 4 progress (12 Dec 2026, Day 3)** builds on the synthetic baseline committed 9 Dec under the internal label **Phase 5.1** (see [`PHASE5_1_FINAL_HANDOVER.md`](PHASE5_1_FINAL_HANDOVER.md)) packaged with an end-to-end monochrome React + Vite & FastAPI workbench across **9 views** (Dashboard, Deal Workspace, Multi-Document Vault, Domain-Grouped Extraction & Evidence Review, Financial Analysis, Policy Checks, Scenario Comparison & Approval, Synchronized Reports & Exports, and Consolidated Audit Trail).
> All active benchmarks run strictly on clearly labeled synthetic demonstration data (`Synthetic Aero Optics Ltd (DEMO)`), while real Tonbo Imaging & AU Bank data-room documents remain `BLOCKED` pending organizer release ([`SOURCE_DATA_RECONCILIATION_REPORT.md`](SOURCE_DATA_RECONCILIATION_REPORT.md)).

---

## Architecture Overview

**"AI Reads, Python Calculates, LibreOffice / Excel COM Verifies, Humans Decide"**

1. **Frontend (`frontend/`, React 18 + Vite 6 + TypeScript):**
   - Banking-grade monochrome workspace serving the 9 UC2 workflow views.
   - Connects to the FastAPI backend via `/api` Vite dev proxy locally, or via build-time `VITE_API_BASE_URL` on cross-origin deployments (e.g., Railway Nginx static service).
2. **Backend (`backend/`, FastAPI + SQLAlchemy 2.x + SQLite WAL):**
   - **Vault & Cited Extraction:** Multi-format ingestion (`.pdf`, `.png`, `.jpg`, `.csv`, `.txt`, `.xlsx`), `SHA-256` deduplication (`409`), `PyMuPDF` + `pdfplumber` + 300-DPI `RapidOCR` scanned fallback, dual PDF/printed page indexing, cropped PNG evidence verification, UC2 6-tier/Field-SOT conflict resolution, `[DATA UNAVAILABLE]` markers, and local isolation blocking `INTERNAL_POLICY` / `RESTRICTED_EXPOSURE` documents from external LLMs.
   - **Deterministic Financial & Policy Engines:** 28-digit Python `Decimal` math (`ROUND_HALF_UP` display formatting; zero LLM financial math) with `Div/0`, negative-EPS, basis-mismatch, and stub guards (`financial_engine.py`); Stage A Pre-IC (`PC-01`–`PC-06`, `PC-08`–`PC-10`) & Stage B Post-Listing (`PC-07`) 4-state policy gates (`PASS`, `FAIL`, `CONDITIONAL`, `MANUAL_REVIEW` + deal-level `BLOCKED`) marked `PROVISIONAL` until verified against AU Bank's Investment Policy (`policy_engine.py`).
   - **Scenarios, Overrides & Number-Lock Export Bundle:** Non-destructive bid scenario versioning (`scenario_service.py`), immutable human `FieldOverride` audit logging (`override_service.py`), strict Number-Lock token verification (`number_lock.py`), 10-tab IPO Working `.xlsx` (`xlsx_exporter.py`), 10-section `.docx`/`.pdf` IC Note (`docx_note_exporter.py`), and synchronized Exception Report & `.csv`/`.json` Audit Trail under a single `export_run_id` (`bundle_exporter.py`).
3. **Persistence & Governance Configs (`backend/app/configs/` & `benchmarks/`):**
   - Provisional YAML governance packs (`field_catalog.yaml`, `sot_matrix.yaml`, `policy_rules.yaml`, `allocation_profiles.yaml`) and Day-1 source readiness documentation (`PHASE5_1_FINAL_HANDOVER.md`, `SOURCE_DATA_RECONCILIATION_REPORT.md`, `SOURCE_DATA_REQUEST_CHECKLIST.md`).

---

## Proposal Module Map & Implementation (M1–M10)

The workbench splits the proposal workflow into case selection and setup, document intake, evidence review, financial analysis, policy review, scenario decisions, exports, and audit history. In evidence review, **Re-OCR** uses the alternate local engine, while **Vision fallback** requires analyst confirmation, `LLM_PROVIDER=gemini`, and a server-side `GEMINI_API_KEY` (public price-band ad crops only). Both actions record an audit event and return candidate suggestions; analysts must use the documented override workflow to modify a field.

| Module | Responsibility | Code (`backend/app/`) |
|---|---|---|
| M1 | Ingestion: checksum, as-of date, supersedes links, confidentiality tagging | `api/routes/documents.py`, `services/document_classifier.py` |
| M2/M3 | PDF parsing, OCR (`RapidOCR` primary -> `Tesseract` fallback -> `PaddleOCR` optional), page index, section index, citation crops, Re-OCR | `services/pdf_parser.py`, `services/ocr_provider.py`, `services/page_indexer.py`, `services/section_index.py`, `services/ocr_review_service.py` |
| M4 | Schema-bound cited extraction; LLM adapter (public filings only), gated Vision fallback | `services/extractor.py`, `services/restated_table_parser.py`, `services/llm_adapter.py`, `services/citation_validator.py` |
| M5 | 6-tier precedence, Field-SOT routing, conflicts, freshness | `services/conflict_detector.py` |
| M6 | Decimal financial engine, self-reconciliation, stub/basis guards | `services/financial_engine.py` |
| M7 | YAML policy rules `PC-01`..`PC-10`, versioned scenarios, binding constraints | `services/policy_engine.py`, `services/scenario_service.py`, `services/insight_service.py` |
| M8 | 6-category exception report | `services/bundle_exporter.py` (+ `ExceptionRecord`) |
| M9 | Number-Lock XLSX / DOCX / PDF outputs | `services/xlsx_exporter.py`, `services/docx_note_exporter.py`, `services/number_lock.py` |
| M10 | Overrides with rationale, approvals, audit trail | `services/override_service.py` |

PC-07 uses the assumed bid as the acquisition basis and accepts an optional observed/current post-listing price when creating a scenario; a verified breach at or below the configured trigger creates a linked critical exception. PC-08, PC-09, and PC-10 check issuer, annual, and overall limits independently without silently coercing missing exposure to zero. By default fresh deployments use `auditor.db`, while existing `tracenote.db` databases are preserved automatically if present. See [`PROPOSAL_CORRECTIONS.md`](PROPOSAL_CORRECTIONS.md) and [`docs/PROPOSAL_ALIGNMENT_STATUS.md`](docs/PROPOSAL_ALIGNMENT_STATUS.md).

> Python **3.12 is required** (`requires-python = ">=3.12,<3.13"`): `rapidocr-onnxruntime` does not have Python 3.13 wheels on standard Linux builds.
> OCR engines: **RapidOCR primary, Tesseract fallback (`pytesseract` + binary), PaddleOCR optional.**
> **All results in this repository are on synthetic data** (`Synthetic Aero Optics Ltd (DEMO)`). No Tonbo Imaging or AU Bank data is included.

---

## Repository Layout

```text
auditor/
├── .env.example                           # Environment variable template (safe placeholders only)
├── .gitignore                             # Excludes .env*, SQLite DBs, storage/, exports, venv, node_modules
├── docker-compose.yml                     # Local multi-container packaging
├── PHASE5_1_FINAL_HANDOVER.md             # Formal frozen Phase 5.1 handover document
├── SOURCE_DATA_RECONCILIATION_REPORT.md   # UC2 source-data audit
├── SOURCE_DATA_REQUEST_CHECKLIST.md       # Data-room acquisition readiness checklist
├── benchmarks/                            # Tonbo benchmark schema & INCOMPLETE scaffold
├── backend/
│   ├── Dockerfile                         # Python 3.12 + LibreOffice Calc/Writer + RapidOCR/ONNX + Tesseract
│   ├── railway.toml                       # Backend Railway Docker & /api/health configuration
│   ├── pyproject.toml & requirements.txt
│   ├── app/                               # FastAPI routes, SQLAlchemy models, services, YAML configs
│   ├── scripts/                           # Phase 5 evaluation runner
│   └── tests/                             # Automated backend unit, integration & workflow suites
└── frontend/
    ├── Dockerfile                         # Multi-stage Node 22 build -> Nginx static runtime ($PORT)
    ├── nginx.default.conf.template        # Dynamic $PORT SPA Nginx config
    ├── railway.toml                       # Frontend Railway Docker configuration
    └── src/                               # React views, typed API client (VITE_API_BASE_URL), components
```

---

## Environment Variables

Copy `.env.example` to `backend/.env` for local configuration. Never commit `.env` or secret credentials.

| Variable | Scope | Default / Example | Purpose |
|---|---|---|---|
| `APP_NAME` | Backend | `AUditor` | FastAPI application title |
| `APP_ENV` | Backend | `development` | Environment label (`development` / `production`) |
| `DATABASE_URL` | Backend | `sqlite:///./storage/auditor.db` | SQLAlchemy DB URI (auto-uses `$RAILWAY_VOLUME_MOUNT_PATH/storage/auditor.db` if unset on Railway) |
| `STORAGE_ROOT` | Backend | `./storage` | Persistent root for uploaded docs, renders, crops, and exports |
| `RAILWAY_VOLUME_MOUNT_PATH` | Backend | *(auto-injected on Railway)* | Persistent volume mount path fallback (e.g. `/data`) when `STORAGE_ROOT` / `DATABASE_URL` are unset |
| `LLM_PROVIDER` | Backend | `offline` | `offline` (deterministic local) \| `gemini` \| `openai_compat` |
| `GEMINI_API_KEY` | Backend | *(empty)* | Optional public-filing LLM key (strictly isolated from `INTERNAL_POLICY` / `RESTRICTED_EXPOSURE`) |
| `OCR_BACKEND` | Backend | `auto` | `auto` \| `rapidocr` \| `tesseract` |
| `OFFICE_BACKEND` | Backend | `auto` | `auto` \| `com_win32` \| `libreoffice` \| `none` (`libreoffice` recommended on Linux containers) |
| `CORS_ORIGINS` | Backend | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed frontend origins; set to your deployed frontend `https://...` URL in production |
| `PORT` | Backend / Frontend | `8000` (backend) / `80` (nginx) | HTTP bind port injected dynamically by Railway at runtime |
| `VITE_API_BASE_URL` | Frontend build | *(empty locally)* | Backend origin baked at Vite build time for cross-origin deployments (e.g. `https://<backend>.up.railway.app`) |
| `VITE_API_PROXY` | Frontend dev | `http://127.0.0.1:8000` | Local Vite dev-server proxy target for `/api` |

---

## Local setup

Use **Python 3.12** for the RapidOCR ONNX dependency and Node.js 22 or newer. Install the Tesseract CLI for local fallback and LibreOffice Calc/Writer for Linux export checks. Windows can use Microsoft Office COM.

On Linux run `python3.12 -m venv .venv` in `backend`, then `.venv/bin/python -m pip install -r requirements.txt`. Start `.venv/bin/python -m uvicorn app.main:app --reload` and run `npm ci && npm run dev` in `frontend` in another terminal. Run `.venv/bin/python -m pytest -q` from `backend` and `npm run build` from `frontend`.

### Windows PowerShell

```powershell
# 1. Backend setup & FastAPI launch (http://127.0.0.1:8000)
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 2. Frontend setup & Vite dev server (http://127.0.0.1:5173) in a second terminal
cd frontend
npm ci
npm run dev
```

Open **`http://127.0.0.1:5173`** in your browser and click **`Open Synthetic Demo`** to launch **`Synthetic Aero Optics Ltd (DEMO)`** (or **`New IPO Case`** to upload documents).

### Automated Verification & Build Commands

```powershell
# 1. Complete Automated Backend Test Suite
cd backend
.\.venv\Scripts\python.exe -m pytest -v

# 2. Frontend TypeScript Check & Production Build
cd frontend
npm run build

# 3. Reproducible Phase 5 L1-L6 Synthetic Scorecard CLI
cd backend
.\.venv\Scripts\python.exe scripts\run_phase5_evaluation.py
```

---

## Railway Deployment Architecture

AUditor deploys cleanly as two separate Railway services from this repository:

1. **`backend` Service (Root Directory: `/backend`):**
   - Uses [`backend/Dockerfile`](backend/Dockerfile) (`python:3.12-slim` + headless LibreOffice Calc/Writer + OpenMP/ONNX Runtime for `RapidOCR` + Tesseract OCR) and exposes `/api/health`.
   - Attach a **Railway Persistent Volume** mounted at `/data` so SQLite WAL storage, document uploads, PNG evidence crops, and generated bundles persist across redeploys (`RAILWAY_VOLUME_MOUNT_PATH=/data` is detected automatically).
   - Set environment variables: `APP_ENV=production`, `OFFICE_BACKEND=libreoffice`, `OCR_BACKEND=auto`, and `CORS_ORIGINS=https://<your-frontend-domain>.up.railway.app` (plus `GEMINI_API_KEY` if enabling external LLM mode).
2. **`frontend` Service (Root Directory: `/frontend`):**
   - Uses multi-stage [`frontend/Dockerfile`](frontend/Dockerfile) (Node 22 Vite static build -> Nginx listening dynamically on `$PORT` with SPA routing fallback).
   - Set build/service variable `VITE_API_BASE_URL=https://<your-backend-domain>.up.railway.app` and redeploy so API calls, PNG evidence crops, and deliverable downloads target your backend service directly.

---

## Known Limitations & Platform Notes

1. **Windows Office COM vs. Linux / Railway LibreOffice Fallback:** Native Microsoft Excel COM (`CalculateFullRebuild`) and Microsoft Word COM TOC/Bookmark PDF sync run **only on Windows with Microsoft Office installed** (`OFFICE_BACKEND=auto` -> `com_win32`). Linux Docker and Railway containers run headless LibreOffice (`OFFICE_BACKEND=libreoffice`) for workbook recalculation and DOCX-to-PDF conversion; Word COM bookmark synchronization and full Excel COM parity are unavailable on Linux and are not simulated.
2. **Pending AU Bank & Tonbo Data-Room Inputs:** As audited in [`SOURCE_DATA_RECONCILIATION_REPORT.md`](SOURCE_DATA_RECONCILIATION_REPORT.md) and [`SOURCE_DATA_REQUEST_CHECKLIST.md`](SOURCE_DATA_REQUEST_CHECKLIST.md), `16 of 17` atomic UC2 Section 3 sources (+ conditional RHP Addenda) remain missing (`554`-p Tonbo RHP, FE & *Jansatta* scanned ads, Anchor Letter, NSE files, Rating Rationale, scanned `13`-page Investment Policy, `30-Sep-2026` Exposure Summary, `Detailed Data Document`, `Read Me`, `Sample IPO Working Excel`, and `Sample IC Note Word`).
3. **Synthetic Data & Incomplete Benchmark Scaffold:** `benchmarks/tonbo_golden_benchmark_INCOMPLETE.json` retains `0/70` real Tonbo ground-truth fields (`BLOCKED`). Zero real Tonbo figures or verified AU Bank policy clauses exist in this repository.
4. **Unreconciled Provisional Rules & Deferred Items:** All `72` catalog slots (`70` initial proposal targets + `2` Basis-for-Offer-Price self-reconciliation fields) and `10` policy rules (`PC-01`–`PC-10`) remain provisional, and the `10`-tab Excel / `10`-section IC Note remain proposed templates per [`PHASE5_1_FINAL_HANDOVER.md`](PHASE5_1_FINAL_HANDOVER.md).
