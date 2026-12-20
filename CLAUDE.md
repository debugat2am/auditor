# CLAUDE.md — AUditor (AUreka Hackathon 2026 · UC2)

This file provides repository guidance for coding agents working in **AUditor** (*Reviewed-Case Workbench for Mainboard & SME IPOs*, evolved from TraceNote).

## Project maintenance

At the end of every major feature, bug fix, or daily test run, update the relevant files in `docs/state/` so they always mirror the real codebase and latest test outputs.

> **CRITICAL REAL-DATA BOUNDARY:** All working pipelines, tests, and benchmarks in this repository run on **clearly labeled synthetic fixtures** (`Synthetic Aero Optics Ltd (DEMO)` and `synthetic_rhp_fixture.py`). `benchmarks/tonbo_golden_benchmark_INCOMPLETE.json` intentionally contains **`0 / 70`** populated ground-truth fields (`BLOCKED`). **Nine of the `10` policy rules** (`PC-01`..`PC-08`, `PC-10`) have `clause_verified_by_human: true` with section and page citations in `policy_rules.yaml` (verified in `e8a4f9e`, 14 Dec 2026); **`PC-09`** (annual exposure limit) stays `false` and in `MANUAL_REVIEW` until an annual envelope is documented.

---

## 1. Repository Navigation & Context References

- **State & Context Index:**
  - [docs/state/PROGRESS.md](docs/state/PROGRESS.md) — Milestone progress, verified vs. deferred scope, and external data-room blockers.
  - [docs/state/ARCHITECTURE_ACTUAL.md](docs/state/ARCHITECTURE_ACTUAL.md) — Actual codebase layout, SQLite schema, FastAPI routes, processing, and confidentiality boundaries.
  - [docs/state/EVAL_SCORECARD.md](docs/state/EVAL_SCORECARD.md) — UC2 weights, L1–L6 gates, `OQ-01`..`OQ-18`, and observed synthetic evaluation numbers.
  - [docs/state/BUGS_AND_DECISIONS.md](docs/state/BUGS_AND_DECISIONS.md) — Open defects/risks, deliberate design choices, and data observations.
  - [docs/state/OUTPUT_SNAPSHOTS.md](docs/state/OUTPUT_SNAPSHOTS.md) — Actual synthetic DB, Exception Report, IC Note Section 3, and Audit CSV snapshots.
- **Authoritative Specifications & Historical Baselines:**
  - `docs/context/ps_aureka.pdf` (local only) — Original 4-page UC2 problem statement.
  - `docs/context/document_12_.pdf` (local only) — Authoritative 12-page Phase 3 Solution Design proposal (`FINAL_AUREKA_PROPOSAL.pdf`).
  - [docs/context/timeline.svg](docs/context/timeline.svg) — AUreka Hackathon 2026 milestones timeline (Phases 3–5, transcribed from supplied image).
  - [PROPOSAL_CORRECTIONS.md](PROPOSAL_CORRECTIONS.md), [docs/PROPOSAL_ALIGNMENT_STATUS.md](docs/PROPOSAL_ALIGNMENT_STATUS.md), [docs/PHASE2_RHP_ROBUSTNESS.md](docs/PHASE2_RHP_ROBUSTNESS.md), [PHASE5_1_FINAL_HANDOVER.md](PHASE5_1_FINAL_HANDOVER.md).

---

## 2. Core Architecture & Stack

**"AI Reads, Python Calculates, LibreOffice / Excel COM Verifies, Humans Decide."**

- **Backend (`backend/`):** Python `3.12` (`pyproject.toml` pins `>=3.12,<3.13` for Linux `rapidocr-onnxruntime` wheels), FastAPI, SQLAlchemy 2.x, SQLite WAL (`auditor.db` default under `STORAGE_ROOT` / `$RAILWAY_VOLUME_MOUNT_PATH/storage`; auto-preserves an existing `tracenote.db` when `auditor.db` is absent).
- **Frontend (`frontend/`):** React 18, TypeScript, Vite 6 across 9 views (`Dashboard`, `New IPO Case` + `Deal Workspace`, `Documents`, `Extraction & Evidence`, `Financial Analysis`, `Policy Checks`, `Scenarios`, `Reports & Exports`, `Audit Trail`).
- **Governance YAML (`backend/app/configs/`):** `field_catalog.yaml` (`0.3-dictionary`: `89` fields across 8 domains, 53 `CRITICAL` and 36 `NON-CRITICAL`; `mandatory_set_verified: false`), `sot_matrix.yaml` (6-tier precedence & Field-SOT routing), `policy_rules.yaml` (`PC-01`..`PC-10`), `allocation_profiles.yaml`.
- **OCR & Office Backends:**
  - OCR order: `RapidOCR` (primary) -> `Tesseract` (local fallback / Re-OCR alternate) -> `PaddleOCR` (optional).
  - Office recalc & DOCX->PDF: `OFFICE_BACKEND=auto` uses native Microsoft Excel/Word COM (`pywin32`, `com` backend with `CalculateFullRebuild` + Word TOC/bookmark sync) on Windows with Office installed, or headless LibreOffice (`OFFICE_BACKEND=libreoffice`) on Linux/containers (XLSX recalc + DOCX->PDF without Word COM sync).
