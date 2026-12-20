# AUditor submission review · 20 December 2026

## Decision

**Freeze new features today.** Review the dashboard, scenario validation and audit fixes before deployment. Keep the current deployment if there is no time to run CI, redeploy, rehearse the public link and roll back if necessary. Policy thresholds, database schema and backend permissions are unchanged. The scenario form now requires explicit confirmation before assuming zero exposure change.

## Sync and review log

- Synced the previous local checkout at `55c4d72`, which was 36 commits behind, to GitHub [main at 2fc8909](https://github.com/debugat2am/auditor/commit/2fc8909fcb95210c2af97ee85e9f524dfd03c795). Local main and remote main matched. The previous branch was preserved.
- Checked the company names against tracked files, available Git history, tests and GitHub PR descriptions. Reviewed the dashboard at phone and desktop widths.
- Isolated the changes on branch `fix/submission-demo-availability`. The production revision and submission portal status remain unverified.

## Was the app tested against Atomberg and Govindah IPOs?

**Neither is verified.** I found no named filing, fixture, test result or benchmark for Atomberg or Govindah, including Govinda spelling variants. A teammate may have tested privately outside Git. The app has general Mainboard and SME workflows, which do not prove coverage of either issuer.

The strongest issuer evidence is **Tonbo Imaging**. [Progress](state/PROGRESS.md) and the [scorecard](state/EVAL_SCORECARD.md) document an earlier offline run on nine documents totaling 604 pages. It populated 59 of 72 provisional mandatory fields. All 59 eligible fields matched local review. Nine were absent, three inapplicable and one calculated only. All 31 Python–Excel comparisons agreed. The run still had 13 open exceptions, including five critical, and PC-09 required manual review. These are recorded results for one bundle, without independent golden labels. I did not rerun that private bundle.

Use this wording in the presentation:

> We tested the workflow with synthetic fixtures and recorded a separate Tonbo Imaging review. All 59 eligible mandatory fields matched local review and all 31 spreadsheet comparisons agreed in that run. Validation for Atomberg and Govindah remains unconfirmed.

Before claiming either additional company, obtain the exact legal name, filing version, input list, run ID, reviewer-checked field results, formula parity and unresolved exceptions for each. Keep private source files outside public Git.

## Dashboard fix and validation

With an empty public case list, **Open synthetic demo** was enabled. Clicking it falsely changed a healthy API from Connected to Offline and instructed the user to run FastAPI on port 8000. Reproduced at 390 and 1440 pixels. The fix disables launch until a synthetic case is available, explains when to refresh, and keeps demo launch errors separate from connection status.

| Check | Result |
|---|---|
| [GitHub CI on main](https://github.com/debugat2am/auditor/actions/runs/50548481176) | Backend and frontend jobs passed before this patch |
| Frontend tests | 6 passed including demo availability and validation error handling |
| TypeScript and Vite production build | Passed |
| Local backend subset | 33 passed in 128.69 seconds. The complete suite was not rerun locally. |
| Headless Chromium | Empty public list kept Connected and disabled launch at both widths. Local and seeded public-mode flows opened the case overview. Public mode was simulated against an isolated local API. |

The existing requirements installed the missing python-pptx dependency locally. To repeat the backend subset from `backend/`, run:

```sh
.venv/bin/python -m pytest -q tests/test_mandatory_score.py tests/test_reconciliation.py tests/test_review_phase1.py tests/test_pre_freeze_regressions.py
```

From `frontend/`, run `npm test` and `npm run build`. The additional scenario suite passed 9 tests in `backend/tests/test_phase3_engine.py`. The new regression rejects ambiguous amounts, verifies signed movement against PC-06, and checks the audit event before and after values.

## Before submission

1. Confirm the public frontend and API are serving the intended revisions. Open the actual judging link in a private browser on phone and desktop.
2. Confirm the public demo is seeded with documents and downloadable reports. Walk through one source citation, one policy decision and one export. Verify write actions remain blocked.
3. If the public demo is empty, have the deployment operator seed it. The dashboard fix alone cannot create public data.
4. Keep a tested backup recording and exported sample ready. Defer new issuer-specific changes, extraction changes and redesigns until after submission.
