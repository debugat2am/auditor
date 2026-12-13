# Phase 2 — Real-format RHP extraction robustness (no LLM)

Fixture: `backend/app/services/synthetic_rhp_fixture.py` (45 pages, `Synthetic Aero Optics Limited`, **fictional data**, no Tonbo content).
Measured with `python backend/scripts/measure_rhp_extraction.py` (offline mode, zero LLM calls).

| Metric (same 45-page fixture) | Before | After |
|---|---|---|
| Distinct catalog fields populated | 25 / 70 | **41 / 72** |
| Observation rows populated (field × period × basis) | 25 | **87** |
| Rows with page citation + verbatim quote | 25 | **87 (100%)** |
| Restated financial fields populated (revenue, EBITDA, PAT, net worth, debt, cash, EPS) | **0** | all, FY24–FY26 + `3MFY27` stub, Consolidated **and** Standalone |
| Ground-truth financial values wrong | n/a (none extracted) | 0 |
| Decoy figures (Risk Factors / MD&A) extracted | — | 0 |

What changed

* `section_index.py` — page→chapter map from the PDF outline (bookmarks) or, when absent, chapter headings; each catalog domain only reads its own chapters (`DOMAIN_CHAPTERS`). Exposed at `GET /api/cases/{id}/documents/{doc_id}/section-index`.
* `restated_table_parser.py` — geometry-based parser for unruled multi-period statements: wrapped headers, latest-first columns, stub periods, `(₹ in million|lakh|crore|thousand|billion)` captions (the old code only recognised "in millions" and silently assumed crore), Consolidated vs Standalone from the statement title. Amounts are never scaled when no unit caption is found.
* Self-reconciliation (`financial_engine.reconcile_basis_for_offer_price`) recomputes RoNW, NAV, EPS and P/E from the restated statements and compares them with the printed Basis-for-Offer-Price table using a print-rounding-aware tolerance; mismatches become `SELF_RECONCILE_MISMATCH` metrics **and** open `UNSUPPORTED_CALCULATION` exceptions.
* Series selection now uses one accounting basis per fiscal year (Consolidated preferred), so a filing that prints both bases no longer double-counts years.
* Catalog `0.2`: +2 NON-CRITICAL fields (`nav_per_share`, `pe_ratio_at_cap_printed`) → 72 fields.

Known gaps (honest)

* Text-only fallback (OCR'd pages) handles single-line headers only; wrapped headers need word geometry from a digital PDF.
* `object_line_items` / `object_amounts_inr` (multi-row Objects tables), anchor-book, subscription and GMP fields are not read from an RHP by design or are not yet table-aware.
* This validates layout robustness on a *synthetic* RHP-style document, not on the real 554-page Tonbo RHP, which is still unavailable.
