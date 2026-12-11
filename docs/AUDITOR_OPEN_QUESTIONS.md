# AUditor — Open Questions Register (OQ-01 … OQ-18)

> **Consolidated reference copy.** This document restates the Open-Question register for quick
> reference. The **authoritative source** remains
> `AUDITOR_PROPOSAL_GAP_ANALYSIS.md` §5 (lines 305–328; internal planning document, kept outside this repository);
> questions are copied faithfully from there. Where the two ever diverge, the gap-analysis register
> governs.
>
> **No Open Question has been resolved.** None can be closed without authoritative external evidence
> (AU Bank Investment Policy clauses, the complete Tonbo Imaging data room, AU reference workbooks,
> or a manual analyst time baseline). No owners, policy decisions, or closure dates are invented
> below — only what the repository and project documents actually record.

## Status legend

- **PROVISIONAL** — implemented with an explicit "pending verification" flag; logic runs but the
  governing clause/definition is unverified.
- **BLOCKED** — cannot be answered or closed without external input that does not exist in this repo.
- **Actionability** — *Internally handled* (the code already models the provisional/blocked behavior)
  vs *Externally blocked* (closure needs organizer/AU Bank input).

## Register

| OQ | Question (per gap analysis §5) | Status | Supporting evidence (files) | Actionability |
|---|---|---|---|---|
| **OQ-01** | `PC-01` rating scope: agency mapping, issuer vs. facility rating | PROVISIONAL / BLOCKED | `configs/policy_rules.yaml`, `app/services/policy_engine.py` (flagged `PROVISIONAL`, `auto_blocked_flag=True`) | Externally blocked (AU Investment Policy clause) |
| **OQ-02** | `PC-02` share basis for post-issue MCap (basic vs. diluted) | PROVISIONAL / BLOCKED | `policy_rules.yaml`, `policy_engine.py` (evaluates `post_issue_total_shares`; tagged provisional) | Externally blocked |
| **OQ-03** | `PC-03` profit measure (PAT vs. operating profit / EBITDA) | PROVISIONAL / BLOCKED | `policy_rules.yaml`, `policy_engine.py` (tests `pat` across 3 comparable FYs; configurable option pending) | Externally blocked |
| **OQ-04** | `PC-04` lock-in shares excluded from free float | PROVISIONAL / BLOCKED | `policy_rules.yaml`, `policy_engine.py` (`total_offer_shares / post_issue_total_shares` proxy; provisional) | Externally blocked |
| **OQ-05** | `PC-05` bank-holding definition and `existing_shares` field | PROVISIONAL / BLOCKED | `policy_rules.yaml`, `policy_engine.py`, `ExposureSnapshot` (explicit `[PROPOSED LOGIC PENDING POLICY VERIFICATION]` banner) | Externally blocked |
| **OQ-06** | `PC-06` industry / group taxonomy mapping | PROVISIONAL / BLOCKED | `policy_rules.yaml`, `policy_engine.py` (matches single `sector_group_tag` snapshot locally; provisional) | Externally blocked |
| **OQ-07** | `PC-07` stop-loss trigger mode and monitoring owner | PROVISIONAL / BLOCKED | `policy_rules.yaml`, `policy_engine.py` (holds in `MANUAL_REVIEW` while unverified → `CONDITIONAL` when verified) | Externally blocked |
| **OQ-08** | Tonbo issuer details against complete RHP | BLOCKED | `benchmarks/tonbo_golden_benchmark_INCOMPLETE.json` (`0/70` real Tonbo fields; synthetic demo separated) | Externally blocked (data room) |
| **OQ-09** | Restated financial periods and basis | BLOCKED | `configs/field_catalog.yaml`, `tonbo_golden_benchmark_INCOMPLETE.json` (pending Tonbo 554-p RHP) | Externally blocked |
| **OQ-10** | KPI definitions and reported values | BLOCKED | `field_catalog.yaml`, `financial_engine.py` (pending Tonbo RHP & Detailed Data Doc) | Externally blocked |
| **OQ-11** | Offer / OFS structure and selling shareholders | BLOCKED | `field_catalog.yaml`, `financial_engine.py` (pending Tonbo RHP Cover / Objects / Capital Structure) | Externally blocked |
| **OQ-12** | Price-Sensitivity grid inputs | PROVISIONAL (conditional) / BLOCKED | `financial_engine.py`, `app/services/xlsx_exporter.py` (conditional `=IF` grid only on verified inputs; never fabricated) | Internally handled; inputs externally gated |
| **OQ-13** | 10-tab workbook and 10-section IC Note vs. AU Bank samples | BLOCKED | `xlsx_exporter.py`, `app/services/docx_note_exporter.py` (stamped `PROPOSED — SUBJECT TO DAY-1 RECONCILIATION`) | Externally blocked (AU sample XLSX/DOCX) |
| **OQ-14** | SME allocation profile test fixture | BLOCKED | `configs/allocation_profiles.yaml`, `tests/test_phase5_evaluation.py` (flagged `SUBJECT_TO_RHP_AND_SEBI_ICDR_VERIFICATION`) | Externally blocked (real SME fixture) |
| **OQ-15** | Viewer redaction (confidentiality masking) rules | PROVISIONAL / BLOCKED | roles, routes & UI masking (`app/services/access_control.py`; `tests/test_unit4a_masked_viewer.py` — lean masking). **Auth/SSO prerequisite deferred** (gap analysis GAP-15) | Partially internal (lean masking coded); masking spec + production auth externally blocked |
| **OQ-16** | LLM hosting: India API vs. local / VPC model | BLOCKED (mitigated) | `app/services/llm_adapter.py`, `app/config.py` (running `LLM_PROVIDER=offline`, `0` external calls) | Hosting decision externally owned |
| **OQ-17** | Manual baseline for measuring time saved (`>= 60%` target) | BLOCKED (unmeasured) | Scorecard / Docs (`scripts/run_phase5_evaluation.py` Productivity = `PENDING_MANUAL_BASELINE`, 0 pts) | Externally blocked (timed manual baseline) |
| **OQ-18** | Stub-period annualisation and EPS basis | BLOCKED | `financial_engine.py`, `ExtractedField` (stub annualisation `STUB_ANNUALISATION_BLOCKED`; EPS basis enhancement planned) | Internally handled (blocked-by-design); policy externally gated |

