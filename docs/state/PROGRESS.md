# AUditor project status

For presentations, use the [finale release entry](#finale-release-28-december-2026) and [presenter guide](../../demo/PRESENTER_GUIDE.md). Entries below are dated snapshots.

**14 Dec 2026 · tested revision `2b2a28f`** · [Evaluation](EVAL_SCORECARD.md) · [Policy configuration](../../backend/app/configs/policy_rules.yaml)

The backend passed **126/126 tests** with `pytest -q` on Linux with LibreOffice. The offline run covered nine documents and 604 pages. Python and Excel agreed on **31/31 checks**. The local review matched **59/59 eligible mandatory fields**. Raw mandatory coverage was **59/72**. The [scorecard](EVAL_SCORECARD.md) explains the exclusions.

The note and workbook preserve page citations for individual risks and litigation entries. Four subscription multiples and peer EV/EBITDA remain `[DATA UNAVAILABLE]`. Gross debt-to-equity is calculated from borrowings and net worth. The policy gate remains blocked pending review.

## Current behavior

- The 89-field catalog includes optional fields. Extraction keeps fiscal periods, accounting bases and share denominators separate. Missing annual amounts remain blank. Offer totals show gross and employee-adjusted amounts.
- Mainboard rules PC-01 through PC-08 and PC-10 have reviewed clause references. PC-01 requires an issuer rating. PC-04 needs eligible float after exclusions. PC-08 and PC-10 evaluate subscriptions against prior audited net worth. PC-07 remains a post-listing condition before acquisition.
- The SME configuration uses two profitable years, a two-year track record, at least 20% eligible float, ownership below 5% and 1.5% single and aggregate subscription limits. Legal checks, default history, conflicts and approvals still need human evidence.
- PC-09 stays in manual review until an annual envelope is documented. Missing exposure balances remain unknown. Approval remains blocked if a pre-committee check requires review.

## Remaining work

Confirm the mandatory catalog and validate the local results against independent annotations before reporting benchmark accuracy. Keep source documents, raw outputs and comparison reports outside Git.

## Pre-freeze overhaul (16 Dec 2026, branch `fix/pre-freeze-overhaul`)

Verified on Linux with LibreOffice, offline (`LLM_PROVIDER=offline`), 16 Dec 2026:

- Backend `pytest -q`: **159 passed**. Frontend: `npx tsc --noEmit`, `npm run build` and `npm test` (`tests/case-read-only.test.mjs`, 2 tests) pass.
- Real nine-document Tonbo reconciliation (604 pages, fresh ingest, run separately on `main` `83f04b1` and this branch, same scripts, outside Git):

| Check | `main` | Branch |
|---|---|---|
| Eligible mandatory fields matching review | 59/59 | **59/59** |
| Python–Excel parity (LibreOffice) | 31/31, 0 formula errors | **31/31, 0 formula errors** |
| Number-Lock | passed, 0 unbound literals | passed, 0 unbound literals |
| Field rows | 249 (18 same-value rows without accounting basis) | 231 canonical rows; all 18 secondary readings kept as corroborating references (document, page, quote, basis), 27 references in total including 9 further pages `main` discarded; also listed in workbook `08_Lineage_&_Sources` column I (18 rows, 27 lines, no formulas) |
| `debt_to_equity` | missing critical | `DERIVED`, no open missing-field exception |
| Open exceptions (DB / workbook / IC Note critical) | 13 / 13 / 5 | 13 / 13 / 5; extraction event keeps 14 raised, appended `EXTRACTION_EXCEPTIONS_RECOUNTED` records 14 raised / 13 open / 5 critical, also for direct script callers |
| IC Note contents page | empty | 10/10 entries point at the real heading page |
| IC Note previews | 10 of 11 pages | 11 of 11 pages |
| Raw codes in IC Note PDF | gate, verdict, stage and unit codes | none except a source file name and one document type in an exception detail |
| PC-09 | manual review | manual review (unchanged) |

- Fixes: policy gate no longer reports ready with zero evaluated checks (`NOT_EVALUATED`); derived ratios get status `DERIVED`; extraction audit counts reflect the post-recalculation state; IC Note contents page populated under LibreOffice, all pages previewed, table rows never split across pages, readable units (INR 852.18 Cr); audit reasons name the actual Office engine; reviewer token verification (`GET /api/reviewer/session`); UTC timestamps shown in IST; refresh-safe hash routing; read-only locks the whole upload form and the scenario submit button.

## Phase 1 review fixes (17 Dec 2026, branch `fix/pre-freeze-overhaul`)

Verified on Linux with LibreOffice, offline, 17 Dec 2026: backend `pytest -q` **166 passed**; frontend `npx tsc --noEmit`, `vite build` and `npm test` (**4 tests**) pass. Synthetic end-to-end smoke (demo case, throwaway storage): parity 20/20 with 0 formula errors, Number-Lock passed, DOCX/PDF sync passed, PC-09 manual review. The real nine-document reconciliation was **not** re-run for this round (supplied files are used only with permission); no extractor, parser or workbook formula code changed.

- **F1** Missing mandatory data stays an approval blocker after every exception is acknowledged (smoke: 31 acknowledged, gate still blocked, "Mandatory data missing for 12 critical field(s) … 12 accepted by a reviewer as disclosed gaps"). `RESOLVED` on a still-empty field returns 400.
- **F2** Every `POST /evaluate` appends `POLICY_RE_EVALUATED` with the strict setting and verdicts before and after.
- **F6** Strict clause mode is stored per case (`deals.policy_strict_mode`); export, scenario creation and approval, reassessment and exception resolution evaluate with it. Before the fix these paths silently ran non-strict.
- **F4** Export freshness fails closed: any later event marks the pack outdated unless `app/services/audit_actions.py` lists it as unable to change pack content.
- **F3** IC Note section records hold the calculated figures each section cites (value, unit, formula, workbook cell, input lineage); `GET /api/cases/{id}/exports/ic-note/sections` returns them with the stored `DRAFT` status and the latest scenario's real approval fields.
- Review drill-down history uses the router's exact case hash (bare `#/case/<id>` URLs broke Back).
- **F5** Reproduced: concurrent recounts of one run raised `UNIQUE constraint failed: audit_events.event_id`. Fixed with `INSERT … ON CONFLICT DO NOTHING` for that event only.

## Historical synthetic baseline

The following section records the earlier synthetic evaluation and its original action items.

**13 Dec 2026 UTC** · branch `isourxbh/auditor-proposal-fixes` · base `eca53eba2fc8b9338201797a07be59edb5a4dd89` + `0de8d6d` (`PUBLIC_DEMO_MODE`) · [PR #2](https://github.com/debugat2am/auditor/pull/2)

The branch includes the merged PR #1. These results describe this checkout, not the deployed site. All financial evidence is synthetic. The reference deal remains **BLOCKED_POLICY_FAIL**.

[Architecture](ARCHITECTURE_ACTUAL.md) · [Evaluation](EVAL_SCORECARD.md) · [Defects and decisions](BUGS_AND_DECISIONS.md) · [Outputs](OUTPUT_SNAPSHOTS.md)

### Gates

Gate definitions follow proposal §10. The [timeline transcription](../context/timeline.svg) shows Phase 4 on 10–20 Dec. Virtual presentations are scheduled for 22 Dec for shortlisted teams.

| Gate | Status | Evidence and remaining requirement |
|---|---|---|
| G1 · Thin end-to-end · 15 Dec | Partial | Synthetic intake through export works. Daily Golden regression and real issuer coverage have no run history here. |
| G2 · Freeze · 18 Dec | Open | Coverage and parity run. No verified freeze or clean Tonbo run. Synthetic deal still has 12 open critical exceptions. |
| G3 · Verification · 19 Dec | Blocked | Tests include SME and six-step demo workflows. Real L1–L6, token costs and timed baseline are absent. |

### Implementation

Done means exercised for the stated synthetic scope. Partial means a concrete gap remains. Mocked denotes a test double. Todo denotes no working implementation.

| Module | Status | Working behavior and boundary |
|---|---|---|
| M1 intake | Done | Upload, SHA-256 deduplication, version links, confidentiality tags and local page assets |
| M2 parsing | Partial | Digital text, table geometry and scan rendering. Wrapped OCR headers remain limited. |
| M3 indexing and OCR | Partial | Outline and heading index, crops, local retry. Real newspaper scans untested. |
| M4 extraction | Partial | 72-field catalog, deterministic extraction, citation checks. Live Gemini untested. |
| M5 reconciliation | Done | Field routing, conflict detection and reviewed cap-price override |
| M6 calculations | Partial | Decimal metrics, basis guards and reconciliation. Independent bank parity absent. |
| M7 policy and scenarios | Partial | Ten provisional checks, scenario forks and binding limits. Clause verification outstanding. |
| M8 exceptions | Partial | Six report categories. This run exercised three. Mandatory labeling needs review. |
| M9 exports | Partial | XLSX, DOCX/PDF, exceptions and audit exports generated. Bank templates unavailable. |
| M10 review | Partial | Overrides, comments, audit and approval checks. Per-reviewer credentials enforced, viewer masking outstanding (`PUBLIC_DEMO_MODE=true` separately locks public deployments to read-only synthetic access). |
| Public demo mode (`0de8d6d`) | Done | Server-side `403` write guard (`PublicDemoWriteGuard`), synthetic-only case scoping (`404`), redacted `/api/health`, disabled OpenAPI docs, `scripts/seed_public_demo.py`, and read-only UI mode. |
| UI workbench | Partial | AU-inspired palette, single sidebar navigation, shape-coded status pills, human enum labels, real workflow state, deal-status hero, lineage drawer and binding-constraint card (before/after shots in `docs/screenshots/`). React production build passed. Dashboard, intake, extraction, financials, policy, scenarios, exports and audit views exist. No fresh browser acceptance run. |
| UI Vision success path | Mocked | Test adapter supplies transcription. Offline requests report unavailable configuration. |
| Real Tonbo benchmark | Todo | Only an incomplete annotation scaffold and schema are present. |

### Latest checks

- Linux, Python 3.12.14, `backend/.venv`. From `backend/` run `.venv/bin/python -m pytest -q`. **59 passed** in 255.05 seconds, zero failed or skipped (pre-`0de8d6d` headless LibreOffice run; Word COM TOC/bookmark sync is not available on Linux).
- Windows, Python 3.13.3 venv (`0de8d6d`): `.venv\Scripts\python.exe -m pytest tests/test_public_demo_mode.py -q` -> **50 passed** in `12.54s` (`109` tests collected across `11` files); pre-`0de8d6d` `eca53eb` full suite passed `59/59` in `231.14s` with Windows Office COM (`com` backend).
- From `frontend/` run `npm run build`. TypeScript and Vite passed with 1,593 modules transformed.
- From `backend/` run `.venv/bin/python scripts/run_phase5_evaluation.py` and `.venv/bin/python scripts/measure_rhp_extraction.py --json`. Both completed (Linux LibreOffice: `50.14s`; Windows COM: `56.55s` in-memory `run_synthetic_scorecard()`). Results use different synthetic fixtures.
- For snapshots retain the scorecard's temporary directory until excerpts are captured. Read `phase5_eval.db` and `storage/exports/<deal>/<run>/` from that same run. Never check in a real deal database or restricted source.

### Next 24 hours

1. Confirm authorized access to the RHP, ads, anchor files, bank templates and redacted inputs. Keep confidential files outside Git.
2. Agree the mandatory-field denominator and compare cited values with verified golden annotations when available. Preserve missing vs zero.
3. Test Vision with real public ad crops after authorization. Missing and full-page crops now trigger audited refusals.
4. Rehearse the correction and blocked-approval flow in the browser. Record a comparable manual baseline for productivity.

### Reference materials

UC2 problem statement · Phase 3 submission · [Timeline, redrawn from the supplied image](../context/timeline.svg)

## 20 Dec 2026 · local submission review

[Submission review](../SUBMISSION_REVIEW.md) records the evidence for Tonbo and the absence of verified Atomberg or Govindah runs. On top of `main` at `2fc8909`, the local dashboard patch disables an unseeded public demo and separates launch errors from API health. Five frontend tests, the production build and 33 targeted backend tests passed. Chromium checks covered 390 and 1440 pixel widths with simulated public mode. Production was not changed.

### Submission patch validation

The scenario form now defaults to unknown movement. Confirm nil explicitly or supply a signed amount in crore. The API rejects ambiguous movement such as `3%`, which previously created a scenario. Audit events retain the prior status before supersession and the movement amount. Validation errors show the message without echoing the rejected request. Local checks passed for 9 scenario tests, 6 frontend tests and the production build. See [submission review](../SUBMISSION_REVIEW.md).

## 20 Dec 2026 · judging-evidence panels (branch `claude/admiring-gates-n2ncvq`)

New on the Audit Trail page, all read from stored data with no LLM:

- **Correction walkthrough** (`GET /api/cases/{id}/walkthrough`): five fixed stages (sources disagree, reviewer decision, recalculation, regeneration, approval gate). Each shows its stored records or "Not recorded yet". Recalculation is shown with the decision because `apply_field_override` recomputes in the same transaction. The gate and its blockers are computed live. Works on the read-only public demo.
- **Extraction coverage** (`GET /api/cases/{id}/extraction-coverage`): mandatory fields split into cited, reviewer-set, conflict, uncited, not applicable and missing, with every gap listed. Labelled coverage, not accuracy.
- **Time and effort ledger** (`GET /api/cases/{id}/effort-ledger`, `POST …/effort-ledger/baseline`, reviewer token): paired manual and tool-assisted timings stored as `MANUAL_BASELINE_RECORDED` audit events. A time-saved figure appears only when both sides exist, graded TIMED or ESTIMATE. Demo-seeder and system events are excluded from reviewer activity. **No real timing has been recorded:** the productivity criterion still has no evidence until a team member times both workflows.

Browser walk (Chromium, 1440 px, local build): every sidebar view opened with no page errors; reviewer sign-in, conflict override, pack generation (7 files, integrity checks passed), blocked approval (expected HTTP 409 with blockers listed) and timing entry all worked. Raw backend codes removed from exception details, audit notes, the override unit list and the financial period column. Checks: backend 171 passed, frontend 6 passed, production build passed.

- **Independent citation re-check** (`GET /api/cases/{id}/traceability-audit`): re-reads the page text stored at ingestion and re-verifies the quote and value of every value the IC Note can use, ignoring stored citation flags; reviewer-set values need a reviewer and a reason; a metric passes only if all its inputs pass. Synthetic demo: 55/55 values and 13/13 computable metrics pass. A test tampers with a stored value and confirms the re-check fails it. Backend 172 passed.

## 20 Dec 2026 · Atomberg real-filing run (branch `claude/sleepy-mayer-xx3hcm`)

The pipeline was run end to end on the public Atomberg Technologies filings in a temporary database with offline LLM. The filings were the BSE issue page, the BSE demand schedule, exchange notice 20261210-57, the anchor intimation letter, and the RHP. The RHP was rebuilt from text because the original PDF was not supplied. Full write-up: [Atomberg run report](../ATOMBERG_RUN_REPORT.md).

- **Extracted field rows:** 40 before fixes, 166 after. **Missing critical:** 42 before, 26 after. **Anchor rows:** 12/53 before, 53/53 after, with a sum equal to the letter's total. **Independent citation re-check:** 166/166 values and 7/7 metrics pass. No source conflicts.
- **Fixed:**
  - interim columns labelled as fiscal years under spanning headers
  - "As of" and "Six month period ended / Financial Year" headers
  - "Total equity and liabilities" read as net worth
  - anchor table continuation across pages
  - anchor-letter and exchange-notice wording
  - false printed page labels ("127", "IM")
  - BSE lot size and segment
  - demand-schedule multiples, arithmetic-checked
  - mixed-offer cover table (OFS shares, fresh-issue amount, pre-offer shares)
  - agreeing documents now kept as corroboration
- **Cross-document reconciliation:** anchor 60.00% of QIB; QIB/NII/RII split 75/15/10; demand-schedule rows; price band, lot, dates and intermediaries. All reconcile.
- **Open:**
  - the net-worth definition decision (Total Equity including NCI against the RHP's owners' net worth; RoNW −79.98% against the printed (67.05%))
  - peer metrics and `pure_ofs_na_flag` should be "not applicable" rather than missing-critical when the RHP says so or the offer is mixed
  - RHP narrative patterns for promoters, sector, objects, litigation and auditor do not match this layout
  - re-run on the original RHP PDF
- **Checks:** backend 182 passed (10 new synthetic-layout regressions in `backend/tests/test_real_layout_regressions.py`). Frontend unchanged.

## 20 Dec 2026 · Govindah Nutrition real-filing run (SME; branch `claude/sleepy-mayer-xx3hcm`)

The pipeline was run end to end on the Govindah Nutrition BSE SME filings in a temporary database with offline LLM:
- the Prospectus (pasted text, rebuilt as a PDF);
- the Business Standard RHP corrigendum (OCR'd newspaper pages);
- a Chittorgarh allotment-day article (tier 5).

Full write-up: [Govindah run report](../GOVINDAH_RUN_REPORT.md). Questions for an outside reviewer: [review questions](../REVIEW_QUESTIONS.md).

- **Catalog fields populated:** 6 before fixes, 36 after (of 89). **Values:** 16 before, 66 after. **Missing critical:** 47 before, 25 after.
- **Citation re-check:** 66/66 values and 21/21 metrics pass. **Conflicts:** 2 false ones before the fixes, 0 after.
- **Fixed:**
  - SME offer-document wording;
  - cover and Definitions terms exempt from chapter scoping;
  - dd-mm-yyyy, `Jun-26` and "March 31,2025" period headers;
  - serial-numbered captions;
  - unit caption lower on the page;
  - peer footnote setting the issuer's basis;
  - dates compared as dates;
  - news-snapshot terms;
  - clearer message when the accounting basis is not stated.
- **Correction:** the 16-page newspaper file set aside in the Atomberg run (first page: a Niyogin letter) is the Govindah corrigendum.
- **Open:**
  - "not applicable" handling for anchor, rating and OFS fields;
  - objects table and face value;
  - basis inference for issuers without subsidiaries;
  - a `PROSPECTUS` doc type;
  - weighted-share EPS reconciliation;
  - re-run on original PDFs.
- **Checks:** backend 190 passed (8 new synthetic regressions in `backend/tests/test_sme_prospectus_regressions.py`). Frontend unchanged.

## 20 Dec 2026 · Govindah review-round re-run (branch `claude/sleepy-mayer-xx3hcm`)

The outside review's decisions (see `docs/REVIEW_QUESTIONS.md`) were implemented as generic rules and the case was re-run with two new original documents: the BSE listing notice 20261217-3 (PDF) and a screenshot of the BSE issue page. The DRHP (26 Sep 2025, pasted text) was run as a separate case, since it is a superseded draft. Report: [Govindah run report §4](../GOVINDAH_RUN_REPORT.md).

| Final-document case | Baseline (c2dff89) | Now |
|---|---|---|
| Catalog fields | 89 | 90 (one optional field: `issue_credit_rating`) |
| Not applicable (cited) | 0 | 12 (8 anchor, 3 OFS, 1 issue rating) |
| Populated / applicable | 36 / 89 | 37 / 78 (47.4%) |
| Values extracted | 66 | 67 |
| Missing critical | 25 | 18 |
| Provisional (tier-5 only) | 0 | 4 subscription fields |
| False values | 1 (`pure_ofs_na_flag` = "NA") | 0 |
| Citation re-check | 66/66 values, 21/21 metrics | 79/79 rows (67 values + 12 N/A bases), 21/21 metrics |
| Backend tests | 190 | 201 |

- Atomberg re-run: no regressions; +1 value (offer shares 5,77,36,392 from the BSE issue page); a false value that c2dff89 would have produced (FY24 revenue labelled as the Sep-2026 half year, rebuilt page 451) is now blocked; 167/167 values and 9/9 metrics re-check.
- DRHP-only case: 21 fields populated, no "[●]" placeholder read as a value, anchor rule correctly not applied (QIB size is "[●]").
- PC-01..PC-10 all `MANUAL_REVIEW`; PC-08..PC-10 still lack internal bank inputs, which stay local and were not supplied.
- **Open:** original filed Prospectus PDF; BSE final bid details (to confirm the 2.18x subscription); objects table; basis inference; weighted EPS.

## Finale release (28 December 2026)

Tested offline on Linux with LibreOffice. Backend: **1,255 passed**. Frontend: 14 tests, type check and build pass. All tests use invented companies or synthetic files.

**Decisions and evidence**

- A verdict belongs to the current bid, the evidence that has been read and the correct segment. A new document or a corrected input expires an approval (`case_integrity.py`).
- PC-09 is calculated from an annual limit and its usage that a reviewer records with cited pages, for one bid version.
- Two exposure files that disagree hold every rule, metric and ticket size that uses them, until a reviewer chooses the governing file and gives a reason. A file that contradicts itself cannot be chosen (`exposure_source.py`).
- The Policy Checks page offers an empty Excel template for the bank balances (`exposure_template.py`). Balances need a date in the file itself, a sector and the unit that the row asks for. Anything else stays with a reviewer.
- An offer total that its own parts contradict is held. An addendum replaces the counts it restates. Counts of two different offers are never added up.
- Conflicting credit ratings, two EBITDA measures and years on different accounting bases are named and not merged.

**Reading filings**

- Cover, definitions, year-end tables, peer tables across pages, objects of the issue, anchor letters and price advertisements are read by layout, not by issuer (`filing_layouts.py`, `ocr_grid.py`).
- Risks, litigation, contingent liabilities, strengths, the business description and industry figures are quoted from the prospectus with their page.
- Gaps in the page numbers of a filing raise a warning.

**Committee note and workbook**

- An at-a-glance table and a decision summary open the note. Section 4 shows one column per period with its accounting basis.
- New ratios: price to book, P/E against peers, EV/EBITDA, growth and anchor concentration. A ratio is shown only when its inputs are on one basis, and the note says why another is missing (`committee_metrics.py`).

**Known limits**

- PC-08, PC-09 and PC-10 need the bank's own balances. The repository holds synthetic ones only.
- PC-06 checks that a sector is named, not that it is the issuer's sector.
- An SME case always keeps some checks in manual review.
- The preparer's name is free text, so separation of duties is disclosed and not enforced.
- Hindi advertisements and tables that continue on a new page without a caption may need a reviewer.
- The catalog has 96 fields: 53 critical and 43 non-critical. The coverage percentage counts all of them, so it is not comparable with earlier builds.
- This page gives no independent accuracy or time figure. [Measuring a first run](../../benchmarks/README.md) describes how to obtain one.
