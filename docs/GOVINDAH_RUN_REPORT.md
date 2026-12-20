# Govindah Nutrition Limited — real-filing run (20 Dec 2026)

SME IPO on BSE SME, Chapter IX of SEBI ICDR. Fresh issue of 40,49,600 shares at ₹178 (₹7,208.29 lakh). Bid
period 11–15 Dec 2026, listing 18 Dec 2026. This is the second real-filing run, after Atomberg (mainboard), and
the first on an SME prospectus.

> Real documents were processed only in a temporary database outside the repository. No Govindah PDF, text or
> database is committed. Tests added in this run use synthetic values only.

## 1. Documents received and what is missing

| Document | Received as | AUditor doc type / tier | Notes |
|---|---|---|---|
| Prospectus dated 16 Dec 2026 (432 pp.) | **Pasted text only** | `RHP` / tier 1 | A PDF was rebuilt from the text for the run. Pages, values and wording are the filer's; the layout is not. AUditor has no `PROSPECTUS` doc type, so `RHP` was used (see Q-G18). |
| RHP corrigendum (Business Standard, 15 Dec 2026, 14 editions) | 16-page PDF; page 1 is a Niyogin Fintech covering letter, page 16 a Tamil page | `RHP_ADDENDUM` / tier 1 | Adds IndusInd Bank as second sponsor bank on 14 Dec (Kotak UPI failures). The text layer is OCR ("PIJBLIC", "t 10.00" for ₹10.00). |
| Chittorgarh allotment-day article (16 Dec 2026) | 6-page PDF | `PUBLIC_SNAPSHOT` / tier 5 | The only source for subscription figures in this set. |

**Correction to the Atomberg report.** The 16-page newspaper file was set aside in the Atomberg run as "another
company's intimation" because its first page is a Niyogin Fintech letter. Pages 2–15 are the Govindah corrigendum.
`docs/ATOMBERG_RUN_REPORT.md` is corrected.

**Not in the set:**

| Missing document | Fields / checks it would fill |
|---|---|
| Original prospectus PDF (or the RHP dated 7 Dec 2026) | Real layout; page geometry for every citation |
| Price band advertisement dated 8 Dec 2026 | Tier-2 confirmation of price band and lot size |
| BSE SME issue page / final bid details (demand schedule) | Official subscription multiples, which now come only from a tier-5 news article |
| Basis of allotment notice (BSE / Bigshare) | Allotment figures; `issue_status` |
| BSE listing and trading notice | Listing date confirmation; `issue_status` |
| Issuer bank-loan credit rating, if any | `credit_rating_*` (PC-01). The prospectus says no rating is required for an equity-only issue. |
| Internal investment policy and exposure summary | PC-08, PC-09 and PC-10 headroom |

No anchor letter is expected. The QIB portion is 40,800 shares (₹72.62 lakh), which is below the ₹200 lakh
minimum anchor bid. See Q-G16.

## 2. Pipeline result

| | Before fixes | After fixes |
|---|---|---|
| Catalog fields populated (of 89) | 6 | **36** |
| Values extracted | 16 | **66** |
| Missing critical | 47 | 25 |
| False values | 2 (a peer's RoNW taken as Govindah's FY26 RoNW; cash ₹3 lakh from a note number) | 0 |
| False conflicts | 2 (December 16, 2026 vs Dec 16, 2026) | 0 |
| Citation re-check | 16/16 | **66/66 values, 21/21 metrics** |
| Backend tests | 182 | **190** (8 new, synthetic) |

Metrics now computed:

| Metric | Value |
|---|---|
| Issue size | ₹68.44–72.08 cr |
| Post-issue market cap | ₹258.41–272.17 cr |
| Issue as % of post-issue capital | 26.48% |
| EBITDA margin FY26 | 9.29% |
| PAT margin FY26 | 5.42% (on total income) |
| P/E at cap (pre-issue EPS ₹10.87) | 16.38 |

Policy checks: every rule is `MANUAL_REVIEW`. The SME thresholds for PC-01, PC-02 and PC-06 are not set.
PC-03 shows FY25 ₹8.01 cr and FY26 ₹12.22 cr profit.

### Bugs found and fixed

1. **SME offer terms not recognised.** Patterns were tuned to mainboard RHP wording. Added cover, Definitions
   and "The Issue" wording for: price band, lot size, fresh issue shares and amount (lakhs converted to crore),
   total issue shares, no-OFS flag, bid dates, segment, BRLM, registrar, pre- and post-issue shares, promoters,
   subsidiaries and sector. The allotment and listing programme now accepts "On or before" and "Stock Exchange"
   (singular). The auditor pattern now accepts "being".
