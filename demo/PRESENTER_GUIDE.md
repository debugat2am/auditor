# Present AUditor from this checkout

**Opening question** — Two registers have the same date. One leaves room for a bid. The other would breach a limit. What should the committee see before a reviewer settles the difference?

Use the synthetic case throughout. The operator presents a single live decision. The slide author explains its consequences. This is an analyst workbench for drafting an IPO appraisal. A person remains responsible for the investment decision.

## Ask an IDE assistant

Open the repository root. Check that this file and both `exposure_15oct_*.csv` files are present. Run `git rev-parse --short HEAD` on each laptop and compare revisions. Either presenter can start with one of these requests.

> **Slides** — Read demo/PRESENTER_GUIDE.md and demo/SLIDE_GUIDE.md. Draft six slides. Give me one headline, a visual, spoken lines, and a repo source per slide. Put the live handoff before the answer. Flag unsupported claims and omit unmeasured results.

> **Live demo** — Read demo/PRESENTER_GUIDE.md and demo/LIVE_WALKTHROUGH.md. Coach me one action at a time on my OS. Start with setup. Ask what I see before advancing. If it differs, diagnose the state without changing the code, deleting data or asking for a token.

> **Mock jury** — Challenge the claim I just made. Ask one question at a time, wait for my answer, then identify the weakest assumption and the exact evidence I should show. Include a wrong extraction, a disputed balance and a missing input.

## Six slides and one live handoff

Suggested timing for a 45-minute slot with an unspecified question period. Aim for 20 minutes of prepared material including the demo. Keep the rest flexible. Follow the chair's time instructions.

| Minutes | What the audience sees | Point to make |
|---|---|---|
| 0–2 | 1. A committee must decide whether the proposed bid fits | A new register can change a decision even when the bid stays fixed. |
| 2–5 | 2. A field in Extraction & Evidence beside its source page | Follow one citation. A page helps a reviewer catch a wrong year or entity. |
| 5–7 | 3. Two dated inputs from [the slide guide](SLIDE_GUIDE.md), slide A | Show ₹42 Cr and ₹49 Cr with the same cutoff. Ask which governs. Hand over before revealing the result. |
| 7–14 | **Live** — follow the [operator steps](LIVE_WALKTHROUGH.md) | Start at PC-06 PASS. Add the competing file, explain the hold, record the owner's confirmation, then show FAIL and the export. |
| 14–16 | 4. Decision history and the two output locations | Tie the chosen source to the opening balance in Excel and the post-deal figure in the draft note. |
| 16–18 | 5. What was actually tested | Separate the synthetic exercise, software tests and any independently measured results. Omit missing measurements. |
| 18–20 | 6. What the reviewer still owns | Name an unresolved risk, who can settle it and what evidence they need. Invite the jury to pick a number to trace. |

For a shorter slot, combine slides 1–3 and 4–6. Preserve the live pause at manual review. Use current synthetic screenshots with one legible crop per claim. Keep the answer off the opening slide.

## What the operator must be able to show

Use [local setup](../README.md#run-locally) and [reviewer access](../README.md#enable-reviewer-actions) before screen sharing. The public demo is read-only. Use a fresh demo database for each rehearsal. Start the presentation at the prepared state in the walkthrough. Keep the terminal, credentials, unrelated tabs and private files off screen.

| Checkpoint | Evidence and speaking cue |
|---|---|
| Ready | [First register](exposure_15oct_42cr.csv) replaces the seeded exposure CSV. With a ₹5 Cr maximum at ₹220 and nil movement, PC-06 displays ₹47.00 Cr and ₹3.00 Cr headroom. This single check passes. |
| Pause | [Second register](exposure_15oct_49cr.csv) is an additional active document. Re-extract. Point to **Exposure files disagree** and the missing ticket recommendation. Ask what evidence would justify choosing either file. |
| Decision | In this fictional exercise the owner confirms an omitted allocation. Explain that reason, record it and select the corrected file. The displayed total is ₹54.00 Cr against ₹50 Cr, a ₹4.00 Cr breach. |
| Proof | Generate a fresh pack. While it runs, ask “Which figure should we expect in the starting balance cell?” Show ₹49 Cr at `06_Anchor_&_Exposure!C7`, ₹54 Cr on PC-06 in the note, then the decision in Audit Trail. |

The bid buys 227,272 whole shares at ₹220, or ₹4.999984 Cr. The exposure calculation takes the larger of industry and group balances when both are present, adds that bid and any movement, then displays two decimals. The CSV's application amount is a separate input. A passing PC-06 never proves the case is approved.

**Rehearse twice.** First let the observer interrupt at each checkpoint and ask to see the evidence. Then time a complete screen share, including creating the report, opening both outputs and handing back to the speaker. If a step fails, describe the observed state. The [walkthrough](LIVE_WALKTHROUGH.md) explains how to diagnose a missing conflict or reviewer control.

## Questions worth preparing

| Jury question | Defensible answer and where to check it |
|---|---|
| Why trust the second file? | Both have the same date. The synthetic owner confirmation justifies the choice. Upload order alone cannot settle it. A self-contradictory file needs correction. See [review controls](../frontend/src/components/ExposureSourceFix.tsx) and [conflict tests](../backend/tests/test_exposure_source.py). |
| Why did the number change? | Show the two CSVs, the unchanged scenario and the movement assumption. See [concentration_base](../backend/app/services/financial_engine.py) and [PC-06](../backend/app/services/policy_engine.py). |
| What happens if data is missing? | Show the affected check and its reason. A missing balance needs evidence. A reviewer must also verify sector identity. See [input tests](../backend/tests/test_exposure_doubt.py). |
| Where is AI used? | Describe the mode actually used. The offline demo uses local OCR and extraction rules. Optional risk drafting can reword public excerpts. A reviewer must accept the draft before inclusion. See [risk drafting](../backend/app/services/risk_draft.py). |
| Can every export agree and still be wrong? | Yes. A wrong source row can propagate consistently. Check issuer, period, basis and units against the page. See [basis tests](../backend/tests/test_column_basis.py) and [offer checks](../backend/tests/test_offer_size_hold.py). |
| Is it ready for autonomous approvals? | The committee decides. Some SME rules require review, and the typed preparer name cannot enforce separation of duties. See [release limits](../docs/state/PROGRESS.md#finale-release-28-december-2026). |

For an evaluation slide, give the build, task, eligible denominator and source of each result. Keep first-run results separate from later human rulings and development reruns. For timing, compare the same deliverable including verification and corrections. Label a one-off comparison as a pilot. Synthetic coverage, test counts and workbook agreement cannot establish extraction accuracy or time saved.

## If the jury asks how the analyst works faster

Open **Audit Trail** after you generate the pack. Under **Time and effort ledger**, show the files and pages read, extraction runs and report exports timed. These are cumulative stage measurements. Repeating extraction adds time. A dash means the stage has no recorded duration. These numbers exclude upload transfer and analyst review, so they cannot establish a percentage of human time saved.

Then choose **Show review queue**. The highest-priority fields appear first. Select **Inspect evidence** beside a provisional value or conflict to jump to the source. Return with the browser Back button. A source reference entered by a reviewer is their attestation. The software does not authenticate the underlying document for them.

The synthetic case includes a price conflict. Under **Scenarios** the price can therefore start blank. Type **220** as the scenario assumption in the walkthrough. That entry does not resolve the disputed source price.
