# Bugs and decisions

**14 Dec 2026 · `2b2a28f`** · [Current results and policy rules](PROGRESS.md) · [Evaluation](EVAL_SCORECARD.md)

A missing prediction never removes a field from scoring. Exclusions require recorded review evidence. Exchange navigation labels and order limits cannot establish actual subscription demand. Printed net gearing cannot stand in for gross debt-to-equity.

## Historical snapshot

13 Dec 2026 · `eca53eb` / `0de8d6d` · [Results](EVAL_SCORECARD.md) · [Run excerpts](OUTPUT_SNAPSHOTS.md)

## Open defects and risks

Severity reflects impact on a real review. High blocks use with sensitive or decision-critical inputs. Medium affects evidence quality or coverage.

| Severity | Finding and evidence | Exact implementation path |
|---|---|---|
| Low | Ratings from two agencies with different long-term grades, or a note giving both the old and new grade ("upgraded from"), are held for a person. Deliberate: nothing in the text safely says which one governs. | `backend/app/services/rating_text.py` |
| High | Reviewer actions now require a server-verified bearer token. General analyst access and viewer masking still need deployment-level controls before use with sensitive inputs. | `backend/app/api/reviewer.py`, `backend/app/api/routes/phase3.py` |
| Medium | IC Note section records carry calculated facts (F3) but Section 1 still has an empty sources array, and no per-section reviewer sign-off exists (status stays `DRAFT`). | `backend/app/services/docx_note_exporter.py` (`_record_section`) |
| Medium | All 72 fields are flagged mandatory, including 19 noncritical ones. All 29 missing fields entered the mandatory category. Confirm the required set before scoring accuracy. | `backend/app/services/extractor.py`, `backend/app/configs/field_catalog.yaml` |
| Medium | Scanned tables lack the word geometry used for wrapped headers. Multi-line OCR headers and multi-row Objects tables remain coverage gaps. | `backend/app/services/restated_table_parser.py`, `backend/app/services/extractor.py` |
| Medium | Separate issuer, annual and overall checks use one existing exposure value. Confirm distinct utilization bases and instrument scope before relying on headroom. | `backend/app/services/policy_engine.py`, `backend/app/db/models.py` |
| Low | Where a filing prints no "Net worth" line, net worth is still read from "Total Equity", which includes non-controlling interest. Where both are printed and differ, the "Net worth" line is used (fixed 25 Dec). | `backend/app/services/conflict_detector.py` (`drop_equity_for_net_worth`) |
| Medium | Peer metrics stay missing-critical when the RHP states there are no listed peers, and `pure_ofs_na_flag` stays missing-critical for a mixed offer. Both should get a cited "not applicable" rule in `applicability.py` (anchor, OFS and issue-rating rules exist since 20 Dec). | `backend/app/services/filing_terms.py`, `backend/app/services/conflict_detector.py` |
| Medium | RHP narrative patterns (promoters, sector, registered office, objects, litigation, auditor, subsidiaries, contingent liabilities) are tuned to one layout and missed Atomberg's wording. | `backend/app/services/filing_terms.py` |
| Medium | Restated statements of issuers without subsidiaries rarely say "standalone", so the basis stays `NOT_APPLICABLE` and revenue growth is blocked. Decide whether a cited "no subsidiary" sentence may set STANDALONE (see `docs/REVIEW_QUESTIONS.md` Q-D1). | `backend/app/services/restated_table_parser.py`, `backend/app/services/financial_engine.py` |
| Low | An issuer rating and a bank facility rating in one document are a scope conflict, even with the same grade, so PC-01 goes to a reviewer. A dated rating without a "Rating History" heading counts as current. Deliberate: nothing in the text safely settles either. | `backend/app/services/conflict_detector.py` (`rating_disputes`) |
| Low | A comparison table whose issuer column is headed by a short name or abbreviation gives no figures, because the name does not match the issuer's legal name. Deliberate. | `backend/app/services/restated_table_parser.py` (`is_issuer_heading`) |
| Medium | Self-reconciled EPS divides by the current share count, not weighted bonus-adjusted shares (Govindah FY25: ₹7.12 against ₹8.07). | `backend/app/services/financial_engine.py` |
| Medium | Table ownership is read from captions on the same page. A subsidiary or segment table that continues on a new page without its caption, or whose caption uses unfamiliar wording, can still be read as the issuer's. The restated statement outranks it when both are read, and unsettled differences are held. | `backend/app/services/restated_table_parser.py` (`table_scopes`) |
| Medium | Citations for Atomberg and Govindah prospectuses point at PDFs rebuilt from pasted text, not the filed PDFs. The page text re-checks pass, but printed-page labels and table geometry are the rebuild's, and one Atomberg page (451) only parses safely because of the misaligned-header guard. Re-run on the filed PDFs before relying on page numbers. | `GOVINDAH_RUN_REPORT.md` §4 |
| Low | `NOT_APPLICABLE` rows raise no exception, so a reviewer confirms them from the field list, not the exception queue. An override still works on them. | `backend/app/services/extractor.py` |
| Low | No `PROSPECTUS` doc type: a final Prospectus is uploaded as `RHP`. SME objects table, face value, registered office and peer table are not matched. | `backend/app/services/document_classifier.py`, `backend/app/services/filing_terms.py` |
| Low | The scorecard labels successful ad extraction RapidOCR on Python 3.12 without checking the actual engine. The label can become stale after configuration changes. | `backend/scripts/run_phase5_evaluation.py` |

