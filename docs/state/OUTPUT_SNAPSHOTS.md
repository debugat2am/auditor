# Output snapshots

13 Dec 2026 UTC · `eca53eb` · Synthetic Benchmark Aero Ltd · `deal-4569f114fc` · extraction `run-34d6686c90` · export `exp-cd8bf66456`

Source: isolated `backend/scripts/run_phase5_evaluation.py` run. All five JSON examples project actual SQLite columns. Nested JSON columns are decoded. IDs and timestamps change each run. No real issuer or bank records appear here.

## Extracted field

```json
{
  "field_id": "fld-312d71d859",
  "field_name": "price_band_floor",
  "raw_value": "210",
  "raw_unit": "INR",
  "period": "IPO_OFFER",
  "file_name": "synthetic_nse_issue_info.pdf",
  "section_ref": "General Filing",
  "pdf_page_index": 1,
  "confidence": 1.0,
  "val_status": "EXTRACTED"
}
```

## Calculated metric

```json
{
  "calc_id": "calc-8bf008af85",
  "metric_code": "issue_size_floor_cr",
  "unrounded_dec_str": "252",
  "formula": "=IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C10)),C7<=0,C10<=0),\"N/A - Missing Share/Floor\",(C7*C10)/10000000)",
  "input_lineage_json": {"total_offer_shares": {"field_id": "fld-e9f0b1753e", "field_name": "total_offer_shares", "value": "12000000", "unit": "SHARES", "period": "IPO_OFFER", "acct_basis": "NOT_APPLICABLE", "status": "EXTRACTED", "source": "synthetic_rhp_draft.pdf (p.1)", "overridden": false}, "price_band_floor": {"field_id": "fld-312d71d859", "field_name": "price_band_floor", "value": "210", "unit": "INR", "period": "IPO_OFFER", "acct_basis": "NOT_APPLICABLE", "status": "EXTRACTED", "source": "synthetic_nse_issue_info.pdf (p.1)", "overridden": false}},
  "period": "IPO_OFFER",
  "unit": "INR_CRORE",
  "exc_status": "OK",
  "excel_cell": "01_Offer_Summary!C13"
}
```

## Compliance test

```json
{
  "test_id": "cmp-b964e169e7",
  "rule_id": "PC-02",
  "policy_clause": "PENDING_DAY_1_POLICY_VERIFICATION [PROVISIONAL — UNVERIFIED POLICY CLAUSE]",
  "threshold": ">= INR 2000.00 Cr",
  "actual_val": "1050.00–1100.00 Cr",
  "status_4state": "FAIL",
  "reviewer_note": null
}
```

## IC note section

```json
{
  "section_id": "sec-4dbc239fb7",
  "deal_id": "deal-4569f114fc",
  "section_name": "1. Executive Appraisal Summary & Recommendation Status",
  "order_idx": 1,
  "verified_facts_json": [],
  "calculated_facts_json": {},
  "narrative_placeholders": "This draft appraisal evaluates Synthetic Benchmark Aero Ltd [EXTRACTED] under deal cut-off date 2026-10-15. Under Scenario v1 (ACTIVE) [SCENARIO] proposing 5.00 INR_CRORE [SCENARIO], implied post-issue market capitalization at the cap price is 1100.00 INR_CRORE [CALCULATED] and issue size is 264.00 INR_CRORE [CALCULATED]. Automated system gate status is BLOCKED_POLICY_FAIL; human Investment Committee sign-off is required.",
  "sources_json": [],
  "rev_status": "DRAFT"
}
```

## Audit event

```json
{
  "event_id": "evt-65b0bc03bda5",
  "actor_id": "eval_reviewer",
  "action_type": "FIELD_OVERRIDDEN",
  "ts": "2026-12-13 09:49:45.557440",
  "before_json": {"raw_value": "225", "raw_unit": "INR", "prior_val_status": "CONFLICTING"},
  "after_json": {"revised_value": "220", "revised_unit": "INR", "normalized_revised_dec": "220", "val_status": "OVERRIDDEN"},
  "reason": "Synthetic benchmark conflict resolution",
  "version_tag": "v0.1"
}
```

## Exception report

First five rows in workbook order from `02_Exceptions_Detail`, including the resolved conflict. The candidate payload column is omitted.

