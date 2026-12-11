# AUditor — AI-Powered IPO Note and Investment Working Automation

AUditor is a **human-in-the-loop IPO analysis and audit-support prototype** built for the AUreka Hackathon 2026
(UC2 — AU Small Finance Bank, DCM team). It turns an IPO document set into a cited, reviewable investment
working: extracted fields with page-level evidence, deterministic financial calculations, provisional policy
checks, scenario versioning, and a synchronized export bundle (Excel workbook, IC Note DOCX/PDF, Exception
Report, Audit Trail).

> **Decision-support only.** AUditor never makes or executes an investment decision. Every scenario approval,
> override and sign-off is a recorded human action; policy results are inputs to a human Investment Committee,
> not decisions.
>
> **Synthetic data only.** All current results use the clearly labelled synthetic issuer
> **Synthetic Aero Optics Ltd (DEMO)**. No real Tonbo Imaging data and no verified AU Bank policy clauses are
> in this repository, and no result here is evidence of real-world extraction accuracy or AU Bank compliance.

**New to the project?** Start with [`docs/AUDITOR_TEAM_HANDOVER.md`](docs/AUDITOR_TEAM_HANDOVER.md).

---

## 1. Problem statement

Preparing an IPO note and investment working for a bank's Investment Committee means reading a 500+ page
Red Herring Prospectus and related documents, re-keying figures into Excel, checking them against internal
investment-policy limits and exposure headroom, and writing an IC Note — manually, under a short bid window,
with little traceability from a number in the note back to its source page.

AUditor's principle: **"AI reads, Python calculates, Office verifies, humans decide."**

- Every extracted value carries its source document, PDF page, printed page label, verbatim quote and an
  evidence crop image.
- Every financial figure is computed by deterministic Python `Decimal` code — never by an LLM.
- Every number in the IC Note is bound to a calculated value (Number-Lock) and cross-checked against the
  recalculated Excel workbook (parity check).
- Every human action (override, scenario, approval, comment, export) is written to an audit trail.

## 2. Key features and workflow

The web workbench has nine views that follow the analyst's workflow:

| # | View | What happens |
|---|---|---|
| 1 | Dashboard | List IPO cases; open the synthetic demo or create a new case |
| 2 | Deal Workspace | Case metadata, clearance status, blockers |
| 3 | Document Vault | Upload PDF / image / CSV / TXT / XLSX; SHA-256 de-duplication; confidentiality tier per document |
| 4 | Extraction & Evidence Review | 70-field catalogue across 8 domains; source citations, evidence crops, conflicts, missing-field exceptions, re-OCR, reviewer overrides |
| 5 | Financial Analysis | Deterministic metrics (valuation, market cap, ratios) with input lineage and Excel cell references |
| 6 | Policy Checks | 8 **provisional** rules (`PC-01`…`PC-07`, `PC-08_10`) with 4-state results: PASS / FAIL / CONDITIONAL / MANUAL_REVIEW |
| 7 | Scenario Comparison & Approval | Versioned bid scenarios; approval is an explicit, audit-logged human action and is refused (HTTP 409) while any rule is provisional, a CRITICAL exception is open, a gate FAILs or needs MANUAL_REVIEW |
| 8 | Reports & Exports | One export run: 10-tab IPO Working `.xlsx`, 10-section IC Note `.docx` + `.pdf`, Exception Report `.xlsx` + `.pdf`, Audit Trail `.csv` + `.json` |
| 9 | Audit Trail | Every case, document, extraction, override, scenario and export event |

Typical flow: create case → upload documents → run extraction → review evidence and resolve exceptions →
evaluate metrics and policy checks → create scenarios → human review/approval → generate the export bundle.

## 3. System architecture

```text
 Browser ──► Frontend (React + Vite SPA, served by Nginx)
               │  HTTPS JSON API (VITE_API_BASE_URL)
               ▼
           Backend (FastAPI)
             ├─ Document vault & page indexer ─ PyMuPDF / pdfplumber, RapidOCR fallback for scans
             ├─ Extraction & citation validator ─ offline deterministic by default; optional LLM for
             │                                     public filings only (internal/restricted docs never leave)
             ├─ Financial engine ─ Python Decimal (28 digits), no LLM math
             ├─ Policy engine ─ provisional YAML rules, 4-state results
             ├─ Scenario / override / access-control services ─ audit-logged, fail-closed authorization
             ├─ Exporters ─ openpyxl workbook, python-docx IC Note, Number-Lock, parity & DOCX/PDF sync
             └─ Office bridge ─ Windows: Excel/Word COM · Linux/Docker: headless LibreOffice (+ UNO)
               │
               ▼
           SQLite (WAL) + file storage (uploads, page renders, evidence crops, exports)
```

