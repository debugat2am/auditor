import { InspectField } from "../components/EvidenceLink";
import { EvidenceImpact } from "../components/EvidenceImpact";
import { useReviewTrail } from "../lib/useReviewTrail";
import { StatusPill } from "../components/StatusPill";
import { DisclaimerStrip } from "../components/DisclaimerStrip";
import { fieldLabel, humanLabel, humanizeText, unitLabel } from "../lib/labels";
import { reviewerBlockReason, useReviewer } from "../lib/useReviewer";
import { IDLE, InlineStatus, errorText, type InlineState } from "../components/InlineStatus";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Eye,
  FileCheck2,
  FileSearch,
  Play,
  Upload,
} from "lucide-react";
import { apiClient, apiUrl } from "../api/client";
import type { CaseTab } from "../components/Layout";
import { FieldRereadActions } from "../components/FieldRereadActions";
import { PageStepper } from "../components/PageStepper";
import { FinancialAnalysisView } from "../components/FinancialAnalysisView";
import { Phase4Panel } from "../components/Phase4Panel";
import { ChangesPanel } from "../components/ChangesPanel";
import { PolicyReviewView } from "../components/PolicyReviewView";
import { ReviewAuditView } from "../components/ReviewAuditView";
import { JudgingEvidence } from "../components/JudgingEvidence";
import { confirmedCap, ScenariosView } from "../components/ScenariosView";
import type {
  AuditEventSummary,
  CaseDetail,
  CoverageSummary,
  DocumentDetail,
  DocumentSummary,
  ExceptionView,
  ExportBundleSummary,
  ExtractedFieldView,
  Phase3EvaluationSummary,
} from "../types/auditor";

interface CaseDetailProps {
  readOnly: boolean;
  /** Active LLM mode from /api/health ("offline" disables the vision fallback button). */
  llmMode?: string | null;
  detail: CaseDetail;
  activeTab: CaseTab;
  onTabChange: (tab: CaseTab) => void;
  onRefreshCase: () => void;
  onBack: () => void;
}

interface BatchUploadItem {
  fileName: string;
  sizeKb: string;
  status: "QUEUED" | "UPLOADING" | "INDEXED" | "DUPLICATE" | "ERROR";
  detail: string;
  sha256Prefix?: string;
}

const DOC_TYPE_OPTIONS = [
  "AUTO",
  "RHP",
  "RHP_ADDENDUM",
  "PRICE_BAND_AD",
  "EXCHANGE_NSE_BSE",
  "ANCHOR_LETTER",
  "RATING_RATIONALE",
  "INVESTMENT_POLICY",
  "EXPOSURE_SUMMARY",
  "PUBLIC_SNAPSHOT",
  "SAMPLE_TEMPLATE",
];

const CONF_OPTIONS = [
  "AUTO",
  "PUBLIC_FILING",
  "LICENSED_EXTERNAL",
  "INTERNAL_POLICY",
  "RESTRICTED_EXPOSURE",
];

const DOMAIN_ORDER = [
  "issuer_profile",
  "offer_structure",
  "financials_kpis",
  "valuation_peers",
  "market_liquidity",
  "risks_governance",
  "objects_of_issue",
  "anchor_book",
];

const DOMAIN_LABELS: Record<string, string> = {
  issuer_profile: "Domain 1 · Issuer Profile",
  offer_structure: "Domain 2 · Offer Structure & Pricing",
  financials_kpis: "Domain 3 · Restated Financials & KPIs",
  valuation_peers: "Domain 4 · Valuation & Peers",
  market_liquidity: "Domain 5 · Market & Liquidity",
  risks_governance: "Domain 6 · Risks, Litigation & Credit Rating",
  objects_of_issue: "Domain 7 · Objects of the Offer",
  anchor_book: "Domain 8 · Anchor Book",
};

const citedRows = (c: CoverageSummary) =>
  c.usable_value_rows ? `${c.cited_value_rows ?? 0} of ${c.usable_value_rows} usable value${c.usable_value_rows === 1 ? "" : "s"}` : "no usable values";
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

const OVERRIDE_UNITS = ["INR", "INR_CRORE", "INR_MILLION", "INR_LAKH", "SHARES", "PERCENT", "RATIO", "COUNT", "DATE", "TEXT", "ENUM"];

const FIELD_STATUS_OPTIONS = [
  "EXTRACTED", "OVERRIDDEN", "DERIVED", "CONFLICTING", "NEEDS_REVIEW", "MISSING_CRITICAL", "MISSING_NON_CRITICAL",
  "NOT_APPLICABLE",
];

function periodLabel(period: string, basis: string): string {
  const p = period === "IPO_OFFER" ? "Offer" : period.replace(/_/g, " ");
  return basis && basis !== "NOT_APPLICABLE" ? `${p} · ${humanLabel(basis)}` : p;
}

