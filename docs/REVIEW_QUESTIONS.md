# Review and decision questions: Atomberg and Govindah real-filing runs (20 Dec 2026)

> **Status, 20 Dec 2026 (later).** One reviewer's answers were adopted:
> - not applicable with a citation for anchor, OFS and equity-issue rating fields (issuer rating kept for PC-01);
> - N/A fields excluded from the completeness denominator;
> - snapshot-only subscription kept provisional;
> - PC-08..PC-10 left in manual review.
>
> See `docs/GOVINDAH_RUN_REPORT.md` §4. Q-A1 (net-worth definition) and the remaining questions are still open.

**Purpose.** This file is written for a second reviewer, such as Gemini or Codex, who has not seen the
repository. Each question gives the facts it needs.

**Context.** AUditor is an IPO review workbench for a bank's investment team.
- It extracts cited values from offer documents and exchange notices.
- It computes metrics in Python with `Decimal`.
- It checks them against ten investment-policy rules (PC-01…PC-10).
- It leaves every decision to a human; it never approves an investment.
- Missing data must show as `[DATA UNAVAILABLE]` / `MANUAL_REVIEW`; it is never coerced to zero.

**Two issues were run:**

| | Atomberg Technologies | Govindah Nutrition |
|---|---|---|
| Segment | Mainboard (BSE/NSE) | SME (BSE SME, SEBI ICDR Chapter IX) |
| Offer | Fresh issue up to ₹4,250 mn + OFS of 71,225,656 shares | Fresh issue of 40,49,600 shares, no OFS |
| Price | ₹127 | ₹178 (band ₹169–178) |
| Bid period | Dec 2026 | 11–15 Dec 2026; listed 18 Dec 2026 |
| Main sources | RHP (pasted text), BSE/NSE notices, demand schedule, anchor letter | Prospectus (pasted text), newspaper RHP corrigendum, a news article |

Figures are in ₹ lakh for Govindah and ₹ million for Atomberg unless stated. "p." means the printed page of the
offer document.

**How to answer.** For each question, give:
- a recommendation;
- the rule or standard you rely on (SEBI ICDR clause, accounting standard, or common market practice);
- your confidence (high / medium / low).

Mark anything you cannot verify from what is given here as unverified. Do not invent figures.

---

## A. Decisions on how AUditor should treat the numbers

**Q-A1. Which net worth should RoNW use (Atomberg)?**
- For FY26, the balance sheet gives three candidates:
  - Total Equity including non-controlling interests: 1,861.46;
  - equity attributable to owners: 2,219.35;
  - the RHP's own "Net worth" (ICDR definition, which excludes NCI and certain reserves): 2,220.37.
- The RHP prints RoNW of (67.05)%.
- The printed figure divides **total** loss, including the NCI share, by **owners'** net worth.
- AUditor currently gives −79.98% (on total equity).

Questions:
1. For an IC note, which numerator and denominator should be the standard?
2. Should AUditor show the RHP's printed figure as well and flag the mixed basis?

**Q-A2. Should RoNW use average or year-end net worth (Govindah)?**
- The printed KPIs use **average** net worth: 37.58 / 45.08 / 44.96% (FY26 / 25 / 24) and 10.50% for Q1 FY27 (not
  annualised).
- The prospectus's Definitions (p. 15) and Annexure ZD (p. 297) both say **year-end** net worth. On that basis the
  figures are 31.80 / 30.08 / 36.71 / 9.98%.
- AUditor recomputes year-end and flags a mismatch.

Questions:
1. Which basis should be the bank's standard?
2. Is it acceptable to show both side by side?
3. Is the disagreement with the issuer's own definition a disclosure defect worth raising with the BRLM?

**Q-A3. Which EBITDA definition (Govindah)?**
- The KPI EBITDA (FY26: 2,087.46) adds back only interest on loans (334.00).
- It leaves out "other borrowing costs" (101.21) and the forex-loan premium (34.39).
- The Definitions and the CareEdge industry report define EBITDA with all finance costs added back, which gives
  2,223.06.