- **Windows with Microsoft Office:** Excel COM recalculates the workbook; Word COM refreshes the IC Note
  table of contents and converts DOCX → PDF.
- **Linux / Docker / Railway:** headless LibreOffice recalculates the workbook; IC Note PDFs are exported
  over UNO (`python3-uno`) so the table of contents, bookmarks and `Page i of N` fields are refreshed. If UNO
  is unavailable it falls back to `soffice --convert-to`, and the PDF validator then reports the stale TOC
  as a failure instead of a pass.
- The table of contents, bookmarks and header/footer flags in each export are **measured from the rendered
  PDF**, not assumed.

## 4. Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12+, FastAPI, SQLAlchemy 2.x, SQLite (WAL), Pydantic settings |
| Documents | PyMuPDF, pdfplumber, RapidOCR (ONNX Runtime), optional Tesseract |
| Exports | openpyxl, python-docx, Excel/Word COM (Windows) or LibreOffice Calc/Writer + UNO (Linux) |
| Frontend | React 18, Vite 6, TypeScript, Vitest |
| Packaging | Docker (backend: `python:3.12-slim` + LibreOffice; frontend: Node 22 build → Nginx), Docker Compose, Railway |

## 5. Repository structure

```text
.
├── README.md                     # This file
├── .env.example                  # Environment variable template (placeholders only)
├── docker-compose.yml            # Local two-container run
├── backend/
│   ├── Dockerfile                # Python 3.12 + LibreOffice Calc/Writer + python3-uno + OCR libraries
│   ├── railway.toml              # Railway build/health-check config for the backend service
│   ├── requirements.txt, pyproject.toml
│   ├── app/
│   │   ├── main.py, config.py    # FastAPI app and settings
│   │   ├── api/routes/           # cases, documents, extraction, phase3 (metrics/policy/scenarios), exports, health
│   │   ├── services/             # extraction, financial/policy engines, exporters, office bridge, access control
│   │   ├── configs/              # Provisional YAML: field catalogue, SOT matrix, policy rules, allocation profiles
│   │   └── db/                   # SQLAlchemy models and seeding
│   ├── scripts/                  # run_phase5_evaluation.py (synthetic scorecard)
│   └── tests/                    # pytest suites
├── frontend/
│   ├── Dockerfile, nginx.default.conf.template, railway.toml
│   └── src/                      # React views, API client, components, Vitest tests
├── benchmarks/                   # Tonbo benchmark schema + INCOMPLETE scaffold (0/70 real fields)
└── docs/                         # Handover, deployment, test report, changelog, traceability, open questions
```

Historical TraceNote-era reports (`PHASE5_*`, `SOURCE_DATA_*`) are kept at the repository root for reference.
The SQLite file is still called `tracenote.db` and the package names are `tracenote-backend` /
`tracenote-frontend` on purpose (data and tooling compatibility).

## 6. Environment variables

Copy `.env.example` to `.env` for local work. **Never commit `.env` or real credentials.** No secret is
required to run the demo.