export function CaseDetailView({
  readOnly,
  llmMode = null,
  detail,
  activeTab,
  onTabChange,
  onRefreshCase,
  onBack,
}: CaseDetailProps) {
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [selectedDocDetail, setSelectedDocDetail] = useState<DocumentDetail | null>(null);
  const [activePageIdx, setActivePageIdx] = useState<number>(1);

  const [coverage, setCoverage] = useState<CoverageSummary | null>(null);
  const [fields, setFields] = useState<ExtractedFieldView[]>([]);
  const [exceptions, setExceptions] = useState<ExceptionView[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selectedField = fields.find(f => f.field_id === selectedId) ?? null;
  const trail = useReviewTrail(detail.deal_id, activeTab, onTabChange);
  const pagePanel = useRef<HTMLDivElement>(null);
  const inspector = useRef<HTMLDivElement>(null);
  const [jumpPage, setJumpPage] = useState(false);
  const [phase3Summary, setPhase3Summary] = useState<Phase3EvaluationSummary | null>(null);
  const [exportBundle, setExportBundle] = useState<ExportBundleSummary | null>(null);
  const [auditEvents, setAuditEvents] = useState<AuditEventSummary[]>([]);

  const [ovValue, setOvValue] = useState("");
  const [ovUnit, setOvUnit] = useState("");
  const [ovSrc, setOvSrc] = useState("REVIEWER_MANUAL_OVERRIDE");
  const [ovReason, setOvReason] = useState("");
  const [ovPeriod, setOvPeriod] = useState("");
  const [ovBasis, setOvBasis] = useState("");
  const [acceptReason, setAcceptReason] = useState("");

  const [domainFilter, setDomainFilter] = useState<string>("ALL");
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  const [includeMissing, setIncludeMissing] = useState<boolean>(true);

  const [uploadFiles, setUploadFiles] = useState<File[]>([]);
  const [batchQueue, setBatchQueue] = useState<BatchUploadItem[]>([]);
  const [uploadDocType, setUploadDocType] = useState<string>("AUTO");
  const [uploadConf, setUploadConf] = useState<string>("AUTO");
  const [uploadDate, setUploadDate] = useState<string>(detail.appraisal_as_of_date);
  const [uploadOwner, setUploadOwner] = useState<string>("analyst_default");
  const [supersedesId, setSupersedesId] = useState<string>("");
  const [allowOcr, setAllowOcr] = useState<boolean>(true);

  const [busyMsg, setBusyMsg] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);
  const [ovStatus, setOvStatus] = useState<InlineState>(IDLE);
  const [acceptStatus, setAcceptStatus] = useState<InlineState>(IDLE);
  const [queueOpen, setQueueOpen] = useState(true);
  const [scrollToFieldId, setScrollToFieldId] = useState<string | null>(null);
  const reviewer = useReviewer();
  const reviewBlock = reviewerBlockReason(reviewer, readOnly);
  const fieldRowRefs = useRef<Record<string, HTMLTableRowElement | null>>({});

  // Page-level banners belong to the step that raised them: clear them when the step changes.
  useEffect(() => {
    setActionMsg(null);
    setActionErr(null);
  }, [activeTab]);

  const loadWorkspaceData = useCallback(async () => {
    try {
      const [docList, fieldData, excList, p3, expLatest, auditList] = await Promise.all([
        apiClient.listDocuments(detail.deal_id),
        apiClient.listExtractedFields(detail.deal_id),
        apiClient.listExceptions(detail.deal_id),
        apiClient.getPhase3Summary(detail.deal_id),
        apiClient.getLatestExportBundle(detail.deal_id),
        apiClient.getAuditEvents(detail.deal_id),
      ]);
      setDocs(docList);
      setCoverage(fieldData.coverage);
      setFields(fieldData.fields);
      setExceptions(excList);
      setPhase3Summary(p3);
      setExportBundle(expLatest);
      setAuditEvents(auditList);
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : "Failed to load workspace data.");
    }
  }, [detail.deal_id]);

  useEffect(() => {
    void loadWorkspaceData();
  }, [loadWorkspaceData]);

  const handleUploadSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (readOnly) return;
    if (uploadFiles.length === 0) {
      setActionErr("Select one or more PDF, PNG/JPG, CSV, TXT, XLSX or exposure PPTX documents to upload.");
      return;
    }
    setActionErr(null);
    setActionMsg(null);

    const queueInit: BatchUploadItem[] = uploadFiles.map((f) => ({
      fileName: f.name,
      sizeKb: (f.size / 1024).toFixed(1),
      status: "QUEUED",
      detail: "Waiting in intake queue",
    }));
    setBatchQueue(queueInit);

    let okCount = 0;
    let errCount = 0;
    for (let i = 0; i < uploadFiles.length; i++) {
      const f = uploadFiles[i];
      setBusyMsg(`Ingesting & indexing file ${i + 1} of ${uploadFiles.length}: ${f.name}...`);
      setBatchQueue((prev) =>
        prev.map((item, idx) =>
          idx === i ? { ...item, status: "UPLOADING", detail: "Parsing pages & OCR..." } : item
        )
      );
      try {
        const res = await apiClient.uploadDocument(detail.deal_id, {
          file: f,
          doc_type: uploadDocType,
          confidentiality: uploadConf,
          version_dt: uploadDate,
          source_owner: uploadOwner,
          supersedes_doc_id: uploadFiles.length === 1 && supersedesId ? supersedesId : undefined,
          is_synthetic_doc: false,
          allow_ocr: allowOcr,
        });
        okCount += 1;
        setBatchQueue((prev) =>
          prev.map((item, idx) =>
            idx === i
              ? {
                  ...item,
                  status: "INDEXED",
                  sha256Prefix: res.document.sha256.slice(0, 12),
                  detail: `${res.document.doc_type} (Tier ${res.document.source_tier}) · ${res.pages_indexed} pp (${res.ocr_pages} OCR, ${res.tables_detected} tbl)` +
                    (res.warnings.length ? ` · Warnings: ${res.warnings.join("; ")}` : ""),
                }
              : item
          )
        );
      } catch (err) {
        errCount += 1;
        const msgText = err instanceof Error ? err.message : "Upload failed.";
        const isDup = msgText.toLowerCase().includes("duplicate") || msgText.includes("409");
        setBatchQueue((prev) =>
          prev.map((item, idx) =>
            idx === i
              ? {
                  ...item,
                  status: isDup ? "DUPLICATE" : "ERROR",
                  detail: msgText,
                }
              : item
          )
        );
      }
    }

    setBusyMsg(null);
    setUploadFiles([]);
    setSupersedesId("");
    setQueueOpen(errCount > 0);
    setActionMsg(`Upload finished: ${okCount} indexed${errCount ? `, ${errCount} skipped or failed (see queue)` : ""}.`);
    await loadWorkspaceData();
    onRefreshCase();
  };

  const handleLoadSyntheticDemo = async () => {
    setActionErr(null);
    setActionMsg(null);
    setBusyMsg("Generating & indexing 5 synthetic multi-format documents (with scanned RapidOCR Price-Band Ad)...");
    try {
      const uploaded = await apiClient.loadSyntheticDemo(detail.deal_id);
      setActionMsg(
        `Indexed ${uploaded.length} synthetic demo documents (RHP, Scanned RapidOCR Price-Band Ad, Conflicting NSE Notice, Local Policy, and Dated Exposure CSV).`
      );
      await loadWorkspaceData();
      onRefreshCase();
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : "Failed to load synthetic demo bundle.");
    } finally {
      setBusyMsg(null);
    }
  };

  const handleInspectDoc = async (docId: string, page = 1) => {
    setActionErr(null);
    const sourceRoute = location.hash;
    const sourceButton = document.activeElement;
    const sourceScroll = window.scrollY;
    setBusyMsg("Loading indexed document pages...");
    try {
      const dd = await apiClient.getDocumentDetail(detail.deal_id, docId);
      if (location.hash !== sourceRoute || !sourceButton?.isConnected) return;
      if (!dd.pages.some(p => p.pdf_page_index === page)) throw new Error("This page is no longer available.");
      setSelectedDocDetail(dd);
      setActivePageIdx(page);
      setJumpPage(true);
      if (activeTab !== "vault") trail.open("vault", sourceButton, sourceScroll);
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : "Failed to inspect document pages.");
    } finally {
      setBusyMsg(null);
    }
  };

  useEffect(() => {
    if (jumpPage && activeTab === "vault" && pagePanel.current) {
      pagePanel.current.scrollIntoView({ block: "start" });
      pagePanel.current.focus({ preventScroll: true });
      setJumpPage(false);
    }
  }, [jumpPage, activeTab]);

  const handleRunExtraction = async () => {
    setActionErr(null);
    setActionMsg(null);
    setBusyMsg("Running cited extraction, 6-tier Field-SOT reconciliation, and citation validation...");
    try {
      const run = await apiClient.runExtraction(detail.deal_id, false);
      setCoverage(run.coverage);
      setFields(run.fields);
      setExceptions(run.exceptions);
      const firstPopulated =
        run.fields.find((f) => f.val_status === "CONFLICTING") ||
        run.fields.find((f) => f.val_status === "NEEDS_REVIEW") ||
        run.fields.find((f) => f.raw_value !== null) ||
        null;
      if (firstPopulated) handleSelectField(firstPopulated);
      setActionMsg(
        `Run ${run.run_id} completed in ${run.duration_ms} ms (${run.docs_scanned} docs, ${run.coverage.populated_catalog_fields}/${run.coverage.applicable_catalog_fields ?? run.coverage.total_catalog_fields} applicable catalog fields, ${citedRows(run.coverage)} with page and quote, ${run.local_only_isolated_docs.length} local-only docs, ${run.coverage.external_llm_calls_made} external LLM calls).`
      );
      await loadWorkspaceData();
      onRefreshCase();
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : "Extraction failed.");
    } finally {
      setBusyMsg(null);
    }
  };

  const handleSelectField = (f: ExtractedFieldView) => {
    if (inspector.current) inspector.current.scrollTop = 0;
    setSelectedId(f.field_id);
    setOvValue(f.override_value ?? f.raw_value ?? "");
    // "Million or crore" is a catalogue placeholder, so the reviewer must pick the unit the source prints.
    const unit = f.override_unit ?? f.raw_unit ?? f.norm_unit ?? "TEXT";
    setOvUnit(unit === "INR_MILLION_OR_CRORE" ? "" : unit);
    setOvPeriod("");
    setOvBasis(f.override_basis ?? "");
    setOvSrc(f.val_status === "NEEDS_REVIEW" ? "" : f.doc_name ? `${f.doc_type}:${f.doc_name} (p.${f.pdf_page_index ?? 1})` : "REVIEWER_MANUAL_OVERRIDE");
    setOvReason("");
    setOvStatus(IDLE);
    setAcceptReason("");
    setAcceptStatus(IDLE);
  };

  function inspectEvidence(id?: string) {
    const target = fields.find(f => f.field_id === id);
    if (!target) {
      setActionErr("This evidence is no longer available. Refresh the case to load the latest fields.");
      return;
    }
    if (domainFilter !== target.domain) setDomainFilter("ALL");
    if (statusFilter !== target.val_status) setStatusFilter("ALL");
    if (target.val_status.startsWith("MISSING_")) setIncludeMissing(true);
    handleSelectField(target);
    setScrollToFieldId(target.field_id);
    trail.open("extraction");
  }

  const handleSubmitOverride = async (e: FormEvent) => {
    e.preventDefault();
    if (readOnly) return;
    if (!selectedField || !ovValue.trim() || ovReason.trim().length < 3) {
      setOvStatus({ kind: "error", text: "Enter the revised value and a rationale (at least 3 characters)." });
      return;
    }
    if (reviewBlock) {
      setOvStatus({ kind: "error", text: reviewBlock });
      return;
    }
    if (selectedField.val_status === "NEEDS_REVIEW" && ovSrc.trim().length < 3) {
      setOvStatus({ kind: "error", text: "Record the source you checked, including its page or reference." });
      return;
    }
    setOvStatus({ kind: "busy", text: "Saving override and recalculating metrics and policy checks…" });
    try {
      await apiClient.submitFieldOverride(detail.deal_id, {
        field_id: selectedField.field_id,
        revised_value: ovValue.trim(),
        revised_unit: ovUnit.trim() || undefined,
        period: ovPeriod.trim().toUpperCase() || undefined,
        // Sent only when the reviewer changes it, so an earlier statement keeps its author.
        acct_basis: ovBasis === (selectedField.override_basis ?? "") ? undefined : ovBasis || "NOT_STATED",
        selected_src: ovSrc.trim(),
        reason: ovReason.trim(),
      });
      setOvStatus({ kind: "ok", text: `Override saved for ${fieldLabel(selectedField.field_name)}. Original value and citation kept; metrics and policy checks recalculated.` });
      setOvReason("");
      await loadWorkspaceData();
      onRefreshCase();
    } catch (err) {
      setOvStatus({ kind: "error", text: errorText(err, "Override could not be saved.") });
    }
  };

  const handleAcceptInspectedEvidence = async () => {
    if (!selectedField) return;
    const openExc = exceptions.find(
      (ex) => ex.linked_entity_id === selectedField.field_id && ex.resolution_status === "OPEN"
    );
    if (!openExc) return;
    if (reviewBlock) {
      setAcceptStatus({ kind: "error", text: reviewBlock });
      return;
    }
    setAcceptStatus({ kind: "busy", text: "Recording verification…" });
    try {
      await apiClient.resolveException(detail.deal_id, openExc.exception_id, {
        resolution_status: "RESOLVED",
        reason: acceptReason.trim(),
      });
      setAcceptStatus({ kind: "ok", text: "Evidence verified and the exception is resolved." });
      await loadWorkspaceData();
      onRefreshCase();
    } catch (err) {
      setAcceptStatus({ kind: "error", text: errorText(err, "Could not record the verification.") });
    }
  };

  const visibleFields = useMemo(() => {
    return fields.filter((f) => {
      if (!includeMissing && (f.val_status === "MISSING_CRITICAL" || f.val_status === "MISSING_NON_CRITICAL")) {
        return false;
      }
      if (domainFilter !== "ALL" && f.domain !== domainFilter) return false;
      if (statusFilter !== "ALL" && f.val_status !== statusFilter) return false;
      return true;
    });
  }, [fields, includeMissing, domainFilter, statusFilter]);

  const groupedDomains = useMemo(() => {
    const groups: Record<string, ExtractedFieldView[]> = {};
    for (const f of visibleFields) {
      if (!groups[f.domain]) groups[f.domain] = [];
      groups[f.domain].push(f);
    }
    return Object.entries(groups).sort(
      ([a], [b]) => (DOMAIN_ORDER.indexOf(a) === -1 ? 99 : DOMAIN_ORDER.indexOf(a)) - (DOMAIN_ORDER.indexOf(b) === -1 ? 99 : DOMAIN_ORDER.indexOf(b))
    );
  }, [visibleFields]);

  const domains = Array.from(new Set(fields.map((f) => f.domain))).sort(
    (a, b) => (DOMAIN_ORDER.indexOf(a) === -1 ? 99 : DOMAIN_ORDER.indexOf(a)) - (DOMAIN_ORDER.indexOf(b) === -1 ? 99 : DOMAIN_ORDER.indexOf(b))
  );

  // Keep the inspector in step with the table: a field hidden by the filters is no longer "selected".
  useEffect(() => {
    if (selectedField && !visibleFields.some((f) => f.field_id === selectedField.field_id)) {
      setSelectedId(null);
    }
  }, [visibleFields, selectedField]);

  // "Inspect evidence" from another step: bring the row into view and highlight it.
  useEffect(() => {
    if (!scrollToFieldId || activeTab !== "extraction") return;
    const row = fieldRowRefs.current[scrollToFieldId];
    if (row) {
      const destination = window.matchMedia("(max-width: 900px)").matches ? inspector.current ?? row : row;
      destination.scrollIntoView({ block: destination === row ? "center" : "start" });
      destination.focus({ preventScroll: true });
      setScrollToFieldId(null);
    }
  });
  const currentPage =
    selectedDocDetail?.pages.find((p) => p.pdf_page_index === activePageIdx) ??
    selectedDocDetail?.pages[0] ??
    null;

  const selectedOpenException = selectedField
    ? exceptions.find(
        (ex) =>
          ex.linked_entity_id === selectedField.field_id &&
          ex.resolution_status === "OPEN" &&
          ex.category !== "MISSING_MANDATORY_FIELD"
      )
    : undefined;

  const openCritical = exceptions.filter((e) => e.resolution_status === "OPEN" && e.severity === "CRITICAL");
  // A case with no documents has nothing to evaluate: never show a policy verdict for it.
  const gateCode = docs.length === 0 ? "PENDING_INTAKE" : (phase3Summary?.overall_clearance_status ?? detail.policy_gate_status);
  const needsConfirmation = fields.filter(f => f.is_mandatory && f.missing_severity === "CRITICAL" && f.val_status === "NEEDS_REVIEW");
  const criticalIds = [...new Set([
    ...openCritical.filter(e => e.linked_entity_type === "FIELD")
      .map(e => e.linked_entity_id).filter(id => fields.some(f => f.field_id === id)),
    ...needsConfirmation.map(f => f.field_id),
  ])];
  const position = selectedField ? criticalIds.indexOf(selectedField.field_id) : -1;
  const priceBandCap = confirmedCap(fields);
  const tests = phase3Summary?.compliance_tests ?? [];
  const policyState: "done" | "blocked" | "review" | "pending" =
    tests.length === 0
      ? "pending"
      : tests.some((t) => t.status_4state === "FAIL")
        ? "blocked"
        : tests.some((t) => t.status_4state === "MANUAL_REVIEW" || t.status_4state === "CONDITIONAL")
          ? "review"
          : "done";
  const heroBlocked = openCritical.length > 0 || needsConfirmation.length > 0 || policyState === "blocked";
  const nextAction: { text: string; cta: string; tab: CaseTab } =
    docs.length === 0
      ? { text: "Upload the public filing documents to start extraction.", cta: "Upload documents", tab: "vault" }
      : fields.length === 0
        ? { text: "Run extraction to populate the field catalog with cited evidence.", cta: "Run extraction", tab: "extraction" }
        : openCritical.length > 0
          ? { text: `Review ${openCritical.length} open critical item(s). Missing facts need supporting evidence.`, cta: "Review critical items", tab: criticalIds.length ? "extraction" : "audit" }
          : needsConfirmation.length > 0
            ? { text: "Verify provisional critical inputs against a primary source.", cta: "Inspect provisional inputs", tab: "extraction" }
          : policyState === "blocked"
            ? { text: "A policy check failed. Review the failing rule and its headroom.", cta: "Open policy checks", tab: "policy" }
            : policyState === "review"
              ? { text: "Some checks need manual review or rest on unverified clauses.", cta: "Open policy checks", tab: "policy" }
              : policyState === "pending" || gateCode.startsWith("BLOCKED")
                ? { text: "Check the current policy and exception status before approval.", cta: "Review checks", tab: "policy" }
              : exportBundle?.stale_since
                ? { text: "Inputs changed after the last export.", cta: "Review outdated pack", tab: "exports" }
              : !exportBundle
                ? { text: "Generate the IC Note bundle for reviewer assessment.", cta: "Go to exports", tab: "exports" }
                : { text: "Deliverables generated. Route for human approval.", cta: "Open audit trail", tab: "audit" };

  // Evidence inspector opens on the first CRITICAL item's crop by default.
  // Only fields currently visible in the table are candidates, so this never fights the filter sync.
  const autoSelectDone = useRef(false);
  useEffect(() => {
    if (autoSelectDone.current || selectedField || visibleFields.length === 0) return;
    const crit = exceptions.find((e) => e.resolution_status === "OPEN" && e.severity === "CRITICAL" && visibleFields.some((f) => f.field_id === e.linked_entity_id && f.doc_id));
    const target =
      (crit && visibleFields.find((f) => f.field_id === crit.linked_entity_id)) ??
      visibleFields.find((f) => f.doc_id && f.pdf_page_index != null);
    if (target) {
      autoSelectDone.current = true;
      handleSelectField(target);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visibleFields, exceptions]);

  const backButton = trail.backLabel && (
    <button type="button" className="btn btn-sm review-back" onClick={() => history.back()}>
      <ArrowLeft size={14} /> Back to {trail.backLabel}
    </button>
  );

  return (
    <InspectField.Provider value={inspectEvidence}>
    <div>
      <div className="page-header">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <h1 className="page-title">{detail.issuer_name}</h1>
            <StatusPill code={detail.status} />
            {detail.is_synthetic_demo && <span className="pill pill-warn">SYNTHETIC DEMO ONLY</span>}
          </div>
          <div className="case-meta">
            <span title="Case ID" className="mono">{detail.deal_id}</span>
            <span>{humanLabel(detail.segment)}</span>
            <span title={detail.offer_type}>
              {detail.offer_type === "UNKNOWN" ? (fields.length ? "Offer structure not found in filings" : "Offer structure: after extraction") : humanLabel(detail.offer_type)}
            </span>
            <span>Cut-off {detail.appraisal_as_of_date}</span>
            <span>{docs.length} document{docs.length === 1 ? "" : "s"}</span>
            <span>Version {detail.active_ver}</span>
            <StatusPill code={gateCode} />
          </div>
        </div>
        <button type="button" className="btn" onClick={onBack}>
          <ArrowLeft size={14} />
          <span>Dashboard</span>
        </button>
      </div>

      {backButton}
      {busyMsg && <div className="banner" role="status">{busyMsg}</div>}
      {actionMsg && <div className="banner">{actionMsg}</div>}
      {actionErr && <div className="banner banner-critical">{actionErr}</div>}

      {trail.mounted("overview") && (
        <div hidden={activeTab !== "overview"}>
        <div>
          <DisclaimerStrip id="case-overview">
            {detail.is_synthetic_demo && <strong>Synthetic demonstration. </strong>}
            Check the source evidence and verify provisional policy clauses before approval.
          </DisclaimerStrip>

          <div className={`card hero-card ${heroBlocked ? "blocked" : ""}`}>
            <div className="next-action">
              <div>
                <div className="card-title">Deal status</div>
                <div style={{ display: "flex", gap: 8, alignItems: "center", margin: "6px 0", flexWrap: "wrap" }}>
                  <StatusPill code={gateCode} />
                  <span className="pill pill-err" style={openCritical.length === 0 ? { background: "#fff", color: "var(--au-purple)", borderColor: "var(--au-purple)" } : undefined}>
                    {openCritical.length} open critical item{openCritical.length === 1 ? "" : "s"}
                  </span>
                </div>
                <div className="stat-detail">
                  <strong>Next action:</strong> {nextAction.text}
                </div>
              </div>
              <button type="button" className="btn btn-cta" onClick={() => nextAction.tab === "extraction" && criticalIds.length ? inspectEvidence(criticalIds[0]) : trail.open(nextAction.tab)}>
                {nextAction.cta}
              </button>
            </div>
          </div>

          <ChangesPanel dealId={detail.deal_id} refreshKey={phase3Summary} />

          <div className="grid-3">
            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-title">Cut-off &amp; ownership</div>
              <div className="stat-value mono" style={{ fontSize: "1rem" }}>
                {detail.prepared_by}
              </div>
              <div className="stat-detail">
                Cut-off date: <span className="mono">{detail.appraisal_as_of_date}</span>
                <br />
                Approved by: {detail.approved_by ?? "Pending human approval"}
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-title">Documents &amp; evidence</div>
              <div className="stat-value tabular">
                {docs.length} docs · {coverage ? `${coverage.populated_catalog_fields} of ${coverage.applicable_catalog_fields ?? coverage.total_catalog_fields}` : "0"} fields
              </div>
              <div className="stat-detail">
                With page + quote: <strong className="mono">{coverage ? citedRows(coverage) : "none yet"}</strong> · Kept local (never sent to AI):{" "}
                <span className="mono">{docs.filter((d) => d.local_only_isolated).length}</span>
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-title">Policy gate &amp; deliverables</div>
              <div className="stat-value" style={{ fontSize: "0.9375rem" }}>
                <StatusPill code={gateCode} />
              </div>
              <div className="stat-detail">
                Open exceptions: <span className="mono">{exceptions.filter((e) => e.resolution_status === "OPEN").length}</span> ·
                Deliverables: <span className="mono">{exportBundle ? `${exportBundle.artifacts.length} files` : "not generated"}</span>
              </div>
            </div>
          </div>

          <div className="card" style={{ marginTop: 18 }}>
            <div className="card-header">
              <h2 className="card-title">Appraisal workflow</h2>
              <span className="stat-detail">Select a step to open it</span>
            </div>
            <div className="step-grid" style={{ marginBottom: 0 }}>
              {[
                {
                  tab: "vault" as CaseTab,
                  step: "Step 02 · Documents",
                  state: docs.length > 0 ? "done" : "pending",
                  statusText: docs.length > 0 ? `${docs.length} indexed` : "Upload filings",
                },
                {
                  tab: "extraction" as CaseTab,
                  step: "Step 03 · Extraction & Evidence",
                  state: fields.length === 0 ? "pending" : criticalIds.length > 0 || openCritical.length > 0 ? "blocked" : "done",
                  statusText: fields.length > 0 ? `${coverage?.populated_catalog_fields ?? 0} fields filled · ${plural(exceptions.filter((e) => e.category === "CONFLICTING_SOURCE_VALUES" && e.resolution_status === "OPEN").length, "conflict")}` : "Run extraction",
                },
                {
                  tab: "financials" as CaseTab,
                  step: "Step 04 · Financial Analysis",
                  state: (phase3Summary?.metrics.length ?? 0) > 0 ? "done" : "pending",
                  statusText: (phase3Summary?.metrics.length ?? 0) > 0 ? `${phase3Summary?.metrics.length} calculated metrics` : "Runs after extraction",
                },
                {
                  tab: "policy" as CaseTab,
                  step: "Step 05 · Policy Checks",
                  state: policyState,
                  statusText: docs.length === 0 ? "Waiting for documents" : humanLabel(phase3Summary?.overall_clearance_status ?? "NOT_EVALUATED"),
                },
                {
                  tab: "scenarios" as CaseTab,
                  step: "Step 06 · Scenarios",
                  state: (phase3Summary?.scenarios.length ?? 0) > 0 ? "done" : "pending",
                  statusText: phase3Summary?.active_scenario ? `v${phase3Summary.active_scenario.scenario_ver} · ${humanLabel(phase3Summary.active_scenario.status)}` : "No scenario yet",
                },
                {
                  tab: "exports" as CaseTab,
                  step: "Step 07 · Reports & Exports",
                  state: exportBundle?.stale_since ? "review" : exportBundle ? "done" : "pending",
                  statusText: exportBundle?.stale_since ? "Outdated · regenerate" : exportBundle ? `${exportBundle.artifacts.length} deliverables` : "Not generated",
                },
                {
                  tab: "audit" as CaseTab,
                  step: "Step 08 · Audit Trail",
                  state: auditEvents.length > 1 ? "done" : "pending",
                  statusText: `${auditEvents.length} audit events`,
                },
              ].map((s) => (
                <button
                  key={s.step}
                  type="button"
                  className={`step-tile ${s.state === "blocked" ? "blocked" : s.state === "review" ? "review" : ""}`}
                  onClick={() => trail.open(s.tab)}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                    <StatusPill
                      code={s.state === "done" ? "DONE" : s.state === "blocked" ? "BLOCKED" : s.state === "review" ? "MANUAL_REVIEW" : "PENDING"}
                      label={{ done: "Done", blocked: "Blocked", review: "Needs review", pending: "Not started" }[s.state as string]}
                    />
                  </div>
                  <div style={{ fontSize: "0.8125rem", fontWeight: 700, color: "#09090b" }}>{s.step}</div>
                  <div className="mono" style={{ fontSize: "0.6875rem", color: "#52525b", marginTop: 4 }}>
                    {s.statusText}
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>
        </div>
      )}

      {trail.mounted("vault") && (
        <div hidden={activeTab !== "vault"}>
        <div>
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Document vault</h2>
              {detail.is_synthetic_demo && (
                <button
                  type="button"
                  className="btn"
                  onClick={() => void handleLoadSyntheticDemo()}
                  disabled={readOnly || Boolean(busyMsg)}
                >
                  <FileCheck2 size={14} />
                  <span>Load demo documents</span>
                </button>
              )}
            </div>

            <p className="stat-detail">Upload the RHP, price-band ad and exchange notice, plus the bank's policy and exposure files. Internal policy and exposure files are read on this machine only and never sent to an AI service.</p>
            <form onSubmit={handleUploadSubmit}>
              <fieldset disabled={readOnly} className="plain-fieldset">
              <div className="form-grid">
                <div className="form-field">
                  <label className="form-label" htmlFor="doc-file">
                    Files (PDF, PNG, JPG, CSV, TXT, XLSX, PPTX)
                  </label>
                  <input
                    id="doc-file"
                    className="input"
                    type="file"
                    disabled={readOnly}
                    multiple
                    accept=".pdf,.png,.jpg,.jpeg,.csv,.txt,.xlsx,.pptx"
                    onChange={(e) => setUploadFiles(Array.from(e.target.files ?? []))}
                  />
                  {uploadFiles.length > 0 && (
                    <div className="mono" style={{ fontSize: "0.6875rem", color: "#52525b" }}>
                      {uploadFiles.length} file(s) queued: {uploadFiles.map((f) => f.name).join(", ")}
                    </div>
                  )}
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="doc-type">
                    Document type
                  </label>
                  <select
                    id="doc-type"
                    className="select"
                    value={uploadDocType}
                    onChange={(e) => setUploadDocType(e.target.value)}
                  >
                    {DOC_TYPE_OPTIONS.map((t) => (
                      <option key={t} value={t}>
                        {humanLabel(t)}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="doc-conf">
                    Confidentiality
                  </label>
                  <select
                    id="doc-conf"
                    className="select"
                    value={uploadConf}
                    onChange={(e) => setUploadConf(e.target.value)}
                  >
                    {CONF_OPTIONS.map((c) => (
                      <option key={c} value={c}>
                        {humanLabel(c)}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="doc-date">
                    Document date
                  </label>
                  <input
                    id="doc-date"
                    className="input mono"
                    type="date"
                    value={uploadDate}
                    onChange={(e) => setUploadDate(e.target.value)}
                  />
                  <div className="reviewer-hint">Bank balances are dated by the file itself, not by this date.</div>
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="doc-owner">
                    Uploaded by
                  </label>
                  <input
                    id="doc-owner"
                    className="input mono"
                    type="text"
                    value={uploadOwner}
                    onChange={(e) => setUploadOwner(e.target.value)}
                  />
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="doc-supersedes">
                    Replaces an earlier version (single file only)
                  </label>
                  <select
                    id="doc-supersedes"
                    className="select"
                    value={supersedesId}
                    onChange={(e) => setSupersedesId(e.target.value)}
                  >
                    <option value="">None: new document</option>
                    {docs
                      .filter((d) => d.is_active)
                      .map((d) => (
                        <option key={d.doc_id} value={d.doc_id}>
                          {d.file_name} ({humanLabel(d.doc_type)})
                        </option>
                      ))}
                  </select>
                </div>

                <div className="form-field full">
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={allowOcr}
                      onChange={(e) => setAllowOcr(e.target.checked)}
                    />
                    <span>Read scanned pages with local OCR (pages with almost no digital text)</span>
                  </label>
                </div>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 14 }}>
                <button type="submit" className="btn btn-primary" disabled={readOnly || Boolean(busyMsg) || uploadFiles.length === 0}
                  title={uploadFiles.length === 0 ? "Choose one or more files first" : undefined}>
                  <Upload size={14} />
                  <span>Upload &amp; index {uploadFiles.length > 1 ? `${uploadFiles.length} files` : "document"}</span>
                </button>
              </div>
              </fieldset>
            </form>

            {batchQueue.length > 0 && !queueOpen && (
              <button type="button" className="btn btn-ghost" style={{ marginTop: 10 }} onClick={() => setQueueOpen(true)}>
                <ChevronRight size={13} /> Upload log ({batchQueue.filter((b) => b.status === "INDEXED").length} of {batchQueue.length} indexed)
              </button>
            )}
            {batchQueue.length > 0 && queueOpen && (
              <div className="table-wrap" style={{ marginTop: 14 }}>
                {batchQueue.every((b) => b.status !== "QUEUED" && b.status !== "UPLOADING") && (
                  <button type="button" className="btn btn-ghost" style={{ margin: "0 0 6px" }} onClick={() => setQueueOpen(false)}>
                    <ChevronDown size={13} /> Hide upload log
                  </button>
                )}
                <table>
                  <thead>
                    <tr>
                      <th>File</th>
                      <th>Size</th>
                      <th>Status</th>
                      <th>Fingerprint</th>
                      <th>Result</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batchQueue.map((item, idx) => (
                      <tr key={idx}>
                        <td className="mono">{item.fileName}</td>
                        <td className="mono">{item.sizeKb} KB</td>
                        <td>
                          <span
                            className={`pill ${
                              item.status === "INDEXED"
                                ? "pill-dark"
                                : item.status === "ERROR" || item.status === "DUPLICATE"
                                  ? "pill-err"
                                  : "pill-warn"
                            }`}
                          >
                            {humanLabel(item.status)}
                          </span>
                        </td>
                        <td className="mono">{item.sha256Prefix ?? "—"}</td>
                        <td style={{ fontSize: "0.75rem" }}>{item.detail}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="card">
            <div className="card-header">
              <h2 className="card-title">Indexed documents ({docs.length})</h2>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  trail.open("extraction");
                  void handleRunExtraction();
                }}
                disabled={readOnly || docs.length === 0 || Boolean(busyMsg)}
                title={docs.length === 0 ? "Upload at least one document first" : undefined}
              >
                <Play size={14} />
                <span>Run cited extraction</span>
              </button>
            </div>

            {docs.length === 0 ? (
              <div className="banner" style={{ marginBottom: 0 }}>
                No documents yet. Choose files above{detail.is_synthetic_demo ? " or press Load demo documents" : ""}, then run cited extraction.
              </div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Document</th>
                      <th>Type</th>
                      <th>Confidentiality</th>
                      <th>SHA-256</th>
                      <th>Pages (digital / OCR)</th>
                      <th>Date</th>
                      <th>Status</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {docs.map((d) => (
                      <tr key={d.doc_id} style={{ opacity: d.is_active ? 1 : 0.6 }}>
                        <td>
                          <strong>{d.file_name}</strong>
                          <div className="mono subtle-id">{d.doc_id}</div>
                          {d.is_synthetic_doc && (
                            <span className="pill pill-warn" style={{ marginLeft: 6 }}>
                              SYNTHETIC
                            </span>
                          )}
                          {d.supersedes_doc_id && (
                            <div style={{ fontSize: "0.6875rem", color: "#52525b" }} className="mono">
                              Supersedes: {d.supersedes_doc_id}
                            </div>
                          )}
                        </td>
                        <td>
                          <span title={d.doc_type}>{humanLabel(d.doc_type)}</span>
                          <div className="subtle-id">Source tier {d.source_tier}</div>
                        </td>
                        <td>
                          <span className={`pill ${d.local_only_isolated ? "pill-dark" : ""}`}>
                            {humanLabel(d.confidentiality)}
                          </span>
                        </td>
                        <td className="mono" style={{ fontSize: "0.6875rem" }} title={d.sha256}>
                          {d.sha256.slice(0, 16)}…
                        </td>
                        <td className="mono tabular">
                          {d.page_count} ({d.digital_pages_count} / {d.ocr_pages_count})
                        </td>
                        <td className="mono">{d.version_dt ?? "—"}</td>
                        <td>
                          <span className={`pill ${d.is_active ? "pill-dark" : "pill-warn"}`}>
                            {d.is_active ? "Active" : "Superseded"}
                          </span>
                        </td>
                        <td style={{ textAlign: "right" }}>
                          <button
                            type="button"
                            className="btn"
                            disabled={!!busyMsg}
                            onClick={() => void handleInspectDoc(d.doc_id)}
                          >
                            <Eye size={13} />
                            <span>View pages</span>
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {selectedDocDetail && (
            <div className="card source-page" ref={pagePanel} tabIndex={-1}>
              <div className="card-header" style={{ flexWrap: "wrap", gap: 8 }}>
                <h2 className="card-title">
                  {selectedDocDetail.file_name} · {selectedDocDetail.pages.length} pages
                </h2>
                <PageStepper
                  current={activePageIdx}
                  total={selectedDocDetail.pages.length}
                  onChange={setActivePageIdx}
                />
              </div>

              {currentPage && (
                <div className="split-2">
                  <div>
                    <div style={{ display: "flex", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                      <span className="pill">
                        PDF page {currentPage.pdf_page_index}{currentPage.printed_page_label ? ` · printed p. ${currentPage.printed_page_label}` : ""}
                      </span>
                      <span className={`pill ${currentPage.ocr_used ? "pill-dark" : ""}`}>
                        {currentPage.ocr_used
                          ? `OCR (${((currentPage.ocr_conf ?? 0) * 100).toFixed(1)}% confidence)`
                          : "Digital text"}
                      </span>
                      <span className="pill">Tables: {currentPage.tables_count}</span>
                    </div>
                    <div className="quote-box" style={{ maxHeight: 420, overflowY: "auto" }}>
                      {currentPage.text_preview || "(No text extracted on page)"}
                    </div>
                  </div>
                  <div>
                    <div className="form-label">Page image</div>
                    {currentPage.png_url ? (
                      <div className="crop-frame">
                        <img
                          src={apiUrl(currentPage.png_url)}
                          alt={`Rendered page ${currentPage.pdf_page_index}`}
                        />
                      </div>
                    ) : (
                      <div className="banner">No PNG preview available.</div>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
        </div>
      )}

      {trail.mounted("extraction") && (
        <div hidden={activeTab !== "extraction"}>
        <div>
          <DisclaimerStrip id="case-extraction">
            Every value carries its source page and quote. Missing fields stay flagged{" "}
            <strong>[DATA UNAVAILABLE]</strong>; conflicts need an explicit reviewer choice; every override keeps the original evidence.
          </DisclaimerStrip>

          <div className="toolbar">
            <div className="row-gap">
              <select
                className="select"
                aria-label="Filter by domain"
                value={domainFilter}
                onChange={(e) => setDomainFilter(e.target.value)}
              >
                <option value="ALL">All domains ({fields.length} fields)</option>
                {domains.map((dom) => (
                  <option key={dom} value={dom}>
                    {DOMAIN_LABELS[dom] ?? dom}
                  </option>
                ))}
              </select>

              <select
                className="select"
                aria-label="Filter by field status"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
              >
                <option value="ALL">All statuses</option>
                {FIELD_STATUS_OPTIONS.map((st) => (
                  <option key={st} value={st}>
                    {humanLabel(st)}
                  </option>
                ))}
              </select>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={includeMissing}
                  onChange={(e) => setIncludeMissing(e.target.checked)}
                />
                <span>Show missing fields</span>
              </label>
            </div>

            <button
              type="button"
              className="btn btn-primary"
              onClick={() => void handleRunExtraction()}
              disabled={readOnly || docs.length === 0 || Boolean(busyMsg)}
              title={docs.length === 0 ? "Upload documents in step 02 first" : undefined}
            >
              <FileSearch size={14} />
              <span>{fields.length ? "Re-run cited extraction" : "Run cited extraction"}</span>
            </button>
          </div>

          {coverage && (
            <div className="grid-3">
              <div className="card" style={{ marginBottom: 0 }}>
                <div className="card-title">Fields with a usable value</div>
                <div className="stat-value tabular">
                  {coverage.populated_catalog_fields} of {coverage.applicable_catalog_fields ?? coverage.total_catalog_fields}{" "}
                  <span className="stat-detail">({coverage.populated_pct}%)</span>
                </div>
                {(coverage.not_applicable_fields ?? 0) > 0 && (
                  <div className="stat-detail">
                    {coverage.not_applicable_fields} of {coverage.total_catalog_fields} fields not applicable to this offer, each with a cited basis
                  </div>
                )}
                {(coverage.provisional_only_fields ?? 0) + (coverage.disputed_only_fields ?? 0) + (coverage.partly_held_fields ?? 0) > 0 && (
                  <div className="stat-detail">
                    Not counted: {coverage.provisional_only_fields ?? 0} waiting for a reviewer, {coverage.disputed_only_fields ?? 0} disputed. Counted, with
                    some years held: {coverage.partly_held_fields ?? 0}
                  </div>
                )}
                <div className="stat-detail">
                  With page and verbatim quote: <strong className="mono">{citedRows(coverage)}</strong>
                </div>
              </div>

              <div className="card" style={{ marginBottom: 0 }}>
                <div className="card-title">Items needing a reviewer</div>
                <div className="stat-value tabular">
                  {plural(coverage.conflicting_fields_count, "conflict")} · {coverage.needs_review_count} low confidence
                </div>
                <div className="stat-detail">
                  Missing critical fields: <span className="mono">{coverage.missing_critical_count}</span> · Open exceptions:{" "}
                  <span className="mono">{coverage.open_exceptions_count}</span>
                </div>
              </div>

              <div className="card" style={{ marginBottom: 0 }}>
                <div className="card-title">Confidentiality boundary</div>
                <div className="stat-value tabular">{coverage.local_isolated_docs_count} documents read locally only</div>
                <div className="stat-detail">
                  External AI calls: <span className="mono">{coverage.external_llm_calls_made}</span> (internal policy and exposure files never leave this machine)
                </div>
              </div>
            </div>
          )}

          {exceptions.some((e) => e.category === "CONFLICTING_SOURCE_VALUES") && (
            <div className="card" style={{ marginTop: 16 }}>
              <div className="card-header">
                <h2 className="card-title">
                  <AlertTriangle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
                  Source conflicts (never resolved automatically)
                </h2>
                <StatusPill code="FAIL" label="Reviewer decision required" />
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Conflict and competing sources</th>
                      <th>Status</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {exceptions
                      .filter((e) => e.category === "CONFLICTING_SOURCE_VALUES")
                      .map((e) => (
                        <tr key={e.exception_id}>
                          <td>
                            <div style={{ fontWeight: 600 }} title={e.trigger_detail}>{humanizeText(e.trigger_detail)}</div>
                            {e.conflict_candidates.length > 0 && (
                              <ul className="candidate-list">
                                {e.conflict_candidates.map((cand, idx) => (
                                  <li key={idx}>
                                    <strong className="mono">{String(cand.raw_value ?? "")}</strong> {unitLabel(String(cand.raw_unit ?? ""))}
                                    {" — "}{humanLabel(String(cand.doc_type ?? ""))}, {String(cand.doc_name ?? "")}, PDF p.{String(cand.pdf_page_index ?? "")}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </td>
                          <td>
                            <StatusPill code={e.resolution_status === "OPEN" ? "FAIL" : "RESOLVED"} label={humanLabel(e.resolution_status)} />
                          </td>
                          <td style={{ textAlign: "right" }}>
                            <button
                              type="button"
                              className="btn"
                              onClick={() => inspectEvidence(e.linked_entity_id)}
                            >
                              {readOnly ? "Inspect" : "Inspect & resolve"}
                            </button>
                          </td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <div className="split-2" style={{ marginTop: 16 }}>
            <div>
              {groupedDomains.length === 0 ? (
                <div className="card">
                  <div className="banner" style={{ marginBottom: 0 }}>
                    {fields.length === 0
                      ? docs.length === 0
                        ? "No documents yet. Upload filings in step 02, then run cited extraction."
                        : "Extraction has not been run yet. Press Run cited extraction."
                      : "No fields match these filters."}
                  </div>
                </div>
              ) : (
                groupedDomains.map(([domName, domFields]) => {
                  const naCnt = domFields.filter((f) => f.val_status === "NOT_APPLICABLE").length;
                  const popCnt = domFields.filter(
                    (f) => f.val_status !== "MISSING_CRITICAL" && f.val_status !== "MISSING_NON_CRITICAL" && f.val_status !== "NOT_APPLICABLE"
                  ).length;
                  return (
                    <div key={domName} className="card" style={{ padding: 0, overflow: "hidden" }}>
                      <div className="domain-header">
                        <strong style={{ fontSize: "0.8125rem" }}>{DOMAIN_LABELS[domName] ?? domName}</strong>
                        <span className="stat-detail">
                          {popCnt} of {domFields.length - naCnt} available{naCnt > 0 ? ` · ${naCnt} not applicable` : ""}
                        </span>
                      </div>
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>Field</th>
                              <th>Value</th>
                              <th>Period &amp; source</th>
                              <th>Status</th>
                            </tr>
                          </thead>
                          <tbody>
                            {domFields.map((f) => {
                              const isSelected = selectedField?.field_id === f.field_id;
                              return (
                                <tr
                                  key={f.field_id}
                                  id={`field-row-${f.field_id}`}
                                  ref={(el) => { fieldRowRefs.current[f.field_id] = el; }}
                                  tabIndex={-1}
                                  onClick={() => handleSelectField(f)}
                                  className={isSelected ? "row-selected" : undefined}
                                  style={{ cursor: "pointer" }}
                                >
                                  <td style={{ fontSize: "0.75rem" }}>
                                    <button type="button" className="field-link" aria-pressed={isSelected} title={f.field_name}
                                      onClick={(event) => { event.stopPropagation(); handleSelectField(f); }}>
                                      {fieldLabel(f.field_name)}
                                    </button>
                                    {f.is_mandatory && (
                                      <div className="subtle-id">{f.missing_severity === "CRITICAL" ? "Critical" : "Mandatory"}</div>
                                    )}
                                  </td>
                                  <td className="mono" style={{ fontSize: "0.75rem" }}>
                                    {f.override_value ? (
                                      <span>
                                        <strong>{f.override_value}</strong> {unitLabel(f.override_unit)}
                                        <div className="subtle-id">Original: {f.raw_value ?? "none"}</div>
                                      </span>
                                    ) : f.raw_value ? (
                                      <span>
                                        <strong>{f.raw_value}</strong>{" "}
                                        <span className="subtle-id">{f.raw_value.includes("%") ? "" : unitLabel(f.raw_unit)}</span>
                                      </span>
                                    ) : f.val_status === "DERIVED" ? (
                                      <span className="subtle-id">Derived: see Financial Analysis</span>
                                    ) : f.val_status === "NOT_APPLICABLE" ? (
                                      <span className="subtle-id" title={f.confidence_basis ?? undefined}>
                                        Not applicable to this offer (cited)
                                      </span>
                                    ) : (
                                      <span className="data-unavailable">[DATA UNAVAILABLE]</span>
                                    )}
                                  </td>
                                  <td style={{ fontSize: "0.6875rem" }}>
                                    <div>{periodLabel(f.period, f.override_basis ?? f.acct_basis)}</div>
                                    {f.doc_name && (
                                      <div className="subtle-id">
                                        {f.doc_name} · p.{f.pdf_page_index}
                                      </div>
                                    )}
                                  </td>
                                  <td>
                                    <StatusPill code={f.val_status} />
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            <div className="card inspector" ref={inspector} tabIndex={-1}>
              <div className="card-header">
                <h2 className="card-title">Evidence inspector</h2>
              </div>
              {criticalIds.length > 0 && (
                <div className="critical-queue">
                  <span>{position < 0 ? `${criticalIds.length} critical fields` : `Critical field ${position + 1} of ${criticalIds.length}`}</span>
                  {position > 0 && <button className="btn btn-sm" type="button" onClick={() => inspectEvidence(criticalIds[position - 1])}>Previous</button>}
                  {position + 1 < criticalIds.length && <button className="btn btn-sm" type="button"
                    onClick={() => inspectEvidence(criticalIds[position + 1])}>{position < 0 ? "Review first" : "Next critical"}</button>}
                </div>
              )}
              {!selectedField ? (
                <div className="banner" style={{ marginBottom: 0 }}>
                  Select a field on the left to see its source document, page, verbatim quote and cropped evidence, and to record a reviewer decision.
                </div>
              ) : (
                <div style={{ fontSize: "0.8125rem" }}>
                  <div style={{ marginBottom: 10 }}>
                    <div style={{ fontSize: "0.9375rem", fontWeight: 700 }}>
                      {fieldLabel(selectedField.field_name)} <StatusPill code={selectedField.val_status} />
                    </div>
                    <div className="mono subtle-id">{selectedField.field_name}</div>
                    {selectedField.doc_id && selectedField.pdf_page_index && (
                      <button className="btn btn-sm evidence-link" type="button" disabled={!!busyMsg}
                        onClick={() => void handleInspectDoc(selectedField.doc_id!, selectedField.pdf_page_index!)}>
                        <Eye size={14} /> Open source page {selectedField.pdf_page_index}
                      </button>
                    )}
                    <EvidenceImpact field={selectedField} summary={phase3Summary} />
                    {selectedField.doc_id ? (
                      <dl className="kv">
                        <dt>Source</dt>
                        <dd>{selectedField.doc_name} ({humanLabel(selectedField.doc_type)})</dd>
                        <dt>Page</dt>
                        <dd>PDF p.{selectedField.pdf_page_index ?? "—"}{selectedField.printed_page_label ? ` · printed p.${selectedField.printed_page_label}` : ""}</dd>
                        {selectedField.section_ref && (<><dt>Section</dt><dd>{selectedField.section_ref}</dd></>)}
                        <dt>Read by</dt>
                        <dd>{humanLabel(selectedField.extraction_method)} · {(selectedField.confidence * 100).toFixed(1)}% confidence</dd>
                      </dl>
                    ) : (
                      <p className="stat-detail">
                        {selectedField.val_status === "DERIVED"
                          ? "Not printed in the filings. Satisfied by a deterministic calculation; see Financial Analysis."
                          : `Not found in any active source document${selectedField.section_ref ? ` (expected in: ${selectedField.section_ref})` : ""}.`}
                      </p>
                    )}
                  </div>

                  {selectedField.verbatim_quote && (
                    <>
                      <div className="form-label" style={{ marginBottom: 4 }}>Verbatim quote</div>
                      <div className="quote-box">{selectedField.verbatim_quote}</div>
                    </>
                  )}

                  {(selectedField.corroborating_sources?.length ?? 0) > 0 && (
                    <div style={{ marginTop: 12 }}>
                      <div className="form-label" style={{ marginBottom: 4 }}>
                        Also printed with the same value ({selectedField.corroborating_sources!.length})
                      </div>
                      <ul className="plain-list">
                        {selectedField.corroborating_sources!.map((s) => (
                          <li key={`${s.doc_id}-${s.pdf_page_index}-${s.acct_basis}`} style={{ marginBottom: 6 }}>
                            <div>
                              {s.doc_name} · PDF p.{s.pdf_page_index}
                              {s.printed_page_label ? ` (printed ${s.printed_page_label})` : ""} ·{" "}
                              {s.acct_basis === "NOT_APPLICABLE" ? "basis not stated" : humanLabel(s.acct_basis)}
                            </div>
                            <button className="btn btn-sm" type="button" disabled={!!busyMsg}
                              onClick={() => void handleInspectDoc(s.doc_id, s.pdf_page_index)}>Open supporting page {s.pdf_page_index}</button>
                            {s.verbatim_quote && <div className="quote-box">{s.verbatim_quote}</div>}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {selectedField.crop_url && (
                    <div style={{ marginTop: 12 }}>
                      <div className="form-label">Cropped evidence</div>
                      <div className="crop-frame">
                        <img
                          src={apiUrl(selectedField.crop_url)}
                          alt={`Crop for ${fieldLabel(selectedField.field_name)}`}
                        />
                      </div>
                    </div>
                  )}

                  {!selectedField.crop_url && selectedField.page_png_url && (
                    <div style={{ marginTop: 12 }}>
                      <div className="form-label">Source page</div>
                      <div className="crop-frame">
                        <img
                          src={apiUrl(selectedField.page_png_url)}
                          alt={`Page for ${fieldLabel(selectedField.field_name)}`}
                        />
                      </div>
                    </div>
                  )}

                  {selectedField.doc_id && (
                    <FieldRereadActions
                      readOnly={readOnly}
                      key={selectedField.field_id}
                      dealId={selectedField.deal_id}
                      fieldId={selectedField.field_id}
                      docType={selectedField.doc_type}
                      confidentiality={selectedField.confidentiality}
                      hasCrop={Boolean(selectedField.crop_url)}
                      llmMode={llmMode}
                      onLogged={() => void apiClient.getAuditEvents(detail.deal_id).then(setAuditEvents).catch(() => {})}
                    />
                  )}

                  {selectedOpenException && !["CONFLICTING", "NEEDS_REVIEW"].includes(selectedField.val_status) && (
                    <div className="subpanel">
                      <div className="form-label" style={{ marginBottom: 6 }}>
                        Confirm this evidence ({humanLabel(selectedOpenException.category)})
                      </div>
                      <input
                        className="input"
                        style={{ width: "100%", marginBottom: 8 }}
                        value={acceptReason}
                        disabled={readOnly}
                        onChange={(e) => setAcceptReason(e.target.value)}
                        placeholder="Verification note (what you checked)"
                        aria-label="Verification note"
                      />
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={readOnly || acceptReason.trim().length < 3 || acceptStatus.kind === "busy"}
                        title={reviewBlock ?? undefined}
                        onClick={() => void handleAcceptInspectedEvidence()}
                      >
                        <CheckCircle2 size={13} />
                        <span>Confirm evidence</span>
                      </button>
                      <InlineStatus state={acceptStatus} />
                    </div>
                  )}

                  {!readOnly && selectedField.val_status !== "DERIVED" && (
                    <form onSubmit={handleSubmitOverride} className="override-form">
                      <div className="form-label" style={{ marginBottom: 6 }}>
                        {selectedField.val_status === "CONFLICTING"
                          ? "Choose the correct source value"
                          : selectedField.val_status === "NEEDS_REVIEW"
                            ? "Verify the provisional value against a primary source"
                          : selectedField.raw_value
                            ? "Correct this value (override)"
                            : "Enter the value from a source document"}
                      </div>
                      {exceptions
                        .filter(
                          (ex) =>
                            selectedField.val_status === "CONFLICTING" && ex.linked_entity_id === selectedField.field_id &&
                            ex.conflict_candidates.length > 0
                        )
                        .map((ex) => (
                          <div key={ex.exception_id} className="row-gap" style={{ marginBottom: 8 }}>
                            {ex.conflict_candidates.map((cand, idx) => (
                              <button
                                key={idx}
                                type="button"
                                className="btn"
                                onClick={() => {
                                  setOvValue(String(cand.raw_value ?? ""));
                                  setOvUnit(String(cand.raw_unit ?? selectedField.raw_unit ?? ""));
                                  setOvSrc(`${String(cand.doc_type)}:${String(cand.doc_name)} (p.${String(cand.pdf_page_index)})`);
                                  setOvReason("");
                                }}
                              >
                                Use {humanLabel(String(cand.doc_type))}: {String(cand.raw_value)}
                              </button>
                            ))}
                          </div>
                        ))}

                      <div className="override-grid">
                        <label className="form-field">
                          <span className="form-label">Revised value *</span>
                          <input
                            className="input mono"
                            value={ovValue}
                            onChange={(e) => setOvValue(e.target.value)}
                            required
                          />
                        </label>
                        <label className="form-field">
                          <span className="form-label">Unit</span>
                          <select className="select" value={ovUnit} onChange={(e) => setOvUnit(e.target.value)}>
                            {!ovUnit && <option value="">Choose the unit</option>}
                            {Array.from(new Set([ovUnit, ...OVERRIDE_UNITS].filter(Boolean))).map((u) => (
                              <option key={u} value={u} title={u}>{unitLabel(u) && unitLabel(u) !== u ? unitLabel(u) : humanLabel(u)}</option>
                            ))}
                          </select>
                        </label>
                        {selectedField.domain === "financials_kpis" && selectedField.val_status.startsWith("MISSING_") && (
                          <label className="form-field">
                            <span className="form-label">Financial year</span>
                            <input className="input mono" placeholder="e.g. FY26" value={ovPeriod}
                              onChange={(e) => setOvPeriod(e.target.value)} />
                          </label>
                        )}
                        {selectedField.domain === "financials_kpis" && selectedField.acct_basis === "NOT_APPLICABLE" && (
                          <label className="form-field">
                            <span className="form-label">Accounting basis (not stated in the source)</span>
                            <select className="select" value={ovBasis} onChange={(e) => setOvBasis(e.target.value)}>
                              <option value="">Not known</option>
                              <option value="CONSOLIDATED">Consolidated</option>
                              <option value="STANDALONE">Standalone</option>
                            </select>
                          </label>
                        )}
                      </div>
                      {selectedField.val_status === "NEEDS_REVIEW" ? (
                        <label className="form-field" style={{ marginTop: 8 }}>
                          <span className="form-label">Source checked and page or reference *</span>
                          <input className="input" required minLength={3} maxLength={128}
                            placeholder="e.g. revised price band notice, PDF page 2"
                            value={ovSrc} onChange={(e) => setOvSrc(e.target.value)} />
                          <span className="stat-detail">The audit trail keeps your reference and the original suggestion. Leave this open if you cannot verify it.</span>
                        </label>
                      ) : (
                        <div className="readonly-meta">
                          <span className="form-label">Source recorded</span>
                          <span className="mono">{ovSrc === "REVIEWER_MANUAL_OVERRIDE" ? "Reviewer entry (no document)" : ovSrc}</span>
                        </div>
                      )}
                      <label className="form-field" style={{ marginTop: 8 }}>
                        <span className="form-label">Rationale *</span>
                        <input
                          className="input"
                          placeholder="Why this value is correct (kept in the audit trail)"
                          value={ovReason}
                          onChange={(e) => setOvReason(e.target.value)}
                          required
                        />
                      </label>
                      <div className="form-actions">
                        <button type="submit" className="btn btn-primary" disabled={ovStatus.kind === "busy"} title={reviewBlock ?? undefined}>
                          Save override &amp; recalculate
                        </button>
                      </div>
                      {reviewBlock && ovStatus.kind === "idle" && <div className="reviewer-hint">{reviewBlock}</div>}
                      <InlineStatus state={ovStatus} />
                    </form>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
        </div>
      )}

      {trail.mounted("financials") && (
        <div hidden={activeTab !== "financials"}>
        <FinancialAnalysisView
          readOnly={readOnly}
          dealId={detail.deal_id}
          summary={phase3Summary}
          onReloadAll={async () => {
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
        </div>
      )}

      {trail.mounted("policy") && (
        <div hidden={activeTab !== "policy"}>
        <ChangesPanel dealId={detail.deal_id} refreshKey={phase3Summary} />
        <PolicyReviewView
          readOnly={readOnly}
          dealId={detail.deal_id}
          summary={phase3Summary}
          documents={docs}
          onReloadAll={async () => {
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
        </div>
      )}

      {activeTab === "scenarios" && (
        <ScenariosView
          readOnly={readOnly}
          dealId={detail.deal_id}
          defaultAuthor={detail.prepared_by}
          defaultPrice={priceBandCap}
          summary={phase3Summary}
          onReloadAll={async () => {
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
      )}

      {activeTab === "exports" && (
        <Phase4Panel
          readOnly={readOnly}
          canGenerate={fields.length > 0}
          dealId={detail.deal_id}
          bundle={exportBundle}
          onBundleGenerated={async (b) => {
            setExportBundle(b);
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
      )}

      {trail.mounted("audit") && (
        <div hidden={activeTab !== "audit"}>
        <JudgingEvidence fields={fields} dealId={detail.deal_id} readOnly={readOnly} refreshKey={auditEvents.length} />
        <ReviewAuditView
          readOnly={readOnly}
          dealId={detail.deal_id}
          auditEvents={auditEvents}
          exceptions={exceptions}
          fields={fields}
          phase3Summary={phase3Summary}
          exportBundle={exportBundle}
          onJumpToExtraction={inspectEvidence}
          onReloadAll={async () => {
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
        </div>
      )}
    </div>
    </InspectField.Provider>
  );
}