## General layout readers (26 Dec 2026)

The readers follow the layouts of filed offer documents. Nothing in the code names an issuer.

- **Document type** (`document_classifier.py`): decided by a document's own title and layout, not the first keyword. Internal markers are tested first, so an exposure note that quotes a rating stays internal. Text that matches no layout still falls back to the old keywords, where "exposure" and "policy" stay restricted.
- **Lost digits** (`ocr_grid.py`, `pdf_parser.py`): a page is read again by OCR only when its text kept separators but lost the digits (",,", "-Dec- ::"). Both readings are kept. If OCR is off or unavailable, a warning names the pages.
- **Rows from OCR boxes**: wrapped names are joined to figures only when the whole table fits one alignment (beside the middle or beside the last line). Otherwise no table is produced. Rebuilt lines start with `[ocr-grid]` and are hidden from the label readers.
- **Offer documents** (`filing_layouts.py`): cover, definitions, EPS / RoNW / NAV by year end, peers by column heading across a page break, numbered objects, contingent total when its rows add up. "[●]" is never a number.
- **Price advertisement**: words are matched without spaces. Shares are accepted only if shares x cap price gives the printed amount and the parts add up. A cap above 120% of the floor is rejected, because OCR can read "₹700" as "3700".
- **General corporate purposes** is stored as printed, with what it is a share of ("not exceed 25% of the Gross Proceeds"). It is a ceiling, not the planned share.
- **Accounting basis**: a table that does not repeat its basis takes it from the prospectus only when at least three different restated statements carry their own title on one basis and no restated statement on the other basis is mentioned ("standalone", "stand-alone" and "stand alone" count alike). References in running text do not count. The row says so. A different unlabelled figure in another document still raises a conflict.
- **Internal headings**: a document whose opening is stamped confidential, internal or restricted, or titled as an internal memo or note, is restricted whatever public wording it quotes later. The stamp may follow a bank name or address, on the same line or a later one. A filing may discuss confidentiality. A public letter stamped "Confidential" is therefore also kept local until a person sets its type. Word patterns cannot cover every internal document: before any external model is switched on, a person should confirm each file as public (not built; external models are off by default).
- **OCR rows**: if a wrapped name could belong to either of two rows, the whole rebuilt table is dropped. The plain OCR text stays.
- **First-time-adoption notes** ("previous GAAP / adjustments / Ind AS" columns) are not read as years. This removed false net worth and cash flow conflicts.
- **Printed unit** of crore fields now follows the figure ("2,500.00" million was shown as 2,500 crore; the crore value itself was right).

Still open: Hindi advertisements, narrative fields (sector, products, litigation), ROCE/OCF for issuers that print them only in the business chapter, and OCR names without spaces ("BETAMUTUALFUND").

## Fixed in the review round on the Govindah re-run (20 Dec 2026)

- **Not applicable, cited (new `backend/app/services/applicability.py`).** A field becomes `NOT_APPLICABLE` only when a tier-1 offer document states or arithmetically implies it cannot exist. The row keeps the page and quote, has no value (never zero) and raises no missing-field exception:
  - OFS fields when the cited offer type is a fresh issue only;
  - all anchor-book fields when the document says there is no anchor portion, or when its stated maximum anchor share of the QIB portion (valued as printed) is below the minimum anchor bid it defines;
  - the new non-mandatory `issue_credit_rating` field when the document says no rating is required for an equity-only issue. `credit_rating_grade` (issuer, PC-01) is never touched.