- CareEdge's Q1 FY27 table prints 2,223.06 as Govindah's *quarterly* EBITDA, which is wrong; the quarter is 695.64.

Questions:
1. Which definition should AUditor standardise on?
2. Should processing fees and the forex premium on an FCNR loan count as interest for EBITDA?

**Q-A4. Is H1 FY27 profit dependent on a one-off gain (Atomberg)?**
- H1 FY27 PAT is 158.96 only because of +930.42 of exceptional income.
- The RHP's EBITDA of 902.08 includes that exceptional income.

Questions:
1. Should AUditor compute EBITDA and PAT excluding exceptional items by default?
2. How should the stub period appear in PC-03 (profitability track record)?

**Q-A5. Which EPS series counts as restated (Govindah)?**
- The restated P&L prints FY25 and FY24 EPS of 16.14 and 6.59. These are pre-bonus; a 1:1 bonus was issued in July
  2025.
- Basis for Issue Price uses 8.07 and 3.30, which are bonus-adjusted.
- Note IV(r) says EPS was restated retrospectively under AS-20.

Questions:
1. Is this an AS-20 non-compliance in the restated statements?
2. Should AUditor always recompute EPS from PAT and weighted bonus-adjusted shares, rather than using printed EPS?

**Q-A6. Which P/E is the headline figure (Govindah)?**
- The prospectus shows 16.38× at cap, on pre-issue EPS of ₹10.87 (FY26 PAT of ₹1,222.31 lakh ÷ 1,12,41,098
  shares).
- On post-issue shares (1,52,90,698) it is 22.27×; market cap at cap is ₹272.17 cr.
- The peer "average" P/E of 44.53 is the midpoint of the highest (67.14) and lowest (21.91). The mean of the four
  peers is 35.07.

Questions:
1. Which P/E should the IC note headline?
2. Is the "average" an error that should be raised with the BRLM?

**Q-A7. When is a public-shareholder holding a "free float" for PC-04 (Govindah)?**
- After the issue, promoter and promoter group hold 64.85% and the public 35.15%; the issue itself is 26.48% of
  post-issue capital.
- Two "public" shareholders (Atul Sharma, Chanda/Chandra Sharma, 2 shares each) give personal guarantees and
  mortgage their own property for the company's loans.
- A pre-IPO holder, Praveen Jaiswal (3.53%), shares the promoter's surname.

Question: Should these holders be treated as promoter-linked when computing eligible float?

**Q-A8. Should profitability use revenue or total income?**
- AUditor computes PAT margin on total income: 5.42% FY26 for Govindah.
- Govindah's KPI uses revenue from operations (5.44%).

Question: Which should be the bank's standard?

---

## B. Govindah: offer, objects and governance

**Q-B1. Is the working-capital object really debt replacement?**
- ₹3,300 lakh of proceeds is for working capital.
- The projected FY27 gap is ₹7,672 lakh, lower than the actual gap: ₹8,990 lakh at Jun-26 and ₹8,450 lakh at
  Mar-26.
- The funding plan cuts short-term bank borrowing from ₹4,491 lakh to ₹2,000 lakh.
- A separate ₹1,460 lakh is for repaying loans.
- Part of that repayment is from cash-credit lines. The amounts (₹353.37 lakh of Kotak CC out of ₹3,414.70 lakh;
  ₹481.40 lakh of ICICI CC out of ₹529.86 lakh) were picked "to reconcile with the DRHP".

Questions:
1. Is earmarking proceeds for revolving cash-credit repayment and for "working capital" that replaces bank lines
   consistent with SEBI ICDR (Reg. 230 and Schedule VI disclosure) and the 15% / ₹10 cr GCP cap?
2. What should the reviewer ask the BRLM?

