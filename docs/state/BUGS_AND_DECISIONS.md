# Bugs and decisions

**14 Dec 2026 · `2b2a28f`** · [Current results and policy rules](PROGRESS.md) · [Evaluation](EVAL_SCORECARD.md)

A missing prediction never removes a field from scoring. Exclusions require recorded review evidence. Exchange navigation labels and order limits cannot establish actual subscription demand. Printed net gearing cannot stand in for gross debt-to-equity.

## Historical snapshot

13 Dec 2026 · `eca53eb` / `0de8d6d` · [Results](EVAL_SCORECARD.md) · [Run excerpts](OUTPUT_SNAPSHOTS.md)

## Open defects and risks

Severity reflects impact on a real review. High blocks use with sensitive or decision-critical inputs. Medium affects evidence quality or coverage.

| Severity | Finding and evidence | Exact implementation path |
|---|---|---|
| High | Reviewer actions now require a server-verified bearer token. General analyst access and viewer masking still need deployment-level controls before use with sensitive inputs. | `backend/app/api/reviewer.py`, `backend/app/api/routes/phase3.py` |
| Medium | IC Note section records carry calculated facts (F3) but Section 1 still has an empty sources array, and no per-section reviewer sign-off exists (status stays `DRAFT`). | `backend/app/services/docx_note_exporter.py` (`_record_section`) |
| Medium | All 72 fields are flagged mandatory, including 19 noncritical ones. All 29 missing fields entered the mandatory category. Confirm the required set before scoring accuracy. | `backend/app/services/extractor.py`, `backend/app/configs/field_catalog.yaml` |
| Medium | Scanned tables lack the word geometry used for wrapped headers. Multi-line OCR headers and multi-row Objects tables remain coverage gaps. | `backend/app/services/restated_table_parser.py`, `backend/app/services/extractor.py` |
| Medium | Separate issuer, annual and overall checks use one existing exposure value. Confirm distinct utilization bases and instrument scope before relying on headroom. | `backend/app/services/policy_engine.py`, `backend/app/db/models.py` |
| Low | The scorecard labels successful ad extraction RapidOCR on Python 3.12 without checking the actual engine. The label can become stale after configuration changes. | `backend/scripts/run_phase5_evaluation.py` |

## Fixed on `fix/pre-freeze-overhaul` (16 Dec 2026)

| Defect | Fix | Regression test |
|---|---|---|
| Clearance summary returned ready-for-approval when no policy tests existed (fail-open). | Returns `NOT_EVALUATED` with a blocker. | `test_pre_freeze_regressions.py` |
| `.env` resolved relative to the working directory; reviewer token hashes silently missing when started elsewhere. Pasted tokens with whitespace failed with 401. | Absolute `env_file` paths; token and hash normalisation; `GET /api/reviewer/session` lets the UI verify a token. | same |
| Successfully derived ratios stayed `MISSING_*`, inflating missing counts across layers. | `DERIVED` status, reverted if the calculation later fails. | same, `test_phase4_exports.py` |
| Extraction audit event recorded exceptions before recalculation, contradicting the Exceptions view. | Append-only: the extraction event keeps the raised count; `reassess_after_input_change` appends one `EXTRACTION_EXCEPTIONS_RECOUNTED` event (raised, open, open critical). Eligibility comes from persisted records only: the latest `ExtractionRun` in the transaction (rolled-back runs never qualify), no prior recount (deterministic event id), and no non-neutral event after the run (overrides, resolutions, newer extractions block it). Works across sessions. | same (rollback, new session, superseded run, override) |
| Duplicate NOT_APPLICABLE candidate rows beside consolidated/standalone values. | `collapse_basis_duplicates` folds them into the canonical row as corroborating references (`extracted_fields.corroborating_sources_json`, API `corroborating_sources`, evidence inspector); different values stay separate rows. | same |
| Offer type stayed UNKNOWN after issue mode was extracted or overridden. | `sync_offer_type_from_fields` with audit event. | same |
| IC Note TOC empty under LibreOffice; preview capped at 10 pages; audit reasons claimed COM on Linux. | Two-pass static TOC inside a TOC field; 60-page preview cap; `office_backend_label`. | same |
| Naive timestamps rendered as local time in the browser. | `UtcDateTime` schema type; UI formats IST. | same |
| IC Note showed unit codes (`23.80 INR_CRORE`) and duplicated `[DATA UNAVAILABLE] [DATA_UNAVAILABLE]` tags; a table row could split across pages, putting the footer inside a value. | `with_unit` display helper; no duplicate tag; `w:cantSplit` and repeating header rows. | same |
| Read-only mode left upload-form fields editable and the scenario submit button enabled (only its fieldset was disabled). | Upload form wrapped in a disabled fieldset; explicit `disabled` on submit. | `frontend/tests/case-read-only.test.mjs` |