| Variable | Scope | Default / example | Purpose |
|---|---|---|---|
| `APP_NAME` | Backend | `AUditor` | Application title |
| `APP_ENV` | Backend | `development` | `development` or `production` |
| `DATABASE_URL` | Backend | `sqlite:///./storage/tracenote.db` | SQLAlchemy URI. If unset on Railway, `$RAILWAY_VOLUME_MOUNT_PATH/storage/tracenote.db` is used |
| `STORAGE_ROOT` | Backend | `./storage` | Uploads, page renders, crops, exports |
| `RAILWAY_VOLUME_MOUNT_PATH` | Backend | injected by Railway | Volume mount (e.g. `/data`) used when `DATABASE_URL` / `STORAGE_ROOT` are unset |
| `CONFIDENCE_PROVISIONAL_THRESHOLD` | Backend | `0.85` | Extraction confidence below which a value is provisional |
| `RATIO_COMPARISON_TOLERANCE_PCT` | Backend | `0.05` | Tolerance for comparing reported vs. calculated ratios |
| `EXCEL_PARITY_REL_TOLERANCE` | Backend | `1e-9` | Python ↔ Excel parity tolerance |
| `DECIMAL_PRECISION` | Backend | `28` | Decimal context precision |
| `LLM_PROVIDER` | Backend | `offline` | `offline` (deterministic, no external calls) \| `gemini` \| `openai_compat` |
| `LLM_MODEL`, `LLM_TEMPERATURE`, `LLM_CACHE_ENABLED` | Backend | `gemini-2.5-flash`, `0.0`, `true` | Only used when an external LLM is enabled |
| `GEMINI_API_KEY` | Backend | empty | Optional; only public-filing documents can ever be sent externally |
| `OCR_BACKEND` | Backend | `auto` | `auto` \| `rapidocr` \| `tesseract` \| `paddleocr` |
| `OFFICE_BACKEND` | Backend | `auto` | `auto` \| `com_win32` \| `libreoffice` \| `none` (`libreoffice` on Linux) |
| `SOFFICE_PATH`, `TESSERACT_CMD` | Backend | empty | Optional explicit binary paths |
| `CORS_ORIGINS` | Backend | `http://localhost:5173,http://127.0.0.1:5173` | Allowed frontend origins (comma-separated) |
| `AUDITOR_PRINCIPAL_USER_ID` | Backend | unset | Optional server-side demo identity (e.g. `analyst_default`). Unset = fail-closed read-only. **Not authentication** — see §12 |
| `PORT` | Both | `8000` backend / `80` Nginx | Injected by Railway |
| `VITE_API_BASE_URL` | Frontend build | empty locally | Backend origin baked in at build time for cross-origin deployments |
| `VITE_API_PROXY` | Frontend dev | `http://127.0.0.1:8000` | Vite dev-server proxy target for `/api` |

| Product name | Value |
|---|---|
| `AUditor` | Application and UI name (`APP_NAME`) |

## 7. Local setup

Prerequisites: Python 3.12+, Node.js 22 + npm, Git. Optional: Microsoft Office on Windows (COM path) or
LibreOffice (Linux path); without either, exports still generate but recalculation/PDF conversion is
reported as unavailable.

### Backend (FastAPI on http://127.0.0.1:8000)

Windows PowerShell:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

macOS / Linux:

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

For a local writable demo, set `AUDITOR_PRINCIPAL_USER_ID=analyst_default` in `.env` (or the shell) before
starting the backend; otherwise the app is read-only by design.

### Frontend (Vite dev server on http://127.0.0.1:5173)

```bash
cd frontend
npm ci
npm run dev
```

The dev server proxies `/api` to `VITE_API_PROXY` (default `http://127.0.0.1:8000`).

### API startup and health check

```bash
curl http://127.0.0.1:8000/api/health
```

Expect HTTP 200 with `"status": "ok"`, `"app_name": "AUditor"`, database/storage status and the selected
OCR, Office and LLM backends. Interactive API docs: http://127.0.0.1:8000/docs

### Docker (both services)

```bash
docker compose up --build
```

Backend on http://127.0.0.1:8000, frontend on http://127.0.0.1:5173. The backend container uses LibreOffice;
data is stored in `backend/storage/` on the host.

## 8. Demo workflow (Synthetic Aero Optics Ltd)

1. Open the frontend and click **Open Synthetic Demo** — this creates/loads
   **Synthetic Aero Optics Ltd (DEMO)** with five synthetic documents.
2. **Extraction & Evidence Review:** 82 field rows (55 populated with citations and evidence crops; missing
   mandatory fields raise CRITICAL exceptions).
3. **Financial Analysis / Policy Checks:** 19 calculated metrics; 8 provisional policy rules. In the demo,
   **PC-02 (minimum post-issue market cap) FAILS**, so the case shows `BLOCKED_POLICY_FAIL` — this is the
   intended demonstration of a blocking gate.
4. **Scenarios:** create and fork bid scenarios. Approval is an explicit human action and is refused while
   any rule is provisional, a CRITICAL exception is open or a gate fails — so with today's provisional rules
   **no scenario can be approved**, by design.
5. **Reports & Exports:** generate the bundle and download the workbook, IC Note DOCX/PDF, Exception Report
   and Audit Trail. The export panel shows parity, Number-Lock and DOCX/PDF sync results.
6. **Audit Trail:** review every recorded action.

