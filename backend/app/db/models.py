from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# 1. DEALS
class Deal(Base):
    __tablename__ = "deals"

    deal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    issuer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    segment: Mapped[str] = mapped_column(String(32), default="MAINBOARD")       # MAINBOARD | SME
    offer_type: Mapped[str] = mapped_column(String(32), default="UNKNOWN")        # FRESH | OFS | MIXED | UNKNOWN
    appraisal_as_of_date: Mapped[str] = mapped_column(String(64), nullable=False)
    active_ver: Mapped[str] = mapped_column(String(32), default="v0.1")
    status: Mapped[str] = mapped_column(String(64), default="DRAFT")
    is_synthetic_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    # Case-level policy setting: hold passes on unverified clauses in MANUAL_REVIEW. Every evaluation
    # (explicit re-run, export, approval, reassessment) reads it, so they cannot disagree.
    policy_strict_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    # Reviewer's choice between disagreeing exposure files; counts only for the evidence revision it names.
    exposure_source_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    prepared_by: Mapped[str] = mapped_column(String(128), default="analyst_default")
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# 2. DOCUMENTS
class DocumentRecord(Base):
    __tablename__ = "documents"

    doc_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    doc_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_tier: Mapped[int] = mapped_column(Integer, default=1)
    version_dt: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_owner: Mapped[str] = mapped_column(String(128), nullable=False)
    confidentiality: Mapped[str] = mapped_column(String(64), nullable=False)     # PUBLIC_FILING | LICENSED_EXTERNAL | INTERNAL_POLICY | RESTRICTED_EXPOSURE
    sha256: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    supersedes_doc_id: Mapped[str | None] = mapped_column(ForeignKey("documents.doc_id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_synthetic_doc: Mapped[bool] = mapped_column(Boolean, default=False)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    retrieval_ts: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ingest_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 3. DOCUMENT_PAGES
class DocumentPage(Base):
    __tablename__ = "document_pages"

    page_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    doc_id: Mapped[str] = mapped_column(ForeignKey("documents.doc_id", ondelete="CASCADE"), index=True)
    pdf_page_index: Mapped[int] = mapped_column(Integer, nullable=False)
    printed_page_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    char_count: Mapped[int] = mapped_column(Integer, default=0)
    ocr_used: Mapped[bool] = mapped_column(Boolean, default=False)
    ocr_conf: Mapped[float | None] = mapped_column(Float, nullable=True)
    tables_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    png_uri: Mapped[str | None] = mapped_column(Text, nullable=True)


# 4. EXTRACTION_RUNS
class ExtractionRun(Base):
    __tablename__ = "extraction_runs"

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_ver: Mapped[str] = mapped_column(String(64), default="0")
    temperature: Mapped[float] = mapped_column(Float, default=0.0)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    scope_domains: Mapped[str] = mapped_column(Text, default="ALL")
    doc_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)    # documents this run read
    token_usage_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    run_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 5. EXPOSURE_SNAPSHOTS
class ExposureSnapshot(Base):
    __tablename__ = "exposure_snapshots"

    snapshot_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    as_of_date: Mapped[str] = mapped_column(String(64), nullable=False)
    sector_group_tag: Mapped[str] = mapped_column(String(128), nullable=False)
    policy_inputs_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    existing_shares: Mapped[str | None] = mapped_column(String(64), nullable=True)
    existing_exposure_cr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issuer_limit_cr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    annual_limit_cr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    overall_limit_cr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_doc_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


# 6. EXTRACTED_FIELDS (UC2 Object 1)
class ExtractedField(Base):
    __tablename__ = "extracted_fields"

    field_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    doc_id: Mapped[str | None] = mapped_column(ForeignKey("documents.doc_id"), nullable=True)
    page_id: Mapped[str | None] = mapped_column(ForeignKey("document_pages.page_id"), nullable=True)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("extraction_runs.run_id"), nullable=True)
    field_name: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    domain: Mapped[str] = mapped_column(String(64), nullable=False)
    sot_domain: Mapped[str] = mapped_column(String(64), nullable=False)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, default=True)
    missing_severity: Mapped[str] = mapped_column(String(32), default="CRITICAL")
    raw_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    norm_dec: Mapped[str | None] = mapped_column(String(128), nullable=True)
    norm_unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    period: Mapped[str] = mapped_column(String(64), default="IPO_OFFER")
    acct_basis: Mapped[str] = mapped_column(String(64), default="NOT_APPLICABLE")
    section_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pdf_page_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    printed_page_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    verbatim_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    crop_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    bbox_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(64), default="DETERMINISTIC_TEXT")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    confidence_basis: Mapped[str | None] = mapped_column(String(255), nullable=True)
    val_status: Mapped[str] = mapped_column(String(64), default="PENDING")
    # Same-value readings from other pages/bases folded into this row (JSON list); evidence only.
    corroborating_sources_json: Mapped[str | None] = mapped_column(Text, nullable=True)