## Grouping (per plan §8, `AUDITOR_IMPLEMENTATION_PLAN.md:370`)

- **OQ-01 – OQ-07** — the seven AU Bank Investment-Policy clauses (`PC-01`…`PC-07`). All `PROVISIONAL`.
- **OQ-08 – OQ-11** — complete Tonbo Section-3 sources (554-page RHP, restated financials, KPIs, offer/OFS).
- **OQ-12** — Price-Sensitivity template inputs.
- **OQ-13** — AU Bank Excel / DOCX 1:1 reconciliation.
- **OQ-14** — SME real fixture.
- **OQ-15** — bank viewer redaction rules (+ production authentication/SSO prerequisite).
- **OQ-16** — LLM India hosting choice.
- **OQ-17** — manual analyst baseline.
- **OQ-18** — stub/EPS policy rule.

## Related external blockers (recorded elsewhere, unchanged)

- Tonbo data room — **16 of 17** required Section-3 sources missing
  ([`SOURCE_DATA_RECONCILIATION_REPORT.md`](../SOURCE_DATA_RECONCILIATION_REPORT.md),
  [`SOURCE_DATA_REQUEST_CHECKLIST.md`](../SOURCE_DATA_REQUEST_CHECKLIST.md)).
- Golden benchmark — `benchmarks/tonbo_golden_benchmark_INCOMPLETE.json` holds **0 real ground-truth values**.
- LibreOffice cross-platform parity — **not executed** on the current Windows host (no `soffice`; no Docker/CI).
- Production authentication / SSO and cloud verification — **not established** by local test success.

_Last reconciled at commit `7da0f4c` (Unit 5A) on branch `feat/auditor-migration`. See
[`AUDITOR_TEST_REPORT.md`](AUDITOR_TEST_REPORT.md) for the evidence snapshot._
