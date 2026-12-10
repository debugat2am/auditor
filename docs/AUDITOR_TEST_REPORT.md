# AUditor — Test Report

**Snapshot:** branch `feat/auditor-migration`, HEAD `7da0f4c` (Unit 5A).
**Backend:** `115 passed, 2 skipped` — exit code `0` (run time 633.75 s).
**Frontend:** `npm run build` (`tsc && vite build`) — **success**, 1587 modules, no TypeScript
errors (8.19 s). This is a **compilation/build check, not browser E2E validation**.

> **Synthetic-only disclaimer.** All passing tests exercise clearly labeled synthetic data
> (`Synthetic Aero Optics Ltd (DEMO)`) and/or Windows Excel/Word COM. **No result here constitutes
> real Tonbo Imaging extraction accuracy or verified AU Bank policy compliance.** See
> [`AUDITOR_OPEN_QUESTIONS.md`](AUDITOR_OPEN_QUESTIONS.md) and
> [`AUDITOR_REQUIREMENTS_TRACEABILITY.md`](AUDITOR_REQUIREMENTS_TRACEABILITY.md).

## 1. Environment
- Windows 11; Python 3.13 (`backend/.venv`); Microsoft Office available (Excel/Word COM).
- `LLM_PROVIDER=offline` (0 external calls); `OFFICE_BACKEND=auto` → `com_win32` on this host.
- **LibreOffice (`soffice`) NOT installed**; no Docker/CI available locally.
- Command: `python -m pytest -p no:cacheprovider -q -rs` (single foreground process).

## 2. Headline result
| Metric | Value |
|---|---|
| Backend tests passed | **115** |
| Backend tests skipped | **2** (both LibreOffice environment skips — see §4) |
| Backend failures / errors | **0** |
| Exit code | **0** |
| Frontend build | **success** (no TS errors) |

The **2 skips are environment-dependent** (LibreOffice absent); they are **not** failures and
**not** a LibreOffice PASS. Zero-skip is therefore **not** claimed on this host.

## 3. Suite inventory (12 backend files) & per-wave evidence
| Test file | Covers | Notable tests |
|---|---|---|
| `test_phase1_setup.py` | L1 OCR probe, schema, health | `test_ocr_and_office_capabilities_probe`, `test_fastapi_health_config_and_cases_roundtrip` |
| `test_phase2_pipeline.py` | L2 extraction, citations, conflicts | `test_citation_validator_rejects_hallucinated_values_and_quotes` |
| `test_phase3_engine.py` | L3 math, L4 policy 4-state, forks | `test_policy_gates_4states_boundaries_and_provisional_strict_mode`, `test_scenario_forking_preserves_approved_and_overrides_preserve_citations` |
| `test_phase4_exports.py` | L3 COM parity, L5 Number-Lock/sync, **LibreOffice companion** | `test_full_phase4_export_bundle_com_parity_docx_pdf_sync_and_downloads`; `test_libreoffice_recalc_parity_docx_pdf_sync_when_available` *(SKIPPED)* |
| `test_phase5_1_regression.py` | PC-01 regex, reconciliation | `test_export_reconciliation_ordering_latest_override_citations_and_integrity` |
| `test_phase5_evaluation.py` | L6 SME E2E, 6-step walkthrough | `test_sme_segment_dry_run_end_to_end_without_code_edits` |
| `test_phase6_workflow.py` | Audit trail, human review | `test_end_to_end_phase6_workflow_evidence_scenarios_exports_and_parity_cleanup` |
| `test_unit4a_masked_viewer.py` | **Wave 4A** security (4 tests) | `test_4a_unauthenticated_fail_closed_and_header_spoof_ignored`, `test_4a_masked_viewer_masks_restricted_and_blocks_writes` |
| `test_unit4b_reocr_vision.py` | **Wave 4B** re-OCR/vision/reviewer-note (10) | guarded re-OCR, vision-disabled-by-default, reviewer-note PATCH |
| `test_unit4c_m9_deliverables.py` | **Wave 4C** M9 deliverables (6 + 1 skip) | calculated_facts, comparison assertions, share-exact parity, 6-category Exception Report; `test_4c_libreoffice_companion_bridge_or_skip` *(SKIPPED)* |
| `test_unit4d_branding.py` | **Wave 4D** rebranding (6) | health/OpenAPI = AUditor, fresh `auditor-` prefix, branding guards |
| `test_unit5a_scorecard.py` | **Wave 5A** Table 9.1 scorecard (6) | exact 7 criteria/weights, transparent total, honest Productivity, blocked-can't-PASS |
| `test_auditor_proposal_alignment.py` | Wave 1–3 alignment + **Page 9 Worked Example** | `test_wave5a_page9_worked_example_v1_fail_v2_pass_and_share_conflict` |