- **Completeness:** `applicable_catalog_fields` and `not_applicable_fields` added to the run summary; `populated_pct` now uses the applicable denominator. Coverage report counts `PROVISIONAL` separately from `UNCITED`.
- **Tier-5 values provisional:** a value whose best source is a `PUBLIC_SNAPSHOT` is `NEEDS_REVIEW` with an exception that names the snapshot and asks for exchange bid details.
- **Traceability:** each not-applicable basis quote is re-checked on its page (`NOT_APPLICABLE_BASIS` rows).
- **Bug I introduced in c2dff89:** `pure_ofs_na_flag` stored "NA" for a fresh issue, reading as pure OFS; now "Fresh Issue".
- **False value:** issuer name read as "Scrip Code | Symbol | ISIN No." from a BSE notice table header; names must contain Limited/Ltd.
- **False value:** cash and equivalents "3" from "Accounting Standard 3"; numbered standards, sections, notes and annexures are stripped before an amount is parsed.
- **False value (pre-existing):** Atomberg revenue 7,969.76 (FY24) labelled six months to Sep 2026 on a page whose bare-year header row was not under the columns; columns that do not receive their own bare year, or whose header carries two different years, are no longer read.
- **Missed on SME exchange pages:** BSE issue page lot read only when minimum bid equalled one lot; SME minimum bid is two lots. Price band without a rupee sign, "Issue Size – No. of Shares" and face value now read.
- **Missed in drafts:** cover offer-type row with "upto" and "₹ [●] lakhs"; summary statements headed "As at March 31st" over bare years; ordinal day suffixes.
- **UI:** field table shows "Not applicable to this offer (cited)" instead of `[DATA UNAVAILABLE]`; domain counts and the coverage card exclude not-applicable fields; `NOT_APPLICABLE` added to the status filter; Number-Lock and workbook show `[NOT APPLICABLE]`.

## Fixed in the Govindah (SME) real-filing run (20 Dec 2026)

Found by running the pipeline on the Govindah Nutrition BSE SME filings ([report](../GOVINDAH_RUN_REPORT.md)). Regressions are in `backend/tests/test_sme_prospectus_regressions.py` (synthetic values).

- `filing_terms.py`:
  - SME cover, Definitions and "The Issue" wording is read: price band, lot, fresh and total issue shares, fresh amount in lakhs (converted to crore), no-OFS flag, bid dates, segment, BRLM, registrar, pre- and post-issue shares, promoters, subsidiaries and sector.
  - The programme dates accept "On or before" and "Stock Exchange" (singular).
  - OCR'd corrigendum text is read.
  - A tier-5 news snapshot is read for price band, lot, dates and subscription.
- `extractor.py`: those full-sentence cover terms are exempt from chapter scoping.
- `restated_table_parser.py`:
  - Periods printed as `30-06-2026`, `31.03.2025`, `Jun-26` and "March 31,2025" are recognised, and fused multi-date header cells are split.
  - Serial numbers and note letters around captions are removed before mapping.
  - The page unit falls back to the single unit every caption on the page agrees on.
  - Peer footnotes no longer set the issuer's basis.
- `conflict_detector.py`: dates compare as calendar dates ("December 16, 2026" = "Dec 16, 2026").
- `financial_engine.py`: the revenue-growth block says "basis not stated" instead of "mismatch (NOT_APPLICABLE vs NOT_APPLICABLE)".

## Fixed in the Atomberg real-filing run (20 Dec 2026)

Found by running the pipeline on public Atomberg filings ([report](../ATOMBERG_RUN_REPORT.md)). Regressions are in `backend/tests/test_real_layout_regressions.py` (synthetic values).

- `restated_table_parser.py`:
  - Spanning headers over bare years ("As at September 30, | As at March 31," over "2026 2025 2026 2025 2024") no longer label interim columns as fiscal years. Before the fix, Sep-2025 revenue was stored as FY25.
  - "As of" and "Six month period ended / Financial Year" headers are parsed.
  - "Total equity and liabilities" is no longer net worth.
- `extractor.py`:
  - The anchor allocation table is followed across pages by serial number up to its Total row. Mutual-fund and insurer sub-tables are not read as allocations. Before the fix, 12 of 53 rows were captured.
- `filing_terms.py`:
  - Anchor-letter wording without "in aggregate" or "the" is matched.
  - The mutual-fund scheme count is captured.
  - The exchange anchor notice is read.
  - BSE lot size and segment are read.
  - Demand-schedule multiples are accepted only if within 0.01 of bid ÷ offered.
  - The mixed-offer cover table is read: issue mode, OFS shares and fresh-issue amount. Fresh-issue shares are never inferred.
  - Pre-offer shares are read.
