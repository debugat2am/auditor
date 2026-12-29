# Architecture in use

**14 Dec 2026 · `2b2a28f`** · [Current results and policy rules](PROGRESS.md) · [Evaluation](EVAL_SCORECARD.md)

The disclosure parser tracks numbered entries within each filing. Excel and Word retain separate entries and page citations. The offline mandatory scorer requires a review for every mandatory field and reports unsupported predictions separately.

Since 26 Dec 2026, `filing_layouts.py` holds the standard offer-document readers and `ocr_grid.py` finds pages with lost digits and rebuilds table rows from OCR boxes.

## Historical snapshot

13 Dec 2026 · `0de8d6d` (adds `PUBLIC_DEMO_MODE` on top of tested base `eca53eb`) · [Run and branch](PROGRESS.md)

## Repository through depth two

Tracked source plus this documentation change. Generated files, hidden VCS data and installed dependencies are excluded.

```text
.
├── .env.example, .gitignore, docker-compose.yml, README.md, CLAUDE.md
├── PHASE5_1_BUGFIX_AND_REGRESSION_REPORT.md, PHASE5_1_FINAL_ACCEPTANCE_REPORT.md
├── PHASE5_1_FINAL_HANDOVER.md, PHASE5_DELIVERABLE_RECONCILIATION_AUDIT.md
├── PROPOSAL_CORRECTIONS.md, SOURCE_DATA_RECONCILIATION_REPORT.md, SOURCE_DATA_REQUEST_CHECKLIST.md
├── backend/
│   ├── app/, scripts/, tests/
│   └── .dockerignore, Dockerfile, pyproject.toml, railway.toml, requirements.txt
├── benchmarks/
│   └── tonbo_golden_benchmark_INCOMPLETE.json, tonbo_golden_benchmark_schema.json
├── docs/
│   ├── context/, screenshots/, state/
│   └── PHASE2_RHP_ROBUSTNESS.md, PROPOSAL_ALIGNMENT_STATUS.md
└── frontend/
    ├── src/, .dockerignore, Dockerfile, index.html, nginx.default.conf.template
    └── package.json, package-lock.json, railway.toml, tsconfig.json, vite.config.ts
```

## Runtime

React and Vite proxy `/api` to FastAPI. The backend uses SQLAlchemy and SQLite WAL. Files under the configured storage root hold originals, page text, PNGs, crops and export bundles. The default database is `auditor.db` under `STORAGE_ROOT` (`backend/storage/auditor.db` or `$RAILWAY_VOLUME_MOUNT_PATH/storage`); if `auditor.db` does not exist and `tracenote.db` is present, `backend/app/config.py` preserves `tracenote.db` automatically. The scorecard evaluation ran in temporary storage.

When `PUBLIC_DEMO_MODE=true` (`backend/app/api/public_demo.py`), the API switches to read-only synthetic-only prototype mode: `PublicDemoWriteGuard` rejects all non-`GET/HEAD/OPTIONS` requests under `/api/` with `403 PUBLIC_DEMO_READ_ONLY`, `require_public_demo_case_scope` and `public_case_filter` restrict case endpoints to `is_synthetic_demo` cases with no non-synthetic documents (`404` otherwise), `/api/health` (`public_demo_mode: true`) redacts DB URL/tables/paths/binaries, `/docs`, `/redoc`, and `/openapi.json` are disabled, and `backend/scripts/seed_public_demo.py` seeds the demo in-process.

## Registered FastAPI routes

Generated from `app.main.create_app()`. Registration alone does not establish successful requests. Framework documentation routes are included.

