# Phase 5.1 Bug-Fix & Regression Testing Report (`deal-a9f4e40568` — v2.0)

> Historical synthetic baseline. Results predate the split of the combined exposure gate into PC-08, PC-09 and PC-10. Real Tonbo validation remains outstanding.

> **Scope:** Controlled Phase 5.1 bug-fix and regression pass addressing all confirmed software defects identified in [`PHASE5_DELIVERABLE_RECONCILIATION_AUDIT.md`](PHASE5_DELIVERABLE_RECONCILIATION_AUDIT.md).  
> **Guardrails Compliance:** Zero changes made to the 8 provisional policy rules (all remain `verified=0` / `PROVISIONAL`), the 70-field YAML catalog, `benchmarks/tonbo_golden_benchmark_INCOMPLETE.json`, `synthetic_bundle.py`, the 10-tab XLSX / 10-section IC Note structures, human approval safeguards, or Phase 6 UI features. Previous export run [`exp-caaeff3bdf`](backend/storage/exports/deal-a9f4e40568/exp-caaeff3bdf/) was preserved untouched on disk (`15` files intact).

---

## 1. Root Cause of Each Defect & Fixes Implemented

| Priority / ID | Defect | Confirmed Root Cause | Fix Implemented |
| :--- | :--- | :--- | :--- |
| **P1 · Export Ordering & Exception Snapshot** | `IC_Note` Section 1 printed `13 open CRITICAL` and `IPO_Working` `00_Control!B13` / `09_Exceptions!R18` showed `29` open (`exc-8028caaa32 = OPEN`), while `IC_Note` Section 8 and `Exception_Report` reported `12` open critical / `28` open total (`exc-8028caaa32 = RESOLVED`). | `bundle_exporter.py` invoked `compute_clearance_summary()` and wrote `IPO_Working` *before* `verify_workbook_recalculation()` auto-resolved prior `OPEN` `WORKBOOK` parity exceptions (`xlsx_exporter.py:689-703`). Only `00_Control` parity row `14` was stamped afterward, leaving `00_Control!B9/B13`, `09_Exceptions`, and `blockers` stale. | Extracted `_write_exceptions_rows()` & `_sync_post_parity_workbook_sheets()` in `xlsx_exporter.py` to refresh `00_Control!B9` (`Clearance Gate Verdict`), `00_Control!B13` (`Open Exceptions Count`), `00_Control!D13` (severity summary), and `09_Exceptions` immediately after COM parity resolution, then recompute finalized `clearance_status, blockers = compute_clearance_summary(...)` inside `bundle_exporter.py` *before* generating `IC_Note` and `Exception_Report`. |
| **P2 · Latest Override Selection & Unique vs. Total Count** | When multiple historical overrides exist on one field, `xlsx_exporter.py` risked overwriting the latest override with the earliest one, and neither `00_Control`, `IC_Note`, nor `Audit_Trail.json` distinguished unique overridden fields (`1`) from historical override events (`2`). | `xlsx_exporter.py` queried `FieldOverride` `ORDER BY created_at DESC` and built `ov_by_fid = {o.field_id: o for o in overrides}`, keeping the *oldest* record. `docx_note_exporter.py` and `phase3.py` also relied on `created_at DESC` instead of tie-safe chronological reversal. | Changed `xlsx_exporter.py` to `ORDER BY created_at ASC` so `ov_by_fid` picks the **latest** override; switched `docx_note_exporter.py` & `phase3.py` to reverse chronological `ASC` queries cleanly; labeled `00_Control!B12` (`1 field(s) / 2 event(s)`), `08_Lineage` (`[LATEST OVERRIDE · N events]`), `IC_Note` Section 8 (`1 unique overridden field(s) across 2 historical override event(s)` + `[LATEST]`/`[HISTORICAL]` tags), and `Audit_Trail.json` (`unique_overridden_fields`, `override_events_count`) while keeping all historical rows intact. |
| **P3.1 · IC Note Excel Coordinate Citations** | `IC_Note` Sections 3, 4, and 7 cited placeholder cells (`01_Offer_Summary!D10`, `02_Valuation!C12/D12/D15`, `03_Restated_Fin!F12/G10`, `08_Lineage_&_Sources!E6`) instead of the real cells verified by Excel COM parity (`01_Offer_Summary!C14/C15`, `02_Valuation_&_Peers!C10/C11/C12/C13`, `03_Restated_Financials!E13..E16`, `07_Policy_Compliance!E9`). | `financial_engine.py` stored conceptual cell/formula strings into `CalculatedMetric`, which `number_lock.py` rendered into `IC_Note`, whereas `xlsx_exporter.py` placed live formulas at `parity_cells` coordinates without syncing `CalculatedMetric.excel_cell`. | Aligned `financial_engine.py` coordinates & explicit Excel formulas with `xlsx_exporter.py` (labeling engine-only checks `Engine Check/Guard (No Workbook Cell)`), and synced `py_m.excel_cell = f"{sh_name}!{coord}"` in `xlsx_exporter.py` prior to `IC_Note` generation. |
| **P3.2 · Exception Report PDF Open/Severity Breakdown** | `Exception_Report_*.pdf` p.1 displayed only flat totals (`27 total`, `1 total`) without showing Open vs. Resolved or severity counts, and clipped long detail strings at `285` chars. | `export_exception_report()` (`bundle_exporter.py`) emitted `"<cat>: <cnt> total"` and used fixed `min(len(line), 285)` char slicing. | Added summary header totals (`Total \| Open \| Resolved/Ack`), `Open by Severity` (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `Resolved CRITICAL`), per-category `open \| resolved` + severity counts in both PDF and `01_Exception_Summary` XLSX (`TOTAL` row added), and word-wrapping helper `_wrap_text()`. |
| **P3.3 · Mid-Word Truncation in IC Note Section 8** | `IC_Note` Section 8 clipped `STALE_SUPERSEDED_DATA` `trigger_detail` mid-word (`"...require reviewer s"`) and sliced override rationales at `[:140]`. | `docx_note_exporter.py` applied `e.trigger_detail[:180]` and `o.reason[:140]`. | Removed fixed character slices on `e.trigger_detail` and `o.reason` in `docx_note_exporter.py` so Word table cells wrap complete exception details and reviewer rationales intact. |
| **P3.4 · Missing `bid_close_date` in IC Note Section 3** | `IC_Note` Section 3 row `"Bid Open / Close Dates"` rendered only `bid_open_date` (`2026-10-12`), omitting `bid_close_date` (`2026-10-14`). | `docx_note_exporter.py` bound only `"field.bid_open_date"`. | Replaced the combined row with explicit Number-Lock rows for `Bid Open Date` (`field.bid_open_date`) and `Bid Close Date` (`field.bid_close_date`). |
| **P3.5 · `PC-01` Rating Regex Dropping `+` from `BBB+`** | `PC-01` displayed `actual_val = "SYNTHETIC BBB+ (Stable)..."` but headroom `+1 notch(es)` and explanation `"Rating BBB meets minimum BBB-..."` (missing `+`; also affected `BBB-`). | `_parse_rating_grade` (`policy_engine.py:67`) used `\b` word boundaries around the grade token; in `re`, `+`/`-` are `\W`, so trailing whitespace (`\W`) had no `\b` boundary after `+`, backtracking to `"BBB"`. | Updated regex to `(?<![A-Z0-9+-])(AAA\|AA[+-]?\|BBB[+-]?\|BB[+-]?\|A[+-]?\|B[+-]?\|C\|D)(?![A-Z0-9+-])`, preserving `BBB+` (`+2 notch(es)`), `BBB-` (`+0 notch(es)`), `BB+`/`BB-`, `AA+`/`AA-`, `A+`, while rejecting short-term tokens like `A1+` without altering eligibility thresholds. |