## 4. Windows COM vs LibreOffice (reported separately)
- **Windows Excel/Word COM — VERIFIED.** `test_full_phase4_export_bundle_com_parity_docx_pdf_sync_and_downloads`
  PASSED: `recalc_backend == "com"`, 16 parity cells, 0 formula errors, all parity passed, SHARES
  exact-zero parity, 10/10 DOCX/PDF headings, sync passed.
- **LibreOffice — NOT EXECUTED (BLOCKED).** `soffice` is not installed; no Docker/CI here. Both
  LibreOffice companion tests **SKIP** with explicit reasons. A skip is **not** a PASS — the
  cross-platform requirement remains **BLOCKED** until this runs and passes in a LibreOffice
  environment. Reproduce there with:
  ```
  OFFICE_BACKEND=libreoffice python -m pytest -q \
    tests/test_phase4_exports.py::test_libreoffice_recalc_parity_docx_pdf_sync_when_available
  ```

## 5. Page 9 Worked Example (synthetic, isolated)
`test_wave5a_page9_worked_example_v1_fail_v2_pass_and_share_conflict` — **PASSED**. Band ₹80–₹100,
25 Cr post-issue shares, ₹42 Cr existing group exposure, issuer limit raised to ₹60 Cr (test data)
so PC-06 (₹50 Cr cap) is the sole differentiator:
- **v1 (₹10 Cr @ ₹100):** `PC-02 = PASS` (floor MCap ₹2,000 / cap ₹2,500 ≥ ₹2,000 Cr);
  `PC-06 = FAIL`, headroom **−2.00** (42 + 10 = 52 > 50); `PC-08_10 ≠ FAIL` (isolated).
- **v2 (₹6 Cr, forked):** v1 preserved in history (`proposed_allotment_cr = 10.0000`, citations
  intact); `PC-06 = PASS`, headroom **+2.00** (42 + 6 = 48 ≤ 50); `PC-02 = PASS`.
- **Share-count conflict:** `post_issue_total_shares.val_status = CONFLICTING` → `PC-02 = MANUAL_REVIEW`.

Honest note: the plan states v1 FAILs PC-06, so v1 is preserved as **SUPERSEDED, not APPROVED**
(approving a failing gate is prohibited). The "fork never mutates an APPROVED version" property is
proven separately by `test_scenario_forking_preserves_approved_and_overrides_preserve_citations`.

## 6. Table 9.1 weighted scorecard (synthetic)
Seven criteria, weights **20 / 20 / 15 / 15 / 10 / 10 / 10 = 100** (helper
`scripts/run_phase5_evaluation.py::build_table_9_1_weighted_scorecard`; regression
`test_unit5a_scorecard.py`):

| Criterion | Weight | Synthetic status | Pts | Real-world |
|---|---|---|---|---|
| Extraction | 20 | PARTIAL | 10.0 | BLOCKED |
| Numerical | 20 | PASS | 20.0 | BLOCKED |
| Traceability | 15 | PASS | 15.0 | BLOCKED |
| Policy | 15 | PARTIAL | 7.5 | BLOCKED |
| Output Completeness | 10 | PASS | 10.0 | DEMONSTRATED_SYNTHETIC |
| Productivity | 10 | PENDING_MANUAL_BASELINE | 0.0 | BLOCKED |
| Usability & Auditability | 10 | PARTIAL | 5.0 | BLOCKED |

**Synthetic infrastructure readiness = 67.5%.** **Real-world acceptance = `NOT_COMPUTABLE_BLOCKED`.**
The 67.5% measures synthetic-infrastructure readiness only — it is **not** a real-world acceptance
score and **not** evidence of AU Bank policy compliance.

## 7. Frozen-bundle integrity
Per-file SHA-256 of the frozen Phase 5.1 bundles `exp-caaeff3bdf` (15 files) and `exp-ef0af45431`
(16 files) under `backend/storage/exports/deal-a9f4e40568/` match the retained
`pre_unit4c` manifest → **FROZEN_BUNDLES_INTACT** (none changed/added/missing). The four
evaluation-run directories (`exp-74bb…`, `exp-95c7…`, `exp-a485…`, `exp-a7d2…`) are preserved
untouched.

## 8. Known limitations (test scope)
- **No frontend automated tests** (no Vitest/Jest/Playwright) — only `tsc`/Vite build. Browser E2E
  not automated (deferred to a separately approved task).
- LibreOffice parity, real-data accuracy (L1 Devanagari, L2 ≥95%), AU Excel reconciliation (OQ-13),
  real policy clauses (OQ-01..07), SME real fixture (OQ-14), and productivity baseline (OQ-17)
  remain **BLOCKED** — see [`AUDITOR_OPEN_QUESTIONS.md`](AUDITOR_OPEN_QUESTIONS.md).

_Numbers in this report were produced by a fresh full-suite run and build at commit `7da0f4c`._
