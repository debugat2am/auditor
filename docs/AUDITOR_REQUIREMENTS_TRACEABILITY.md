# AUditor — Requirements Traceability

Maps the FINAL AUreka UC2 proposal's acceptance levels (**L1–L6**) and milestones (**M1–M10**) to
implementation files, **actual test names**, evidence classes and honest statuses, as of branch
`feat/auditor-migration`, HEAD `7da0f4c` (Unit 5A).

Authoritative sources: [`AUDITOR_IMPLEMENTATION_PLAN.md`](AUDITOR_IMPLEMENTATION_PLAN.md),
[`AUDITOR_PROPOSAL_GAP_ANALYSIS.md`](AUDITOR_PROPOSAL_GAP_ANALYSIS.md) (M1–M10 register §4, OQ §5),
L1–L6 definitions in [`../SOURCE_DATA_RECONCILIATION_REPORT.md`](../SOURCE_DATA_RECONCILIATION_REPORT.md) §10.

> **Synthetic ≠ real acceptance.** Passing synthetic/local tests prove the software machinery, not
> real-world outcomes. No synthetic result is converted into real Tonbo accuracy or AU Bank policy
> compliance. Real-data, policy, and production criteria stay **BLOCKED** (see
> [`AUDITOR_OPEN_QUESTIONS.md`](AUDITOR_OPEN_QUESTIONS.md)).

## Legend
**Status:** `PASS` · `PARTIAL` · `FAIL` · `BLOCKED` · `NOT_TESTED`.
**Evidence class:** **A** synthetic/local · **B** real issuer/data-room · **C** AU Bank policy ·
**D** production/cloud.

## L1–L6 acceptance traceability

| Level | Criterion | Implementation | Actual test(s) | Status | Evidence present / blocked |
|---|---|---|---|---|---|
| **L1** | Scanned OCR (FE & Jansatta ads, incl. Devanagari) | `services/ocr_provider.py`, `services/pdf_parser.py` | `test_phase1_setup.py::test_ocr_and_office_capabilities_probe` (synthetic English PNG → RapidOCR) | **PARTIAL** | A ✓; **B BLOCKED** (no real 12-Oct-2026 ads — OQ-08..11) |
| **L2** | Mandatory extraction ≥95% | `services/extractor.py`, `configs/field_catalog.yaml` | `test_phase2_pipeline.py` (citations/conflicts); coverage cited 100%, 43/70 populated | **PARTIAL** | A ✓; **B BLOCKED** (no Detailed Data denominator / 554-pg RHP) |
| **L3** | Numerical parity 100% (Excel/Python) | `services/financial_engine.py`, `services/xlsx_exporter.py`, `services/office_bridge.py` | `test_phase4_exports.py::test_full_phase4_export_bundle_com_parity_docx_pdf_sync_and_downloads`; `test_unit4c_m9_deliverables.py` (share-exact); `test_phase3_engine.py::test_decimal_precision_div0_negative_eps_and_cross_basis_guards` | **PARTIAL** | A ✓ (COM); **C BLOCKED** (AU Excel recon OQ-13); **D BLOCKED** (LibreOffice/Linux) |
| **L4** | Policy PC-01..PC-08_10 | `configs/policy_rules.yaml`, `services/policy_engine.py` | `test_phase3_engine.py::test_policy_gates_4states_boundaries_and_provisional_strict_mode`; `test_auditor_proposal_alignment.py::test_wave5a_page9_worked_example_...`; `test_unit3b_*`, `test_unit3c_*` | **PARTIAL** | A ✓ (4-state logic); **C BLOCKED** (all PROVISIONAL, OQ-01..07) |
| **L5** | Provenance & sync, 100% cited | `services/number_lock.py`, `services/docx_note_exporter.py`, `services/access_control.py` | `test_phase4_exports.py::test_number_lock_enforces_tokens_and_rejects_unbound_literals`; `test_unit4a_masked_viewer.py` (masking); `test_phase2_pipeline.py::test_citation_validator_...` | **PASS (synthetic)** | A ✓; **B BLOCKED** (real material-fact traceability) |
| **L6** | SME dry run & ≥60% time cut | `configs/allocation_profiles.yaml`, `services/*` | `test_phase5_evaluation.py::test_sme_segment_dry_run_end_to_end_without_code_edits` | **BLOCKED** | A partial ✓; **B/Productivity BLOCKED** (OQ-14, OQ-17) |

## M1–M10 milestone traceability
Original status/gaps are quoted from `AUDITOR_PROPOSAL_GAP_ANALYSIS.md` §4 (pre-migration baseline).
"Current (synthetic/local)" reflects gaps closed by Waves 1–5A, with the closing commit. Real-data,
policy and production scope remains BLOCKED regardless.