2. **Cover and Definitions terms dropped by chapter scoping.** These pages are outside the offer chapter, so the
   new full-sentence terms were added to the existing allow-list.
3. **Periods printed as `30-06-2026`, `31.03.2025`, `Jun-26` or `March 31,2025` were not recognised.** This
   affected restated annexure headers and the summary balance sheet. Fused header cells holding several dates are
   now split as well.
4. **Serial numbers and note letters in row captions** ("1 Revenue From Operations P", "(a) …", "1. …") stopped
   the caption from matching.
5. **Unit caption lower on the page** ("(₹ In lakhs apart from %)") was not seen, because only the first 1,500
   characters were read. The page-level fallback now accepts a unit when every caption on the page agrees.
6. **Peer footnote set the issuer's basis.** "Peers are on a consolidated basis" made Govindah's KPI rows
   CONSOLIDATED. Sentences about peers are now ignored when the basis is taken from the page.
7. **Dates compared as text.** "December 16, 2026" and "Dec 16, 2026" were raised as HIGH conflicts. Dates now
   compare as calendar dates, and a different date is still a conflict.
8. **Misleading growth message.** "Cross-basis mismatch (NOT_APPLICABLE vs NOT_APPLICABLE)" now reads "Accounting
   basis not stated on the source pages". The block itself is unchanged (see Q-G17).
9. **News-snapshot terms** (tier 5) are now read: price band, lot, dates and subscription by category. They
   rank below the prospectus and only fill gaps.

### Still missing (25 critical)

- **Should read N/A rather than missing:**
  - anchor fields (no anchor portion);
  - credit rating (the prospectus says it is not required);
  - `ofs_shares` (pure fresh issue).
- **Not matched in this layout:**
  - face value (₹10);
  - issuer legal name;
  - registered office;
  - objects table (₹462.17 / 3,300 / 1,460 / 1,000 lakh);
  - total debt;
  - litigation summary;
  - top risks;
  - product lines;
  - peer table (its layout differs from the mainboard peer pattern).
- **Accounting basis:** the restated statements never say "standalone". See Q-G17.
- **`sector_industry`:** matched by the pattern but not selected. To check.
- **Self-reconciled EPS:** uses the current share count (11,241,098) for every year. FY25 is therefore ₹7.12,
  against ₹8.07 bonus-adjusted and weighted. Needs period-end or weighted shares (see Q-G14).

## 3. Discrepancies inside the filings

Page numbers below are the prospectus's printed page numbers.

### Accounting and KPIs

| # | Finding | Where |
|---|---|---|
| D1 | **RoNW basis contradicts itself.** The KPI and Basis for Issue Price figures (37.58 / 45.08 / 44.96 / 10.50%) are PAT ÷ average net worth. The Definitions and Annexure ZD both say "net worth at the end of the year". On that basis the figures are 31.80 / 30.08 / 36.71 / 9.98%. | p. 15, 129–131, 297 |
| D2 | **EBITDA has two definitions.** The KPI figure (2,087.46 FY26) adds back only interest (334.00). Definitions, the CareEdge KPI definition and the cash-flow statement add back all finance cost (469.60), giving 2,223.06. CareEdge's Q1 FY27 table prints **2,223.06** as Govindah's Q1 EBITDA; the real Q1 figure is 695.64. | p. 13, 130, 177–178, 81 |
| D3 | **Restated EPS not bonus-adjusted.** FY25 and FY24 are 16.14 and 6.59 (pre-bonus) in the restated P&L, while FY26 is post-bonus. Basis for Issue Price uses 8.07 and 3.30. Note IV(r) says all periods were adjusted. | p. 80, 257, 128 |
| D4 | **Industry P/E "average" 44.53 is the midpoint of high and low.** The arithmetic mean of the four peers is 35.07. | p. 129 |
| D5 | **NAV per share printed 134.20 (Jun-26) and 29.06 (FY26)** in Other Financial Information. Elsewhere it is 37.94 and 34.20. | p. 303 vs 129 |
| D6 | **ROCE formula.** The note says average capital employed, including DTL. The figures use closing equity plus debt and interest-only EBIT. | p. 131, 298 |
| D7 | **Variance explanations wrong in direction:** "inventory turnover up due to increase in inventory"; "net capital turnover down due to decrease in revenue" (revenue rose); "ROCE up due to decrease in EBIT". | p. 299 |
| D8 | **Litigation materiality threshold mis-stated.** It is given as "5% of average PAT = ₹783.30 lakh", but ₹783.30 lakh is the average itself; 5% is ₹39.16 lakh. As "lower of", the threshold should be ₹39.16 lakh, not ₹76.88 lakh. | p. 328 |
| D9 | **Working-capital table FY24 current assets printed 3,758.97.** The components sum to 3,785.97; the gap (3,500.74) uses the correct total. | p. 118 |
| D10 | **Supplier shares use a base of about ₹5,412 lakh.** Total purchases are ₹5,452.68 lakh. The Q1 ranking is also out of order (Top 3 > Top 2). | p. 43, 190 |
| D11 | **Stock-statement reconciliation (Annex F(a)).** FY24 differences use the opposite sign to later years. Sep-24 shows a ₹1,049.86 lakh gap that the risk factor calls "not material". | p. 279 |
| D12 | **MSME interest.** Annex G shows ₹17.36 lakh overdue to MSMEs at Jun-26 (₹4.54 lakh over a year), but the note says no interest applies. | p. 279–280 |
| D13 | **Doubtful receivables of ₹124.23 lakh** are included in trade receivables with no allowance booked. | p. 287–288 |
| D14 | **Interest under Section 234B/C not provided** for FY26 and Q1 FY27 (Annex ZB note 6). Unpaid income-tax provision is ₹590.05 lakh at Jun-26. | p. 296, 281 |

