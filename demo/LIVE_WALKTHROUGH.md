# A new register changes the verdict

This exercise uses invented data, a fictional limit and a synthetic case. It demonstrates one policy check, PC-06. Other checks can block the case independently.

## Setup on a laptop

Use a writable local instance from the release you plan to demonstrate. Follow the project README sections “Run locally” and “Enable reviewer actions”. Enter the reviewer token privately before sharing your screen. Keep external AI off. The public read-only site cannot perform the reviewer action.

Use a clean demo instance. Opening the demo again can reuse earlier work. Never reset a real case or use a benchmark database. To repeat with the native setup, stop the demo backend, then start a new one in a separate empty storage directory. From backend on Linux or macOS with the virtual environment and reviewer configuration already prepared, use the following commands. They affect only the new process and leave the prior directory intact.

```bash
DEMO_DIR=$(mktemp -d) || exit 1
STORAGE_ROOT="$DEMO_DIR" DATABASE_URL="sqlite:///$DEMO_DIR/demo.db" LLM_PROVIDER=offline PUBLIC_DEMO_MODE=false .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Start the frontend as described in the README. A disposable copy of the repository with fresh local storage also works. Keep [the initial CSV](exposure_15oct_42cr.csv) and [the corrected CSV](exposure_15oct_49cr.csv) unchanged.

## Before presenting

1. Choose **Open synthetic demo**. The case cutoff is 15 October 2026.
2. In **Documents** upload only `exposure_15oct_42cr.csv` as **Internal exposure summary**. Under **Replaces an earlier version**, select the demo's existing exposure CSV. Leave confidentiality on automatic. Use 15 October 2026 as document date. The balance date is also inside the file.
3. In **Extraction & Evidence**, run cited extraction. Under **Scenarios** select **Maximum amount (INR Cr)**, enter **5** and an assumed price of **220**. Set exposure change since the snapshot to **Confirmed nil**. Save a new version.
4. Under **Policy Checks**, locate **PC-06**. Verify PASS, displayed exposure ₹47.00 Cr and headroom ₹3.00 Cr. The case itself may be blocked. Start the live presentation here.

## Live exercise

| Step | Operator action | What the audience should see |
|---|---|---|
| 1 | Show PC-06. Explain that the maximum bid is ₹5 Cr. | With ₹42 Cr already on the books, this check passes. |
| 2 | Upload `exposure_15oct_49cr.csv` as **Internal exposure summary** with the same date. This time leave **Replaces an earlier version** at **None: new document**. Run cited extraction again. | Both files remain active and both claim the same cutoff. |
| 3 | Open **Policy Checks** and pause at **Exposure files disagree**. | PC-06 is in manual review. There is no usable maximum ticket while the balances disagree. |
| 4 | For this exercise, assume the register owner has confirmed an allocation omitted from the first file. Choose the 49 Cr CSV under **Governing file**. Enter “Synthetic exercise. The register owner confirmed the corrected file includes the omitted allocation.” Click **Use this file**. | The input is now settled. PC-06 fails at ₹54.00 Cr against the fictional ₹50 Cr cap. The displayed shortfall is ₹4.00 Cr. |
| 5 | Open **Reports & Exports** and generate the current pack. Compare the PC-06 row in the draft note with cell C7 on the workbook's `06_Anchor_&_Exposure` tab. Open **Audit Trail** to inspect the review history. | C7 is the ₹49 Cr starting balance. The note shows both ₹49 Cr and the ₹54 Cr displayed result. |

**Why use the second file?** The scenario stipulates human confirmation of the omitted allocation. Both dates are the same. Filename, upload order and the larger balance alone do not prove authority.

**Why does the arithmetic show more decimals?** At ₹220, the whole-share amount used in the tested scenario is ₹4.999984 Cr. The note displays the result rounded to two decimals. Industry and group are separate concentration checks. Do not add the two copies of the same exposure.

## Rehearsal and slide cues

- Before opening the app, ask “Two registers have the same date. Which one should the committee use?” Pause once the audience sees both balances.
- For an introductory slide, use the two dated files and the question. For a results slide, show the held state and the corrected rule. Label the full exercise synthetic. Keep internal files, personal identifiers and reviewer credentials out of screenshots.
- If the conflict does not appear, check that both CSVs are active, have different balances and the same cutoff, and were extracted after the second upload. A replacement or a previous reviewer choice removes this conflict. Rehearse again in a fresh local session.
- If the selector is absent, check writable mode and your reviewer session privately. A file contradicting itself requires a corrected replacement. Two separate competing files allow a reviewer choice.
- A reviewer can settle the evidence and still receive a failed policy check. No trade is placed and no approval is implied.
