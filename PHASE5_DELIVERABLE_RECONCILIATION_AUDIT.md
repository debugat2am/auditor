# Phase 5 Deliverable Reconciliation Audit (`deal-a9f4e40568` — v2.0)

> **Audit Mode:** Strictly Read-Only Diagnostic Reconciliation (Zero edits made to source code, SQLite database, YAML configs, schemas, or existing export artifacts).  
> **Evaluated Scope:** Latest exported v2.0 bundle [`exp-caaeff3bdf`](backend/storage/exports/deal-a9f4e40568/exp-caaeff3bdf/) (`2026-12-08T18:09:50Z`) cross-checked against live SQLite state ([`tracenote.db`](backend/storage/tracenote.db)), React UI / FastAPI aggregation code, and export generators.  
> **Data Separation Notice:** All artifacts evaluated belong to the hypothetical synthetic fixture **`Synthetic Aero Optics Ltd (DEMO)`** (`is_synthetic_demo = true`). No real Tonbo Imaging data or verified AU Small Finance Bank Investment Policy clauses are present or claimed.

---

## 1. Executive Summary

Manual review of the latest v2.0 deliverable pack (`IPO_Working_deal-a9f4e40568_v2_0.xlsx`, `IC_Note_deal-a9f4e40568_v2_0.pdf`, `Exception_Report_deal-a9f4e40568.pdf`, and `Audit_Trail_deal-a9f4e40568.csv`) alongside the running TraceNote workbench identified **two primary causes explaining the reported discrepancies** plus **four additional cross-deliverable synchronization and reporting defects**:

1. **Reviewer Override Count (`UI = 2` vs. `Deliverables = 1`) — Snapshot Staleness + Event-vs-Field Ambiguity:**
   - The `exp-caaeff3bdf` bundle was exported at **`2026-12-08T18:09:50Z`** (`23:39:50 IST`), when SQLite held **1 override** (`ovr-f1a152a39f`, `2026-12-07T23:51:59Z`) and **1 `FIELD_OVERRIDDEN` audit event** (`evt-c6491c9f6960`). All 4 deliverables accurately reflect that snapshot (`1`).
   - During subsequent manual validation at **`2026-12-08T19:30:58Z`** (`~81 minutes later`), a **second override submission (`ovr-83abdd0a6f`, `evt-279335a3ff56`)** was logged on the **same field (`price_band_cap`, `fld-8165fcdf23`)** retaining `225 -> 220 INR`, without regenerating the export bundle.
   - **Authoritative Counts:** Unique overridden fields = **`1`** (`price_band_cap`); immutable override ledger submissions = **`1`** inside `exp-caaeff3bdf` (point-in-time valid) and **`2`** in live `tracenote.db` as of `19:30:58Z`.

2. **Exception Counts (`Exception Report = 27 missing / 29 total / 28 open`, `IC Note = 12 critical missing & 13 open critical`, `Excel Control = 29`) — Intra-Bundle Execution-Order Bug:**
   - The underlying missing counts are **consistent once scoped**: `27` missing mandatory fields = `12 CRITICAL` + `15 LOW`, and IC Note Section 8 correctly isolates the `12 critical missing mandatory catalog field(s)`.
   - **However, an actual pipeline ordering bug caused mid-bundle state drift inside `exp-caaeff3bdf`:** `bundle_exporter.py` evaluated `compute_clearance_summary()` (`line 314`) and wrote `IPO_Working` `00_Control!B13` / `09_Exceptions` (`line 326`) **before** `verify_workbook_recalculation()` (`xlsx_exporter.py:689-703`) auto-resolved `exc-8028caaa32` (`UNSUPPORTED_CALCULATION`, `CRITICAL` v1 parity failure) to `RESOLVED`. Consequently:
     - `IC_Note` **Section 1 (p.3)** and `IPO_Working` (`00_Control!B13 = 29`, `09_Exceptions!D18 = OPEN`) reflect the **pre-recalc** state (`13` open critical / `29` open total), whereas
     - `IC_Note` **Section 8 (p.6)** and **`Exception_Report` (.pdf / .xlsx)** reflect the **post-recalc** state (`12` open critical / `28` open total, with `exc-8028caaa32` marked `RESOLVED`).

