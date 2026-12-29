export interface HealthResponse {
  status: "ok" | "degraded";
  app_name: string;
  version: string;
  python_version: string;
  database: {
    url: string;
    journal_mode: string;
    foreign_keys_enabled: boolean;
    table_count: number;
    tables: string[];
    seeded_policy_rules: number;
    seeded_roles: number;
  };
  configs: {
    field_catalog_count: number;
    field_catalog_reconciled: boolean;
    sot_matrix_routes: number;
    policy_rules_yaml_count: number;
    allocation_profiles: string[];
  };
  storage: {
    root: string;
    writable: boolean;
    subdirectories: Record<string, boolean>;
  };
  capabilities: {
    ocr: {
      selected: string;
      preferred: string;
      python_version: string;
      providers: Record<string, boolean>;
    };
    office: {
      preferred: string;
      selected: string;
      com: Record<string, unknown>;
      libreoffice: Record<string, unknown>;
    };
    llm: {
      configured_provider: string;
      active_provider: string;
      active_mode: string;
      gemini_sdk_installed: boolean;
      gemini_api_key_configured: boolean;
      restricted_tiers_blocked_externally: string[];
    };
  };
  /** True when the backend runs with PUBLIC_DEMO_MODE (read-only, synthetic-only, redacted health). */
  public_demo_mode?: boolean;
}

export interface PolicyRuleSummary {
  rule_id: string;
  lifecycle_stage: string;
  clause_ref: string;
  verified: boolean;
  threshold_expr: string;
  uc2_verbatim_rule: string;
}

export interface CaseCreate {
  issuer_name: string;
  segment: "MAINBOARD" | "SME";
  offer_type: "FRESH" | "OFS" | "MIXED" | "UNKNOWN";
  appraisal_as_of_date: string;
  prepared_by: string;
  is_synthetic_demo: boolean;
}

export interface CaseSummary {
  deal_id: string;
  issuer_name: string;
  segment: string;
  offer_type: string;
  appraisal_as_of_date: string;
  active_ver: string;
  status: string;
  is_synthetic_demo: boolean;
  prepared_by: string;
  approved_by: string | null;
  created_at: string;
  updated_at: string;
  document_count: number;
  extracted_fields_count: number;
  pending_fields_count: number;
  open_conflicts_count: number;
  open_exceptions_count: number;
  policy_gate_status: string;
}

export interface AuditEventSummary {
  event_id: string;
  deal_id: string;
  actor_id: string;
  role: string;
  action_type: string;
  ts: string;
  source_ref: string | null;
  before_json?: string | null;
  after_json?: string | null;
  reason: string | null;
  version_tag: string;
}

export interface CaseDetail extends CaseSummary {
  recent_audit_events: AuditEventSummary[];
  seeded_policy_rules_count: number;
  exceptions_count?: number;
}

export interface DocumentSummary {
  doc_id: string;
  deal_id: string;
  file_name: string;
  doc_type: string;
  source_tier: number;
  version_dt: string | null;
  source_owner: string;
  confidentiality: string;
  local_only_isolated: boolean;
  sha256: string;
  supersedes_doc_id: string | null;
  is_active: boolean;
  is_synthetic_doc: boolean;
  page_count: number;
  ocr_pages_count: number;
  digital_pages_count: number;
  retrieval_ts: string | null;
  ingest_ts: string;
}

export interface DocumentPageInfo {
  page_id: string;
  doc_id: string;
  pdf_page_index: number;
  printed_page_label: string | null;
  char_count: number;
  ocr_used: boolean;
  ocr_conf: number | null;
  tables_count: number;
  text_preview: string;
  png_url: string | null;
}

export interface DocumentDetail extends DocumentSummary {
  pages: DocumentPageInfo[];
}

export interface DocumentUploadResponse {
  status: string;
  document: DocumentSummary;
  warnings: string[];
  pages_indexed: number;
  ocr_pages: number;
  digital_pages: number;
  tables_detected: number;
  metadata_extra: Record<string, unknown>;
}

export interface ExtractedFieldView {
  field_id: string;
  deal_id: string;
  doc_id: string | null;
  doc_name: string | null;
  doc_type: string | null;
  source_tier: number | null;
  confidentiality: string | null;
  page_id: string | null;
  run_id: string | null;
  field_name: string;
  domain: string;
  sot_domain: string;
  is_mandatory: boolean;
  missing_severity: string;
  raw_value: string | null;
  raw_unit: string | null;
  norm_dec: string | null;
  norm_unit: string | null;
  period: string;
  acct_basis: string;
  section_ref: string | null;
  pdf_page_index: number | null;
  printed_page_label: string | null;
  verbatim_quote: string | null;
  crop_url: string | null;
  page_png_url: string | null;
  extraction_method: string;
  confidence: number;
  confidence_basis: string | null;
  val_status: string;
  override_value?: string | null;
  override_unit?: string | null;
  override_basis?: string | null;
  override_by?: string | null;
  override_reason?: string | null;
  /** Same-value readings on other pages or bases, folded into this row as evidence. */
  corroborating_sources?: CorroboratingSource[];
}

