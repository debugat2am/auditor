# AUditor — Test Report

**Snapshot:** branch `feat/auditor-migration`, code commit `f3e904c`
(`fix: harden LibreOffice PDF export and navigation validation`). Documentation-only commits after it do not
change code or tests.

> **Synthetic-only disclaimer.** All results exercise clearly labelled synthetic data
> (`Synthetic Aero Optics Ltd (DEMO)`). **No result here constitutes real Tonbo Imaging extraction accuracy or
> verified AU Bank policy compliance.** All 8 policy rules are provisional; the Tonbo golden benchmark has
> 0/70 real fields. See [`AUDITOR_OPEN_QUESTIONS.md`](AUDITOR_OPEN_QUESTIONS.md).

## 1. Headline results

| Suite | Environment | Result |
|---|---|---|
| Backend (pytest) | Windows 11, Python 3.13, Microsoft Excel/Word COM, no LibreOffice | **126 passed, 4 skipped, 0 failed** |
| Backend (pytest) | Linux Docker image (`python:3.12-slim`, LibreOffice 26.8.3.1 + `python3-uno`), read-only repo mount | **129 passed, 1 skipped, 0 failed** |
| Frontend (Vitest) | Node 22 | **15/15 passed** (3 files) |
| Frontend build | `tsc && vite build` | **success** (1587 modules) |

Skips are environment-dependent and are **not** passes:
- Windows (4): three LibreOffice-only tests (`soffice` not installed) and one POSIX-only process-group sweep test.
- Linux (1): the Windows Excel/Word COM test.

Run notes:
- The backend suites were run on a working tree byte-identical to `f3e904c` (the commit only staged those files).
- One earlier Windows run had a single Excel COM failure (`test_4c_bundle_calculated_facts…`, Excel exited
  with code 1) while a Docker build ran concurrently; it passed when re-run alone and in every later full run.
  Windows COM runs are slow and sensitive to machine load (7–31 min per full run).

## 2. Commands

```powershell
# Windows backend
cd backend; .\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -q -rs
# Frontend
cd frontend; npm test; npm run build
```

```bash
# Linux backend (repo mounted read-only for the branding guards)
docker build -t auditor-backend backend/
docker run --rm --network none -v "$PWD:/repo:ro" -e AUDITOR_REPO_ROOT=/repo auditor-backend \
  python -m pytest -p no:cacheprovider -q -rs
```

## 3. Export validation (fresh exports, same synthetic deal)

| Check | LibreOffice (Docker) | Windows COM |
|---|---|---|
| Workbook parity (15 checked cells) | all within tolerance, max rel. diff 3.5e-15 | all within tolerance, max rel. diff 1e-16 |
| Formula errors / `IFERROR` | 0 / 0 | 0 / 0 |
| Workbook sheets | 10 | 10 |
| IC Note headings DOCX ↔ PDF | 10/10 | 10/10 |
| TOC placeholder in PDF | absent | absent |
| TOC entries whose page number equals the PDF bookmark page | **10/10** | **10/10** |
| Running header + `Page i of N` on every page | 8/8 pages | 7/7 pages |
| `toc_updated` / `headers_footers_updated` / `sync_passed` | true / true / true | true / true / true |

`toc_updated` and `headers_footers_updated` are **measured from the PDF** by
`validate_ic_note_pdf_navigation`; any failure is added to `issues`, so `sync_passed` cannot be true with a stale
TOC or unevaluated fields. Office-free regression tests cover a stale placeholder, a wrong bookmark page, a
TOC entry missing its page number, a wrong/unevaluated footer total and a missing header.

LibreOffice UNO process cleanup was also exercised in Docker by freezing `soffice` mid-conversion: in 7 genuine
hangs both the in-script watchdog and the caller timeout killed the whole process tree, no `soffice` process
survived, and the `--convert-to` fallback still produced a PDF.

## 4. Suite inventory (15 backend test files)