---

## 2. Files Modified & Created

- **Backend Service & Route Fixes:**
  - [bundle_exporter.py](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/app/services/bundle_exporter.py)
  - [xlsx_exporter.py](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/app/services/xlsx_exporter.py)
  - [financial_engine.py](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/app/services/financial_engine.py)
  - [docx_note_exporter.py](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/app/services/docx_note_exporter.py)
  - [policy_engine.py](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/app/services/policy_engine.py)
  - [phase3.py](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/app/api/routes/phase3.py)
- **Regression Test Suite Added:**
  - [test_phase5_1_regression.py](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/tests/test_phase5_1_regression.py) (`14` test cases)

---

## 3. Verification Results (All Run After Final Edit)

| Check | Command | Observed Result |
| :--- | :--- | :--- |
| **Complete Pytest Suite (Phases 1–6 + 5.1)** | `.\.venv\Scripts\python.exe -m pytest -v` | **`31 passed` in `219.39s` (`0:03:39`)** — `0` failed, `0` skipped (`17` prior tests + `14` new Phase 5.1 regression tests in `test_phase5_1_regression.py`). |
| **Phase 5 Synthetic Evaluation CLI** | `.\.venv\Scripts\python.exe scripts\run_phase5_evaluation.py` | Exit **`0`** in **`48.02s`**: `populated_fields: 43 / 70`, `cited_pct: 100.0`, `reconciled_with_detailed_data_doc: false`, COM parity `16/16` (`0` formula errors), `8` policy gates, `number_lock_passed: true`, `docx_pdf_sync_passed: true` (`10` headings), `local_isolated_docs: 2`, `external_llm_calls: 0`. |
| **Fresh Synthetic Demo Export Run** | `POST /api/cases/deal-a9f4e40568/exports/generate` | Generated new Run ID **[`exp-ef0af45431`](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431)** while leaving [`exp-caaeff3bdf`](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-caaeff3bdf) **100% untouched (`15` files intact)**. |