export interface CorroboratingSource {
  doc_id: string;
  doc_name: string;
  page_id?: string | null;
  pdf_page_index: number;
  printed_page_label?: string | null;
  section_ref?: string | null;
  acct_basis: string;
  raw_value: string;
  verbatim_quote?: string | null;
  extraction_method?: string | null;
}

export interface ExceptionView {
  exception_id: string;
  deal_id: string;
  category: string;
  severity: string;
  linked_entity_type: string;
  linked_entity_id: string;
  conflict_candidates: Array<Record<string, unknown>>;
  trigger_detail: string;
  resolution_status: string;
}

export interface CoverageSummary {
  catalog_version: string;
  catalog_reconciled_with_detailed_data_doc: boolean;
  catalog_reconciliation_notice: string;
  total_catalog_fields: number;
  critical_catalog_fields: number;
  populated_catalog_fields: number;
  not_applicable_fields?: number;
  applicable_catalog_fields?: number | null;
  populated_pct: number;
  provisional_only_fields?: number;
  disputed_only_fields?: number;
  partly_held_fields?: number;
  value_rows?: number;
  usable_value_rows?: number;
  cited_populated_fields: number;
  cited_value_rows?: number;
  cited_pct: number | null;
  missing_critical_count: number;
  missing_non_critical_count: number;
  conflicting_fields_count: number;
  needs_review_count: number;
  open_exceptions_count: number;
  local_isolated_docs_count: number;
  external_llm_calls_made: number;
}

export interface ExtractionRunResponse {
  run_id: string;
  deal_id: string;
  model_name: string;
  temperature: number;
  duration_ms: number;
  run_ts: string;
  docs_scanned: number;
  local_only_isolated_docs: string[];
  coverage: CoverageSummary;
  fields: ExtractedFieldView[];
  exceptions: ExceptionView[];
}

export interface FieldsListResponse {
  coverage: CoverageSummary;
  fields: ExtractedFieldView[];
}

export interface CalculatedMetricView {
  calc_id: string;
  deal_id: string;
  scenario_id: string | null;
  metric_code: string;
  formula: string;
  formula_variant: string;
  input_lineage: Record<string, unknown>;
  unrounded_dec_str: string | null;
  rounded_display_str: string | null;
  unit: string;
  period: string;
  stub_flag: boolean;
  parity_ok: boolean | null;
  excel_cell: string | null;
  exc_status: string;
}

export interface ComplianceTestView {
  test_id: string;
  deal_id: string;
  rule_id: string;
  rule_name: string;
  scenario_id: string | null;
  lifecycle_stage: string;
  policy_clause: string;
  is_provisional_rule: boolean;
  threshold: string;
  actual_val: string | null;
  headroom: string | null;
  status_4state: "PASS" | "FAIL" | "CONDITIONAL" | "MANUAL_REVIEW";
  auto_blocked_flag: boolean;
  explanation: string;
  inputs_lineage: Record<string, unknown>;
  reviewer_note: string | null;
}

export interface ScenarioCreate {
  input_mode: "SHARES" | "LOTS" | "ALLOTMENT_CR";
  lots_or_shares: string;
  assumed_price_inr: string;
  observed_price_inr?: string;
  post_cutoff_mvmt: "UNKNOWN" | "CONFIRMED_ZERO" | "QUANTIFIED";
  post_cutoff_mvmt_cr?: string;
  author: string;
  notes?: string;
}

export interface ScenarioView {
  scenario_id: string;
  deal_id: string;
  input_mode: string;
  lots_or_shares: string;
  assumed_price_inr: string | null;
  proposed_shares_calc: string | null;
  proposed_allotment_cr: string | null;
  observed_price_inr: string | null;
  stop_loss_trigger_inr: string | null;
  post_cutoff_mvmt: string;
  post_cutoff_mvmt_cr: string | null;
  scenario_ver: number;
  parent_scenario_id: string | null;
  author: string;
  status: string;
  approved_by: string | null;
  approved_at: string | null;
  notes: string | null;
  created_at: string;
  /** Set when the lot size behind the saved share count has changed. */
  quantity_issue?: string | null;
}

export interface FieldOverrideCreate {
  field_id: string;
  revised_value: string;
  revised_unit?: string;
  /** Financial year, needed when supplying a missing annual figure. */
  period?: string;
  /** Only when the source does not say whether the figure is consolidated or standalone. */
  acct_basis?: string;
  selected_src?: string;
  reason: string;
}