| Test file | Covers |
|---|---|
| `test_phase1_setup.py` | OCR/Office capability probe, schema, health |
| `test_phase2_pipeline.py` | Extraction, citations, conflicts |
| `test_phase3_engine.py` | Decimal math, 4-state policy gates, scenario forking |
| `test_phase4_exports.py` | Number-Lock, COM parity bundle, LibreOffice parity, LibreOffice TOC/bookmark/page-field regression |
| `test_ic_note_navigation_validator.py` | Office-free IC Note PDF navigation validator (3) |
| `test_libreoffice_uno.py` | UNO export lifecycle: timeout tree-kill, error propagation, post-run sweep, fallback, health flag (9) |
| `test_phase5_1_regression.py` | PC-01 parsing, export reconciliation, cell-reference citations |
| `test_phase5_evaluation.py` | SME end-to-end, 6-step walkthrough |
| `test_phase6_workflow.py` | Audit trail, human review workflow |
| `test_unit4a_masked_viewer.py` | Fail-closed access control, masked viewer |
| `test_unit4b_reocr_vision.py` | Guarded re-OCR, vision fallback disabled by default, reviewer notes |
| `test_unit4c_m9_deliverables.py` | Calculated facts, comparison assertions, Exception Report categories |
| `test_unit4d_branding.py` | AUditor branding guards and preserved identifiers |
| `test_unit5a_scorecard.py` | Table 9.1 weighted scorecard |
| `test_auditor_proposal_alignment.py` | Wave 1–3 alignment, Page 9 worked example |

## 5. Live deployment checks (Railway, `auditor` project)

Deployed commit `f3e904c`. Checked against the live services on 2026-12-11:

| Check | Result |
|---|---|
| `GET /api/health` | 200; `app_name` AUditor; DB on `/data/storage/tracenote.db` (WAL, 16 tables, 8 rules, 3 roles); storage writable; LibreOffice selected with `uno_toc_refresh_available: true`; OCR RapidOCR; LLM offline, no API key configured |
| Frontend | 200; SPA deep links 200; JS bundle targets the new backend URL |
| CORS | Preflight from the frontend origin allowed; foreign origin gets no `Access-Control-Allow-Origin` |
| Synthetic demo | Created: 5 synthetic documents, 82 field rows (55 extracted/conflicting, 27 missing), 29 exceptions |
| Citations / traceability | 55/55 populated fields carry document, PDF page, printed page label and verbatim quote; evidence crops download as PNG |
| Calculations / policy | 19 metrics; re-evaluation gives identical values; 8 provisional rules: PC-01 PASS, **PC-02 FAIL**, PC-03–06 PASS, PC-07 MANUAL_REVIEW, PC-08_10 PASS; status `BLOCKED_POLICY_FAIL` |
| Scenario | Created (HTTP 201); approving a superseded scenario refused (HTTP 400). Approval of the active scenario was **not** attempted live; the approval block is covered by backend tests |
| Export bundle | 200 in ~10 s; LibreOffice backend; parity passed (16 checks, 0 formula errors); Number-Lock passed; IC Note PDF 9 pages, 10 bookmarks, no placeholder, header and footer on every page, synthetic label present, `sync_passed` true; workbook 10 sheets, 0 `IFERROR`; Exception Report XLSX (2 sheets) + PDF; Audit Trail CSV + JSON |
| Audit trail | 15 events (case, ingestion, extraction, scenario, parity, sync, export …) |
| Upload + extraction | Synthetic PDF uploaded to a separate labelled test case (201); duplicate rejected by SHA-256 (409); deterministic extraction found price band floor 95, cap 100, lot 150, each with a verbatim quote |
| Persistence | After a backend restart: both cases, the latest export, IC Note download and all 15 audit events still present |
| Secrets exposure | No key/secret values in health/config/OpenAPI or the JS bundle; `/.env` 404 on backend (SPA fallback on frontend); path traversal to the DB refused (403) |
| Logs | No errors or tracebacks in the backend log |

Observed: from the test client, 3 of roughly 60 GET requests (across three runs) stalled during body
transfer; the two that were retried succeeded, while `curl` timings for the same endpoint were 0.7–6.8 s. This looks like intermittent network/edge
latency rather than an application error, but it was not root-caused.

Not tested live: browser click-through of the UI (no automated browser E2E), external LLM extraction (disabled),
OCR of a scanned upload on Railway, and scenario approval.

## 6. Page 9 worked example and Table 9.1 scorecard

Covered by `test_wave5a_page9_worked_example_v1_fail_v2_pass_and_share_conflict` and `test_unit5a_scorecard.py`,
both passing in the runs above. Synthetic infrastructure readiness on the Table 9.1 scorecard is **67.5%**;
real-world acceptance is **`NOT_COMPUTABLE_BLOCKED`**. The 67.5% measures synthetic readiness only.

## 7. Not verified / blocked

- Real-data accuracy (Tonbo RHP, Devanagari ads), real policy clauses (OQ-01…07), AU Bank template
  reconciliation (OQ-13), SME real fixture (OQ-14), productivity baseline (OQ-17).
- Browser end-to-end automation.
- The historical frozen Phase 5.1 export bundles live only in a local `backend/storage/` directory (not in Git)
  and were not re-verified in this snapshot.