### Verified `exp-ef0af45431` Artifacts
- [IPO_Working_deal-a9f4e40568_v2_0.xlsx](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IPO_Working_deal-a9f4e40568_v2_0.xlsx) (`31,029` bytes) — Excel COM parity `PASS` (`16/16` cells, `0` formula errors).
- [IC_Note_deal-a9f4e40568_v2_0.docx](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IC_Note_deal-a9f4e40568_v2_0.docx) (`46,624` bytes) & [IC_Note_deal-a9f4e40568_v2_0.pdf](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IC_Note_deal-a9f4e40568_v2_0.pdf) (`335,219` bytes, `8` pages) — Number-Lock `PASS` (`53/190` tokens referenced, `0` unbound literals), Word COM DOCX↔PDF sync `PASS` (`10/10` headings matched, TOC & bookmarks updated).
- [Exception_Report_deal-a9f4e40568.xlsx](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Exception_Report_deal-a9f4e40568.xlsx) (`8,308` bytes) & [Exception_Report_deal-a9f4e40568.pdf](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Exception_Report_deal-a9f4e40568.pdf) (`18,367` bytes, `2` pages).
- [Audit_Trail_deal-a9f4e40568.csv](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Audit_Trail_deal-a9f4e40568.csv) (`11,758` bytes, `34` rows) & [Audit_Trail_deal-a9f4e40568.json](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Audit_Trail_deal-a9f4e40568.json) (`21,605` bytes).
- [manifest.json](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/manifest.json)

---

## 4. Before (`exp-caaeff3bdf`) vs. After (`exp-ef0af45431`) Comparison