**Q-B2. Are the issue expenses reasonable?**
- Total ₹986.12 lakh, 13.68% of a ₹7,208 lakh issue:
  - BRLM ₹248 lakh;
  - underwriting ₹306.30 lakh;
  - SCSB and broker commission ₹360.50 lakh.
- The fee notes cap processing fees and selling commission at ₹1 lakh each.

Questions:
1. Is 13.68% within the normal range for BSE SME issues?
2. Is the ₹360.50 lakh line consistent with the ₹1 lakh caps?

**Q-B3. Is the D2C channel the company's or a related party's?**
- D2C segment revenue equals sales to Govindah Ventures LLP in every period:
  - Q1 FY27: 105.44 = 105.44;
  - FY26: 392.57 = 392.57;
  - FY25: 325.84 vs 326.76;
  - FY24: 228.75 vs 229.80.
- The LLP is controlled by the promoter and sits at his address.
- The prospectus presents the app-based subscription service (3,000 households) as a company strength. It also
  says the LLP "primarily sources from Govindah Nutrition" under a non-compete.

Questions:
1. Is this a disclosure concern?
2. Should AUditor tag related-party revenue on its own?

**Q-B4. How material are supplier advances and concentration?**
- Advances to suppliers: ₹2,903 lakh at Mar-26 (40 days of purchases), with the top 4 suppliers taking 85–86% of
  purchases.
- Trade payables: about 4 days.
- Loose-milk sales roughly equal purchases of stock-in-trade, so about 35–46% of revenue is resale.
- Stock statements to banks differed from the books by up to ₹1,049.86 lakh (Sep-24).

Question: Which of these should be mandatory IC questions? Suggest wording.

**Q-B5. How serious are the statutory dues and tax position?**
- Income-tax provision of ₹590.05 lakh unpaid at Jun-26.
- Advance tax delayed in every quarter.
- Interest under Sections 234B/C not provided for FY26 or Q1 FY27.
- A ₹193.08 lakh demand reported as paid but not yet given effect.
- Contingent liabilities of only ₹6.33 lakh, against ₹217 lakh of tax claims in the litigation section.
- Annex G shows ₹17.36 lakh overdue to MSMEs with no interest under MSMED Act Section 16.

Questions:
1. Should any of these be treated as unprovided liabilities in AUditor's net worth?
2. If so, how should that be shown without changing the issuer's figures?

**Q-B6. Are there regulatory and disclosure defects?**
- Two pending Section 454 adjudication applications are disclosed in RF 14, while "Statutory/Regulatory actions"
  says Nil.
- The ISIN appears as both INE1KBR01019 and INE1GUJ01014.
- The 2021 bonus (176:1) is described as from "free reserves" but was funded from the securities premium of a
  ₹2,748-per-share loan conversion.
- The private placement price appears as ₹151.66 in one place and ₹151 in others.
- The litigation materiality threshold quotes average PAT (₹783.30 lakh) as if it were 5% of it (₹39.16 lakh).

Questions:
1. Which of these are material?
2. Which would you expect SEBI or BSE to raise?

**Q-B7. Is Brickwork Ratings eligible as monitoring agency?**
- The monitoring agency is Brickwork Ratings India Pvt Ltd.

Question: Is Brickwork a SEBI-registered credit rating agency eligible to act as monitoring agency under ICDR
Reg. 262 as of Dec 2026? Please verify from SEBI's register; our understanding is that its registration was
cancelled in 2022.

**Q-B8. Is the issue structure normal for an SME issue?**
- QIB 40,800 shares (1.06% of the net issue), NII 25.09%, individual investors 73.85%.
- The anchor portion is described, but no anchor bid is possible: the QIB portion of ₹72.62 lakh is below the ₹200
  lakh minimum anchor bid.

Questions:
1. Is this structure normal for BSE SME?
2. Should AUditor mark anchor fields not applicable when the QIB portion is below the minimum anchor bid?