```text
GET,HEAD   /openapi.json
GET,HEAD   /docs
GET,HEAD   /docs/oauth2-redirect
GET,HEAD   /redoc
GET        /api/health
GET        /api/config/policy-rules
GET        /api/config/overview
GET,POST   /api/cases
POST       /api/cases/demo/ensure
GET        /api/cases/{deal_id}
GET,POST   /api/cases/{deal_id}/documents
GET        /api/cases/{deal_id}/documents/{doc_id}
POST       /api/cases/{deal_id}/load-synthetic-demo
GET        /api/cases/{deal_id}/artifacts/{asset_path:path}
GET        /api/cases/{deal_id}/documents/{doc_id}/section-index
POST       /api/cases/{deal_id}/extract
GET        /api/cases/{deal_id}/fields
GET        /api/cases/{deal_id}/exceptions
POST       /api/cases/{deal_id}/fields/{field_id}/re-ocr
POST       /api/cases/{deal_id}/fields/{field_id}/vision-fallback
GET        /api/cases/{deal_id}/phase3
POST       /api/cases/{deal_id}/evaluate
POST       /api/cases/{deal_id}/scenarios
POST       /api/cases/{deal_id}/scenarios/{scenario_id}/approve
POST       /api/cases/{deal_id}/overrides
POST       /api/cases/{deal_id}/exceptions/{exception_id}/resolve
POST       /api/cases/{deal_id}/comments
PATCH      /api/config/policy-rules/{rule_id}/verify
GET        /api/cases/{deal_id}/audit-events
GET        /api/cases/{deal_id}/binding-constraints
GET        /api/cases/{deal_id}/metrics/{calc_id}/lineage
GET        /api/cases/{deal_id}/walkthrough
GET        /api/cases/{deal_id}/extraction-coverage
GET        /api/cases/{deal_id}/effort-ledger
POST       /api/cases/{deal_id}/effort-ledger/baseline
GET        /api/cases/{deal_id}/traceability-audit
POST       /api/cases/{deal_id}/exports/generate
GET        /api/cases/{deal_id}/exports/latest
GET        /api/cases/{deal_id}/exports/{export_run_id}/download/{filename}
```

## SQLite schema

All tables and columns from the evaluation database via SQLite PRAGMA. A star marks a primary key. Arrows identify foreign keys. Types and constraints are defined in `backend/app/db/models.py`, additive upgrades in `backend/app/db/init_db.py`.

```text
audit_events(event_id*, deal_id→deals.deal_id, actor_id, role, action_type, ts, source_ref, before_json, after_json, reason, version_tag, prev_hash)
calculated_metrics(calc_id*, deal_id→deals.deal_id, scenario_id→scenarios.scenario_id, metric_code, formula, formula_variant, input_lineage_json, unrounded_dec_str, rounded_display_str, unit, period, stub_flag, parity_ok, excel_cell, exc_status)
comments(comment_id*, deal_id→deals.deal_id, user_id, target_type, target_id, comment_text, created_at)
compliance_tests(test_id*, deal_id→deals.deal_id, rule_id→policy_rules.rule_id, scenario_id→scenarios.scenario_id, lifecycle_stage, policy_clause, threshold, actual_val, headroom, status_4state, auto_blocked_flag, is_provisional_rule, explanation, inputs_lineage_json, reviewer_note)
deals(deal_id*, issuer_name, segment, offer_type, appraisal_as_of_date, active_ver, status, is_synthetic_demo, prepared_by, approved_by, created_at, updated_at, policy_strict_mode, exposure_source_json)
document_pages(page_id*, doc_id→documents.doc_id, pdf_page_index, printed_page_label, char_count, ocr_used, ocr_conf, tables_json, text_uri, png_uri)
documents(doc_id*, deal_id→deals.deal_id, file_name, doc_type, source_tier, version_dt, source_owner, confidentiality, sha256, supersedes_doc_id→documents.doc_id, is_active, is_synthetic_doc, page_count, file_path, retrieval_ts, ingest_ts)
exceptions(exception_id*, deal_id→deals.deal_id, category, severity, linked_entity_type, linked_entity_id, conflict_candidates_json, trigger_detail, resolution_status)
exposure_snapshots(snapshot_id*, deal_id→deals.deal_id, as_of_date, sector_group_tag, existing_shares, existing_exposure_cr, issuer_limit_cr, annual_limit_cr, overall_limit_cr, source_doc_id)
extracted_fields(field_id*, deal_id→deals.deal_id, doc_id→documents.doc_id, page_id→document_pages.page_id, run_id→extraction_runs.run_id, field_name, domain, sot_domain, is_mandatory, missing_severity, raw_value, raw_unit, norm_dec, norm_unit, period, acct_basis, section_ref, pdf_page_index, printed_page_label, verbatim_quote, crop_uri, bbox_json, extraction_method, confidence, confidence_basis, val_status)
extraction_runs(run_id*, deal_id→deals.deal_id, model_name, model_ver, temperature, prompt_hash, cache_hit, scope_domains, token_usage_json, duration_ms, run_ts)
field_overrides(override_id*, deal_id→deals.deal_id, field_id→extracted_fields.field_id, field_name, user_id, reviewer_role, original_value, original_unit, revised_value, revised_unit, normalized_revised_dec, selected_src, reason, created_at)
ic_note_sections(section_id*, deal_id→deals.deal_id, section_name, order_idx, verified_facts_json, calculated_facts_json, narrative_placeholders, sources_json, rev_status)
policy_rules(rule_id*, policy_doc_id→documents.doc_id, rule_version, lifecycle_stage, clause_ref, verified, config_mode_opt, threshold_expr, uc2_verbatim_rule)
roles(user_id*, username, role, max_conf_tier, active)
scenarios(scenario_id*, deal_id→deals.deal_id, input_mode, lots_or_shares, assumed_price_inr, proposed_shares_calc, proposed_allotment_cr, observed_price_inr, post_cutoff_mvmt, post_cutoff_mvmt_cr, scenario_ver, parent_scenario_id, author, status, approved_by, approved_at, notes, created_at)
```