# 7. CALCULATED_METRICS (UC2 Object 2)
class CalculatedMetric(Base):
    __tablename__ = "calculated_metrics"

    calc_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    scenario_id: Mapped[str | None] = mapped_column(ForeignKey("scenarios.scenario_id"), nullable=True)
    metric_code: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    formula: Mapped[str] = mapped_column(Text, nullable=False)
    formula_variant: Mapped[str] = mapped_column(String(64), default="BANK_STANDARD")
    input_lineage_json: Mapped[str] = mapped_column(Text, default="{}")
    unrounded_dec_str: Mapped[str | None] = mapped_column(String(128), nullable=True)
    rounded_display_str: Mapped[str | None] = mapped_column(String(128), nullable=True)
    unit: Mapped[str] = mapped_column(String(64), default="INR_CRORE")
    period: Mapped[str] = mapped_column(String(64), default="IPO_OFFER")
    stub_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    parity_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    excel_cell: Mapped[str | None] = mapped_column(String(64), nullable=True)
    exc_status: Mapped[str] = mapped_column(String(64), default="OK")


# 8. POLICY_RULES
class PolicyRule(Base):
    __tablename__ = "policy_rules"

    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_doc_id: Mapped[str | None] = mapped_column(ForeignKey("documents.doc_id"), nullable=True)
    rule_version: Mapped[str] = mapped_column(String(64), default="0.1-provisional")
    lifecycle_stage: Mapped[str] = mapped_column(String(32), default="PRE_IC")    # PRE_IC | POST_LISTING
    clause_ref: Mapped[str] = mapped_column(String(128), default="PENDING_DAY_1_POLICY_VERIFICATION")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    config_mode_opt: Mapped[str] = mapped_column(Text, default="{}")
    threshold_expr: Mapped[str] = mapped_column(Text, default="")
    uc2_verbatim_rule: Mapped[str] = mapped_column(Text, default="")


# 9. COMPLIANCE_TESTS (UC2 Object 3)
class ComplianceTest(Base):
    __tablename__ = "compliance_tests"

    test_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    rule_id: Mapped[str] = mapped_column(ForeignKey("policy_rules.rule_id"), nullable=False)
    scenario_id: Mapped[str | None] = mapped_column(ForeignKey("scenarios.scenario_id"), nullable=True)
    lifecycle_stage: Mapped[str] = mapped_column(String(32), default="PRE_IC")
    policy_clause: Mapped[str] = mapped_column(String(128), default="PENDING_VERIFICATION")
    threshold: Mapped[str] = mapped_column(String(128), default="")
    actual_val: Mapped[str | None] = mapped_column(String(128), nullable=True)
    headroom: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status_4state: Mapped[str] = mapped_column(String(32), default="MANUAL_REVIEW") # PASS | FAIL | CONDITIONAL | MANUAL_REVIEW
    auto_blocked_flag: Mapped[bool] = mapped_column(Boolean, default=True)
    is_provisional_rule: Mapped[bool] = mapped_column(Boolean, default=True)
    explanation: Mapped[str] = mapped_column(Text, default="")
    inputs_lineage_json: Mapped[str] = mapped_column(Text, default="{}")
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)


# 10. EXCEPTIONS
class ExceptionRecord(Base):
    __tablename__ = "exceptions"

    exception_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), default="HIGH")            # CRITICAL | HIGH | MEDIUM | LOW
    linked_entity_type: Mapped[str] = mapped_column(String(64), default="FIELD")
    linked_entity_id: Mapped[str] = mapped_column(String(64), default="")
    conflict_candidates_json: Mapped[str] = mapped_column(Text, default="[]")
    trigger_detail: Mapped[str] = mapped_column(Text, default="")
    resolution_status: Mapped[str] = mapped_column(String(32), default="OPEN")     # OPEN | RESOLVED | ACKNOWLEDGED


# 11. IC_NOTE_SECTIONS (UC2 Object 4)
class ICNoteSection(Base):
    __tablename__ = "ic_note_sections"

    section_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    section_name: Mapped[str] = mapped_column(String(255), nullable=False)
    order_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    verified_facts_json: Mapped[str] = mapped_column(Text, default="{}")
    calculated_facts_json: Mapped[str] = mapped_column(Text, default="{}")
    narrative_placeholders: Mapped[str] = mapped_column(Text, default="")
    sources_json: Mapped[str] = mapped_column(Text, default="[]")
    rev_status: Mapped[str] = mapped_column(String(32), default="DRAFT")