| Milestone | Implementation | Original status (gap analysis) | Current (synthetic/local) | Closing evidence |
|---|---|---|---|---|
| **M1** Document Vault & Checksums | `api/routes/documents.py`, `services/document_classifier.py`, `db/models.py` | IMPLEMENTED | **PASS (A)** | baseline; `test_phase2_pipeline.py` |
| **M2–M3** Parsing, OCR & Chapter Index | `services/pdf_parser.py`, `services/ocr_provider.py`, `services/extractor.py` | PARTIALLY IMPLEMENTED (chapter index weak; Devanagari unverified; Paddle stub) | **PARTIAL (A)** — TOC/chapter indexing improved (Wave 2A) | `test_auditor_proposal_alignment.py` Unit 2A tests; **B BLOCKED** (Devanagari) |
| **M4** Public-Doc Extraction, Cache & Vision | `services/extractor.py`, `services/llm_adapter.py` | PARTIALLY IMPLEMENTED (no Re-OCR/Vision; cache/telemetry inert) | **PARTIAL (A)** — guarded Re-OCR + vision-fallback scaffold + cache/telemetry (Wave 2C/4B) | `test_unit4b_reocr_vision.py`; **external Vision SDK not fully wired**; `listing_date` conditional |
| **M5** 6-Tier Precedence, As-Of & Rebuilds | `configs/sot_matrix.yaml`, `services/conflict_detector.py` | PARTIALLY IMPLEMENTED (rebuilds wiped non-dirty domains) | **PARTIAL→IMPROVED (A)** — scoped dirty-domain rebuilds (Wave 2A) | `test_auditor_proposal_alignment.py::test_unit2a_scoped_rebuild_*` |
| **M6** Financial Engine & Excel Formulas | `services/financial_engine.py`, `services/xlsx_exporter.py` | PARTIALLY IMPLEMENTED (no fixed-₹ fresh issue; EPS basis; share-exact; PS grid) | **PARTIAL→IMPROVED (A)** — EPS basis guard, fixed-₹ fresh issue, conditional Price-Sensitivity grid, SHARES exact-zero parity (Wave 3A/4C) | `test_unit3a_*`, `test_unit4c_m9_deliverables.py`; **C BLOCKED** (OQ-13) |
| **M7** Policy Engine + Versioned Scenarios | `services/policy_engine.py`, `services/scenario_service.py` | PARTIALLY IMPLEMENTED (silent-zero; approval bypass; PC-07 breach) | **PARTIAL→IMPROVED (A)** — missing-exposure not silent-zero, approval bypass removed, PC-07 breach→FAIL (Wave 3B); non-destructive forks | `test_unit3b_*`; `test_phase3_engine.py::test_scenario_forking_...`; Page 9 example; **C BLOCKED** (OQ-01..07) |
| **M8** Six Exception Categories | `services/extractor.py`, `services/bundle_exporter.py` | PARTIALLY IMPLEMENTED (Cat-4 partial; **Cat-6 never generated**) | **PASS (A)** — Cat-4 UNSUPPORTED_CALCULATION + Cat-6 POLICY_BREACH_OR_AMBIGUITY now emitted (Wave 3C) | `test_unit3c_*`; `test_unit4c` 6-category assertion |
| **M9** Synchronized Deliverables | `services/xlsx_exporter.py`, `docx_note_exporter.py`, `bundle_exporter.py` | PARTIALLY IMPLEMENTED (TraceNote titles; COM-hardcoded wording; `calculated_facts_json` always `{}`; Exception Report missing live exceptions) | **PARTIAL→IMPROVED (A)** — AUditor titles (4D), backend-derived backend wording, `calculated_facts_json` populated for calc-bearing sections (narrative-only legitimately `{}`), live exceptions (4C) | `test_unit4c_m9_deliverables.py`, `test_unit4d_branding.py`; **D BLOCKED** (LibreOffice) |
| **M10** Lean Review, Masking & Audit Trail | `services/override_service.py`, `services/access_control.py`, `api/routes/phase3.py` | PARTIALLY IMPLEMENTED (no MASKED_VIEWER; no reviewer_note; no Re-OCR/Vision) | **PARTIAL→IMPROVED (A)** — fail-closed MASKED_VIEWER masking (4A), reviewer-note endpoint (4B), Re-OCR/Vision actions (4B) | `test_unit4a_masked_viewer.py`, `test_unit4b_reocr_vision.py`; **auth/SSO deferred — OQ-15; NOT production auth** |

## PC-01 … PC-08_10 (provisional policy map)
All 8 gates implemented with strict 4-state logic (`PASS/FAIL/CONDITIONAL/MANUAL_REVIEW`) in
`services/policy_engine.py`; **all flagged PROVISIONAL** (`PENDING_DAY_1_POLICY_VERIFICATION`) pending
authoritative AU clauses (OQ-01..07). Stage A Pre-IC = PC-01..PC-06, PC-08_10; Stage B Post-Listing =
PC-07. Evidence: `test_phase3_engine.py`, `test_unit3b_*`, `test_unit3c_*`, Page 9 worked example.

## Table 9.1 weighted scorecard
Seven criteria, weights 20/20/15/15/10/10/10 = 100. **Synthetic infrastructure readiness = 67.5%**;
**real-world acceptance = `NOT_COMPUTABLE_BLOCKED`**. Full table, computation and regression evidence
in [`AUDITOR_TEST_REPORT.md`](AUDITOR_TEST_REPORT.md) §6 (helper
`scripts/run_phase5_evaluation.py::build_table_9_1_weighted_scorecard`; tests
`backend/tests/test_unit5a_scorecard.py`).

## Evidence summary by class
- **A (synthetic/local): present** across L1–L6 machinery, M1–M10, 115 passed / 2 skipped.
- **B (real issuer/data-room): absent** — Tonbo data room 16/17 sources missing; benchmark 0/70.
- **C (AU Bank policy): absent** — PC-01..10 provisional; no authoritative clauses.
- **D (production/cloud): absent** — LibreOffice not executed; no production auth/SSO; cloud redeploy
  not verified (Unit 5C scope).