```text
Exception ID | Category | Severity | Status | Trigger Detail
exc-e273792df7 | CONFLICTING_SOURCE_VALUES | CRITICAL | RESOLVED | price_band_cap (IPO_OFFER): Exact divergence (INR): EXCHANGE_NSE_BSE='225' vs PRICE_BAND_AD='220'
exc-f5ce200e6c | MISSING_MANDATORY_FIELD | CRITICAL | OPEN | peer_company_names (valuation_peers) absent across active SOT documents -> [DATA UNAVAILABLE].
exc-9e473d65b0 | MISSING_MANDATORY_FIELD | CRITICAL | OPEN | peer_ev_ebitda (valuation_peers) absent across active SOT documents -> [DATA UNAVAILABLE].
exc-72cda3a87b | MISSING_MANDATORY_FIELD | CRITICAL | OPEN | peer_ronw_pct (valuation_peers) absent across active SOT documents -> [DATA UNAVAILABLE].
exc-23adb39fef | MISSING_MANDATORY_FIELD | CRITICAL | OPEN | nii_subscription_times (market_liquidity) absent across active SOT documents -> [DATA UNAVAILABLE].
```

## IC note

Section 3 of the DOCX. Each table row occupies one line and pipes separate cells.

```text
3. Offer Structure, Pricing & Timeline
Offer Parameter | Value | Tag | Source / Lineage Citation
IPO Segment | MAINBOARD | EXTRACTED | [synthetic_rhp_draft.pdf, PDF p.1 / Pr.1]
Issue Structure / Mode | MIXED | EXTRACTED | [synthetic_rhp_draft.pdf, PDF p.1 / Pr.1]
Face Value | 10.00 INR | EXTRACTED | [synthetic_rhp_draft.pdf, PDF p.1 / Pr.1]
Price Band Floor | 210.00 INR | EXTRACTED | [synthetic_nse_issue_info.pdf, PDF p.1 / Pr.1]
Price Band Cap | 220.00 INR | OVERRIDDEN | [Override by eval_reviewer via PRICE_BAND_AD:synthetic_fe_price_band_scanned.pdf (p.1); Orig: synthetic_nse_issue_info.pdf, PDF p.1 / Pr.1]
Bid Lot Size | 65 SHARES | EXTRACTED | [synthetic_nse_issue_info.pdf, PDF p.1 / Pr.1]
Total Offer Shares | 12,000,000 SHARES | EXTRACTED | [synthetic_rhp_draft.pdf, PDF p.1 / Pr.1]
Fresh Issue Shares | 8,000,000 SHARES | EXTRACTED | [synthetic_rhp_draft.pdf, PDF p.1 / Pr.1]
Offer for Sale (OFS) Shares | 4,000,000 SHARES | EXTRACTED | [synthetic_rhp_draft.pdf, PDF p.1 / Pr.1]
Calculated Issue Size (Cap) | 264.00 INR_CRORE | CALCULATED | [Calc Engine: issue_size_cap_cr | 01_Offer_Summary!C14 | =IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C11)),C7<=0,C11<=0),"N/A - Missing Share/Cap",(C7*C11)/10000000)]
Offer Shares Sum Check Delta | 0 SHARES | CALCULATED | [Calc Engine: self_reconcile_offer_shares_delta | 01_Offer_Summary!C15 | =IF(OR(NOT(ISNUMBER(C7)),NOT(ISNUMBER(C8)),NOT(ISNUMBER(C9))),"N/A - Missing Offer Split",(C8+C9)-C7)]
Bid Open Date | 2026-10-12 | EXTRACTED | [synthetic_fe_price_band_scanned.pdf, PDF p.1 / Pr.1]
Bid Close Date | 2026-10-14 | EXTRACTED | [synthetic_fe_price_band_scanned.pdf, PDF p.1 / Pr.1]
```

## Audit CSV

Header and first two records in export order.

```csv
event_id,deal_id,ts,actor_id,role,action_type,source_ref,version_tag,reason,before_json,after_json
evt-6a5991925a68,deal-4569f114fc,2026-12-13T09:49:35.432047,eval_harness,ANALYST,CASE_CREATED,UI_CASE_CREATION,v0.1,Initial Phase 1 IPO appraisal deal creation,,"{""issuer_name"": ""Synthetic Benchmark Aero Ltd"", ""segment"": ""MAINBOARD"", ""offer_type"": ""MIXED"", ""appraisal_as_of_date"": ""2026-10-15"", ""is_synthetic_demo"": true}"
evt-4955a225a541,deal-4569f114fc,2026-12-13T09:49:35.966758,synthetic_demo,ANALYST,DOCUMENT_INGESTED,doc-53dd5703de:synthetic_rhp_draft.pdf,v0.1,Ingested (explicit_upload_tag),,"{""doc_type"": ""RHP"", ""source_tier"": 1, ""confidentiality"": ""PUBLIC_FILING"", ""sha256"": ""d03cd7df782f12049c8eeb6bd9486982b53087c68b3211a3a2cb269f9a5d619c"", ""pages"": 3, ""ocr_pages"": 0}"
```