All demo documents and exports are labelled synthetic.

## 9. Running tests

```powershell
# Backend (Windows; COM tests run when Excel/Word are installed, LibreOffice tests skip without soffice)
cd backend
.\.venv\Scripts\python.exe -m pytest -q -rs

# Frontend unit tests and production build
cd frontend
npm test
npm run build

# Synthetic L1–L6 scorecard
cd backend
.\.venv\Scripts\python.exe scripts\run_phase5_evaluation.py
```

Linux / LibreOffice suite inside the backend image (the read-only repo mount is needed by the branding tests):

```bash
docker build -t auditor-backend backend/
docker run --rm --network none -v "$PWD:/repo:ro" -e AUDITOR_REPO_ROOT=/repo auditor-backend \
  python -m pytest -p no:cacheprovider -q -rs
```

Latest results are in [`docs/AUDITOR_TEST_REPORT.md`](docs/AUDITOR_TEST_REPORT.md).

## 10. Current validation status (synthetic data)

| Check | Result |
|---|---|
| Backend, Windows (Excel/Word COM) | 126 passed, 4 skipped (LibreOffice-only / POSIX-only tests) |
| Backend, Linux Docker (LibreOffice + UNO) | 129 passed, 1 skipped (COM-only test) |
| Frontend | 15/15 Vitest tests; production build OK |
| IC Note PDF (LibreOffice and COM) | 10/10 TOC entries match PDF bookmarks; header and `Page i of N` on every page; `sync_passed` true |
| Workbook parity | All cells within tolerance; 0 formula errors |
| Hosted demo (Railway) | Health, CORS, demo workflow, exports, upload/extraction and persistence verified — see the test report |

## 11. Deployment

AUditor deploys cleanly as two Railway services from this repository (backend from `backend/`, frontend from
`frontend/`), with a persistent volume on the backend. Full steps, variables and verification:
[`docs/AUDITOR_DEPLOYMENT.md`](docs/AUDITOR_DEPLOYMENT.md).

## 12. Known limitations

1. **Synthetic data only.** The Tonbo golden benchmark is incomplete (**0/70** real fields); **16** core UC2
   source documents remain outstanding. No real-world extraction accuracy is claimed.
2. **Provisional policy.** All **8** policy rules are provisional until verified against AU Bank's
   authoritative (13-page) Investment Policy, which has not been provided or verified. No AU Bank compliance
   is claimed.
3. **No authentication.** Access control is fail-closed authorization only. `AUDITOR_PRINCIPAL_USER_ID` gives
   every visitor of a deployment the same server-side identity; production use needs SSO/identity-provider
   integration (OQ-15).
4. **Templates are proposed.** The 10-tab workbook and 10-section IC Note are proposed layouts, not
   reconciled with AU Bank sample files (OQ-13).
5. **Platform differences.** Excel/Word COM runs only on Windows with Office; Linux uses LibreOffice, whose
   pagination differs slightly from Word.
6. **Other gaps:** the health endpoint still reports version `0.1.0-phase1`; Tesseract is installed in the
   image but not detected (RapidOCR is used); there is no automated browser end-to-end test; the productivity
   (time-saved) baseline is unmeasured.

Open questions OQ-01 … OQ-18: [`docs/AUDITOR_OPEN_QUESTIONS.md`](docs/AUDITOR_OPEN_QUESTIONS.md).

## 13. Documentation index

- [`docs/AUDITOR_TEAM_HANDOVER.md`](docs/AUDITOR_TEAM_HANDOVER.md) — team handover: what exists, how to run it, what is missing
- [`docs/AUDITOR_DEPLOYMENT.md`](docs/AUDITOR_DEPLOYMENT.md) — Railway / Docker deployment
- [`docs/AUDITOR_TEST_REPORT.md`](docs/AUDITOR_TEST_REPORT.md) — latest test and live-deployment results
- [`docs/AUDITOR_CHANGELOG.md`](docs/AUDITOR_CHANGELOG.md) — migration history by commit
- [`docs/AUDITOR_REQUIREMENTS_TRACEABILITY.md`](docs/AUDITOR_REQUIREMENTS_TRACEABILITY.md) — L1–L6 / M1–M10 traceability
- [`docs/AUDITOR_OPEN_QUESTIONS.md`](docs/AUDITOR_OPEN_QUESTIONS.md) — unresolved questions needing bank / organizer input
