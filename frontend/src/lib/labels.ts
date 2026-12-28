/** Human labels for raw backend enums. The raw code is always kept for tooltips. */
const LABELS: Record<string, string> = {
  // Clearance gate
  BLOCKED_POLICY_FAIL: "Blocked: policy check failed",
  BLOCKED_EXCEPTIONS_OR_MANUAL_REVIEW: "Blocked: open exceptions or manual review",
  BLOCKED_PROVISIONAL_CLAUSES: "Blocked: clauses pending verification",
  BLOCKED_OPEN_CRITICAL: "Blocked: open critical items",
  BLOCKED_MANUAL_REVIEW: "Blocked: manual review needed",
  READY_WITH_CONDITIONS: "Ready for IC, with conditions",
  READY_FOR_IC_APPROVAL: "Ready for IC approval",
  READY_FOR_IC_REVIEW: "Ready for IC review",
  NOT_EVALUATED: "Not evaluated",
  PENDING_POLICY_EVALUATION: "Policy checks pending",
  PENDING_INTAKE: "Pending intake",
  PENDING_DAY_1_POLICY_VERIFICATION: "Clause not yet verified",
  PENDING_POLICY_VERIFICATION: "Clause not yet verified",
  // Verdicts & stages
  MANUAL_REVIEW: "Manual review",
  CONDITIONAL: "Conditional",
  PASS: "Pass",
  FAIL: "Fail",
  PRE_IC: "Pre-IC",
  POST_LISTING: "Post-listing",
  // Severity / status
  CRITICAL: "Critical",
  HIGH: "High",
  MEDIUM: "Medium",
  LOW: "Low",
  OPEN: "Open",
  RESOLVED: "Resolved",
  ACKNOWLEDGED: "Acknowledged",
  DRAFT: "Draft",
  APPROVED: "Approved",
  AWAITING_REASSESSMENT: "Awaiting reassessment",
  // Exceptions
  CONFLICTING_SOURCE_VALUES: "Conflicting sources",
  MISSING_MANDATORY_FIELD: "Missing mandatory field",
  STALE_SUPERSEDED_DATA: "Stale or superseded data",
  MISSING_PAGES: "Possible missing pages",
  LOW_CONFIDENCE_OR_TABLE: "Low-confidence reading",
  POLICY_BREACH_OR_AMBIGUITY: "Policy breach or ambiguity",
  UNSUPPORTED_CALCULATION: "Calculation does not reconcile",
  SELF_RECONCILE_MISMATCH: "Printed vs computed mismatch",
  DIFFERENT_DENOMINATOR: "Filing uses average net worth",
  // Field status
  EXTRACTED: "Extracted",
  OVERRIDDEN: "Overridden",
  CONFLICTING: "Conflicting",
  NEEDS_REVIEW: "Low confidence",
  MISSING_CRITICAL: "Missing (critical)",
  MISSING_NON_CRITICAL: "Missing",
  DERIVED: "Derived",
  // Scenarios
  ALLOTMENT_CR: "Allotment (INR Cr)",
  SHARES: "Shares",
  LOTS: "Lots",
  CONFIRMED_ZERO: "Confirmed nil",
  QUANTIFIED: "Quantified",
  UNKNOWN: "Not set",
  ACTIVE: "Active",
  SUPERSEDED: "Superseded",
  AWAITING_ASSESSMENT: "Awaiting assessment",
  // Case / offer
  FRESH: "Fresh issue",
  OFS: "Offer for sale",
  MIXED: "Fresh + OFS",
  MAINBOARD: "Mainboard",
  SME: "SME",
  // Documents & confidentiality
  AUTO: "Auto-detect",
  RHP: "Red Herring Prospectus",
  RHP_ADDENDUM: "RHP addendum",
  PRICE_BAND_AD: "Price-band advertisement",
  EXCHANGE_NSE_BSE: "Exchange issue notice (NSE/BSE)",
  ANCHOR_LETTER: "Anchor allocation letter",
  RATING_RATIONALE: "Credit rating rationale",
  INVESTMENT_POLICY: "Internal investment policy",
  EXPOSURE_SUMMARY: "Internal exposure summary",
  PUBLIC_SNAPSHOT: "Public market snapshot",
  SAMPLE_TEMPLATE: "Sample template",
  PUBLIC_FILING: "Public filing",
  LICENSED_EXTERNAL: "Licensed external data",
  INTERNAL_POLICY: "Internal policy (local only)",
  RESTRICTED_EXPOSURE: "Restricted exposure (local only)",
  // Periods, stages, statuses
  IPO_OFFER: "Offer terms",
  OPEN_FOR_BIDDING: "Open for bidding",
  NOT_APPLICABLE: "Not applicable",
  // Units
  INR: "INR",
  INR_CRORE: "INR Cr",
  INR_MILLION: "INR Mn",
  INR_LAKH: "INR lakh",
  PERCENT: "%",
  RATIO: "x",
  TEXT: "",
  ENUM: "",
  DATE: "",
  COUNT: "",
};

