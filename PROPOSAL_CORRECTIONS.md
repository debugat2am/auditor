# AUditor · UC2 Phase 3 submission edits

Reviewed against the supplied 12-page proposal `document_12_.pdf`. This companion records the implementation changes and suggested submission edits. The original submission is unchanged.

## Scope and dates

Use **AUditor** throughout. The synthetic software baseline was committed on 9 December 2026 under the internal milestone name Phase 5.1. The proposal's 10–20 December Phase 4 window covers demonstration and validation. On Day 3, 12 December, only synthetic evidence is available. All L1–L6 figures are synthetic. No real Tonbo accuracy, latency or AU Bank clause verification has been established.

Page 1 includes the full Human Decision Authority statement in the PDF text. If it appears clipped in print, use this shorter version.

> AUditor helps analysts prepare IPO investment working papers. It links extracted values to source evidence, calculates financial metrics, checks policy and generates draft reports for human review. Investment decisions remain with the bank.

## Extraction and controls

On pages 2, 4–6 and 10–12, including Table 9 and risk R5, the proposal's initial target catalog covers **70 baseline fields, pending Day-1 reconciliation** (plus 2 Basis-for-Offer-Price self-reconciliation fields added in `field_catalog.yaml` v0.2 for a working total of 72). Baseline counts for Table 4.1:

| Domain | Baseline Fields (Working v0.2) |
|---|---:|
| Issuer profile | 8 |
| Offer structure | 13 |
| Financials and KPIs | 16 (18 in v0.2 with `nav_per_share` & `pe_ratio_at_cap_printed`) |
| Valuation and peers | 7 |
| Market and liquidity | 7 |
| Risks and governance | 7 |
| Objects of issue | 5 |
| Anchor book | 7 |
| Total | 70 (72 in v0.2) |

In Sections 3 and 4, the stack summary, Exhibit A, demo script, R1 and the contingency plan, describe RapidOCR (ONNX) as primary, Tesseract as local fallback, and PaddleOCR as optional/when installed. Re-OCR retries locally with the alternate available engine. Optional Gemini Vision transcribes only public price-band advertisement crops after analyst confirmation. Review suggestions before applying a documented override.

In Section 4.1 on page 6, keep Prompt-Injection Guard as control 6 and remove redundant bullets before the numbered controls. On page 8, keep the complete PC-04 free-float rule in a single table row.

## Policy and worked example

On pages 1, 2 and 10 use **10 checks, PC-01 through PC-10**. PC-07 covers post-listing monitoring. PC-08 checks the issuer limit, PC-09 the annual limit and PC-10 overall exposure. Page 8 also mentions an instrument limit. The current data model has no separate instrument limit. Confirm its scope with the policy owner before treating these checks as exhaustive. Human verification remains necessary for provisional clauses.

The synthetic example uses an ₹80–₹100 band and 25 crore shares. Against the ₹50 crore PC-06 cap, ₹42 crore existing exposure plus a ₹10 crore ticket leaves −₹2 crore headroom (FAIL). A ₹6 crore ticket leaves ₹2 crore (PASS). These outcomes apply to PC-06 alone.

## Real-data gate

When the organizer releases the RHP and supporting files, ingest them and annotate the incomplete benchmark with page, table and quote provenance. Reconcile all 70 fields and policy references against the supplied documents and validate against the benchmark schema. Remove the incomplete suffix only after verification. Keep internal policy and exposure files local.