| Verification Point | Before (`exp-caaeff3bdf`) | After (`exp-ef0af45431`) |
| :--- | :--- | :--- |
| **`IC_Note` Section 1 Open Critical Exceptions** | `13 open CRITICAL exception(s)` *(stale pre-parity)* | **`12 open CRITICAL exception(s)`** *(matches Section 8 & Exception Report)* |
| **`IPO_Working` `00_Control!B13` Open Exceptions** | `29` *(included `exc-8028caaa32` before resolve)* | **`28`** (`CRITICAL=12, HIGH=1, LOW/MED=15; 1 resolved (Total=29)`) |
| **`IPO_Working` `09_Exceptions` `exc-8028caaa32`** | `OPEN` *(stale snapshot)* | **`RESOLVED`** *(reconciles 1:1 with `IC_Note` & `Exception_Report`)* |
| **`IPO_Working` `00_Control!B12` Override Count** | `1` *(predated `19:30:58Z` override #2)* | **`1 field(s) / 2 event(s)`** *(distinguishes unique fields from total events)* |
| **`08_Lineage_&_Sources` `price_band_cap`** | `220 (INR) [OVERRIDE]` *(latent `DESC` overwrite risk)* | **`220 (INR) [LATEST OVERRIDE · 2 events]`**; orig `225 (INR)` preserved |
| **`IC_Note` Section 8 Override & Detail Text** | `1 logged override(s)`; truncated detail (`...require reviewer s`); `o.reason[:140]` clip risk | **`1 unique overridden field(s) across 2 historical override event(s)`**; full untruncated `trigger_detail` & rationales; `[LATEST]` + `[HISTORICAL]` badges |
| **`IC_Note` Section 3 Bid Dates** | `Bid Open / Close Dates` -> `2026-10-12` *(omitted `bid_close_date`)* | **`Bid Open Date` (`2026-10-12`) + `Bid Close Date` (`2026-10-14`)** |
| **`IC_Note` Workbook Cell Citations** | Legacy `01_Offer_Summary!D10`, `02_Valuation!D12/D15`, `03_Restated_Fin!G10` | **`01_Offer_Summary!C14/C15`, `02_Valuation_&_Peers!C10/C11/C13`, `03_Restated_Financials!E16`** |
| **`Exception_Report` PDF Summary** | Flat `27 total` / `1 total` | **`29 Total \| 28 Open \| 1 Resolved/Ack`**; `Open by Severity: CRITICAL=12, HIGH=1, MEDIUM=0, LOW=15 \| Resolved CRITICAL=1`; per-category open/resolved + severity |
| **`PC-01` Rating Parse (`SYNTHETIC BBB+`)** | `Rating BBB meets minimum BBB-` (`+1 notch(es)`) | **`Rating BBB+ meets minimum BBB-` (`+2 notch(es) above BBB-`)** |
| **`PC-02` & Clearance Gate** | `PC-02 FAIL (-900.00 Cr)` / `BLOCKED_POLICY_FAIL` | **`PC-02 FAIL (-900.00 Cr)` / `BLOCKED_POLICY_FAIL`** *(unchanged)* |
| **`Audit_Trail` CSV & JSON** | `30` events, `1` `FIELD_OVERRIDDEN` (`225 -> 220`) | **`34` events, `2` `FIELD_OVERRIDDEN` events** (`unique_overridden_fields: 1`, `override_events_count: 2`), originals preserved |

---

## 5. Remaining Limitations (Outside Phase 5.1 Scope)

1. **Missing Real AU Bank & Tonbo Data Room:** `16 of 17` atomic UC2 Section 3 inputs remain unavailable (`tonbo_golden_benchmark_INCOMPLETE.json` stays `0/70` `BLOCKED`), so all 8 policy rules remain `PROVISIONAL` (`verified=0`) and all template layouts remain proposed subject to Day-1 reconciliation.
2. **Audit-Trail UI Stale-Bundle Notice & Override Source Default:** As noted in prior audits (deferred unless authorized under a UI/workflow pass), `CaseDetail.tsx` (`handleSelectField` resetting `ovSrc` to `f.doc_name`, evidence inspector not rendering override rationale, and no `is_stale` banner on `Phase4Panel` when edits post-date the latest export bundle) and `ReviewAuditView` (`Resolve / Ack` on missing critical exceptions) were left untouched to respect the Phase 5.1 guardrail boundaries.
3. **DOCX Multi-Page Table Row Split (Cosmetic):** In `IC_Note` `exp-ef0af45431`, adding the second historical override row naturally grew the document from `7` to `8` pages, wrapping the `[HISTORICAL]` override row across pages 6–7 (`w:cantSplit` not applied). All text remains complete and legible.
