# Atomberg Technologies Limited: real-filing extraction run (20 Dec 2026)

This is the first run of the AUditor pipeline on a real mainboard IPO, using public filings only. It used a temporary database, `LLM_PROVIDER=offline` and `OFFICE_BACKEND=libreoffice`. No document or database was committed. The Govindah Nutrition run is deferred.

## Inputs

| Document | Type uploaded | Pages | Notes |
|---|---|---|---|
| BSE issue page (`BSEINDIA.pdf`) | `EXCHANGE_NSE_BSE` | 3 | Browser print of 20 Dec 2026 |
| BSE demand schedule | `EXCHANGE_NSE_BSE` | 2 | Last updated 15 Dec 2026, 5:00 PM |
| Exchange notice 20261210-57 | `EXCHANGE_NSE_BSE` | 2 | Anchor allocation notice, 10 Dec 2026 |
| Anchor intimation letter | `ANCHOR_LETTER` | 5 | 53 allocations, MF sub-table and insurer sub-table |
| RHP dated 6 Dec 2026 | `RHP` | 586 | **Rebuilt from pasted text, not the original PDF.** See the caveat below. |

Duplicate uploads had identical hashes and were processed once. One other upload, a 16-page newspaper file, was set aside here as another company's intimation because its first page is a Niyogin Fintech (BSE 538772) letter. **Correction:** pages 2–15 are the Govindah Nutrition RHP corrigendum; it is processed in `docs/GOVINDAH_RUN_REPORT.md`.

**RHP caveat:** the original RHP PDF was not supplied. Its text, 581 pages with page 279 unreadable, was rebuilt into a PDF with one page per printed page. The rebuild places numbers and period headers in columns so that the geometric table parser can run, but spanning or wrapped headers in the original cannot be reproduced faithfully. RHP coverage figures below are therefore indicative. The original PDF should be re-run.

## Results

