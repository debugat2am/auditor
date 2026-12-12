# Proposal alignment: status by phase

All results are on **Synthetic Aero Optics Ltd (DEMO)**; no real Tonbo Imaging or AU Bank data exists in this repo.

| Phase | State | Notes |
|---|---|---|
| 1 Proposal vs repo fixes | Done | Rename to AUditor, Python 3.12 pin, OCR chain, Linux test fix, re-OCR + gated Vision fallback, PC-08/09/10 split, PC-07 breach path, module map, worked-example test |
| 2 Real-RHP robustness | Done on synthetic fixture | Section index, restated-table parser, EPS/RoNW/NAV/P-E self-reconciliation, 45-page fixture. Not validated on the real Tonbo RHP (unavailable). See `PHASE2_RHP_ROBUSTNESS.md` |
| 3 AU-inspired UI/UX | Done | Tokens from the written spec (reference image `au-brand-reference.jpg` was not supplied). Own AUditor mark, no AU logo. Before/after shots in `docs/screenshots/` |
| 4 Differentiators | Partial | Done: (1) "Why this number?" lineage chain, (4) binding-constraint finder. Deferred: role workspaces, "Break it" judge mode, IC Note docx hyperlinks + evidence appendix, live rubric scorecard (rubric criteria were not in the prompt), command bar |

## Phase 4 endpoints
- `GET /api/cases/{deal_id}/binding-constraints`: largest ticket per PC-05/06/08/09/10, labelled provisional.
- `GET /api/cases/{deal_id}/metrics/{calc_id}/lineage`: source → quote → value → formula → policy check → IC Note sentence. No LLM.
