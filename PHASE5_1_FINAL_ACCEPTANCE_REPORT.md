# Phase 5.1 Final Acceptance Report (`exp-ef0af45431`)

> Historical synthetic baseline. Results predate the split of the combined exposure gate into PC-08, PC-09 and PC-10. Real Tonbo validation remains outstanding.

> **Review Mode:** Strictly Read-Only Acceptance Audit (`?mode=ro` SQLite connection; zero modifications to source code, database, YAML configurations, or export bundles).  
> **Target Bundle:** [`exp-ef0af45431`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/) (`deal-a9f4e40568` — `Synthetic Aero Optics Ltd (DEMO)`, v2.0).  
> **Overall Acceptance Verdict:** **9 / 9 CHECKS PASSED** (`PHASE 5.1 ACCEPTED`).

---

## Summary Checklist (PASS / FAIL)

| # | Acceptance Criterion | Result | Primary Evidence Source(s) |
| :---: | :--- | :---: | :--- |
| **1** | `00_Control!B13` represents `28` OPEN exceptions, not total exceptions (`29`) | **PASS** | `IPO_Working` `00_Control!A13:D13` (`28`), `09_Exceptions` (`28 OPEN`, `1 RESOLVED`, `29` total) |
| **2** | Exception Report shows `29` total, `28` open, and `1` resolved/acknowledged | **PASS** | `Exception_Report_...pdf` p.1, `Exception_Report_...xlsx` (`01_Exception_Summary` & `02_Exceptions_Detail`) |
| **3** | IC Note Section 1 and Section 8 agree with the same finalized exception snapshot | **PASS** | `IC_Note_...pdf` p.3 (`12 open CRITICAL`), p.6 (`28 open`, `12` critical missing, `exc-8028caaa32 RESOLVED`) |
| **4** | Latest override selected when multiple overrides exist for the same field | **PASS** | `tracenote.db` (`ovr-83abdd0a6f`), `IPO_Working` (`00_Control!B12`, `01_Offer_Summary!C11:D11`, `08_Lineage`), `IC_Note` Sec. 3 & 8 |
| **5** | Both historical override events remain preserved in Audit Trail CSV and JSON | **PASS** | `Audit_Trail_...csv` (`2` `FIELD_OVERRIDDEN` rows), `Audit_Trail_...json` (`2` `field_overrides`, `2` audit events) |
| **6** | All workbook cell references in IC Note point to the correct live cells | **PASS** | All `6/6` `Sheet!Cell` refs in `IC_Note` match `IPO_Working` live formula cells & values |
| **7** | `PC-01` correctly preserves `BBB+` and `BBB-` | **PASS** | `exp-ef0af45431` `07_Policy_Compliance` (`SYNTHETIC BBB+`, `+2 notch(es)`), `_parse_rating_grade` (`BBB+` & `BBB-`) |
| **8** | All 8 policy rules remain `PROVISIONAL` and `PC-02` remains `FAIL` | **PASS** | `tracenote.db` `policy_rules` (`verified=0`), `IPO_Working` `07_Policy_Compliance`, `IC_Note` Sec. 9, `manifest.json` |
| **9** | Previous export `exp-caaeff3bdf` remains unchanged | **PASS** | All `15` historical files in `exp-caaeff3bdf/` intact with original timestamps, byte sizes & SHA-256 hashes |

---

## Detailed Direct Verification Evidence

### 1. `00_Control!B13` Represents `28` OPEN Exceptions (Not Total `29`) — **PASS**
- [`IPO_Working_deal-a9f4e40568_v2_0.xlsx`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IPO_Working_deal-a9f4e40568_v2_0.xlsx) (`00_Control` Row 13):
  - `A13`: `Open Exceptions Count`
  - `B13`: `28`
  - `C13`: `MONITOR`
  - `D13`: `CRITICAL=12, HIGH=1, LOW/MED=15; 1 resolved (Total=29). See 09_Exceptions.`
- Cross-check against `09_Exceptions` tab: **`29` total rows** (`28` `OPEN`, `1` `RESOLVED` — `exc-8028caaa32`, `UNSUPPORTED_CALCULATION`, `CRITICAL`, `RESOLVED`).

### 2. Exception Report Shows `29` Total, `28` Open, `1` Resolved/Acknowledged — **PASS**
- [`Exception_Report_deal-a9f4e40568.pdf`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Exception_Report_deal-a9f4e40568.pdf) (Page 1):
  - `Summary: 29 Total | 28 Open | 1 Resolved/Ack`
  - `Open by Severity: CRITICAL=12, HIGH=1, MEDIUM=0, LOW=15 | Resolved CRITICAL=1`
  - `MISSING_MANDATORY_FIELD: 27 total | 27 open | 0 resolved (CRITICAL:12 open, LOW:15 open)`
  - `STALE_SUPERSEDED_DATA: 1 total | 1 open | 0 resolved (HIGH:1 open)`
  - `UNSUPPORTED_CALCULATION: 1 total | 0 open | 1 resolved (CRITICAL:1 resolved)`