export interface AnnualLimitReviewCreate {
  scenario_id: string;
  financial_year: string;
  approved_limit_cr: string;
  utilised_cr: string;
  basis: "ALLOTMENT" | "SUBSCRIPTION";
  clause_ref: string;
  limit_doc_id: string;
  limit_page: number;
  usage_doc_id: string;
  usage_page: number;
  reason: string;
  /** Evidence shown when the form was opened; the server refuses an older one. */
  evidence_revision: string;
  /** Every other active policy or exposure file, and why none of them governs. */
  set_aside_doc_ids: string[];
  source_choice_reason?: string;
}

export interface ExposureConflict {
  label: string;
  options: { doc_id: string; file_name: string; value: string }[];
}

export interface CaseChanges {
  since: { at: string; by: string; action: string; reason: string | null } | null;
  documents: { doc_id: string; file_name: string; doc_type: string; extracted: boolean; replaces: string | null; lines: { page: number; text: string }[] }[];
  verdicts: { rule_id: string; before: string; after: string; why: string }[];
  reviewed_source: {
    file_name: string; page: number; utilised_cr: string; reviewer: string;
    lines: { page: number; text: string }[]; replaced_by_new_review: boolean;
  } | null;
  conflicts: string[];
}

export interface KeyRisksDraft {
  draft_id: string;
  origin: "AI" | "TEMPLATE";
  model_name: string;
  status: "PENDING" | "ACCEPTED" | "REJECTED";
  note: string;
  sentences: { excerpt_id: string; sentence: string; text: string; file_name: string; page: number }[];
  reviewed_by: string | null;
  review_reason: string | null;
  created_at: string;
  /** False once the evidence has changed. */
  current: boolean;
}

export interface ExportHistoryItem {
  export_run_id: string;
  generated_at: string;
  heading: string;
  evidence_revision: string | null;
  scenario_version: number | null;
  note_url: string | null;
}

export interface FieldOverrideView {
  override_id: string;
  deal_id: string;
  field_id: string;
  field_name: string;
  user_id: string;
  reviewer_role: string;
  original_value: string | null;
  original_unit: string | null;
  revised_value: string;
  revised_unit: string | null;
  normalized_revised_dec: string | null;
  selected_src: string | null;
  reason: string;
  created_at: string;
}

export interface ReviewCommentView {
  comment_id: string;
  deal_id: string;
  user_id: string;
  target_type: string;
  target_id: string;
  comment_text: string;
  created_at: string;
}

export interface Phase3EvaluationSummary {
  deal_id: string;
  active_scenario: ScenarioView | null;
  scenarios: ScenarioView[];
  metrics: CalculatedMetricView[];
  compliance_tests: ComplianceTestView[];
  overrides: FieldOverrideView[];
  comments: ReviewCommentView[];
  overall_clearance_status: string;
  clearance_blockers: string[];
  /** Case-level setting used by every policy evaluation (re-run, export, approval). */
  strict_clause_verification?: boolean;
  segment_conflict?: { case: string; document: string } | null;
  exposure_conflict?: ExposureConflict[];
  evidence?: { revision: string; extracted_at: string | null; pending_files: string[] };
  financial_history?: FinancialHistory | null;
  provisional_policy_notice: string;
  llm_calls_made: number;
}

/** The statements by period. Each column has its own accounting basis, so a change of basis can be seen. */
export interface FinancialHistory {
  columns: string[];
  basis: string[];
  rows: { label: string; cells: { text: string; source: string; corrected: boolean }[] }[];
  note: string;
}

export interface ExportFileArtifact {
  key: string;
  label: string;
  file_name: string;
  format: string;
  size_bytes: number;
  download_url: string;
}

export interface ExcelParityCheckResult {
  recalc_backend: string;
  recalc_succeeded: boolean;
  formula_error_cells: Array<Record<string, string>>;
  parity_checks: Array<Record<string, unknown>>;
  all_parity_passed: boolean;
  formula_cell_count?: number | null;
  formula_cells_not_compared?: string[];
  warnings: string[];
}

export interface DocxPdfSyncResult {
  conversion_backend: string;
  toc_updated: boolean;
  headers_footers_updated: boolean;
  bookmarks_exported: boolean;
  docx_sections_count: number;
  pdf_page_count: number;
  headings_matched: number;
  headings_total: number;
  sync_passed: boolean;
  preview_image_urls: string[];
  issues: string[];
}

export interface NumberLockResult {
  tokens_registered: number;
  tokens_referenced: number;
  missing_tokens: string[];
  unbound_literal_violations: string[];
  number_lock_passed: boolean;
}