- **Public Demo Hardening (`PUBLIC_DEMO_MODE=true`):** Implemented in [backend/app/api/public_demo.py](backend/app/api/public_demo.py) & [backend/scripts/seed_public_demo.py](backend/scripts/seed_public_demo.py). Blocks all non-safe `/api/*` writes (`403 PUBLIC_DEMO_READ_ONLY`), confines reads to synthetic-only cases (`404` otherwise), redacts `/api/health`, and disables `/docs`, `/redoc`, and `/openapi.json`. Keep `PUBLIC_DEMO_MODE=false` (default) for local dev and tests.
- **Deployment:** Dual Railway Docker services with `PUBLIC_DEMO_MODE=true`: [backend/Dockerfile](backend/Dockerfile) on a single replica (SQLite WAL) with a volume mounted at `/var/data` (database `/var/data/storage/auditor.db`) and healthcheck `/api/health`; [frontend/Dockerfile](frontend/Dockerfile) Nginx static runtime with healthcheck `/`. Both services auto-deploy from `main` only after CI passes (Railway "Wait for CI"). Render + Vercel remains a documented alternative (see [README.md](README.md)).
- **CI & branch protection:** [.github/workflows/ci.yml](.github/workflows/ci.yml) runs the full backend `pytest` suite (Python 3.12, LibreOffice, offline LLM) and the frontend `node --test` suite plus `npm run build` (Node 22) on every pull request and push to `main`. `main` is protected: both checks must pass, for admins too, and force-pushes and deletion are blocked.

---

## 3. Development, Build & Verification Commands

### Backend (`backend/`)

```powershell
# Windows local dev server (http://127.0.0.1:8000)
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Full backend test suite (17 test files; 166 passed in CI on efe9cd8, 19 Dec 2026)
.\.venv\Scripts\python.exe -m pytest -v

# Reproducible Phase 5 L1-L6 synthetic evaluation CLI (writes backend/storage/cache/phase5_synthetic_scorecard.json)
.\.venv\Scripts\python.exe scripts\run_phase5_evaluation.py

# Phase 2 45-page synthetic RHP extraction benchmark (ephemeral temp DB only)
.\.venv\Scripts\python.exe scripts\measure_rhp_extraction.py --json

# Operator-only in-process seed for PUBLIC_DEMO_MODE deployments
.\.venv\Scripts\python.exe scripts\seed_public_demo.py
```

On Linux, replace `.venv\Scripts\python.exe` with `.venv/bin/python` (and set `OFFICE_BACKEND=libreoffice` for headless recalculation). Keep tests hermetic using temp directories / dependency overrides so live `storage/` and DB state stay untouched.

### Frontend (`frontend/`)

```powershell
cd frontend
npm ci
npm run dev       # http://127.0.0.1:5173 (proxies /api -> VITE_API_PROXY or 127.0.0.1:8000)
npx tsc --noEmit  # Strict TypeScript check
npm test          # node --test tests/*.test.mjs (read-only, evidence and review drill-down checks)
npm run build     # Vite production bundle (tsc && vite build)
```

---

## 4. Non-Negotiable Engineering & Governance Rules

1. **Zero Data Fabrication:** Never invent Tonbo Imaging figures, populate `tonbo_golden_benchmark_INCOMPLETE.json` from assumptions, or set `clause_verified_by_human: true` on any `policy_rules.yaml` rule (currently only `PC-09` is `false`) without cited human/policy evidence.
2. **Confidentiality Firewall:** Never transmit `INTERNAL_POLICY` (`INVESTMENT_POLICY`) or `RESTRICTED_EXPOSURE` (`EXPOSURE_SUMMARY`) content to any external LLM or Vision endpoint (`vision_fallback_field` enforces `403` for restricted/non-price-band-ad docs; default `LLM_PROVIDER=offline`).
3. **No Silent Zero Coercion:** Missing numeric fields or absent/stale `ExposureSnapshot` data must resolve to `[DATA UNAVAILABLE]` / `MANUAL_REVIEW` with explicit exceptions—never coerce `None` to `0`.
4. **Deterministic Financial & Excel Math:** Perform financial math strictly in Python `Decimal(prec=28)` (`ROUND_HALF_UP` display); emit explicit `=IF(...)` workbook formula guards (**never `=IFERROR(...)`**); bind every material IC Note number via Number-Lock.
5. **Immutable Evidence & Auditability:** Never overwrite original extracted values or historical overrides/scenarios; require rationale on overrides, fork scenarios cleanly, keep `AuditEvent` append-only, and never implement automated investment approval.
6. **Clean Working Tree Discipline:** Never commit `.env*`, SQLite DBs, `storage/` uploads/exports, or real bank documents.