### Offer, objects and capital

| # | Finding | Where |
|---|---|---|
| O1 | **Working-capital object does not follow from the projection.** Projected FY27 working-capital gap is ₹7,672 lakh, below the actual ₹8,990 lakh at Jun-26 and ₹8,450 lakh at Mar-26. ₹3,300 lakh of proceeds is earmarked for working capital while short-term borrowings fall from ₹4,491 lakh to ₹2,000 lakh. In effect this is debt replacement. | p. 118–119 |
| O2 | **Repayment amounts chosen to reconcile.** Of the ₹1,460 lakh repayment, ₹353.37 lakh (Kotak CC, out of ₹3,414.70 lakh) and ₹481.40 lakh (ICICI CC, out of ₹529.86 lakh) are "reflected to reconcile" with the DRHP figure. | p. 124 |
| O3 | **Loan terms differ between Objects and Indebtedness:**<br>• Canara TL interest rates swapped (8.25% / 8.50% against 8.75% / 8.25%);<br>• GECL sanction date 15/11 vs 15/12/2021;<br>• SMFG sanction 28/11 vs 28/10/2024, with repayment starting 04/11/2024, before sanction and disbursement;<br>• Kotak TL repayment 48 instalments from Jan-24 vs 22 from Mar-26;<br>• GECL balance of ₹30.42 lakh at Sep-26 does not follow from ₹60.83 lakh at Jun-26 and ₹6.08 lakh a month. | p. 122–124, 318–326 |
| O4 | **Issue expenses of ₹986.12 lakh (13.68%)** include ₹360.50 lakh (5%) of SCSB and broker commission. The fee notes cap processing and selling commission at ₹1 lakh each. | p. 125–126 |
| O5 | **Capex quantities don't line up.** "20 BMCs at 5 locations" and "400 AMCUs at 400 villages … at 5 new VLC points", against a strategy of 150 → 350 VLCs and 10 new chilling centres. The AMCU GST line says "200 units" for 400. | p. 113–117, 200 |
| O6 | **Private placement price.** Capital Structure gives ₹151.66, but RF 77 and the WACA table give ₹151, and the cash received was ₹999.99 lakh (= ₹151). The ₹3.49 lakh premium "differential" received in Q1 FY27 does not equal 0.66 × 6,62,248 = ₹4.37 lakh. | p. 99–100, 66, 135, 269 |
| O7 | **2021 bonus (176:1) funded from securities premium, not "free reserves".** Premium was ₹493.21 lakh after the ₹2,748 loan conversion, and ₹0.17 lakh remained afterwards. | p. 99, 269 |
| O8 | **"Shares issued in last 12 months" (RF 77)** lists the March 2025 placement, 20 months before the prospectus. Capital Structure says no issue below the issue price in the last year. | p. 66, 101 |
| O9 | **QIB / MF split.** The MF portion "5% of net QIB or 2,400 shares" works out to 2,040 shares, rounded up to 3 lots. "Balance QIB portion up to 40,800" should be 38,400. | p. 9, 76 |
| O10 | **ISIN appears twice with different values:** INE1KBR01019 and INE1GUJ01014. | p. 2, 342, 354 |
| O11 | **Compliance officer phone** "+91 930179455" (nine digits) against +91 9243062625 elsewhere. Promoter age is 51 in one place and 53 in another. | p. 350, 244 vs 226 |
| O12 | **Borrowing totals use the wrong date.** RF 40 gives "As on March 31, 2026 … ₹4,996.10 lakh, 85.63% secured", but these are the 30 June figures. March was ₹5,268.45 lakh. RF 57 calls ₹649.64 lakh a director loan; the director loan is ₹560.39 lakh. | p. 50, 59 |
| O13 | **Pending Section 454 adjudication** (two SRNs dated 4 Jun 2026) is listed in the risk factors, but "Statutory/Regulatory actions: Nil". | p. 34 vs 329 |
| O14 | **ROC delay table errors:**<br>• due dates before event dates (#13, #17);<br>• filing dates before event dates (#27, #28);<br>• "6 days" for a 68-day delay (#18). | p. 31–34 |
| O15 | **LM track record.** The 180-day "over 50% discount" count for FY26 should be 2 (Studio LSD, Victory), not 1. Chittorgarh credits the LM with 9 listed IPOs; the prospectus lists 8. | p. 351–352 |
| O16 | **Capacity basis contradicts itself.** The text says 20 hours a day at 90% efficiency, but the numbers are 24-hour nameplate × 365 (36.5M L). The stated basis gives 27.4M L. | p. 40, 203 |
| O17 | **Farmer procurement.** The business section says about 20,000 L/day comes direct from farmers; actual is about 10,200 (FY26) to 12,800 (Q1) L/day, 9–11% of procurement. | p. 180, 185 |
| O18 | **Related-party data:**<br>• FY25 salary total printed 10.01, components sum to 25.60;<br>• FY26 % printed 0.28 (actual 0.18);<br>• MD remuneration Q1 4.62 vs 4.72. | p. 85, 230, 242 |

### Business-model observations for the reviewer (not arithmetic errors)

- **The D2C segment is the related-party sale.**
  - D2C revenue is 105.44 / 392.57 / 325.84 / 228.75.
  - Sales to Govindah Ventures LLP are 105.44 / 392.57 / 326.76 / 229.80. The LLP is promoter-controlled, has its
    office at the promoter's house, and has a non-compete with the company.
  - The "only D2C subscription platform in MP" (3,000 households, 45 agents) is therefore the LLP's.
- **Pass-through milk trading.**
  - Loose-milk sales (₹2,318 lakh Q1 / ₹7,791 lakh FY26) track purchases of stock-in-trade (₹2,168 / ₹6,907 lakh).
  - About 35–46% of revenue is resale.
- **Concentration and prepayment.**
  - Top 4 suppliers: 85–86% of purchases. Advances to suppliers: ₹2,903 lakh at Mar-26 (40 days).
  - Top 10 customers: about 88% of revenue.
  - Q1 wholesale revenue (₹3,099.20 lakh) equals the top 3 customers exactly.
- **Collection stress.**
  - Receivable days rose 64 → 67 → 76 → 91.
  - Three Section 138 cheque-dishonour cases filed in Oct 2026 (₹41.8 lakh).
  - ₹124 lakh doubtful receivables with no allowance.
- **Liquidity.**
  - Cash ₹14.72 lakh at Jun-26.
  - DSCR (Annex ZE) 0.37 for FY26.
  - ₹590 lakh income tax unpaid, and advance tax delayed every quarter.
- **Valuation basis.**
  - The disclosed P/E of 16.38 uses pre-issue EPS.
  - On post-issue shares it is 22.27, as Chittorgarh shows.
  - The peer "average" is overstated (D4).

### Across documents

| Check | Result |
|---|---|
| Fresh issue shares 40,49,600 | Prospectus = corrigendum (every edition) = article ✅ |
| Price band ₹169–178, lot 800, minimum 1,600 | Prospectus = article ✅ |
| Allotment 16 Dec, listing 18 Dec 2026 | Prospectus = article ✅ |
| Subscription 2.18×: 84.02 lakh bid ÷ 38.46 lakh offered = 2.185 | ✅; category-weighted ≈ 83.95 lakh |
| Market cap ₹272.17 cr; P/E 22.3 on FY26 PAT | Article = AUditor ✅ |
| Corrigendum says the RHP is on "the website of the NSE i.e. www.bseindia.com" | ❌ wrong exchange named |
| Corrigendum page refs (History p. 207, SEBI disclaimer p. 343) | RHP pagination; the prospectus has p. 221 / 344, so not comparable |

Open decisions are in `docs/REVIEW_QUESTIONS.md`.