- `pdf_parser.py`: a bare number that repeats on the page is not a page label (it was "127", the anchor price). "PGIM" is no longer read as page "IM".
- `conflict_detector.py`: when documents agree, the lower-ranked readings are kept as corroborating references instead of being dropped.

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
- `backend/app/services/scenario_service.py` versions bids. Every blocker applies to every approval; the earlier acknowledgement exemption was removed on 25 Dec 2026. The reviewer is authenticated by token. The preparer's name is free text, so separation of duties is disclosed and not enforced.
- `backend/app/services/office_bridge.py` supports headless LibreOffice on Linux (`OFFICE_BACKEND=libreoffice`) and `pywin32` Microsoft Office COM on Windows (`OFFICE_BACKEND=auto` -> `"com"`). Linux LibreOffice parity verifies Excel formulas and PDF conversion, but does not exercise Windows Excel `CalculateFullRebuild` or Word COM TOC/bookmark synchronization (verified only on Windows with Office installed).
- `backend/app/services/financial_engine.py` keeps math deterministic and filters by basis. Spreadsheet parity detects formula divergence but cannot validate a shared incorrect assumption.
- `backend/app/db/database.py` uses SQLite WAL and `backend/app/config.py` defaults to `auditor.db` under `STORAGE_ROOT` while automatically preserving an existing `tracenote.db` when `auditor.db` is absent. Local files and database rows must be retained together for evidence links to work.
- `backend/app/services/insight_service.py` computes the binding-constraint ticket (PC-05/06/08/09/10) and the "Why this number?" lineage deterministically, with no LLM. The binding-constraint result is always labelled provisional: it excludes subscription checks. PC-09 counts only while a current allotment-basis annual review exists.
- UI palette (`frontend/src/index.css`) follows the written AU token values only. The brand reference image `docs/design/au-brand-reference.jpg` was never supplied; no AU logo or wordmark is used.
- Deferred Phase 4 items: role workspaces, "Break it" judge mode, DOCX click-to-source links with evidence appendix, a live rubric scorecard in the UI (only the offline synthetic L1-L6 scorecard in `backend/scripts/run_phase5_evaluation.py` exists), command bar.

## Data observations

**No Tonbo document quirks have been verified.** Only the problem statement, design proposal and an incomplete benchmark are available for context. The real RHP, ads, anchor data, policy, exposure source and bank templates remain outstanding.

The synthetic ad says ₹220 and the exchange notice ₹225. A logged override selects ₹220. The September exposure snapshot predates the October appraisal. Negative numbers in parentheses, stub periods and dual accounting bases belong to the separate test fixture. None of these observations should be attributed to Tonbo.

**Atomberg (public filings, 20 Dec 2026):**
- Restated losses in FY24, FY25 and FY26, so PC-03 FAIL is genuine. H1 FY27 PAT of 158.96 rests on +930.42 of exceptional income, which EBITDA of 902.08 includes.
- The RHP computes RoNW as total PAT over owners' net worth, which mixes bases.
- Page cross-references for Objects (181/182) and Basis for Offer Price (195/196) are inconsistent.
- The total offer (104,697,909 shares) is only derivable as anchor plus the BSE issue size, which is about ₹1,329.7 crore at ₹127. It would fail PC-02 if a reviewer enters it.
- The ₹9 employee discount is inferred (₹40 million ÷ 338,983), not read from a document.

### Govindah Nutrition (SME, Dec 2026) observations

The full list, with page numbers, is in [Govindah run report](../GOVINDAH_RUN_REPORT.md) §3. The main ones:
- **RoNW.** Printed figures use average net worth; the issuer's own Definitions and Annexure ZD say year-end (37.58% against 31.80% for FY26).
- **EBITDA.** The KPI figure adds back interest only (2,087.46). Definitions and CareEdge add back all finance cost (2,223.06), and CareEdge prints 2,223.06 as Q1 EBITDA.
- **EPS.** Restated FY24 and FY25 EPS are not bonus-adjusted.
- **Peer P/E.** The "average" (44.53) is the midpoint of high and low; the mean is 35.07.
- **Working-capital object.** Projected FY27 working capital is below the current level, so the ₹3,300 lakh object reads as replacing bank lines.
- **D2C revenue.** It equals sales to the promoter's LLP.
- **Disclosure errors:**
  - two different ISINs;
  - litigation materiality threshold mis-stated;
  - Section 454 adjudications not shown under regulatory actions.
