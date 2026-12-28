# UC2 evaluation scorecard

**Historical synthetic run.** “Current” in this table refers to the dated run below. For the release, see [finale checks and limitations](PROGRESS.md#finale-release-28-december-2026). These results do not measure accuracy on an unseen filing.

**14 Dec 2026 · `2b2a28f`** · [Current results and policy rules](PROGRESS.md)

| Measure | Previous run | Current run |
|---|---:|---:|
| Backend tests passed | 118/118 | **126/126** |
| Python–Excel parity | 30/30 | **31/31** |
| Populated source fields | 64/89 | 74/89 |
| Populated critical fields | 41/53 | 47/53 |
| Populated mandatory fields | 49/72 | 59/72 |
| Eligible mandatory fields matching local review | 49/59 (83.05%) | **59/59 (100%)** |

The same local review covered both runs. Each field counted once, including multi-period series. The review checked expected values or text excerpts, periods and page citations. Of 72 provisional mandatory fields, nine were absent, three did not apply and one was calculated only. No unsupported predictions appeared for those 13 fields.

This is a provisional result for one nine-document bundle. Independent labels are still needed for benchmark accuracy. Formula parity does not clear the policy gate.

## Historical snapshot

13 Dec 2026 · `eca53eb` · UC2 page 4 · [Evidence](OUTPUT_SNAPSHOTS.md)

Synthetic Benchmark Aero Ltd, extraction `run-34d6686c90`, export `exp-cd8bf66456`. The offline scorecard ran in 50.14 seconds on Linux Python 3.12.14 with headless LibreOffice (recalculation and PDF conversion only; Word COM TOC/bookmark sync requires Windows Office COM, separately verified on Windows `eca53eb` in `56.55s` with `"backend": "com"`, `16/16` parity, and `10/10` headings). Commit `0de8d6d` also added `50/50` passing `PUBLIC_DEMO_MODE` tests (`backend/tests/test_public_demo_mode.py`). There is no independently labeled Tonbo set. No weighted score can be justified.

## Seven acceptance criteria

| Criterion | Weight and target | Observed result and limit |
|---|---|---|
| Extraction accuracy | 20% · ≥95% mandatory | 43/72 catalog fields populated (59.7%), 41/53 critical. Coverage only. Mandatory accuracy unmeasured. |
| Numerical accuracy | 20% · 100% | 16/16 Excel parity cells matched Python, zero formula errors. 18/18 stored metrics have OK status. No independent bank workbook comparison. |
| Source traceability | 15% · 100% material facts | 100% reported citations for populated fields. Number-Lock found zero unbound literals. No independent audit of all material facts. The citation re-check (Audit Trail) re-verifies every IC Note input against stored page text: 55/55 values, 13/13 metrics on the synthetic demo. This is still a machine check, not an independent human audit. |
| Policy compliance | 15% · all applicable limits | 10/10 rules executed. 8 pass, 1 fail, 1 manual. Zero clauses human-verified. |
| Output completeness | 10% · ≥90% standard sections | 10/10 proposed sections stored, 10/10 PDF headings matched. Missing facts remain. Bank template completeness unknown. |
| Productivity | 10% · ≥60% time saved | 50.14 s for automated setup through export. No timed manual baseline or measured reviewer time. The effort ledger (Audit Trail) now records paired manual and tool-assisted timings; none has been recorded yet. |
| Usability and auditability | 10% · correct, approve, regenerate, inspect | 1 override, 1 scenario, 14 DB audit events, 1 export. Approval blocked in this case. Separate workflow tests exercise approval and forking. No user study. |

## Missing values and formula checks

- 12 critical gaps by group: anchor shares, amount, price, names and investor allocations (5), peer names, EV/EBITDA and RoNW (3), NII and RII subscriptions (2), statutory flags and pure-OFS applicability (2). Another 17 noncritical fields are missing.
- Synthetic cap price ₹225 (exchange) vs ₹220 (ad) required a reviewer override to ₹220. The stale exposure warning remained open. Offer and post-issue share deltas both equal zero.
- Separate 45-page synthetic RHP, `scripts/measure_rhp_extraction.py --json`: 41/72 names populated, 91/91 observations cited, zero missing or wrong values in the fixture's consolidated ground-truth subset. No failing formula surfaced. Anchor and subscription inputs require other sources.
- The incomplete Tonbo benchmark cannot rank real field or formula errors. Do not count missing fixture documents as parser failures.

## Policy results

₹5 Cr scenario at ₹220. All thresholds are provisional. Clearance is `BLOCKED_POLICY_FAIL`.

| ID | Result | Evidence |
|---|---|---|
| PC-01 | PASS | Synthetic BBB+ Stable vs BBB− Stable |
| PC-02 | FAIL | ₹1,050–1,100 Cr market cap vs ₹2,000 Cr minimum |
| PC-03 | PASS | Three positive PAT years, minimum ₹21 Cr |
| PC-04 | PASS | Free float 24% vs 10% minimum |
| PC-05 | PASS | Holding 0.47% vs strict 1% ceiling |
| PC-06 | PASS | ₹17.50 Cr group utilization, ₹32.50 Cr remaining |
| PC-07 | MANUAL_REVIEW | ₹209 trigger, unverified monitoring rule |
| PC-08 | PASS | Issuer headroom ₹7.50 Cr |
| PC-09 | PASS | Annual headroom ₹82.50 Cr |
| PC-10 | PASS | Overall headroom ₹482.50 Cr |

## Open questions

IDs follow proposal Table 11.2. A provisional implementation does not resolve a bank policy question.

| ID | State | Evidence or decision needed |
|---|---|---|
| OQ-01 | Open | Rating agency mapping and issuer vs facility scope |
| OQ-02 | Open | Basic vs diluted post-issue shares |
| OQ-03 | Open | PAT currently used. Confirm profit measure. |
| OQ-04 | Open | Lock-in exclusions from free float |
| OQ-05 | Open | Bank holding perimeter and existing shares source |
| OQ-06 | Open | Group and industry taxonomy |
| OQ-07 | Open | Trigger mode and monitoring owner |
| OQ-08 | Open | Tonbo issuer details from complete RHP |
| OQ-09 | Open | Restated periods and accounting basis |
| OQ-10 | Open | Issuer KPI definitions and reported numbers |
| OQ-11 | Open | Offer, OFS and selling holders |
| OQ-12 | Open | Price sensitivity grid inputs |
| OQ-13 | Open | Compare workbook and note against bank samples |
| OQ-14 | Resolved for fixture | Synthetic SME dry run in `backend/tests/test_phase5_evaluation.py`. Real SME validation remains open. |
| OQ-15 | Open | Viewer masking and confidentiality requirements |
| OQ-16 | Open | Approved India API, local or VPC hosting |
| OQ-17 | Open | Comparable timed manual first draft |
| OQ-18 | Open | Confirm stub annualization and EPS basis |

## 20 Dec 2026 · Atomberg real-filing coverage (not accuracy)

Five public filings were used: BSE issue page, demand schedule, exchange anchor notice, anchor letter, and the RHP rebuilt from text. **Extracted rows:** 40 before fixes, 166 after. **Mandatory coverage:** 30/72. **Missing critical:** 26 of 53. **Citation re-check:** 166/166 values and 7/7 metrics. No ground truth was labelled, so this measures coverage and citation integrity, not accuracy. Backend tests: 182 passed. Details: [Atomberg run report](../ATOMBERG_RUN_REPORT.md).

## 20 Dec 2026 · Govindah Nutrition (SME) real-filing coverage (not accuracy)

Three documents were used:
- the Prospectus, rebuilt from pasted text;
- the newspaper RHP corrigendum (OCR);
- a news snapshot.

| | Before fixes | After fixes |
|---|---|---|
| Catalog fields populated (of 89) | 6 | 36 |
| Missing critical | 47 | 25 |
| Citation re-check | — | 66/66 values, 21/21 metrics |
| Conflicts | — | 0 |

Metrics:
- issue size ₹68.44–72.08 cr;
- post-issue market cap ₹258.41–272.17 cr;
- P/E at cap 16.38 (pre-issue EPS).

All ten policy rules are `MANUAL_REVIEW`; SME thresholds are not set for PC-01, PC-02 and PC-06.

No ground truth was labelled. Backend tests: 190 passed. Details: [Govindah run report](../GOVINDAH_RUN_REPORT.md).

## 20 Dec 2026 · Govindah review-round re-run (coverage, not accuracy)

Documents: Prospectus (rebuilt from text), RHP corrigendum (OCR), allotment article (tier 5), BSE listing notice 20261217-3 (original PDF), BSE issue page (screenshot, OCR).

| | Baseline | Now |
|---|---|---|
| Populated / applicable catalog fields | 36 / 89 | 37 / 78 (47.4%) |
| Not applicable, cited | 0 | 12 |
| Mandatory coverage (raw / eligible) | — | 28/72 / 28/63 |
| Missing critical | 25 | 18 |
| Provisional | 0 | 4 (subscription from the article) |
| Re-check | 66/66, 21/21 | 79/79, 21/21 |
| Conflicts | 0 | 0 |

Policy: all ten rules `MANUAL_REVIEW`. Backend tests: 201 passed (21 files). Frontend: `node --test` and build pass.