| | Before fixes | After fixes |
|---|---|---|
| Field rows extracted | 40 | **166** |
| Missing critical fields | 42 | 26 |
| Missing non-critical fields | 31 | 26 |
| Anchor allocation rows captured | 12 of 53 | **53 of 53** (sum 4,69,61,517, matching the letter's total) |
| Independent citation re-check | — | 166 of 166 values pass; 7 of 7 metrics pass |
| Source conflicts | 0 | 0 |

Part of the before figure came from the first text rebuild, which had no columns and no ₹ glyph. The fixes listed below were confirmed with synthetic geometry tests, so they do not rely on the rebuild.

### Pipeline bugs found and fixed

1. **Interim columns mislabelled as fiscal years** (`restated_table_parser.py`). Some headers span bare years, for example "As at September 30, | As at March 31," over "2026 2025 2026 2025 2024". The March-31 fallback converted every bare year to `FY`, so the Sep-2025 column was stored as **FY25**: revenue 6,518.55 sat beside the true FY25 9,595.12. Header fragments without a year are now attached to every column beneath them.
2. **"As of" and "Six month period ended … / Financial Year" headers were not parsed** at all. "As of" was absent from the header vocabulary and from `normalise_period`. Atomberg's KPI tables for EBITDA, borrowings, net worth and RoNW use these headers.
3. **"Total equity and liabilities" read as net worth.** It equals total assets: 13,205.27 against total equity of 2,647.40.
4. **Anchor allocation table cut off at page 1.** Continuation pages repeat no header. The table is now followed through its serial numbers to the Total row. The mutual-fund and insurer sub-tables, which renumber from 1, are not read as allocations.
5. **Anchor letter wording not matched.** "allocation of X Equity Shares, to Anchor Investors at Anchor Investor Allocation Price" (no "in aggregate", no "the") left the anchor price missing. "domestic mutual funds, which have applied through a total of 29 schemes" left the scheme count missing.
6. **False printed page labels.** Anchor pages were labelled "127", the anchor price repeated on every row. Page 3 was labelled "IM", from "PGIM India…" read as "Pg" plus roman numerals.
7. **BSE pages not read.** The pipeline did not read:
   - lot size ("Market Lot 118 / Minimum Bid Quantity 118"),
   - segment ("MainBoard"),
   - demand-schedule multiples: QIB 67.28x, NII 55.04x, RII 31.00x, total 57.08x,
   - the timestamp,
   - the exchange anchor notice (4,69,61,517 shares at ₹127).

   A multiple is accepted only if it is within 0.01 of bid ÷ offered.
8. **RHP cover table of a mixed offer** was not matched. It holds the issue mode, the OFS of 71,225,656 shares, the fresh issue of ₹4,250.00 million (425 crore) and the pre-offer shares of 515,251,381. Fresh-issue shares stay `[●]` until pricing and are never inferred.
9. **Agreeing documents dropped.** When two documents agreed, only the top-ranked one was kept. The anchor letter now appears as a corroborating source for the exchange notice's figures.

Regression tests: `backend/tests/test_real_layout_regressions.py`, with synthetic values only.

### Cross-document checks (all reconcile)

| Check | Result |
|---|---|
| Anchor: per-row shares × ₹127 = amount (53 rows) | All match |
| Anchor totals: 46,961,517 shares, ₹5,96,41,12,659 | Sums match; MF 25,145,951 (53.55%) and insurers 3,149,796 (6.71%) match |
| Anchor = 60% of QIB (46,961,517 ÷ 78,269,196) | 60.00% |
| Net offer split QIB / NII / RII | 75.00% / 15.00% / 10.00% |
| NII: more-than-₹10 lakh bucket = two-thirds | 0.6667 |
| BSE issue size 5,77,36,392 = QIB + NII + RII + employee (net of anchor) | Matches |
| Max bid QIB 5,73,97,324 and NII 2,60,89,682 = categories rounded down to lot 118 | Match |
| Demand schedule sub-rows sum to category rows; every multiple = bid ÷ offered | All match |
| Price band ₹120–127, face value ₹10, dates 11–15 Dec, BRLMs, registrar | Consistent across BSE page, notice, anchor letter and RHP |
| Implied total offer 104,697,909 shares; fresh 33,472,253 after OFS | Fresh value is ₹4,247.9 million if employees pay ₹118, within the ₹4,250 million cap. The ₹9 employee discount is inferred from ₹40 million ÷ 338,983 shares, not read from a document. |

### Discrepancies and observations in the RHP

- **Net worth definition.** The pipeline takes "Total Equity", which includes non-controlling interest: FY26 1,861.46; Sep-26 2,647.40. The RHP's own "Net worth" is 2,220.37 and 2,714.83, attributable to owners. That figure also differs by 1.02 from the balance-sheet "Equity attributable to owners" of 2,219.35. As a result, AUditor's reconciled FY26 RoNW is **−79.98%**, while the RHP prints **(67.05%)**. **Decision needed:** which definition the IC Note should use.
- **RoNW mixes bases.** The RHP divides total PAT, including the NCI share, by owners' net worth: 158.96 ÷ 2,714.83 = 5.86%. Owners' H1 PAT is 261.32.
- **H1 FY27 profit came from exceptional income.** Loss before exceptional items was (771.46); exceptional income was +930.42; PAT was 158.96. EBITDA of 902.08 starts from PAT, so it includes the exceptional gain.
- **Margins use different bases.** AUditor's PAT margin is on total income: FY26 −11.24%. Margins on revenue would be −11.51%.
- Page cross-references are inconsistent: "Objects of the Offer" is cited as page 181 and 182, and "Basis for Offer Price" as page 195 and 196.
- The pledge of 19,169,584 promoter shares, the GST show-cause notices of ₹3,767.45 million and the indirect-tax contingency of 145.06% of net worth are disclosed. Extracting them as risk flags is not covered yet.
- **PC-03 FAIL is genuine.** There are restated losses in FY24, FY25 and FY26.

### Still missing, and why

| Field group | Reason |
|---|---|
| Credit rating (PC-01) | No rating document in the bundle |
| Fresh-issue shares, total offer shares, post-issue shares | `[●]` in the RHP until pricing; not inferred. A reviewer can enter 104,697,909 with rationale. At ₹127 this is an issue of about ₹1,329.7 crore, which would **fail PC-02 (≥ ₹2,000 crore)**. |
| Peer metrics | The RHP says there are no comparable listed peers. These should become "not applicable" with a citation rather than missing-critical. Design gap. |
| `pure_ofs_na_flag` | Meaningful only for pure-OFS offers. It should be "not applicable" for a mixed offer. Design gap. |
| EBITDA, total debt, RoNW, ROCE, D/E | Present in KPI tables with spanning headers. The parser fix should capture them from the original PDF; the text rebuild cannot reproduce those headers. |
| Promoters, sector, registered office, issuer name, litigation, objects, auditor, subsidiaries, contingent liabilities | RHP patterns are tuned to one earlier layout and do not match Atomberg's wording. Open item. |
| Issue status | The BSE page has no explicit "Closed" status label; status is never inferred from dates. |