3. **Policy & Template Governance — Verified Compliant:**
   - All **8 policy rule entries (`PC-01`–`PC-08_10`)** remain explicitly marked `PROVISIONAL` (`verified = 0`, `PENDING_DAY_1_POLICY_VERIFICATION`).
   - Both the **10-tab workbook** and **10-section IC Note** carry explicit `PROPOSED ... SUBJECT TO DAY-1 RECONCILIATION` / `UNRECONCILED_DAY1` disclosures.
   - **`PC-02` (`FAIL`)** and overall **`BLOCKED_POLICY_FAIL`** gate status match across `manifest.json`, Excel, and IC Note.

---

## 2. Cross-File Consistency Matrix (`exp-caaeff3bdf` vs. Live SQLite / UI)

| Control / Governance Metric | `tracenote.db` / Live UI (Current) | `manifest.json` (`exp-caaeff3bdf`) | `IPO_Working_..._v2_0.xlsx` | `IC_Note_..._v2_0.pdf` (v2.0) | `Exception_Report_...pdf` & `.xlsx` | `Audit_Trail_...csv` & `.json` | Reconciliation Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Export Run ID** | `exp-caaeff3bdf` (latest folder) | `exp-caaeff3bdf` (`2026-12-08T18:09:50Z`) | `00_Control!B6`: `exp-caaeff3bdf` | Cover & Footers: `exp-caaeff3bdf` | Header: `exp-caaeff3bdf` | CSV row 30 / JSON key: `exp-caaeff3bdf` | **CONSISTENT** *(predates 19:30:58Z override #2)* |
| **Deal / Synthetic Flag** | `deal-a9f4e40568` · `Synthetic Aero Optics Ltd (DEMO)` (`true`) | `deal-a9f4e40568` · `is_synthetic_demo: true` | `00_Control`: `True` (`SYNTHETIC`) | Cover & Notices: `SYNTHETIC TEST CASE` | `Synthetic: True` | `is_synthetic_demo: true` | **CONSISTENT** |
| **Active Scenario Version** | `v2` (`sc-69ed8e2b40`, `ACTIVE`, `227,273` sh @ `220` = `5.000006 Cr`) | Embedded via parity (`5.000006`) | `00_Control!B11`: `v2 (ACTIVE)`; `06_Anchor_&_Exposure`: `227273`, `220`, `5.000006` | Cover: `v2 (ACTIVE)`; Sec. 10: `v2 ACTIVE 227273 220 5.00 (exact: 5.000006)` | `N/A` *(no scenario table)* | CSV row 15 / JSON `scenarios`: `v2 ACTIVE` | **CONSISTENT** |
| **Price Band Cap Override** | `price_band_cap`: orig `225`, rev `220` (`OVERRIDDEN`) | Reflected in `issue_size_cap_cr = 264`, `mcap_cap = 1100` | `01_Offer!C11=220` (`OVERRIDDEN`); `08_Lineage!R70`: `225 -> 220 [OVERRIDE]` | Sec. 3: `220.00 INR OVERRIDDEN`; Sec. 8: `225 -> 220 (INR)` | Excluded (`price_band_cap` conflict cleared prior) | Row 10 `evt-c6491c9f6960`: `225 -> 220`, rationale preserved | **CONSISTENT** *(bundle predates override #2)* |
| **Reviewer Override Count** | **`2` ledger rows (`1` unique field)** *(UI `Reviewer Overrides (2)`)* | `—` | **`1`** (`00_Control!B12`) | **`1`** (Sec. 8 summary + 1 table row) | `—` | CSV: **`1`** `FIELD_OVERRIDDEN` (`exp` snapshot) · JSON: **`1`** override | **MISMATCH** *(Stale export vs. 19:30:58Z edit; see Issue #1)* |
| **Open Exceptions Count** | **`28` OPEN** (`29` total incl. `1` RESOLVED) | `—` | **`29`** (`00_Control!B13` label `Open Exceptions Count`; `09_Exceptions!R18 = OPEN`) | Sec. 1 (p.3): **`13 open CRITICAL`** vs Sec. 8 (p.6): **`exc-8028caaa32 = RESOLVED` + `12` critical missing** | `.xlsx`: `27` missing (`27` open), `1` stale (`1` open), `1` calc (`0` open) = **`28` OPEN / `29` total** | Reflected at extraction row 27 (`exceptions: 28`) | **CONFLICTING** *(Pipeline order-of-ops bug; see Issue #2)* |
| **Policy Rule Provisional Status** | All `8` rules `verified=0` (`PROVISIONAL`) | `has_unverified_clauses: true` | `00_Control!C10`: `PROVISIONAL`; `07_Policy`: all 8 `PROVISIONAL (UNVERIFIED)` | Cover + Sec. 9: all 8 `Clause Flag = PROVISIONAL` | `POLICY_BREACH_OR_AMBIGUITY: 0` | `—` | **CONSISTENT** |
| **PC-02 & Overall Clearance** | `PC-02 FAIL (-900.00 Cr)` / `BLOCKED_POLICY_FAIL` | `BLOCKED_POLICY_FAIL` | `00_Control!B9`: `BLOCKED_POLICY_FAIL`; `07_Policy!R7`: `FAIL` (`1100 < 2000 Cr`) | Cover & Sec. 1: `BLOCKED_POLICY_FAIL`; Sec. 9: `PC-02 FAIL (-900.00 Cr)` | `—` *(not raised as `POLICY_BREACH_OR_AMBIGUITY` exception)* | `—` | **CONSISTENT** |
| **Template Governance Labels** | Proposed Day-1 unreconciled YAML/templates | Explicit `provisional_notice` | All 10 tabs: `PROPOSED 10-TAB WORKBOOK STRUCTURE` | Cover & Footers: `PROPOSED TEMPLATE — SUBJECT TO DAY-1 RECONCILIATION` | `Synthetic: True` header | `—` | **CONSISTENT** |
| **Number-Lock & Excel Parity** | `16/16` COM parity cells `OK`; `0` errors | `number_lock_passed: true` (`52/190`); `all_parity_passed: true` (`16/16 com`) | `00_Control!B14`: `PASS (16 cells verified via com)` | IC Note built via strict `_bind` / `_reg_row` (`0` unbound literals) | Lists prior v1 parity mismatch as `RESOLVED` | Row 28 `EXCEL_PARITY_VERIFIED` (`all_parity_passed: true`) | **PASS** *(caveat: Issue #4 cell-ref drift in IC Note)* |
| **DOCX ↔ PDF Sync** | Synchronized via Word COM | `sync_passed: true`, `10/10` headings, `7` pages, `bookmarks_exported: true` | `—` | 7 pages rendered with TOC & bookmarks; matches `.docx` | `—` | Row 29 `IC_NOTE_DOCX_PDF_SYNCED` (`7` pp, `10` headings) | **PASS** *(caveat: Issue #5 omitted Bid Close Date in Sec. 3)* |

---

## 3. Confirmed Issues (Detailed Breakdown)

### Issue #1 [HIGH] — Stale Export Bundle vs. Live UI Overrides (`UI = 2` vs. `Deliverables = 1`) & Event/Field Counting Ambiguity

- **Observed Symptoms:** Live UI (`ReviewAuditView.tsx`) renders `Reviewer Overrides (2)`, whereas `IPO_Working_..._v2_0.xlsx`, `IC_Note_..._v2_0.pdf`, and `Audit_Trail_...csv` all report `1`.
- **Root Cause:**
  1. **Temporal Snapshot Drift:** `exp-caaeff3bdf` completed at **`2026-12-08 18:09:50Z`**. At **`2026-12-08 19:30:58Z`**, a second `FieldOverride` (`ovr-83abdd0a6f`, `evt-279335a3ff56`) was submitted for `fld-8165fcdf23` (`price_band_cap`: `225 -> 220`, rationale: *"Demo validation: Retaining INR 220 as the manually reviewed price band cap..."*) without generating a new export bundle.
  2. **Overlapping Semantics:** Both `ovr-f1a152a39f` (`12-07 23:51:59Z`) and `ovr-83abdd0a6f` (`12-08 19:30:58Z`) apply to the same `ExtractedField` (`price_band_cap`). Currently, `ReviewAuditView` (`phase3.py:148-156`), `xlsx_exporter.py:212`, and `docx_note_exporter.py:492` count **total `FieldOverride` history rows**, without separating *Unique Fields Overridden (`1`)* from *Override Events Logged (`1` in export / `2` live)*.
  3. **Latent Reverse-Overwrite Bug (`xlsx_exporter.py:129, 529`):** When multiple overrides exist for one `field_id`, `xlsx_exporter.py:129` queries `ORDER BY FieldOverride.created_at DESC` (newest first) and builds `ov_by_fid = {o.field_id: o for o in overrides}` (`line 529`). Because later entries overwrite earlier ones during dict construction, **`08_Lineage_&_Sources` would keep the OLDEST override instead of the latest one**, directly contradicting `financial_engine.py:143-150`, `number_lock.py:115`, and `extraction.py:239-244` (`ORDER BY created_at ASC`).
  4. **Incorrect Default Source Tag on Override #2:** Because `CaseDetail.tsx:308` resets `ovSrc` using `f.doc_name` (`synthetic_nse_issue_info.pdf`, which holds `₹225`), `ovr-83abdd0a6f` logged `selected_src = 'EXCHANGE_NSE_BSE:synthetic_nse_issue_info.pdf (p.1)'` rather than the `PRICE_BAND_AD` (`₹220`) source.
- **Files/Functions Responsible:**
  - `backend/app/services/bundle_exporter.py` (no bundle staleness flag comparing `generated_at` vs. latest `AuditEvent.ts` / `FieldOverride.created_at`)
  - `backend/app/services/xlsx_exporter.py` (`export_ipo_working_xlsx`, lines 129 & 529)
  - `frontend/src/pages/CaseDetail.tsx` (`handleSelectField`, line 308) & `frontend/src/components/Phase4Panel.tsx`
- **Severity & Impact:** **HIGH** — A reviewer comparing the live dashboard (`2`) against exported IC packs (`1`) sees an apparent integrity discrepancy and receives no UI warning that downloaded reports predate the latest human override. On future exports after multiple overrides, `08_Lineage_&_Sources` would display an outdated override record.

---

### Issue #2 [HIGH] — Intra-Bundle Exception Count Mismatch (`13` vs. `12` Open Critical; `29` vs. `28` Open Total)

- **Observed Symptoms:** Within the exact same `exp-caaeff3bdf` bundle:
  - `IPO_Working` `00_Control!B13` states `Open Exceptions Count = 29`, and `09_Exceptions!R18` lists `exc-8028caaa32` (`UNSUPPORTED_CALCULATION`) as `OPEN`.
  - `IC_Note` **Section 1 (p.3)** states `13 open CRITICAL exception(s)`.
  - Meanwhile, `IC_Note` **Section 8 (p.6)** and **`Exception_Report` (.pdf & .xlsx)** show `exc-8028caaa32` as **`RESOLVED`**, leaving **`12` open CRITICAL** and **`28` open total**.
- **Root Cause:** Execution ordering inside `generate_full_export_bundle()` ([bundle_exporter.py:314-359](file:///C:/Users/ayush/OneDrive/Documents/AUreka/tracenote/backend/app/services/bundle_exporter.py#L314-L359)):
  1. `compute_clearance_summary()` (`line 314`) runs **before** Excel COM verification and bakes `"13 open CRITICAL exception(s)..."` into `blockers`.
  2. `export_ipo_working_xlsx()` (`line 326`) queries `exceptions` (`xlsx_exporter.py:134`) and writes `00_Control!B13 = 29` and `09_Exceptions!D18 = OPEN` **before** `verify_workbook_recalculation()` (`line 560`) resolves `exc-8028caaa32` in DB (`lines 689-703`).
  3. `verify_workbook_recalculation()` (`lines 706-712`) patches only `00_Control` row 14 (`Excel COM Recalculation Parity`), leaving `00_Control!B13` and `09_Exceptions!D18` stale.
  4. `generate_full_export_bundle()` passes the **stale pre-recalc `blockers` list** (`"13 open CRITICAL..."`) into `export_ic_note_docx_and_pdf()` (`line 346`), creating an internal contradiction between IC Note Page 3 and IC Note Page 6!
- **Files/Functions Responsible:**
  - `backend/app/services/bundle_exporter.py` (`generate_full_export_bundle`, lines 311–359)
  - `backend/app/services/xlsx_exporter.py` (`export_ipo_working_xlsx`, lines 133–137, 213, 554–567, 689–713)
- **Severity & Impact:** **HIGH** — Direct self-contradiction inside the signed-off IC Note PDF (`13` vs. `12` critical open) and between Excel (`29` open, `exc-8028caaa32 OPEN`) and Exception Report (`28` open, `exc-8028caaa32 RESOLVED`).

---

### Issue #3 [MEDIUM] — Stale Formula Cell References Inside IC Note Lineage Citations

- **Observed Symptoms:** `manifest.json` and `IPO_Working_..._v2_0.xlsx` place key formula metrics at:
  - `issue_size_cap_cr`: `01_Offer_Summary!C14`
  - `self_reconcile_offer_shares_delta`: `01_Offer_Summary!C15`
  - `post_issue_mcap_floor_cr`: `02_Valuation_&_Peers!C10`
  - `post_issue_mcap_cap_cr`: `02_Valuation_&_Peers!C11`
  - `implied_pe_cap`: `02_Valuation_&_Peers!C13`
  - `revenue_yoy_growth_fy26_pct`: `03_Restated_Financials!E16`
  Yet `IC_Note_..._v2_0.pdf` (Sections 3, 4, 7) cites mismatched coordinates (`01_Offer_Summary!D10`, `08_Lineage_&_Sources!E6`, `02_Valuation!C12`, `02_Valuation!D12`, `02_Valuation!D15`, `03_Restated_Fin!G10`) and old cell variables (`B5/B7`, `C10/D10`).
- **Root Cause:** `financial_engine.py` saves hardcoded conceptual sheet/cell strings into `calculated_metrics.excel_cell` & `formula`, which `number_lock.py` prints in `IC_Note`, whereas `xlsx_exporter.py` lays out the actual 10-tab sheets with different tab names and cell coordinates (`parity_cells` dict) without syncing `CalculatedMetric.excel_cell` / `formula`.
- **Files/Functions Responsible:** `backend/app/services/financial_engine.py`, `backend/app/services/xlsx_exporter.py`, `backend/app/services/number_lock.py`.
- **Severity & Impact:** **MEDIUM** — Undermines 1:1 traceability when an IC reviewer attempts to look up a calculated IC Note figure in the companion Excel file.

---

### Issue #4 [MEDIUM] — Exception Report PDF Summary Omits Open vs. Resolved & Severity Breakdown; IC Note Truncates Detail

- **Observed Symptoms:**
  1. `Exception_Report_...pdf` p.1 prints flat category totals (`MISSING_MANDATORY_FIELD: 27 total`, `UNSUPPORTED_CALCULATION: 1 total`) without showing `Open` count (`27` vs `0`) or severity breakdown (`12 CRITICAL` / `15 LOW`), unlike `Exception_Report_...xlsx` (`01_Exception_Summary`).
  2. `IC_Note` Section 8 (p.6) truncates `STALE_SUPERSEDED_DATA` `trigger_detail` mid-word (`"...require reviewer s"`).
- **Files/Functions Responsible:** `backend/app/services/bundle_exporter.py` (`export_exception_report`, lines 141–145), `backend/app/services/docx_note_exporter.py` (`line 495`, `e.trigger_detail[:180]`).
- **Severity & Impact:** **MEDIUM** — Makes PDF summary harder to reconcile visually against IC Note Section 8 (`12` critical missing) and hides resolved status in the header block.

---

### Issue #5 [LOW] — Minor Narrative / Regex Defects in IC Note Section 3 & Policy Rule `PC-01`

- **Observed Symptoms:**
  1. `IC_Note` Section 3 (p.4) row `Bid Open / Close Dates` only binds `field.bid_open_date` (`2026-10-12`) even though `bid_close_date` (`2026-10-14`) is populated in `extracted_fields` and shown in `IPO_Working` `01_Offer_Summary!C19`.
  2. Policy Rule `PC-01` (`compliance_tests`, `07_Policy_Compliance!H6`, `IC_Note` p.6) displays `actual_val = "SYNTHETIC BBB+ (Stable)..."`, while its explanation string reads `"Rating BBB meets minimum BBB-..."` (dropping `+`) because `_parse_rating_grade` uses `\b(AAA|AA[+-]?|A[+-]?|BBB[+-]?|...)\b` (`policy_engine.py:67`), where `+` followed by whitespace has no `\b` word boundary.
- **Files/Functions Responsible:** `backend/app/services/docx_note_exporter.py` (`line 410`), `backend/app/services/policy_engine.py` (`_parse_rating_grade`, line 67).
- **Severity & Impact:** **LOW** — Cosmetic/precision discrepancy only; does not change `PC-01` verdict or any financial figures.

---

## 4. Recommended Fixes (Prioritized)

| Priority | Issue Addressed | Concrete Change Recommended |
| :---: | :--- | :--- |
| **P1 (High)** | Issue #2 — Stale Intra-Bundle Exception Counts | In `bundle_exporter.py:generate_full_export_bundle()`, either (a) run `export_ipo_working_xlsx()` COM parity resolution **first**, then recompute `compute_clearance_summary()` before writing `IC_Note` and stamp updated `Open Exceptions Count` + `09_Exceptions` status back into the workbook on COM pass/resolve, or (b) run workbook generation/parity prior to finalizing `00_Control` / `09_Exceptions` & `blockers`. |
| **P1 (High)** | Issue #1 — Stale Export vs. Live UI & Dict Ordering | Add `is_stale` check on `ExportBundleSummary` (comparing `manifest.generated_at` vs. latest `FieldOverride.created_at` / `AuditEvent.ts` / `ExtractedField.run_id`) with an explicit **"Export Predates Latest Changes — Regenerate Bundle"** banner in `Phase4Panel` and `ReviewAuditView`. Fix `xlsx_exporter.py:129` from `created_at.desc()` to `created_at.asc()` so `ov_by_fid` retains the latest override. In `CaseDetail.tsx:308`, prefill `ovSrc` with existing override source if present. Clearly distinguish **Overrides Logged (`N` events on `M` fields)**. |
| **P2 (Medium)** | Issue #3 — Workbook Coordinate Sync | Align `CalculatedMetric.excel_cell` & formula references in `financial_engine.py` (or update them via `parity_cells` mapping during workbook generation) so `IC_Note` citations match exact live sheets/cells in `IPO_Working_*.xlsx`. |
| **P2 (Medium)** | Issue #4 — Exception Report PDF Summary & IC Truncation | Print `Total`, `Open`, and `Critical / High / Low` counts in `Exception_Report_*.pdf` summary lines (`bundle_exporter.py:141-145`) matching `01_Exception_Summary`, and widen or word-wrap `trigger_detail` in `IC_Note` Section 8 instead of hard slicing `[:180]`. |
| **P3 (Low)** | Issue #5 — Bid Close Date & Rating `+` Regex | Add `Bid Close Date` (`field.bid_close_date`) in `docx_note_exporter.py:410`, and replace trailing `\b` in `_parse_rating_grade` (`policy_engine.py:67`) with lookaround `(?<![A-Z0-9])(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|C|D)(?![A-Z0-9])` so `BBB+` parses cleanly. |

---

## 5. Items Requiring Human Verification (Pending Day-1 AU Bank & Tonbo Release)

1. **Decide whether Duplicate No-Op Overrides Should Be Filtered or Labelled:** Confirm whether re-confirming the same override value (`price_band_cap: 225 -> 220`) should remain logged as a second audit/override row (`ovr-83abdd0a6f`) alongside a clean unique-field count in UI and deliverables.
2. **Policy Clause & Threshold Sign-Off (`PC-01`–`PC-08_10`):** All 8 policy rules remain `PROVISIONAL`. Verify exact lock-in free-float definition (`PC-04`), `< 1%` holding threshold (`PC-05`), sector/group exposure cap (`PC-06`), 5% post-listing stop-loss monitoring ownership (`PC-07`), and whether any of the 12 currently missing critical fields (e.g., `statutory_regulatory_flags`, `anchor_*`) gate Pre-IC rules under AU Bank's scanned 13-page Investment Policy.
3. **1:1 Template Reconciliation:** Reconcile proposed 10-tab `IPO_Working` structure and proposed 10-section `IC_Note` structure against AU Bank's actual `Sample IPO Working Excel` and `Sample IC Note Word`.
4. **Exposure Cut-Off Gap Sign-Off (`exc-abcb035ff1`):** Verify post-cutoff (`2026-09-30` vs. `2026-10-15`) exposure movements before final IC submission.
5. **Real Tonbo Source Data Room (`16 of 17` Sources Pending):** Re-run full extraction, workbook generation, COM parity, and `>= 95%` benchmark accuracy validation once the actual Tonbo Imaging data-room files and AU Bank templates are supplied.