Remaining after this branch: corroborating references are not printed in the Word IC Note (deliberately unchanged); a run followed by an input change before any recalculation gets no recount (its extraction count stands, the later change has its own event); exception details still print a raw document type (for example `EXPOSURE_SUMMARY`); the workbook still uses enum codes.


## Fixed in the Phase 1 review round (17 Dec 2026)

| Defect | Fix | Regression test |
|---|---|---|
| F1: acknowledging every missing-field exception cleared the gate while 12 mandatory fields were empty; `RESOLVED` allowed on an empty field. | Blocker derived from the fields (mandatory, `MISSING_CRITICAL`, no override); `RESOLVED` refused with 400 until a value exists. | `test_review_phase1.py` (mutation-checked) |
| F2: strict-mode and other explicit re-runs wrote no audit event. | `POLICY_RE_EVALUATED` with strict flag, verdicts before/after and changed rules. The snapshot flushes first (sessions use autoflush off; found by the test). | same |
| F6: export, approval, scenario and reassessment paths evaluated non-strict, so a strict `MANUAL_REVIEW` could revert to `PASS`. | `deals.policy_strict_mode`; callers without an explicit flag use it. | same (fails with the old default) |
| F4: staleness used a fixed list of actions; new action types left packs "current". | Fail-closed classification in `app/services/audit_actions.py`. | same |
| F3: `calculated_facts_json` always `{}`. | Per-section cited `calc.*` facts with workbook cell and lineage; read-only sections endpoint. | `test_phase4_exports.py` (mutation-checked) |
| Drill-down `pushState` replaced the deal id on a bare case hash, producing a second keyless history entry. | `lib/route.ts` `caseHash`. | `frontend/tests/case-read-only.test.mjs` (fails on old regex) |
| F5: concurrent recount of one run raised `IntegrityError` and failed the caller's transaction. | `INSERT … ON CONFLICT(event_id) DO NOTHING`; caller's pending rows flushed first so their errors still raise. No savepoint (pysqlite). | `test_review_phase1.py` (fails on old code) |

Decision: all shipped rules except PC-09 are human-verified, so strict mode changes no verdict on the shipped configuration; tests mark PC-02 unverified in a temp DB only.

## Deliberate choices and temporary substitutes

- `backend/app/services/llm_adapter.py` uses deterministic offline responses by default. Gemini requires explicit configuration. The setting comment mentions OpenAI compatibility but the factory selects only offline or Gemini.
- `backend/app/services/synthetic_bundle.py` and `backend/app/services/synthetic_rhp_fixture.py` provide separate synthetic test inputs. They have different coverage denominators for field observations.
- `backend/app/services/scenario_service.py` versions bids. An acknowledgement can remove the provisional-clause blocker. Other blockers still apply. This is a demo workflow, not an authenticated bank approval.
- `backend/app/services/office_bridge.py` supports headless LibreOffice on Linux (`OFFICE_BACKEND=libreoffice`) and `pywin32` Microsoft Office COM on Windows (`OFFICE_BACKEND=auto` -> `"com"`). Linux LibreOffice parity verifies Excel formulas and PDF conversion, but does not exercise Windows Excel `CalculateFullRebuild` or Word COM TOC/bookmark synchronization (verified only on Windows with Office installed).
- `backend/app/services/financial_engine.py` keeps math deterministic and filters by basis. Spreadsheet parity detects formula divergence but cannot validate a shared incorrect assumption.
- `backend/app/db/database.py` uses SQLite WAL and `backend/app/config.py` defaults to `auditor.db` under `STORAGE_ROOT` while automatically preserving an existing `tracenote.db` when `auditor.db` is absent. Local files and database rows must be retained together for evidence links to work.
- `backend/app/services/insight_service.py` computes the binding-constraint ticket (PC-05/06/08/09/10) and the "Why this number?" lineage deterministically, with no LLM. The binding-constraint result is always labelled provisional: it excludes subscription checks and the annual review, and PC-09 is still not human-verified.
- UI palette (`frontend/src/index.css`) follows the written AU token values only. The brand reference image `docs/design/au-brand-reference.jpg` was never supplied; no AU logo or wordmark is used.
- Deferred Phase 4 items: role workspaces, "Break it" judge mode, DOCX click-to-source links with evidence appendix, a live rubric scorecard in the UI (only the offline synthetic L1-L6 scorecard in `backend/scripts/run_phase5_evaluation.py` exists), command bar.

## Data observations

**No Tonbo document quirks have been verified.** Only the problem statement, design proposal and an incomplete benchmark are available for context. The real RHP, ads, anchor data, policy, exposure source and bank templates remain outstanding.

The synthetic ad says ₹220 and the exchange notice ₹225. A logged override selects ₹220. The September exposure snapshot predates the October appraisal. Negative numbers in parentheses, stub periods and dual accounting bases belong to the separate test fixture. None of these observations should be attributed to Tonbo.