- [`Exception_Report_deal-a9f4e40568.xlsx`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Exception_Report_deal-a9f4e40568.xlsx):
  - `01_Exception_Summary` TOTAL row: `['TOTAL (ALL CATEGORIES)', 29, 28, 1, 12, 1, 15]`.
  - `02_Exceptions_Detail`: `29` detail rows (`28` `OPEN`, `1` `RESOLVED`).

### 3. IC Note Section 1 and Section 8 Agree on Finalized Exception Snapshot — **PASS**
- [`IC_Note_deal-a9f4e40568_v2_0.pdf`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IC_Note_deal-a9f4e40568_v2_0.pdf):
  - **Section 1 (Page 3):** `• 12 open CRITICAL exception(s) (missing mandatory fields or unresolved source conflicts).` under `BLOCKED_POLICY_FAIL`.
  - **Section 8 (Page 6):** `Summary: 28 open exception(s) (12 CRITICAL: 12 critical missing mandatory + 0 non-missing; 15 non-critical missing; 1 open / 2 total non-missing), and 1 unique overridden field(s) across 2 historical override event(s) (original extracted citations preserved).`
  - **Section 8 Table:** Lists `UNSUPPORTED_CALCULATION | CRITICAL | RESOLVED` alongside `STALE_SUPERSEDED_DATA | HIGH | OPEN` with complete untruncated detail (`"...post-cutoff exposure movements require reviewer sign-off."`).

### 4. Latest Override Selected Across Multiple Overrides on `price_band_cap` — **PASS**
- `tracenote.db` (`field_overrides` for `fld-8165fcdf23` / `price_band_cap`):
  1. Earlier override `ovr-f1a152a39f` (`2026-12-07 23:51:59.139093`): `225 -> 220`, `selected_src = PRICE_BAND_AD:synthetic_fe_price_band_scanned.pdf (p.1)`.
  2. Latest override `ovr-83abdd0a6f` (`2026-12-08 19:30:58.505055`): `225 -> 220`, `selected_src = EXCHANGE_NSE_BSE:synthetic_nse_issue_info.pdf (p.1)`.
- Verified latest selection (`ovr-83abdd0a6f`) across deliverables:
  - `IPO_Working` `00_Control!B12`: `1 field(s) / 2 event(s)` (`IMMUTABLE`).
  - `IPO_Working` `01_Offer_Summary` Row 11: value `220`, citation `Override by reviewer_demo (EXCHANGE_NSE_BSE:synthetic_nse_issue_info.pdf (p.1))`, status `OVERRIDDEN`.
  - `IPO_Working` `08_Lineage_&_Sources`: Original `225 (INR)` -> Effective `220 (INR) [LATEST OVERRIDE · 2 events]`.
  - `IC_Note` Section 3: `[Override by reviewer_demo via EXCHANGE_NSE_BSE:synthetic_nse_issue_info.pdf (p.1); Orig: synthetic_nse_issue_info.pdf, PDF p.1 / Pr.1]`.
  - `IC_Note` Section 8 Ledger: Lists both rows, clearly tagging `ovr-83abdd0a6f` `[LATEST]` and `ovr-f1a152a39f` `[HISTORICAL]`.

### 5. Both Historical Override Events Preserved in `Audit_Trail` CSV and JSON — **PASS**
- [`Audit_Trail_deal-a9f4e40568.csv`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Audit_Trail_deal-a9f4e40568.csv) (`34` data rows): preserves **`2` `FIELD_OVERRIDDEN` rows**:
  - `evt-c6491c9f6960` (`2026-12-07T23:51:59.151691`, `PRICE_BAND_AD:synthetic_fe_price_band_scanned.pdf (p.1)`), `before_json` `raw_value="225"`, `after_json` `revised_value="220"`.
  - `evt-279335a3ff56` (`2026-12-08T19:30:58.591953`, `EXCHANGE_NSE_BSE:synthetic_nse_issue_info.pdf (p.1)`), `before_json` `raw_value="225"`, `after_json` `revised_value="220"`.
- [`Audit_Trail_deal-a9f4e40568.json`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/Audit_Trail_deal-a9f4e40568.json): confirms `export_run_id="exp-ef0af45431"`, `unique_overridden_fields=1`, `override_events_count=2`, `len(field_overrides)=2` (`ovr-f1a152a39f`, `ovr-83abdd0a6f`), and `len(FIELD_OVERRIDDEN)=2`.

### 6. All Workbook Cell References in IC Note Point to Correct Live Cells — **PASS**
All `6` `Sheet!Cell` citations extracted from [`IC_Note_deal-a9f4e40568_v2_0.docx`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/IC_Note_deal-a9f4e40568_v2_0.docx) match exact live formulas and COM-evaluated values in `IPO_Working_deal-a9f4e40568_v2_0.xlsx`:

| IC Note Cited Coordinate | Metric Code | Live Workbook Row Label | Evaluated Value |
| :--- | :--- | :--- | :---: |
| `01_Offer_Summary!C14` | `issue_size_cap_cr` | `Calculated: Issue Size at Cap` | `264` (`264.00 INR_CRORE`) |
| `01_Offer_Summary!C15` | `self_reconcile_offer_shares_delta` | `Self-Reconcile: (Fresh + OFS) - Total Offer Delta` | `0` (`0 SHARES`) |
| `02_Valuation_&_Peers!C10` | `post_issue_mcap_floor_cr` | `Calculated: Post-Issue Market Cap (Floor)` | `1050` (`1050.00 INR_CRORE`) |
| `02_Valuation_&_Peers!C11` | `post_issue_mcap_cap_cr` | `Calculated: Post-Issue Market Cap (Cap)` | `1100` (`1100.00 INR_CRORE`) |
| `02_Valuation_&_Peers!C13` | `implied_pe_cap` | `Calculated: Implied P/E Multiple (Cap)` | `22.448979591836732` (`22.45 RATIO`) |
| `03_Restated_Financials!E16` | `revenue_yoy_growth_fy26_pct` | `Revenue YoY Growth (FY25 -> FY26)` | `28.099173553719005` (`28.10 PERCENT`) |

### 7. `PC-01` Correctly Preserves `BBB+` and `BBB-` — **PASS**
- **Bundle Output (`exp-ef0af45431`):** `07_Policy_Compliance` Row 6 (`PC-01`) evaluates `'SYNTHETIC BBB+ (Stable) SynthRating Agency / Stable'` -> Headroom **`+2 notch(es) above BBB-`**, Verdict **`PASS`**, Explanation **`[Provisional unverified rule — blocks IC clearance] Rating BBB+ meets minimum BBB- threshold without negative watch.`** (reconciled identically in `IC_Note` Section 9).
- **Direct `_parse_rating_grade` Read-Only Verification:**
  - `_parse_rating_grade('SYNTHETIC BBB+ (Stable)')` -> `('BBB+', 7, False)`
  - `_parse_rating_grade('CRISIL BBB- (Negative Watch)')` -> `('BBB-', 9, True)`
  - `_parse_rating_grade('ICRA BBB-')` -> `('BBB-', 9, False)`

### 8. All 8 Policy Rules Remain `PROVISIONAL` and `PC-02` Remains `FAIL` — **PASS**
- `tracenote.db` `policy_rules`: all `8` rules (`PC-01`, `PC-02`, `PC-03`, `PC-04`, `PC-05`, `PC-06`, `PC-07`, `PC-08_10`) retain `verified = 0` and `clause_ref = 'PENDING_DAY_1_POLICY_VERIFICATION'`.
- `IPO_Working` `07_Policy_Compliance` and `IC_Note` Section 9: every rule shows `PROVISIONAL (UNVERIFIED)` / `PROVISIONAL`.
- `PC-02` evaluates `1100` Cr `< >= INR 2000.00 Cr` (Headroom `-900.00 Cr`), Verdict **`FAIL`**, driving [`manifest.json`](backend/storage/exports/deal-a9f4e40568/exp-ef0af45431/manifest.json) `has_unverified_clauses = true` and `clearance_status = "BLOCKED_POLICY_FAIL"`.

### 9. Previous Export `exp-caaeff3bdf` Remains Unchanged — **PASS**
- [`exp-caaeff3bdf`](backend/storage/exports/deal-a9f4e40568/exp-caaeff3bdf/) preserves all **`15` original files** (`export_run_id = "exp-caaeff3bdf"`, `generated_at = "2026-12-08T18:09:50.893984Z"`), verified untouched by size and SHA-256 prefix:
  - `IPO_Working_deal-a9f4e40568_v2_0.xlsx`: `30,899` bytes (`dc3cef204619`)
  - `IC_Note_deal-a9f4e40568_v2_0.docx`: `46,147` bytes (`16fdb12d1174`)
  - `IC_Note_deal-a9f4e40568_v2_0.pdf`: `332,185` bytes (`9b202506c174`)
  - `Exception_Report_deal-a9f4e40568.xlsx`: `8,091` bytes (`f5e3f343fe4f`)
  - `Exception_Report_deal-a9f4e40568.pdf`: `17,735` bytes (`840428b881be`)
  - `Audit_Trail_deal-a9f4e40568.csv`: `10,194` bytes (`98a219cc301a`)
  - `Audit_Trail_deal-a9f4e40568.json`: `18,456` bytes (`b88606bc6808`)
  - `manifest.json`: `8,588` bytes (`b82387903b46`) + `ic_note_preview_p1.png`–`p7.png` (`7` PNG files).