**Q-B9. How should a late sponsor-bank change be treated?**
- IndusInd Bank was added as second sponsor bank on 14 Dec 2026, one day before the issue closed, because Kotak's
  UPI mandates were failing.
- The corrigendum also says the RHP is on "the website of the NSE i.e. www.bseindia.com".

Question: Is either a ground for an IC caveat on subscription quality or investor complaints?

**Q-B10. Is a news article an acceptable source for subscription multiples?**
- The only source for subscription in this set is a Chittorgarh article (tier 5): 2.18× overall, individual
  investors 2.18×, NII 2.12×, QIB 3.88×.
- 84.02 lakh shares were bid against 38.46 lakh offered.

Question: Should AUditor accept tier-5 subscription data at all, or block until the BSE final bid details are
uploaded?

---

## C. Atomberg: offer questions still open

**Q-C1. Does PC-02 apply when the total offer size is only derivable?**
- The total offer is 104,697,909 shares, about ₹1,329.66 cr at ₹127. This is derivable only from the exchange
  figures, because the fresh-issue shares are "[●]" in the RHP.
- PC-02 requires an offer size of at least ₹2,000 cr.

Questions:
1. Should AUditor compute the offer size from exchange-published category sizes (fresh shares implied as
   33,472,253)?
2. Or keep it manual until the Prospectus is filed?

**Q-C2. How should an inferred employee discount be handled?**
- Implied fresh issue: 33,472,253 shares, worth ₹4,247.9 mn. That needs an employee discount of about ₹9 per share
  to stay within the ₹4,250 mn cap.
- No discount was found in the documents.

Question: Should AUditor flag an inferred discount, or ignore it?

**Q-C3. Should peer fields be N/A when there are no listed peers?**
- The RHP says there are no listed peers.

Question: Should peer valuation fields be not applicable (not missing-critical), and should PC rules that need
peers move to manual review?

**Q-C4. How should printed page cross-references that disagree be shown?**
- "Objects of the Offer" is cited as both p. 181 and p. 182; "Basis for Offer Price" as both p. 195 and p. 196.

Question: Should AUditor show internal cross-reference mismatches to reviewers or drop them as noise?

---

## D. Questions about the pipeline design

**Q-D1. Should a "standalone" basis be inferred?**
- Govindah has no subsidiaries, but its restated statements never say "standalone".
- AUditor marks the basis as not stated and blocks the revenue-growth calculation.

Question: Is it acceptable to infer standalone when the prospectus states the company has no subsidiary, with the
inference shown to the reviewer? Or must a reviewer always confirm the basis?

**Q-D2. Is a separate Prospectus document type needed?**
- AUditor has `RHP` and `RHP_ADDENDUM` but no `PROSPECTUS` type.
- The final Prospectus supersedes the RHP: it has the issue price and final share counts.

Question: Should it be a separate tier-1 type that ranks above the RHP when both are uploaded?

**Q-D3. When is "not applicable" different from "missing"?**
- Candidates for "not applicable" rather than missing-critical:
  - anchor fields when there is no anchor portion;
  - credit rating when the issue is equity-only;
  - OFS fields for a pure fresh issue;
  - peer fields when the RHP says there are no listed peers.

Question: Which of these is safe to mark automatically from a cited sentence, and which must a reviewer confirm?

**Q-D4. What denominator should self-reconciled EPS use?**
- AUditor checks printed EPS by dividing PAT by the current share count.
- For Govindah FY25 that gives ₹7.12, while the bonus-adjusted weighted EPS is ₹8.07.

Question: Should the check use weighted shares adjusted for bonuses and splits (AS-20 / Ind AS 33) when the filing
gives them, and fall back to the current count only with a warning?

**Q-D5. Can figures be reconstructed from pasted text?**
- Both runs used a PDF rebuilt from pasted text, because the original PDFs were not supplied.

Question: Should IC-facing numbers from such a run be marked provisional until the original PDF is re-run?