export interface ExportBundleSummary {
  stale_since?: string | null;
  stale_reason?: string | null;
  export_run_id: string;
  deal_id: string;
  generated_at: string;
  is_synthetic_demo: boolean;
  has_unverified_clauses: boolean;
  clearance_status: string;
  number_lock: NumberLockResult;
  excel_parity: ExcelParityCheckResult;
  docx_pdf_sync: DocxPdfSyncResult;
  artifacts: ExportFileArtifact[];
  review_status?: {
    heading: string; reasons: string[]; evidence_revision: string; scenario_version: number | null;
    extracted_at: string | null; pending_files: string[];
  } | null;
  provisional_notice: string;
}

export interface ReOcrResult {
  field_id: string;
  stored_value: string | null;
  primary_engine: string;
  alternate_engine: string | null;
  status: string;
  message: string;
  local_only: boolean;
  candidates: {
    engine: string;
    text: string;
    confidence: number;
    numeric_guess: string | null;
    matches_stored_value: boolean;
  }[];
}

export interface VisionFallbackResult {
  field_id: string;
  stored_value: string | null;
  provider: string;
  status: string;
  message: string;
  candidate_text: string | null;
  numeric_guess: string | null;
}

export interface BindingConstraintRow {
  rule_id: string;
  label: string;
  max_ticket_cr: string | null;
  max_ticket_display: string;
  basis: string;
  note: string;
  already_breached: boolean;
}

export interface BindingConstraints {
  deal_id: string;
  scenario_id: string | null;
  provisional: boolean;
  notice: string;
  constraints: BindingConstraintRow[];
  binding_rule_id: string | null;
  max_ticket_cr: string | null;
  max_ticket_display?: string;
}

export interface MetricLineage {
  calc_id: string;
  metric_code: string;
  chain: string[];
  inputs: Array<Record<string, unknown>>;
  formula: string;
  value: string | null;
  unrounded: string | null;
  unit: string;
  excel_cell: string | null;
  policy_checks: Array<{ rule_id: string; status: string; actual_val: string | null; explanation: string }>;
  ic_note_sentence: string;
  llm_used: boolean;
}

export interface EffortLedger {
  deal_id: string;
  automated: {
    reading?: { documents: number; measured: number; seconds: number | null; pages: number; ocr_pages: number };
    reports?: { exports: number; measured: number; seconds: number | null };
    extraction_runs: number;
    measured_runs: number;
    total_seconds: string | null;
    runs: Array<{ run_id: string; seconds: number | null; at: string | null }>;
  };
  reviewer: {
    actions: number;
    first_action_at: string | null;
    last_action_at: string | null;
    elapsed_span_minutes: string | null;
    by_action: Record<string, number>;
    automated_events_excluded: number;
  };
  manual_baseline: {
    minutes: string;
    method: string;
    scope: string;
    measured_by: string;
    recorded_at: string | null;
    notes: string | null;
  } | null;
  tool_timing: EffortLedger["manual_baseline"];
  baseline_history: number;
  time_saved:
    | { available: false; reason: string }
    | { available: true; manual_minutes: string; tool_minutes: string; pct_saved: string; basis: string; evidence_grade: "TIMED" | "ESTIMATE" };
}

export interface WalkthroughStep {
  kind: "CONFLICT_DETECTED" | "REVIEWER_DECISION" | "RECALCULATED" | "REGENERATED" | "APPROVED" | "EXCEPTION_RESOLVED" | "APPROVAL_GATE";
  title: string;
  detail: string;
  at: string | null;
  status?: string;
  reason?: string;
  actor?: string;
  source?: string | null;
  candidates?: Array<Record<string, unknown>>;
  blockers?: string[];
  approval_possible?: boolean;
}

export interface Walkthrough {
  deal_id: string;
  read_only: boolean;
  steps: WalkthroughStep[];
  recorded_events: number;
}

export interface ExtractionCoverage {
  deal_id: string;
  mandatory_total: number;
  counts: Record<"CITED" | "REVIEWER_SET" | "CONFLICT" | "NOT_APPLICABLE" | "UNCITED" | "MISSING", number> & { PROVISIONAL?: number };
  raw_coverage: string;
  eligible_coverage: string;
  eligible_definition: string;
  accuracy: { measured: boolean; reason: string };
  gaps: Array<{ field: string; domain: string; severity: string; state: string; value: string | null; page: number | null; observations: number }>;
}

export interface TraceabilityAudit {
  deal_id: string;
  method: string;
  values: { total: number; PASS?: number; FAIL?: number };
  metrics: { total: number; PASS?: number; FAIL?: number; UNTRACED?: number };
  failures: Array<{ field?: string; metric?: string; period: string; value: string | null; status: string; reason?: string; page?: number | null }>;
}
