# AUditor

**IPO appraisal workbench for the AUreka 2026 UC2 challenge.** AUditor helps a debt capital markets analyst turn offer documents into a cited investment working and a draft Investment Committee note. A reviewer can trace a price back to its source, record a correction, see which limits change, and export the workbook and note together.

**Preparing slides or a live demo?** Open the [presenter guide](demo/PRESENTER_GUIDE.md) for a slide outline, live handoff, jury questions and prompts for your IDE assistant. The two-register exercise needs a writable local instance.

[Run locally](#run-locally) · [Walk through the demo](#walk-through-the-demo) · [Live exercise: a new register changes the verdict](demo/LIVE_WALKTHROUGH.md) · [Verification](#what-has-been-verified) · [Project status](docs/state/PROGRESS.md)

| Deal workspace | Policy review |
| --- | --- |
| ![Synthetic deal workspace showing the appraisal workflow](docs/screenshots/after-02-deal-workspace.png) | ![Policy review showing rule outcomes for the synthetic case](docs/screenshots/after-04-policy.png) |

## Walk through the demo

For the main presentation follow the [two-register walkthrough](demo/LIVE_WALKTHROUGH.md). The short price-citation exercise below uses a separate fresh case.

1. Select **Open Synthetic Demo** on the dashboard. The first run builds the document packet, indexes pages, extracts fields and creates a ₹5 crore bid scenario.
2. Open **Extraction & Evidence** and inspect **price_band_cap**. The synthetic exchange notice says ₹225 and the advertisement says ₹220. Follow the citations to see why the sources disagree.
3. In a writable local session, enter your reviewer token in the sidebar. Record the ₹220 correction with a reason. The original value, source and reviewer remain available in **Audit Trail**.
4. Open **Policy Checks**. In the reference run the market-cap check fails and the case shows **BLOCKED_POLICY_FAIL**. Correcting the price does not clear the independent policy failure.
5. In **Reports & Exports**, generate the bundle. Inspect the working XLSX, draft IC note in DOCX/PDF, exception report and audit files from the same run. A public read-only demo serves its pre-generated files.

Two longer exercises use invented files from [demo](demo/): [two exposure registers that disagree](demo/LIVE_WALKTHROUGH.md), and [an annual limit whose usage changes after sign-off](demo/README.md). Both need a writable local session.

## What it does when the evidence is not clear

| Situation | Behaviour |
| --- | --- |
| Two bank registers of the same date disagree | The rules, metrics and ticket size that use them are withheld until a reviewer chooses the governing file and gives a reason |
| A register has no date, no sector, two values for one item, or a unit that the row does not ask for | The rule stays in manual review and quotes the entry |
| The reader detects an offer total that contradicts its parts or excludes anchor shares | The total and the issue size that depends on it are held |
| Years are on different accounting bases | Growth and the profitability check are not calculated across the change |
| A new document arrives after approval | The approval expires |

Leave an unknown balance blank. Only record zero when there is evidence for it. **Policy Checks** offers an empty Excel template for the bank balances that the limits need.

## Adjust the workspace

Open **Display** in the top bar to switch between light and dark appearance, adjust density, scale text from 80% to 150% or hide the sidebar for focused review. Preferences stay in the current browser. Press **Escape** to close the panel or use **Reset** for the defaults.

## Review local source documents

Create a separate IPO case for source documents and keep the LLM provider offline for confidential materials. Upload files under **Documents**. The policy scan and capital-market exposure slides receive restricted classifications. PowerPoint intake supports editable slide text and tables and shows a text preview. Use a PDF for image-only slides. Check the exposure date and units before using the figures. Percentage limits require a verified base before they can be expressed in rupees.

## Run locally

### Docker Compose

From the repository root, use Docker Compose 2.24 or newer. The backend and frontend bind to the laptop's loopback interface. The default run uses offline extraction and stores the database, uploads and exports in `backend/storage/`.

```bash
docker compose up --build
```

Open **http://127.0.0.1:5173**. The backend health endpoint is **http://127.0.0.1:8000/api/health**. For custom settings, copy `.env.example` to `backend/.env` before starting. Recreate the backend after changing the file with `docker compose up -d --force-recreate backend`.

### Native development

Use Python 3.12 and Node.js 22 or newer. Linux exports use LibreOffice Calc and Writer. RapidOCR runs from the Python requirements. Install the Tesseract executable for the alternate OCR path. Windows with desktop Microsoft Office can use Excel and Word COM.

From the repository root, start the backend in one terminal:

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

On Windows PowerShell, create the environment with `py -3.12 -m venv .venv` and use `.\.venv\Scripts\python.exe` in place of `.venv/bin/python`. Start the frontend from the repository root in a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

### Enable reviewer actions

Overrides, exception decisions, review comments, policy-clause verification and scenario approval require a per-person bearer token. The backend resolves the token to the reviewer recorded in the audit trail. Intake and analyst actions are available locally. Keep the writable workbench on loopback.

Run the following in a private terminal. Replace `local_reviewer` with the reviewer's ID. The first line of output is the token to enter in the **Reviewer token** field when a case is open. Copy the second line into `backend/.env`, replacing any existing `REVIEWER_TOKEN_HASHES` entry, and restart the backend. For multiple reviewers, combine their ID and digest pairs into one JSON object.

```bash
python -c "import hashlib,json,secrets; t=secrets.token_urlsafe(32); print(t); print('REVIEWER_TOKEN_HASHES='+json.dumps({'local_reviewer':hashlib.sha256(t.encode()).hexdigest()}))"
```

The browser holds the token in memory while the case view is open. API clients send it in the `Authorization: Bearer` header. Rotate or revoke a credential by replacing or deleting its digest and restarting the backend. Use public demo mode for a shared demonstration.

## How it works

| Stage | Implementation | Output |
| --- | --- | --- |
| Intake and evidence | FastAPI, SQLite WAL, SHA-256 deduplication, PyMuPDF, pdfplumber and local OCR | Versioned documents, page text, images and citation crops |
| Extraction and reconciliation | A provisional 96-field catalog, source precedence rules and conflict detection | Sourced values, missing fields and reviewer decisions |
| Financials and policy | Python Decimal calculations, ten YAML rules and versioned bid scenarios | Metrics, headroom, blockers and the evidence behind each decision |
| Export and review | openpyxl, python-docx, LibreOffice or Office COM, and audit records | Workbook recalculation checks, IC note, exceptions and export manifest |

The default LLM provider is `offline`. The optional Key risks draft links each sentence to an excerpt and requires reviewer acceptance for export. Optional Gemini Vision requires a server-side key and a stored partial-page crop of a public price-band advertisement. Re-OCR runs locally. The architecture and module map cover source routing, financial formulas, policy stages and export verification. [Architecture](docs/state/ARCHITECTURE_ACTUAL.md) · [Proposal alignment](docs/PROPOSAL_ALIGNMENT_STATUS.md)

## What has been verified

The [release record](docs/state/PROGRESS.md#finale-release-28-december-2026) reports 1,255 backend tests and 14 frontend tests passing. They exercise software behaviour using synthetic data. This repository provides no independent accuracy or time-saving figure.

Reproduce one decision with the [two-register walkthrough](demo/LIVE_WALKTHROUGH.md). Check that PC-06 moves through PASS, MANUAL_REVIEW and FAIL, then compare the selected balance with the generated workbook and draft note. Other rules can still block the case. PC-09 needs evidence of the annual envelope and its usage. Some SME checks require manual review.

Restricted snapshots may provide `previous_audited_net_worth_cr`, `application_cr`, `outstanding_subscriptions_cr` and `subscription_segment` for the appraisal date. Supply `eligible_float_shares`, `industry_allotment_cr`, `group_allotment_cr`, `track_record_years` and `tech_led` only with supporting evidence. Subscription amounts and estimated allotments have separate meanings. A workbook parity check compares the engine with recalculated formulas. It does not establish source completeness or policy clearance.

Linux uses LibreOffice for workbook recalculation and PDF conversion. The note exporter can populate contents entries from the rendered PDF. Native Word field updates use Office COM on Windows. [Historical synthetic scorecard](docs/state/EVAL_SCORECARD.md) · [Source checklist](SOURCE_DATA_REQUEST_CHECKLIST.md)

To reproduce the checks from a native setup:

```bash
# From backend/
.venv/bin/python -m pytest -q
.venv/bin/python scripts/run_phase5_evaluation.py
.venv/bin/python scripts/measure_rhp_extraction.py --json

# From frontend/
npm test
npm run build
```

## Public read-only deployment

Use a separate synthetic database, one backend instance, a persistent disk and HTTPS. The public API serves eligible synthetic cases, rejects writes, redacts internal fields from health responses and disables interactive API documentation.

| Component | Settings |
| --- | --- |
| Backend | Build from `backend/Dockerfile`. Use `PUBLIC_DEMO_MODE=true`, `LLM_PROVIDER=offline`, `OFFICE_BACKEND=libreoffice` and the exact frontend origin in `CORS_ORIGINS`. Check `/api/health`. |
| Storage | On Render, mount a persistent disk and set `STORAGE_ROOT=/var/data/storage`. On Railway, attach a volume and leave storage settings unset to use its mount path automatically. SQLite follows the storage root unless `DATABASE_URL` is explicit. Back up the database and evidence files together. |
| Demo seed | From the backend directory in the deployed service, run `python scripts/seed_public_demo.py`. It creates the synthetic case and an export bundle. Use `--force-export` to regenerate the files. |
| Frontend | On Vercel, use the `frontend` root, Vite preset, `npm run build` and `dist`. On Railway, build from `frontend/Dockerfile`. Set `VITE_API_BASE_URL` to the backend HTTPS origin at build time. |

Before sharing, open the demo, download a seeded export, confirm `public_demo_mode` in health, and check that the case and export persist after a backend restart. Keep reviewer credentials and provider keys out of frontend build variables. [Configuration template](.env.example) · [Public demo implementation](backend/app/api/public_demo.py)

## Repository guide

- [Backend](backend/) contains the API routes, storage models, extraction and financial services, configuration packs, evaluation scripts and regression tests.
- [Frontend](frontend/) contains the React/TypeScript dashboard, evidence inspector, policy and scenario views, and export workbench.
- [Project status](docs/state/PROGRESS.md), [output snapshots](docs/state/OUTPUT_SNAPSHOTS.md) and [handover](PHASE5_1_FINAL_HANDOVER.md) document the synthetic build and its outstanding validation work.
- [Demo files](demo/) are synthetic. [Measuring a first run](benchmarks/README.md) describes a blind test on an unseen filing. [Timeline](docs/context/timeline.svg)
