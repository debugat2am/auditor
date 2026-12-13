# AUditor project status

**13 Dec 2026 UTC** · branch `isourxbh/auditor-proposal-fixes` · base `eca53eba2fc8b9338201797a07be59edb5a4dd89` + `0de8d6d` (`PUBLIC_DEMO_MODE`) · [PR #2](https://github.com/debugat2am/auditor/pull/2)

The branch includes the merged PR #1. These results describe this checkout, not the deployed site. All financial evidence is synthetic. The reference deal remains **BLOCKED_POLICY_FAIL**.

[Architecture](ARCHITECTURE_ACTUAL.md) · [Evaluation](EVAL_SCORECARD.md) · [Defects and decisions](BUGS_AND_DECISIONS.md) · [Outputs](OUTPUT_SNAPSHOTS.md)

## Gates

Gate definitions follow [proposal §10](../context/document_12_.pdf). The [timeline transcription](../context/timeline.svg) shows Phase 4 on 11–20 Dec, while the proposal starts planning on 10 Dec. Both end on 20 Dec. Virtual presentations are scheduled for 22 Dec for shortlisted teams.

| Gate | Status | Evidence and remaining requirement |
|---|---|---|
| G1 · Thin end-to-end · 15 Dec | Partial | Synthetic intake through export works. Daily Golden regression and real issuer coverage have no run history here. |
| G2 · Freeze · 18 Dec | Open | Coverage and parity run. No verified freeze or clean Tonbo run. Synthetic deal still has 12 open critical exceptions. |
| G3 · Verification · 19 Dec | Blocked | Tests include SME and six-step demo workflows. Real L1–L6, token costs and timed baseline are absent. |

## Implementation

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
| M10 review | Partial | Overrides, comments, audit and approval checks. Role enforcement and viewer masking outstanding (`PUBLIC_DEMO_MODE=true` separately locks public deployments to read-only synthetic access). |
| Public demo mode (`0de8d6d`) | Done | Server-side `403` write guard (`PublicDemoWriteGuard`), synthetic-only case scoping (`404`), redacted `/api/health`, disabled OpenAPI docs, `scripts/seed_public_demo.py`, and read-only UI mode. |
| UI workbench | Partial | AU-inspired palette, single sidebar navigation, shape-coded status pills, human enum labels, real workflow state, deal-status hero, lineage drawer and binding-constraint card (before/after shots in `docs/screenshots/`). React production build passed. Dashboard, intake, extraction, financials, policy, scenarios, exports and audit views exist. No fresh browser acceptance run. |
| UI Vision success path | Mocked | Test adapter supplies transcription. Offline requests report unavailable configuration. |
| Real Tonbo benchmark | Todo | Only an incomplete annotation scaffold and schema are present. |

## Latest checks

- Linux, Python 3.12.14, `backend/.venv`. From `backend/` run `.venv/bin/python -m pytest -q`. **59 passed** in 255.05 seconds, zero failed or skipped (pre-`0de8d6d` headless LibreOffice run; Word COM TOC/bookmark sync is not available on Linux).
- Windows, Python 3.13.3 venv (`0de8d6d`): `.venv\Scripts\python.exe -m pytest tests/test_public_demo_mode.py -q` -> **50 passed** in `12.54s` (`109` tests collected across `11` files); pre-`0de8d6d` `eca53eb` full suite passed `59/59` in `231.14s` with Windows Office COM (`com` backend).
- From `frontend/` run `npm run build`. TypeScript and Vite passed with 1,593 modules transformed.
- From `backend/` run `.venv/bin/python scripts/run_phase5_evaluation.py` and `.venv/bin/python scripts/measure_rhp_extraction.py --json`. Both completed (Linux LibreOffice: `50.14s`; Windows COM: `56.55s` in-memory `run_synthetic_scorecard()`). Results use different synthetic fixtures.
- For snapshots retain the scorecard's temporary directory until excerpts are captured. Read `phase5_eval.db` and `storage/exports/<deal>/<run>/` from that same run. Never check in a real deal database or restricted source.

- Merged `claude/admiring-gates-n2ncvq` with `main` (Linux, Python 3.12): **109 passed** in 70s; `npm run build` passed.

## Next 24 hours

1. Confirm authorized access to the RHP, ads, anchor files, bank templates and redacted inputs. Keep confidential files outside Git.
2. Agree the mandatory-field denominator and compare cited values with verified golden annotations when available. Preserve missing vs zero.
3. Restrict Vision to actual crops and test the missing-crop path. Review access controls before introducing sensitive inputs.
4. Rehearse the correction and blocked-approval flow in the browser. Record a comparable manual baseline for productivity.

## Reference materials

[UC2 problem statement](../context/ps_aureka.pdf) · [Phase 3 submission](../context/document_12_.pdf) · [Timeline, redrawn from the supplied image](../context/timeline.svg)