# 12. SCENARIOS
class InvestmentScenario(Base):
    __tablename__ = "scenarios"

    scenario_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    input_mode: Mapped[str] = mapped_column(String(32), default="SHARES")           # SHARES | LOTS | ALLOTMENT_CR
    lots_or_shares: Mapped[str] = mapped_column(String(64), nullable=False)
    assumed_price_inr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposed_shares_calc: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposed_allotment_cr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    observed_price_inr: Mapped[str | None] = mapped_column(String(64), nullable=True)   # PC-07 post-listing observed price
    post_cutoff_mvmt: Mapped[str] = mapped_column(String(64), default="UNKNOWN")   # UNKNOWN | CONFIRMED_ZERO | QUANTIFIED
    post_cutoff_mvmt_cr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    scenario_ver: Mapped[int] = mapped_column(Integer, default=1)
    parent_scenario_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    author: Mapped[str] = mapped_column(String(128), default="analyst_default")
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")              # ACTIVE | AWAITING_ASSESSMENT | APPROVED | SUPERSEDED
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 13. COMMENTS (lean/optional Task 6)
class ReviewComment(Base):
    __tablename__ = "comments"

    comment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    comment_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 14. FIELD_OVERRIDES
class FieldOverride(Base):
    __tablename__ = "field_overrides"

    override_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    field_id: Mapped[str] = mapped_column(ForeignKey("extracted_fields.field_id"), nullable=False)
    field_name: Mapped[str] = mapped_column(String(128), default="")
    user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reviewer_role: Mapped[str] = mapped_column(String(32), default="REVIEWER")
    original_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    revised_value: Mapped[str] = mapped_column(Text, nullable=False)
    revised_unit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Set only when the source states no accounting basis and the reviewer does. The extracted row keeps its own.
    revised_basis: Mapped[str | None] = mapped_column(String(64), nullable=True)
    basis_stated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    normalized_revised_dec: Mapped[str | None] = mapped_column(String(128), nullable=True)
    selected_src: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 14b. ANNUAL_LIMIT_REVIEWS (append-only PC-09 evidence, valid for one bid version)
class AnnualLimitReview(Base):
    __tablename__ = "annual_limit_reviews"

    review_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    scenario_id: Mapped[str] = mapped_column(ForeignKey("scenarios.scenario_id"), nullable=False)
    bid_allotment_cr: Mapped[str] = mapped_column(String(64), nullable=False)
    financial_year: Mapped[str] = mapped_column(String(8), nullable=False)
    approved_limit_cr: Mapped[str] = mapped_column(String(64), nullable=False)
    utilised_cr: Mapped[str] = mapped_column(String(64), nullable=False)     # before this bid
    basis: Mapped[str] = mapped_column(String(32), nullable=False)           # ALLOTMENT | SUBSCRIPTION
    clause_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    limit_doc_id: Mapped[str] = mapped_column(ForeignKey("documents.doc_id"), nullable=False)
    limit_page: Mapped[int] = mapped_column(Integer, nullable=False)
    usage_doc_id: Mapped[str] = mapped_column(ForeignKey("documents.doc_id"), nullable=False)
    usage_page: Mapped[int] = mapped_column(Integer, nullable=False)
    # What the reviewer saw. NULL only on rows written before these columns existed; those never count.
    evidence_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    segment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tested_bid_cr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    set_aside_docs_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_choice_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 14c. NARRATIVE_DRAFTS (AI or template prose; only an accepted draft reaches the IC Note)
class NarrativeDraft(Base):
    __tablename__ = "narrative_drafts"

    draft_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    section: Mapped[str] = mapped_column(String(32), nullable=False)          # KEY_RISKS
    origin: Mapped[str] = mapped_column(String(16), nullable=False)           # AI | TEMPLATE
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    evidence_revision: Mapped[str] = mapped_column(String(64), nullable=False)
    sentences_json: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="PENDING")        # PENDING | ACCEPTED | REJECTED
    reviewed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    review_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# 15. ROLES (Lean role/masking configuration per Task 6)
class UserRole(Base):
    __tablename__ = "roles"

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="ANALYST")             # ANALYST | REVIEWER | AUDITOR | MASKED_VIEWER
    max_conf_tier: Mapped[str] = mapped_column(String(64), default="RESTRICTED_EXPOSURE")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


# 16. AUDIT_EVENTS (UC2 Object 5)
class AuditEvent(Base):
    __tablename__ = "audit_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    deal_id: Mapped[str] = mapped_column(ForeignKey("deals.deal_id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    source_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_tag: Mapped[str] = mapped_column(String(32), default="v0.1")
    prev_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)     # Time-permitting optional