export function humanLabel(code: string | null | undefined): string {
  if (!code) return "—";
  if (code in LABELS) return LABELS[code] || code;
  const t = code.replace(/_/g, " ").toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

/** Unit suffix for display ("" for text-like units). */
export function unitLabel(unit: string | null | undefined): string {
  if (!unit) return "";
  return unit in LABELS ? LABELS[unit] : unit;
}

/** Banker labels for calculated metric codes. */
const METRIC_LABELS: Record<string, string> = {
  issue_size_floor_cr: "Issue size at floor price",
  issue_size_cap_cr: "Issue size at cap price",
  net_issue_size_cap_cr: "Net issue size at cap (after employee discount)",
  post_issue_mcap_floor_cr: "Post-issue market cap at floor",
  post_issue_mcap_cap_cr: "Post-issue market cap at cap",
  implied_pe_floor: "P/E at floor (printed basic EPS)",
  implied_pe_cap: "P/E at cap (printed basic EPS)",
  pre_offer_eps: "EPS on pre-offer shares",
  pre_offer_pe_floor: "P/E at floor (pre-offer shares EPS)",
  pre_offer_pe_cap: "P/E at cap (pre-offer shares EPS)",
  anchor_top_five_pct: "Anchor book: share of the five largest investors",
  anchor_top_ten_pct: "Anchor book: share of the ten largest investors",
  revenue_cagr_pct: "Revenue growth per year (CAGR)",
  ebitda_cagr_pct: "EBITDA growth per year (CAGR)",
  pat_cagr_pct: "PAT growth per year (CAGR)",
  enterprise_value_floor_cr: "Enterprise value at floor",
  enterprise_value_cap_cr: "Enterprise value at cap",
  ev_ebitda_floor: "EV / EBITDA at floor",
  ev_ebitda_cap: "EV / EBITDA at cap",
  peer_median_pe: "Peer median P/E",
  pe_premium_floor_pct: "P/E premium or discount to peer median at floor",
  pe_premium_cap_pct: "P/E premium or discount to peer median at cap",
  price_to_book_floor: "Price to book at floor",
  price_to_book_cap: "Price to book at cap",
  post_issue_free_float_pct: "Post-issue free float",
  ebitda_margin_latest_pct: "EBITDA margin (latest FY)",
  pat_margin_latest_pct: "PAT margin (latest FY)",
  reconciled_ronw_pct: "Return on net worth (recomputed)",
  roe_ronw_pct: "Return on net worth",
  reconciled_debt_to_equity: "Debt / equity (recomputed)",
  nav_per_share: "NAV per share",
  scenario_proposed_allotment_cr: "Scenario allotment",
  scenario_bank_holding_pct: "Bank holding after allotment",
  scenario_post_deal_group_exposure_cr: "Post-deal group exposure",
  scenario_stop_loss_trigger_inr: "Stop-loss trigger price",
  industry_allotment_cr: "Industry / group allotment",
  self_reconcile_offer_shares_delta: "Check: fresh + OFS = total offer shares",
  self_reconcile_post_shares_delta: "Check: pre-issue + fresh = post-issue shares",
  self_reconcile_pe_cap: "Check: printed P/E vs cap ÷ EPS",
};

export function metricLabel(code: string): string {
  if (METRIC_LABELS[code]) return METRIC_LABELS[code];
  const growth = code.match(/^revenue_yoy_growth_(fy\d+)_pct$/);
  if (growth) return `Revenue growth ${growth[1].toUpperCase()} (YoY)`;
  return fieldLabel(code);
}

const ACRONYMS = new Set(["ipo", "rhp", "pat", "eps", "ebitda", "pe", "nav", "cin", "qib", "nii", "rii", "ofs", "brlm", "ev", "kpi", "ronw", "roe", "inr", "nse", "bse", "sme", "isin", "fy"]);

/** "price_band_cap" -> "Price band cap"; keeps finance acronyms upper-case. */
export function fieldLabel(name: string | null | undefined): string {
  if (!name) return "—";
  const words = name.split("_").filter(Boolean).map((w) => (ACRONYMS.has(w) ? w.toUpperCase() : w));
  const text = words.join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Audit action codes -> plain-English event names. */
const ACTION_LABELS: Record<string, string> = {
  CASE_CREATED: "Case created",
  DOCUMENT_INGESTED: "Document indexed",
  DOCUMENT_SUPERSEDED: "Document superseded",
  SCENARIO_FORKED_FROM_APPROVED: "Scenario forked after approval",
  DUPLICATE_DOCUMENT_REJECTED: "Duplicate document rejected",
  LOCAL_ISOLATED_EXTRACTION: "Confidential document read locally",
  EXTRACTION_RUN_COMPLETED: "Extraction completed",
  EXTRACTION_EXCEPTIONS_RECOUNTED: "Exceptions re-counted after recalculation",
  POLICY_RE_EVALUATED: "Policy checks re-run",
  OFFER_STRUCTURE_SET_FROM_EVIDENCE: "Offer structure set from filing",
  FIELD_OVERRIDDEN: "Reviewer override",
  APPROVAL_EXPIRED: "Approval expired",
  EXPOSURE_SOURCE_CHOSEN: "Exposure file chosen",
  VERDICTS_CHANGED: "Policy verdicts changed",
  NARRATIVE_DRAFTED: "Key risks drafted",
  NARRATIVE_ACCEPTED: "Key risks accepted",
  NARRATIVE_REJECTED: "Key risks rejected",
  CASE_SEGMENT_CHANGED: "Case segment changed",
  ANNUAL_LIMIT_REVIEWED: "Annual limit evidence recorded",
  EXCEPTION_RESOLVED: "Exception resolved",
  EXCEPTION_ACKNOWLEDGED: "Exception acknowledged",
  REVIEW_COMMENT_ADDED: "Reviewer note",
  SCENARIO_CREATED: "Scenario created",
  SCENARIO_APPROVED: "Scenario approved",
  EXCEL_PARITY_VERIFIED: "Workbook parity verified",
  EXCEL_PARITY_MISMATCH: "Workbook parity mismatch",
  IC_NOTE_DOCX_PDF_SYNCED: "IC Note DOCX/PDF synchronised",
  IC_NOTE_SYNC_WARNING: "IC Note sync warning",
  EXPORT_BUNDLE_GENERATED: "Deliverable pack generated",
  RE_OCR_RUN: "Re-OCR run",
  VISION_FALLBACK_REFUSED: "Vision fallback refused",
  POLICY_CLAUSE_VERIFIED: "Policy clause verified",
  MANUAL_BASELINE_RECORDED: "Timing recorded for the effort ledger",
  VISION_FALLBACK_USED: "Vision fallback used",
  VISION_FALLBACK_NOT_CONFIGURED: "Vision fallback not configured",
};

export function actionLabel(code: string): string {
  return ACTION_LABELS[code] ?? humanLabel(code);
}

export type PillKind = "fail" | "conditional" | "pass" | "review" | "info";

export function pillKindFor(code: string | null | undefined): PillKind {
  const c = (code ?? "").toUpperCase();
  if (c === "FAIL" || c === "CRITICAL" || c === "CONFLICTING" || c === "MISSING_CRITICAL" || c.startsWith("BLOCKED")) return "fail";
  if (c === "CONDITIONAL" || c === "HIGH" || c === "NEEDS_REVIEW" || c.startsWith("PENDING")) return "conditional";
  if (c === "PASS" || c.startsWith("READY") || c === "RESOLVED" || c === "ACKNOWLEDGED" || c === "DONE" || c === "EXTRACTED" || c === "OVERRIDDEN" || c === "DERIVED" || c === "APPROVED") return "pass";
  if (c.includes("REVIEW")) return "review";
  return "info";
}


/** Replace backend codes embedded in free text (exception details, audit notes) with banker labels. */
export function humanizeText(text: string | null | undefined): string {
  if (!text) return "";
  return text
    .replace(/\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/g, (code) => (code in LABELS && LABELS[code] ? LABELS[code] : code))
    .replace(/(?<![\w./-])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w.-])/g, (name) => fieldLabel(name));
}