## Processing and confidentiality

- `backend/app/services/pdf_parser.py` uses PyMuPDF (runtime binding 2.2) for text and rendering, pdfplumber 0.11.11 for tables. Digital pages render at 150 DPI, scans at 300 DPI. pypdfium2 5.15.2 is installed but unused by that parser.
- Pillow 13.0.0 handles images. RapidOCR ONNX Runtime 1.4.4 with onnxruntime 1.32.0 ships `ch_PP-OCRv4_det_infer.onnx`, `ch_PP-OCRv4_rec_infer.onnx` and `ch_ppocr_mobile_v2.0_cls_infer.onnx`. Auto selection tries RapidOCR, Tesseract via pytesseract 0.3.13, then optional PaddleOCR. Selection by availability does not guarantee retry on low confidence.
- `llm_adapter.py` defaults to offline `deterministic-local-v1`. Optional Gemini text and Vision use google-genai 3.9.0 and configured `gemini-2.5-flash`. No external model was called during the scorecard. Decimal calculations, YAML policy evaluation and template export are local.
- Field status after reconciliation (`conflict_detector.py`, `extractor.py`): `EXTRACTED`, `NEEDS_REVIEW` (low confidence, or best source only a tier-5 `PUBLIC_SNAPSHOT`), `CONFLICTING`, `MISSING_CRITICAL` / `MISSING_NON_CRITICAL`, `DERIVED`, `OVERRIDDEN` and `NOT_APPLICABLE`. `applicability.py` sets `NOT_APPLICABLE` only from a tier-1 offer-document statement or the document's own arithmetic (fresh-issue-only → OFS fields; anchor portion impossible → anchor fields; equity issue needs no rating → `issue_credit_rating`). The row keeps `doc_id`, page and quote, carries no value and raises no exception; coverage excludes it from the denominator and the traceability audit re-checks its quote.
- `document_classifier.py` prevents downgrading recognized policy and exposure types. `extractor.py` skips external extraction on `INTERNAL_POLICY` and `RESTRICTED_EXPOSURE`. `llm_adapter.py` rejects both tiers. `ocr_review_service.py` requires a public price-band ad for Vision. Two synthetic documents were isolated locally. This verifies application routing for correctly classified inputs, not user authorization, network isolation or protection from mislabeled uploads.
- `openpyxl` and `python-docx` build the files. `backend/app/services/office_bridge.py` (`OFFICE_BACKEND=auto`) selects headless LibreOffice on Linux containers (verified in the Linux scorecard run for workbook recalculation and DOCX->PDF conversion; Word COM TOC/bookmark sync does not run on Linux) and selects `pywin32` Microsoft Excel/Word COM (`"com"` backend: `CalculateFullRebuild` + Word TOC/bookmark sync) on Windows hosts with Office installed (verified in Windows runs).
