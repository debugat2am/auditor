# Finale demo: a register changes after sign-off

**Presenting?** Start with the [presenter guide](PRESENTER_GUIDE.md). It uses the PC-06 exercise. This page also describes a separate annual-limit exercise.

Everything here is synthetic. None of it is AU Bank or issuer data.

For two exposure registers that disagree, use the [live walkthrough](LIVE_WALKTHROUGH.md) and its [slide guide](SLIDE_GUIDE.md). The scene below is separate. Start each one in a fresh demo case.

| File | Upload as | Purpose |
|---|---|---|
| `annual_limit_policy.txt` | Investment policy | FY27 annual limit of ₹200 Cr |
| `annual_usage_v1.txt` | Exposure summary | ₹150 Cr used so far |
| `annual_usage_v2.txt` | Exposure summary | ₹199 Cr used so far |
| `exposure_15oct_49cr.csv` | Exposure summary, as a new document | Second register for the [live walkthrough](LIVE_WALKTHROUGH.md) |
| `exposure_15oct_42cr.csv` | Exposure summary, replacing the demo's 30 Sep file | Industry and group balances of ₹42 Cr each (optional PC-06 scene) |

## Main scene (about 3 minutes)

1. Open the synthetic demo. Upload the policy and version 1, then run cited extraction.
2. Under **Scenarios**, save a ₹5 Cr bid at ₹220 with the exposure change confirmed as nil.
3. Under **Policy Checks**, open **Annual evidence** on PC-09. Enter FY27, amounts allotted, ₹200 Cr and ₹150 Cr, and cite page 1 of each file. PC-09 passes with ₹45 Cr left.
4. Upload version 2. PC-09 goes to manual review at once, and the evidence form refuses until the file is extracted.
5. Run extraction. PC-09 stays held. **What changed** shows both registers side by side.
6. Record the evidence again with version 2 and ₹199 Cr, and say why version 1 no longer governs. PC-09 fails by ₹4 Cr. The ticket card under **Scenarios** drops to ₹1 Cr.
7. Generate the pack and open the note. Its first page says "DRAFT — REVIEW BLOCKED", with the reasons and evidence revision.

## Optional scene: the ₹50 Cr group limit

Replace the 30 Sep exposure file with `exposure_15oct_42cr.csv` and extract. A ₹1 Cr bid passes PC-06 (₹43 Cr). A ₹10 Cr bid fails it (₹52 Cr).

The evidenced approval is covered by `test_an_evidenced_case_reaches_approval_through_the_api_alone`. It fills the demo's missing fields with synthetic reviewer values, so describe it that way if you show it.
