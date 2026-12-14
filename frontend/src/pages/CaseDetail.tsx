import { StatusPill } from "../components/StatusPill";
import { DisclaimerStrip } from "../components/DisclaimerStrip";
import { humanLabel } from "../lib/labels";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Eye,
  FileCheck2,
  FileSearch,
  Play,
  Upload,
} from "lucide-react";
import { apiClient, apiUrl } from "../api/client";
import type { CaseTab } from "../components/Layout";
import { FieldRereadActions } from "../components/FieldRereadActions";
import { FinancialAnalysisView } from "../components/FinancialAnalysisView";
import { Phase4Panel } from "../components/Phase4Panel";
import { PolicyReviewView } from "../components/PolicyReviewView";
import { ReviewAuditView } from "../components/ReviewAuditView";
import { ScenariosView } from "../components/ScenariosView";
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

function fieldStatusClass(valStatus: string): string {
  if (valStatus === "EXTRACTED" || valStatus === "OVERRIDDEN") return "pill pill-dark";
  if (valStatus === "MISSING_CRITICAL" || valStatus === "CONFLICTING") return "pill pill-err";
  return "pill pill-warn";
}

export function CaseDetailView({
  readOnly,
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
  const [selectedField, setSelectedField] = useState<ExtractedFieldView | null>(null);
  const [phase3Summary, setPhase3Summary] = useState<Phase3EvaluationSummary | null>(null);
  const [exportBundle, setExportBundle] = useState<ExportBundleSummary | null>(null);
  const [auditEvents, setAuditEvents] = useState<AuditEventSummary[]>([]);

  const [ovValue, setOvValue] = useState("");
  const [ovUnit, setOvUnit] = useState("");
  const [ovSrc, setOvSrc] = useState("REVIEWER_MANUAL_OVERRIDE");
  const [ovReason, setOvReason] = useState("");
  const [acceptReason, setAcceptReason] = useState("Verified extracted value and quote against cropped source evidence.");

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
    setActionMsg(`Batch ingestion finished: ${okCount} indexed, ${errCount} skipped/errored.`);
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

  const handleInspectDoc = async (docId: string) => {
    setActionErr(null);
    setBusyMsg("Loading indexed document pages...");
    try {
      const dd = await apiClient.getDocumentDetail(detail.deal_id, docId);
      setSelectedDocDetail(dd);
      setActivePageIdx(1);
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : "Failed to inspect document pages.");
    } finally {
      setBusyMsg(null);
    }
  };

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
        `Run ${run.run_id} completed in ${run.duration_ms} ms (${run.docs_scanned} docs, ${run.coverage.populated_catalog_fields}/${run.coverage.total_catalog_fields} provisional catalog fields, ${run.coverage.cited_pct}% cited, ${run.local_only_isolated_docs.length} local-only docs, ${run.coverage.external_llm_calls_made} external LLM calls).`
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
    setSelectedField(f);
    setOvValue(f.override_value ?? f.raw_value ?? "");
    setOvUnit(f.override_unit ?? f.raw_unit ?? f.norm_unit ?? "TEXT");
    setOvSrc(f.doc_name ? `${f.doc_type}:${f.doc_name} (p.${f.pdf_page_index ?? 1})` : "REVIEWER_MANUAL_OVERRIDE");
    setOvReason("");
  };

  const handleSubmitOverride = async (e: FormEvent) => {
    e.preventDefault();
    if (readOnly) return;
    if (!selectedField || !ovValue.trim() || ovReason.trim().length < 3) {
      setActionErr("Provide revised value and mandatory rationale (min 3 characters).");
      return;
    }
    setActionErr(null);
    setBusyMsg(`Saving override for ${selectedField.field_name} & recalculating metrics...`);
    try {
      await apiClient.submitFieldOverride(detail.deal_id, {
        field_id: selectedField.field_id,
        revised_value: ovValue.trim(),
        revised_unit: ovUnit.trim() || undefined,
        selected_src: ovSrc,
        reason: ovReason.trim(),
      });
      setActionMsg(
        `Override logged on ${selectedField.field_name}: original value & page citation preserved; metrics & policy checks recalculated.`
      );
      setOvReason("");
      await loadWorkspaceData();
      onRefreshCase();
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : "Override submission failed.");
    } finally {
      setBusyMsg(null);
    }
  };

  const handleAcceptInspectedEvidence = async () => {
    if (!selectedField) return;
    const openExc = exceptions.find(
      (ex) => ex.linked_entity_id === selectedField.field_id && ex.resolution_status === "OPEN"
    );
    if (!openExc) return;
    setActionErr(null);
    setBusyMsg(`Confirming inspected evidence for ${selectedField.field_name}...`);
    try {
      await apiClient.resolveException(detail.deal_id, openExc.exception_id, {
        resolution_status: "RESOLVED",
        reason: acceptReason.trim() || "Verified source quote and PNG crop evidence.",
      });
      setActionMsg(`Inspected evidence verified & exception ${openExc.exception_id} resolved cleanly.`);
      await loadWorkspaceData();
      onRefreshCase();
    } catch (err) {
      setActionErr(err instanceof Error ? err.message : "Failed to confirm evidence.");
    } finally {
      setBusyMsg(null);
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

  const domains = Array.from(new Set(fields.map((f) => f.domain)));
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
  const tests = phase3Summary?.compliance_tests ?? [];
  const policyState: "done" | "blocked" | "review" | "pending" =
    tests.length === 0
      ? "pending"
      : tests.some((t) => t.status_4state === "FAIL")
        ? "blocked"
        : tests.some((t) => t.status_4state === "MANUAL_REVIEW" || t.status_4state === "CONDITIONAL")
          ? "review"
          : "done";
  const heroBlocked = openCritical.length > 0 || policyState === "blocked";
  const nextAction: { text: string; cta: string; tab: CaseTab } =
    docs.length === 0
      ? { text: "Upload the public filing documents to start extraction.", cta: "Upload documents", tab: "vault" }
      : fields.length === 0
        ? { text: "Run extraction to populate the field catalog with cited evidence.", cta: "Run extraction", tab: "extraction" }
        : openCritical.length > 0
          ? { text: `Resolve ${openCritical.length} open critical item(s) — each needs a reviewer decision with evidence.`, cta: "Review critical items", tab: "extraction" }
          : policyState === "blocked"
            ? { text: "A policy check failed. Review the failing rule and its headroom.", cta: "Open policy checks", tab: "policy" }
            : policyState === "review"
              ? { text: "Some checks need manual review or rest on unverified clauses.", cta: "Open policy checks", tab: "policy" }
              : !exportBundle
                ? { text: "Everything is clear. Generate the IC Note bundle.", cta: "Go to exports", tab: "exports" }
                : { text: "Deliverables generated. Route for human approval.", cta: "Open audit trail", tab: "audit" };

  // Evidence inspector opens on the first CRITICAL item's crop by default.
  useEffect(() => {
    if (selectedField || fields.length === 0) return;
    const crit = exceptions.find((e) => e.resolution_status === "OPEN" && e.severity === "CRITICAL" && fields.some((f) => f.field_id === e.linked_entity_id && f.doc_id));
    const target =
      (crit && fields.find((f) => f.field_id === crit.linked_entity_id)) ??
      fields.find((f) => f.doc_id && f.pdf_page_index != null);
    if (target) handleSelectField(target);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fields, exceptions]);

  return (
    <div>
      <div className="page-header">
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <h1 className="page-title">{detail.issuer_name}</h1>
            <StatusPill code={detail.status} />
            {detail.is_synthetic_demo && <span className="pill pill-warn">SYNTHETIC DEMO ONLY</span>}
          </div>
          <p className="page-subtitle mono">
            {detail.deal_id} · {detail.segment} · {detail.offer_type} · Cut-Off: {detail.appraisal_as_of_date} · Docs:{" "}
            {docs.length} · Ver: {detail.active_ver} · Gate: {humanLabel(phase3Summary?.overall_clearance_status ?? detail.policy_gate_status)}
          </p>
        </div>
        <button type="button" className="btn" onClick={onBack}>
          <ArrowLeft size={14} />
          <span>Dashboard</span>
        </button>
      </div>

      {busyMsg && <div className="banner">{busyMsg}</div>}
      {actionMsg && <div className="banner">{actionMsg}</div>}
      {actionErr && <div className="banner banner-critical">{actionErr}</div>}

      {activeTab === "overview" && (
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
                  <StatusPill code={phase3Summary?.overall_clearance_status ?? detail.policy_gate_status} />
                  <span className="pill pill-err" style={openCritical.length === 0 ? { background: "#fff", color: "var(--au-purple)", borderColor: "var(--au-purple)" } : undefined}>
                    {openCritical.length} open critical item{openCritical.length === 1 ? "" : "s"}
                  </span>
                </div>
                <div className="stat-detail">
                  <strong>Next action:</strong> {nextAction.text}
                </div>
              </div>
              <button type="button" className="btn btn-cta" onClick={() => onTabChange(nextAction.tab)}>
                {nextAction.cta}
              </button>
            </div>
          </div>

          <div className="grid-3">
            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-title">Appraisal Cut-Off &amp; Ownership</div>
              <div className="stat-value mono" style={{ fontSize: "1rem" }}>
                {detail.prepared_by}
              </div>
              <div className="stat-detail">
                As-Of Date: <span className="mono">{detail.appraisal_as_of_date}</span>
                <br />
                Approved By: {detail.approved_by ?? "Pending Human Approval"}
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-title">Document &amp; Extraction Coverage</div>
              <div className="stat-value tabular">
                {docs.length} Docs · {coverage ? `${coverage.populated_catalog_fields}/${coverage.total_catalog_fields}` : "0"} Fields
              </div>
              <div className="stat-detail">
                Cited: <strong className="mono">{coverage?.cited_pct ?? 0}%</strong> · Local-Only:{" "}
                <span className="mono">{docs.filter((d) => d.local_only_isolated).length}</span>
              </div>
            </div>

            <div className="card" style={{ marginBottom: 0 }}>
              <div className="card-title">Policy Gate &amp; Deliverables</div>
              <div className="stat-value" style={{ fontSize: "0.9375rem" }}>
                <StatusPill code={phase3Summary?.overall_clearance_status ?? detail.policy_gate_status} />
              </div>
              <div className="stat-detail">
                Open Exceptions: <span className="mono">{exceptions.filter((e) => e.resolution_status === "OPEN").length}</span> ·
                Exports: <span className="mono">{exportBundle ? `${exportBundle.artifacts.length} files` : "Not Run"}</span>
              </div>
            </div>
          </div>

          <div className="card" style={{ marginTop: 18 }}>
            <div className="card-header">
              <h2 className="card-title">End-to-End Appraisal Workflow Tracker</h2>
              <span className="pill">Click any stage to open</span>
            </div>
            <div className="step-grid" style={{ marginBottom: 0 }}>
              {[
                {
                  tab: "vault" as CaseTab,
                  step: "Step 02 · Documents",
                  state: docs.length > 0 ? "done" : "pending",
                  statusText: docs.length > 0 ? `${docs.length} indexed` : "Upload PDFs",
                },
                {
                  tab: "extraction" as CaseTab,
                  step: "Step 03 · Extraction & Evidence",
                  state: fields.length === 0 ? "pending" : openCritical.length > 0 ? "blocked" : "done",
                  statusText: fields.length > 0 ? `${coverage?.populated_catalog_fields ?? 0} populated · ${exceptions.filter((e) => e.category === "CONFLICTING_SOURCE_VALUES" && e.resolution_status === "OPEN").length} conflicts` : "Run Extraction",
                },
                {
                  tab: "financials" as CaseTab,
                  step: "Step 04 · Financial Analysis",
                  state: (phase3Summary?.metrics.length ?? 0) > 0 ? "done" : "pending",
                  statusText: `${phase3Summary?.metrics.length ?? 0} Decimal metrics`,
                },
                {
                  tab: "policy" as CaseTab,
                  step: "Step 05 · Policy Checks",
                  state: policyState,
                  statusText: humanLabel(phase3Summary?.overall_clearance_status ?? "Pending"),
                },
                {
                  tab: "scenarios" as CaseTab,
                  step: "Step 06 · Scenarios",
                  state: (phase3Summary?.scenarios.length ?? 0) > 0 ? "done" : "pending",
                  statusText: phase3Summary?.active_scenario ? `v${phase3Summary.active_scenario.scenario_ver} (${phase3Summary.active_scenario.status})` : "No Scenario",
                },
                {
                  tab: "exports" as CaseTab,
                  step: "Step 07 · Reports & Exports",
                  state: exportBundle ? "done" : "pending",
                  statusText: exportBundle ? `${exportBundle.artifacts.length} deliverables` : "Generate Bundle",
                },
                {
                  tab: "audit" as CaseTab,
                  step: "Step 08 · Review & Audit",
                  state: auditEvents.length > 0 ? "done" : "pending",
                  statusText: `${auditEvents.length} audit events`,
                },
              ].map((s) => (
                <button
                  key={s.step}
                  type="button"
                  className={`step-tile ${s.state === "blocked" ? "blocked" : s.state === "review" ? "review" : ""}`}
                  onClick={() => onTabChange(s.tab)}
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
      )}

      {activeTab === "vault" && (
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

            <p className="stat-detail">Exposure slides stay local. Editable text and tables appear in the preview. Review percentage limits separately from rupee balances.</p>
            <form onSubmit={handleUploadSubmit}>
              <div className="form-grid">
                <div className="form-field">
                  <label className="form-label" htmlFor="doc-file">
                    Documents · PDF, PNG, JPG, CSV, TXT, XLSX or exposure PPTX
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
                    UC2 Source Classification (6-Tier Precedence)
                  </label>
                  <select
                    id="doc-type"
                    className="select"
                    value={uploadDocType}
                    onChange={(e) => setUploadDocType(e.target.value)}
                  >
                    {DOC_TYPE_OPTIONS.map((t) => (
                      <option key={t} value={t}>
                        {t}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="doc-conf">
                    Confidentiality Boundary
                  </label>
                  <select
                    id="doc-conf"
                    className="select"
                    value={uploadConf}
                    onChange={(e) => setUploadConf(e.target.value)}
                  >
                    {CONF_OPTIONS.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="doc-date">
                    Document / Snapshot Version Date
                  </label>
                  <input
                    id="doc-date"
                    className="input mono"
                    type="date"
                    value={uploadDate}
                    onChange={(e) => setUploadDate(e.target.value)}
                  />
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="doc-owner">
                    Source Owner / Provenance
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
                    Supersedes Existing Active Document (Single-File Revision)
                  </label>
                  <select
                    id="doc-supersedes"
                    className="select"
                    value={supersedesId}
                    onChange={(e) => setSupersedesId(e.target.value)}
                  >
                    <option value="">None (New Upload)</option>
                    {docs
                      .filter((d) => d.is_active)
                      .map((d) => (
                        <option key={d.doc_id} value={d.doc_id}>
                          {d.doc_id} · {d.file_name} ({d.doc_type})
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
                    <span>Enable local RapidOCR on scanned / image pages (&lt; 40 digital characters/page)</span>
                  </label>
                </div>
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 14 }}>
                <button type="submit" className="btn btn-primary" disabled={readOnly || Boolean(busyMsg)}>
                  <Upload size={14} />
                  <span>Upload &amp; Index {uploadFiles.length > 1 ? `${uploadFiles.length} Files` : "Document"}</span>
                </button>
              </div>
            </form>

            {batchQueue.length > 0 && (
              <div className="table-wrap" style={{ marginTop: 14 }}>
                <table>
                  <thead>
                    <tr>
                      <th>Queued File</th>
                      <th>Size</th>
                      <th>Ingestion Status</th>
                      <th>SHA-256 Prefix</th>
                      <th>Details / Warnings / Errors</th>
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
                            {item.status}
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
              <h2 className="card-title">Indexed Documents &amp; SHA-256 Provenance ({docs.length})</h2>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  onTabChange("extraction");
                  void handleRunExtraction();
                }}
                disabled={readOnly || docs.length === 0 || Boolean(busyMsg)}
              >
                <Play size={14} />
                <span>Run Cited Extraction</span>
              </button>
            </div>

            {docs.length === 0 ? (
              <div className="banner" style={{ marginBottom: 0 }}>
                No documents uploaded yet. Select PDF/CSV/image files above{detail.is_synthetic_demo ? " or click Load demo documents" : ""}.
              </div>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Doc ID &amp; File</th>
                      <th>Type &amp; Tier</th>
                      <th>Confidentiality</th>
                      <th>SHA-256 Checksum</th>
                      <th>Pages (Dig/OCR)</th>
                      <th>Date</th>
                      <th>Status</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {docs.map((d) => (
                      <tr key={d.doc_id} style={{ opacity: d.is_active ? 1 : 0.6 }}>
                        <td>
                          <div className="mono" style={{ fontSize: "0.6875rem" }}>{d.doc_id}</div>
                          <strong>{d.file_name}</strong>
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
                          <span className="pill">{d.doc_type}</span>
                          <div style={{ fontSize: "0.6875rem", marginTop: 4 }} className="mono">
                            Tier {d.source_tier}
                          </div>
                        </td>
                        <td>
                          <span className={`pill ${d.local_only_isolated ? "pill-dark" : ""}`}>
                            {d.confidentiality}
                          </span>
                          {d.local_only_isolated && (
                            <div style={{ fontSize: "0.6875rem", color: "#09090b", marginTop: 3 }}>
                              100% Local Only (No LLM)
                            </div>
                          )}
                        </td>
                        <td className="mono" style={{ fontSize: "0.6875rem" }} title={d.sha256}>
                          {d.sha256.slice(0, 16)}…
                        </td>
                        <td className="mono tabular">
                          {d.page_count} ({d.digital_pages_count}/{d.ocr_pages_count})
                        </td>
                        <td className="mono">{d.version_dt ?? "—"}</td>
                        <td>
                          <span className={`pill ${d.is_active ? "pill-dark" : "pill-warn"}`}>
                            {d.is_active ? "ACTIVE" : "SUPERSEDED"}
                          </span>
                        </td>
                        <td style={{ textAlign: "right" }}>
                          <button
                            type="button"
                            className="btn"
                            onClick={() => void handleInspectDoc(d.doc_id)}
                          >
                            <Eye size={13} />
                            <span>Inspect Pages</span>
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
            <div className="card">
              <div className="card-header" style={{ flexWrap: "wrap", gap: 8 }}>
                <h2 className="card-title">
                  Page Index &amp; OCR Viewer: {selectedDocDetail.file_name} ({selectedDocDetail.pages.length} pp.)
                </h2>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {selectedDocDetail.pages.map((p) => (
                    <button
                      key={p.page_id}
                      type="button"
                      className={`btn ${activePageIdx === p.pdf_page_index ? "btn-primary" : ""}`}
                      onClick={() => setActivePageIdx(p.pdf_page_index)}
                    >
                      Page {p.pdf_page_index}
                      {p.printed_page_label ? ` / Pr.${p.printed_page_label}` : ""}
                    </button>
                  ))}
                </div>
              </div>

              {currentPage && (
                <div className="split-2">
                  <div>
                    <div style={{ display: "flex", gap: 8, marginBottom: 8, flexWrap: "wrap" }}>
                      <span className="pill">
                        [{selectedDocDetail.doc_type}, Page {currentPage.pdf_page_index} / Pr. p.{" "}
                        {currentPage.printed_page_label ?? "N/A"}]
                      </span>
                      <span className={`pill ${currentPage.ocr_used ? "pill-dark" : ""}`}>
                        {currentPage.ocr_used
                          ? `RapidOCR (${((currentPage.ocr_conf ?? 0) * 100).toFixed(1)}%)`
                          : "Digital Text"}
                      </span>
                      <span className="pill">Tables: {currentPage.tables_count}</span>
                    </div>
                    <div className="quote-box" style={{ maxHeight: 420, overflowY: "auto" }}>
                      {currentPage.text_preview || "(No text extracted on page)"}
                    </div>
                  </div>
                  <div>
                    <div className="form-label">Rendered Source Page Preview</div>
                    {currentPage.png_url ? (
                      <div className="crop-frame">
                        <img
                          src={currentPage.png_url}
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
      )}

      {activeTab === "extraction" && (
        <div>
          <DisclaimerStrip id="case-extraction">
            <strong>Field catalog:</strong> {coverage?.catalog_reconciliation_notice ?? "Source fields follow the detailed data dictionary."} Missing fields stay flagged [DATA UNAVAILABLE]; conflicts need an explicit reviewer choice; every override keeps the original evidence.
          </DisclaimerStrip>

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14, flexWrap: "wrap", gap: 10 }}>
            <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
              <select
                className="select"
                aria-label="Filter by domain"
                value={domainFilter}
                onChange={(e) => setDomainFilter(e.target.value)}
              >
                <option value="ALL">All 8 Domains ({fields.length})</option>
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
                <option value="ALL">All Statuses</option>
                <option value="EXTRACTED">EXTRACTED</option>
                <option value="OVERRIDDEN">OVERRIDDEN</option>
                <option value="CONFLICTING">CONFLICTING</option>
                <option value="NEEDS_REVIEW">NEEDS_REVIEW (&lt;0.85)</option>
                <option value="MISSING_CRITICAL">MISSING_CRITICAL</option>
                <option value="MISSING_NON_CRITICAL">MISSING_NON_CRITICAL</option>
              </select>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={includeMissing}
                  onChange={(e) => setIncludeMissing(e.target.checked)}
                />
                <span>Include [DATA UNAVAILABLE] Slots</span>
              </label>
            </div>

            <button
              type="button"
              className="btn btn-primary"
              onClick={() => void handleRunExtraction()}
              disabled={readOnly || docs.length === 0 || Boolean(busyMsg)}
            >
              <FileSearch size={14} />
              <span>Run Cited Extraction</span>
            </button>
          </div>

          {coverage && (
            <div className="grid-3">
              <div className="card" style={{ marginBottom: 0 }}>
                <div className="card-title">Catalog Populated &amp; Cited</div>
                <div className="stat-value tabular">
                  {coverage.populated_catalog_fields} / {coverage.total_catalog_fields} ({coverage.populated_pct}%)
                </div>
                <div className="stat-detail">
                  With Verified Page + Quote: <strong className="mono">{coverage.cited_pct}%</strong>
                </div>
              </div>

              <div className="card" style={{ marginBottom: 0 }}>
                <div className="card-title">Conflicts &amp; Low-Confidence Flags</div>
                <div className="stat-value tabular">
                  {coverage.conflicting_fields_count} Conflicts · {coverage.needs_review_count} Low-Conf
                </div>
                <div className="stat-detail">
                  Missing Critical: <span className="mono">{coverage.missing_critical_count}</span> · Open Exceptions:{" "}
                  <span className="mono">{coverage.open_exceptions_count}</span>
                </div>
              </div>

              <div className="card" style={{ marginBottom: 0 }}>
                <div className="card-title">Confidentiality Boundary Log</div>
                <div className="stat-value tabular">{coverage.local_isolated_docs_count} Local-Only Docs</div>
                <div className="stat-detail">
                  External LLM Calls: <span className="mono">{coverage.external_llm_calls_made}</span> (Internal Policy &amp; Exposure strictly isolated)
                </div>
              </div>
            </div>
          )}

          {exceptions.some((e) => e.category === "CONFLICTING_SOURCE_VALUES") && (
            <div className="card" style={{ marginTop: 16 }}>
              <div className="card-header">
                <h2 className="card-title">
                  <AlertTriangle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
                  Detected Source Conflicts (Never Silently Resolved)
                </h2>
                <span className="pill pill-err">Human Resolution Required</span>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Detail &amp; Competing Source Candidates</th>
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
                            <div style={{ fontWeight: 600 }}>{e.trigger_detail}</div>
                            {e.conflict_candidates.length > 0 && (
                              <ul style={{ margin: "6px 0 0 16px", padding: 0, fontSize: "0.75rem" }} className="mono">
                                {e.conflict_candidates.map((cand, idx) => (
                                  <li key={idx}>
                                    [{String(cand.doc_type ?? "")} · {String(cand.doc_name ?? "")} · PDF p.
                                    {String(cand.pdf_page_index ?? "")}]{" "}
                                    <strong>{String(cand.raw_value ?? "")}</strong> {String(cand.raw_unit ?? "")}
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
                              onClick={() => {
                                const target = fields.find((f) => f.field_id === e.linked_entity_id);
                                if (target) handleSelectField(target);
                              }}
                            >
                              {readOnly ? "Inspect" : "Inspect & Resolve"}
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
                    No fields match the current filter, or extraction has not been run yet. Click <strong>Run Cited Extraction</strong>.
                  </div>
                </div>
              ) : (
                groupedDomains.map(([domName, domFields]) => {
                  const popCnt = domFields.filter(
                    (f) => f.val_status !== "MISSING_CRITICAL" && f.val_status !== "MISSING_NON_CRITICAL"
                  ).length;
                  return (
                    <div key={domName} className="card" style={{ padding: 0, overflow: "hidden" }}>
                      <div className="domain-header">
                        <strong style={{ fontSize: "0.8125rem" }}>{DOMAIN_LABELS[domName] ?? domName}</strong>
                        <span className="mono" style={{ fontSize: "0.6875rem", color: "#52525b" }}>
                          {popCnt}/{domFields.length} populated
                        </span>
                      </div>
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>Field</th>
                              <th>Value &amp; Unit</th>
                              <th>Period / Citation</th>
                              <th>Status</th>
                            </tr>
                          </thead>
                          <tbody>
                            {domFields.map((f) => {
                              const isSelected = selectedField?.field_id === f.field_id;
                              return (
                                <tr
                                  key={f.field_id}
                                  onClick={() => handleSelectField(f)}
                                  style={{
                                    cursor: "pointer",
                                    background: isSelected ? "#f4f4f5" : undefined,
                                  }}
                                >
                                  <td className="mono" style={{ fontSize: "0.75rem" }}>
                                    <button type="button" className="field-link" aria-pressed={isSelected}
                                      onClick={(event) => { event.stopPropagation(); handleSelectField(f); }}>
                                      {f.field_name}
                                    </button>
                                    {f.is_mandatory && (
                                      <div style={{ fontSize: "0.625rem", color: "#52525b" }}>{f.missing_severity}</div>
                                    )}
                                  </td>
                                  <td className="mono" style={{ fontSize: "0.75rem" }}>
                                    {f.override_value ? (
                                      <span>
                                        <strong>{f.override_value}</strong> {f.override_unit}
                                        <div style={{ fontSize: "0.6875rem", color: "#52525b" }}>Orig: {f.raw_value ?? "None"}</div>
                                      </span>
                                    ) : f.raw_value ? (
                                      <span>
                                        <strong>{f.raw_value}</strong>{" "}
                                        <span style={{ color: "#52525b" }}>{f.raw_unit}</span>
                                      </span>
                                    ) : (
                                      <span style={{ color: "#3f3f46", fontWeight: 600 }}>[DATA UNAVAILABLE]</span>
                                    )}
                                  </td>
                                  <td style={{ fontSize: "0.6875rem" }} className="mono">
                                    <div>
                                      {f.period} · {f.acct_basis}
                                    </div>
                                    {f.doc_name && (
                                      <div style={{ color: "#52525b" }}>
                                        {f.doc_name} (p.{f.pdf_page_index})
                                      </div>
                                    )}
                                  </td>
                                  <td>
                                    <span className={fieldStatusClass(f.val_status)}>{f.val_status}</span>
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

            <div className="card" style={{ position: "sticky", top: 16 }}>
              <div className="card-header">
                <h2 className="card-title">Evidence Inspector &amp; Manual Override</h2>
                <span className="pill">Quote + Crop Verification</span>
              </div>
              {!selectedField ? (
                <div className="banner" style={{ marginBottom: 0 }}>
                  Select any field row on the left to inspect its source document, PDF page number, verbatim supporting quote, PNG crop, and submit verified acceptance or manual override with rationale.
                </div>
              ) : (
                <div style={{ fontSize: "0.8125rem" }}>
                  <div style={{ marginBottom: 10 }}>
                    <div className="mono" style={{ fontSize: "0.9375rem", fontWeight: 700 }}>
                      {selectedField.field_name}
                    </div>
                    <div style={{ color: "#52525b", fontSize: "0.75rem" }} className="mono">
                      Doc: {selectedField.doc_name ?? "None"} ({selectedField.doc_id ?? "—"})
                      <br />
                      Page: PDF p.{selectedField.pdf_page_index ?? "—"} / Pr.{" "}
                      {selectedField.printed_page_label ?? "N/A"} · Sec: {selectedField.section_ref ?? "—"}
                      <br />
                      Method: {selectedField.extraction_method} · Conf:{" "}
                      {(selectedField.confidence * 100).toFixed(1)}%
                    </div>
                  </div>

                  <div className="form-label" style={{ marginBottom: 4 }}>
                    Verbatim Supporting Quote
                  </div>
                  <div className="quote-box">
                    {selectedField.verbatim_quote ?? "[DATA UNAVAILABLE — Absent across active SOT documents]"}
                  </div>

                  {selectedField.crop_url && (
                    <div style={{ marginTop: 12 }}>
                      <div className="form-label">Cropped Evidence Verification PNG</div>
                      <div className="crop-frame">
                        <img
                          src={apiUrl(selectedField.crop_url)}
                          alt={`Crop for ${selectedField.field_name}`}
                        />
                      </div>
                    </div>
                  )}

                  {!selectedField.crop_url && selectedField.page_png_url && (
                    <div style={{ marginTop: 12 }}>
                      <div className="form-label">Full Source Page PNG</div>
                      <div className="crop-frame">
                        <img
                          src={apiUrl(selectedField.page_png_url)}
                          alt={`Page for ${selectedField.field_name}`}
                        />
                      </div>
                    </div>
                  )}

                  <FieldRereadActions
                    readOnly={readOnly}
                    key={selectedField.field_id}
                    dealId={selectedField.deal_id}
                    fieldId={selectedField.field_id}
                    docType={selectedField.doc_type}
                    confidentiality={selectedField.confidentiality}
                    onLogged={() => void apiClient.getAuditEvents(detail.deal_id).then(setAuditEvents).catch(() => {})}
                  />

                  {selectedOpenException && selectedField.val_status !== "CONFLICTING" && (
                    <div
                      style={{
                        marginTop: 12,
                        padding: 10,
                        border: "1px solid #09090b",
                        borderRadius: 6,
                        background: "#f8fafc",
                      }}
                    >
                      <div className="form-label" style={{ marginBottom: 6 }}>
                        Accept &amp; Verify Inspected Evidence ({selectedOpenException.category})
                      </div>
                      <input
                        className="input"
                        style={{ width: "100%", marginBottom: 8 }}
                        value={acceptReason}
                        onChange={(e) => setAcceptReason(e.target.value)}
                        placeholder="Verification note confirming PNG/quote matches..."
                      />
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={readOnly || Boolean(busyMsg)}
                        onClick={() => void handleAcceptInspectedEvidence()}
                      >
                        <CheckCircle2 size={13} />
                        <span>Accept Inspected Evidence</span>
                      </button>
                    </div>
                  )}

                  <form
                    onSubmit={handleSubmitOverride}
                    style={{
                      marginTop: 14,
                      paddingTop: 12,
                      borderTop: "1px solid #e4e4e7",
                    }}
                  >
                    <div className="form-label" style={{ marginBottom: 6 }}>
                      Manual Override / Conflict Selection (Rationale Required)
                    </div>
                    {exceptions
                      .filter(
                        (ex) =>
                          ex.linked_entity_id === selectedField.field_id &&
                          ex.conflict_candidates.length > 0
                      )
                      .map((ex) => (
                        <div key={ex.exception_id} style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
                          {ex.conflict_candidates.map((cand, idx) => (
                            <button
                              key={idx}
                              type="button"
                              className="btn"
                              disabled={readOnly}
                              onClick={() => {
                                setOvValue(String(cand.raw_value ?? ""));
                                setOvUnit(String(cand.raw_unit ?? selectedField.raw_unit ?? ""));
                                setOvSrc(`${String(cand.doc_type)}:${String(cand.doc_name)} (p.${String(cand.pdf_page_index)})`);
                                setOvReason(
                                  `Selected ${String(cand.doc_type)} candidate (${String(cand.raw_value)}) after evidence crop inspection.`
                                );
                              }}
                            >
                              Pick {String(cand.doc_type)}: {String(cand.raw_value)}
                            </button>
                          ))}
                        </div>
                      ))}

                    <div className="form-grid" style={{ gap: 8 }}>
                      <input
                        className="input mono"
                        placeholder="Revised Value"
                        value={ovValue}
                        onChange={(e) => setOvValue(e.target.value)}
                        required
                      />
                      <input
                        className="input mono"
                        placeholder="Unit (INR, INR_MILLION, SHARES)"
                        value={ovUnit}
                        onChange={(e) => setOvUnit(e.target.value)}
                      />
                      <input
                        className="input mono"
                        placeholder="Selected Source Ref"
                        value={ovSrc}
                        onChange={(e) => setOvSrc(e.target.value)}
                      />
                      <input
                        className="input full"
                        style={{ gridColumn: "1 / -1" }}
                        placeholder="Mandatory Reviewer Rationale *"
                        value={ovReason}
                        onChange={(e) => setOvReason(e.target.value)}
                        required
                      />
                    </div>
                    <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 8 }}>
                      <button type="submit" className="btn btn-primary" disabled={readOnly || Boolean(busyMsg)}>
                        Save Override &amp; Recalculate
                      </button>
                    </div>
                  </form>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {activeTab === "financials" && (
        <FinancialAnalysisView
          readOnly={readOnly}
          dealId={detail.deal_id}
          summary={phase3Summary}
          onReloadAll={async () => {
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
      )}

      {activeTab === "policy" && (
        <PolicyReviewView
          readOnly={readOnly}
          dealId={detail.deal_id}
          summary={phase3Summary}
          onReloadAll={async () => {
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
      )}

      {activeTab === "scenarios" && (
        <ScenariosView
          readOnly={readOnly}
          dealId={detail.deal_id}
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
          dealId={detail.deal_id}
          bundle={exportBundle}
          onBundleGenerated={async (b) => {
            setExportBundle(b);
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
      )}

      {activeTab === "audit" && (
        <ReviewAuditView
          readOnly={readOnly}
          dealId={detail.deal_id}
          auditEvents={auditEvents}
          exceptions={exceptions}
          fields={fields}
          phase3Summary={phase3Summary}
          exportBundle={exportBundle}
          onJumpToExtraction={(fieldId) => {
            if (fieldId) {
              const target = fields.find((f) => f.field_id === fieldId);
              if (target) handleSelectField(target);
            }
            onTabChange("extraction");
          }}
          onReloadAll={async () => {
            await loadWorkspaceData();
            onRefreshCase();
          }}
        />
      )}
    </div>
  );
}
