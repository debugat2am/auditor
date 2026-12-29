# Measuring the first run on an unseen filing

Three people, three roles. Nobody who labels may see AUditor's output for this filing first, and labels come only from the filed documents, never from another AI tool's summary.

Keep the labels, lock, captured run and reports in one folder outside the repository.

## Before anyone extracts

1. **Freeze the code.** Commit everything, then restart the API from that commit. `/api/health` must show the same `code_revision` as `git describe --always --dirty`, without `-dirty`. No changes until the run is captured and scored.
2. **Label.** A times an unaided manual draft first and stops the clock. Labelling is separate work and is not part of that time. A writes down which files were used, then copies `blind_labels_template.csv` to a new file outside the repository and fills in every row.
   - `availability` is PRESENT, ABSENT, NOT_APPLICABLE or DERIVED_ONLY.
   - Add one row per period. Fill `basis` (CONSOLIDATED or STANDALONE) only where the filing states it.
   - Give the PDF page number, for example `PDF p.212`.
3. **Freeze the labels** from `backend/`:
   ```
   .venv/bin/python scripts/score_labels.py freeze labels.csv
   ```

## The run

4. B creates a **new** case, uploads the files, and runs extraction **once**. Upload every file first: a second extraction ends the first-run claim.
5. Capture at once:
   ```
   .venv/bin/python scripts/score_labels.py capture labels.csv --case <case id> --out first_run.json
   ```
6. B finishes the draft and records the time.
7. Score the saved file, not the case:
   ```
   .venv/bin/python scripts/score_labels.py score labels.csv --predictions first_run.json --manual-min <A's minutes> --assisted-min <B's minutes> --out score.md
   ```

## What to report

- **Values correct / eligible** is the headline. The figure after wording rulings is secondary.
- Citation accuracy is separate: the same file and the same page.
- "First-run claim: supported" must appear. If it says NOT SUPPORTED, report the reason with the score.
- `score` never overwrites a report. If the scoring code has changed since the capture, the new report says RESCORED. Show it beside the original.
- Keep `first_run.json` and `score.md` after later fixes. Report any improved score as a second figure.
- Call the time saving a two-operator pilot.
