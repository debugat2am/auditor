import type {
  AuditEventSummary,
  CaseCreate,
  CaseDetail,
  CaseSummary,
  DocumentDetail,
  DocumentSummary,
  DocumentUploadResponse,
  ExceptionView,
  ExtractionRunResponse,
  FieldsListResponse,
  HealthResponse,
  PolicyRuleSummary,
  Phase3EvaluationSummary,
  ScenarioCreate,
  AnnualLimitReviewCreate,
  CaseChanges,
  ExportHistoryItem,
  KeyRisksDraft,
  FieldOverrideCreate,
  ReviewCommentView,
  ExportBundleSummary,
  ReOcrResult,
  BindingConstraints,
  MetricLineage,
  EffortLedger,
  Walkthrough,
  ExtractionCoverage,
  TraceabilityAudit,
  VisionFallbackResult,
} from "../types/auditor";

const rawApiBase = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");

export function apiUrl(path: string): string {
  if (!path) return path;
  if (/^https?:\/\//i.test(path)) return path;
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return rawApiBase ? `${rawApiBase}${normalized}` : normalized;
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

function detailMessage(data: unknown): string | null {
  const detail = (data as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail.flatMap((issue) => {
      if (typeof issue?.msg !== "string") return [];
      const field = Array.isArray(issue.loc) ? issue.loc[issue.loc.length - 1] : undefined;
      const label = typeof field === "string" && field !== "body" ? field.replace(/_/g, " ") + ": " : "";
      return [label + issue.msg.replace(/^Value error, /, "")];
    });
    return messages.join(" ") || null;
  }
  if (detail && typeof detail === "object") {
    const d = detail as { message?: unknown; error?: unknown; blockers?: unknown };
    if (Array.isArray(d.blockers) && d.blockers.length) {
      return `${d.error === "APPROVAL_BLOCKED" ? "Approval blocked" : "Request refused"}: ${d.blockers.join(" ")}`;
    }
    if (d.message) return String(d.message);
  }
  return null;
}

async function parseError(res: Response): Promise<never> {
  const text = await res.text();
  let message: string | null = null;
  try {
    message = detailMessage(JSON.parse(text));
  } catch {
    message = null;
  }
  if (res.status === 401) {
    message = "Reviewer token not accepted. Paste the token into the sidebar (do not retype it) and press Check.";
  } else if (res.status === 503 && message?.toLowerCase().includes("reviewer")) {
    message = "Review actions are not configured on this server (REVIEWER_TOKEN_HASHES is empty).";
  } else if (res.status === 403 && text.includes("PUBLIC_DEMO_READ_ONLY")) {
    message = "This public demo is read-only. Changes are disabled on the server.";
  }
  throw new ApiError(message ?? `Request failed (HTTP ${res.status})${text ? `: ${text.slice(0, 200)}` : ""}`, res.status);
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(apiUrl(url), {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    await parseError(res);
  }
  return (await res.json()) as T;
}

/* ---------------- Reviewer session (token kept for this browser tab only) ---------------- */

const TOKEN_KEY = "auditor.reviewerToken";
const ID_KEY = "auditor.reviewerId";

export interface ReviewerState {
  hasToken: boolean;
  reviewerId: string | null; // set only after the server accepted the token
}

function readStorage(key: string): string {
  try {
    return sessionStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
}

function writeStorage(key: string, value: string) {
  try {
    if (value) sessionStorage.setItem(key, value);
    else sessionStorage.removeItem(key);
  } catch {
    /* storage unavailable: keep in memory only */
  }
}

/** Whitespace is never part of a token; pasted tokens often carry a trailing newline. */
function cleanToken(value: string): string {
  return value.replace(/\s+/g, "");
}

let reviewerToken = cleanToken(readStorage(TOKEN_KEY));
let reviewerId: string | null = readStorage(ID_KEY) || null;
const listeners = new Set<(s: ReviewerState) => void>();

function emit() {
  const state = getReviewerState();
  listeners.forEach((fn) => fn(state));
}

export function getReviewerState(): ReviewerState {
  return { hasToken: reviewerToken.length > 0, reviewerId };
}

export function subscribeReviewer(fn: (s: ReviewerState) => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function getReviewerToken(): string {
  return reviewerToken;
}

export function setReviewerToken(value: string) {
  const next = cleanToken(value);
  if (next === reviewerToken) return;
  reviewerToken = next;
  reviewerId = null;
  writeStorage(TOKEN_KEY, next);
  writeStorage(ID_KEY, "");
  emit();
}

/** Ask the server who this token belongs to. Throws ApiError (401/503) on failure. */
export async function verifyReviewerToken(): Promise<string> {
  if (!reviewerToken) throw new ApiError("Paste a reviewer token first.", 400);
  const res = await requestJson<{ reviewer_id: string }>("/api/reviewer/session", {
    headers: { Authorization: `Bearer ${reviewerToken}` },
  });
  reviewerId = res.reviewer_id;
  writeStorage(ID_KEY, reviewerId);
  emit();
  return reviewerId;
}

function reviewRequest<T>(url: string, init: RequestInit): Promise<T> {
  if (!reviewerToken) {
    return Promise.reject(new ApiError("Reviewer sign-in required: paste your reviewer token in the sidebar first.", 401));
  }
  return requestJson<T>(url, {
    ...init,
    headers: { Authorization: `Bearer ${reviewerToken}` },
  }).catch((err) => {
    if (err instanceof ApiError && err.status === 401 && reviewerId) {
      reviewerId = null;
      writeStorage(ID_KEY, "");
      emit();
    }
    throw err;
  });
}

export const apiClient = {
  getHealth: () => requestJson<HealthResponse>("/api/health"),
  getPolicyRules: () => requestJson<PolicyRuleSummary[]>("/api/config/policy-rules"),
  listCases: () => requestJson<CaseSummary[]>("/api/cases"),
  createCase: (payload: CaseCreate) =>
    requestJson<CaseSummary>("/api/cases", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getCaseDetail: (dealId: string) =>
    requestJson<CaseDetail>(`/api/cases/${encodeURIComponent(dealId)}`),
  ensureSyntheticDemo: () =>
    requestJson<CaseDetail>("/api/cases/demo/ensure", {
      method: "POST",
    }),
  getAuditEvents: (dealId: string) =>
    requestJson<AuditEventSummary[]>(`/api/cases/${encodeURIComponent(dealId)}/audit-events`),

  listDocuments: (dealId: string) =>
    requestJson<DocumentSummary[]>(`/api/cases/${encodeURIComponent(dealId)}/documents`),

  getDocumentDetail: (dealId: string, docId: string) =>
    requestJson<DocumentDetail>(
      `/api/cases/${encodeURIComponent(dealId)}/documents/${encodeURIComponent(docId)}`
    ),

  uploadDocument: async (
    dealId: string,
    form: {
      file: File;
      doc_type: string;
      confidentiality: string;
      version_dt?: string;
      source_owner?: string;
      supersedes_doc_id?: string;
      is_synthetic_doc?: boolean;
      allow_ocr?: boolean;
    }
  ): Promise<DocumentUploadResponse> => {
    const fd = new FormData();
    fd.append("file", form.file);
    fd.append("doc_type", form.doc_type);
    fd.append("confidentiality", form.confidentiality);
    if (form.version_dt) fd.append("version_dt", form.version_dt);
    if (form.source_owner) fd.append("source_owner", form.source_owner);
    if (form.supersedes_doc_id) fd.append("supersedes_doc_id", form.supersedes_doc_id);
    fd.append("is_synthetic_doc", String(Boolean(form.is_synthetic_doc)));
    fd.append("allow_ocr", String(form.allow_ocr ?? true));

    const res = await fetch(apiUrl(`/api/cases/${encodeURIComponent(dealId)}/documents`), {
      method: "POST",
      body: fd,
    });
    if (!res.ok) {
      await parseError(res);
    }
    return (await res.json()) as DocumentUploadResponse;
  },

  loadSyntheticDemo: (dealId: string) =>
    requestJson<DocumentUploadResponse[]>(
      `/api/cases/${encodeURIComponent(dealId)}/load-synthetic-demo`,
      { method: "POST" }
    ),

  runExtraction: (dealId: string, useLlmIfConfigured = false) =>
    requestJson<ExtractionRunResponse>(`/api/cases/${encodeURIComponent(dealId)}/extract`, {
      method: "POST",
      body: JSON.stringify({ use_llm_if_configured: useLlmIfConfigured }),
    }),

  listExtractedFields: (dealId: string, domain?: string, valStatus?: string) => {
    const params = new URLSearchParams();
    if (domain && domain !== "ALL") params.set("domain", domain);
    if (valStatus && valStatus !== "ALL") params.set("val_status", valStatus);
    const qs = params.toString() ? `?${params.toString()}` : "";
    return requestJson<FieldsListResponse>(
      `/api/cases/${encodeURIComponent(dealId)}/fields${qs}`
    );
  },

  listExceptions: (dealId: string) =>
    requestJson<ExceptionView[]>(`/api/cases/${encodeURIComponent(dealId)}/exceptions`),

  getPhase3Summary: (dealId: string) =>
    requestJson<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/phase3`),

  /** Omit `strictClauseVerification` to keep the case's stored strict-mode setting. */
  evaluatePhase3: (dealId: string, strictClauseVerification?: boolean) =>
    requestJson<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/evaluate`, {
      method: "POST",
      body: JSON.stringify(strictClauseVerification === undefined ? {} : { strict_clause_verification: strictClauseVerification }),
    }),

  createScenario: (dealId: string, payload: ScenarioCreate) =>
    requestJson<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/scenarios`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  approveScenario: (
    dealId: string,
    scenarioId: string,
    payload: { reason: string }
  ) =>
    reviewRequest<Phase3EvaluationSummary>(
      `/api/cases/${encodeURIComponent(dealId)}/scenarios/${encodeURIComponent(scenarioId)}/approve`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  submitFieldOverride: (dealId: string, payload: FieldOverrideCreate) =>
    reviewRequest<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/overrides`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  recordAnnualLimit: (dealId: string, payload: AnnualLimitReviewCreate) =>
    reviewRequest<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/annual-limit-review`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  changeSegment: (dealId: string, payload: { segment: "MAINBOARD" | "SME"; reason: string }) =>
    reviewRequest<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/segment`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  resolveException: (
    dealId: string,
    exceptionId: string,
    payload: { resolution_status: "RESOLVED" | "ACKNOWLEDGED"; reason: string }
  ) =>
    reviewRequest<Record<string, unknown>>(
      `/api/cases/${encodeURIComponent(dealId)}/exceptions/${encodeURIComponent(exceptionId)}/resolve`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  addReviewComment: (
    dealId: string,
    payload: { target_type: string; target_id: string; comment_text: string }
  ) =>
    reviewRequest<ReviewCommentView>(`/api/cases/${encodeURIComponent(dealId)}/comments`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  verifyPolicyRule: (
    ruleId: string,
    payload: { verified: boolean; clause_ref: string; reason: string },
    dealId?: string
  ) =>
    reviewRequest<Record<string, unknown>>(
      `/api/config/policy-rules/${encodeURIComponent(ruleId)}/verify${dealId ? `?deal_id=${encodeURIComponent(dealId)}` : ""}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),

  getLatestExportBundle: (dealId: string) =>
    requestJson<ExportBundleSummary | null>(`/api/cases/${encodeURIComponent(dealId)}/exports/latest`),

  getExportHistory: (dealId: string) =>
    requestJson<ExportHistoryItem[]>(`/api/cases/${encodeURIComponent(dealId)}/exports/history`),

  chooseExposureSource: (dealId: string, payload: { doc_id: string; evidence_revision: string; reason: string }) =>
    reviewRequest<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/exposure-source`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getChanges: (dealId: string) => requestJson<CaseChanges>(`/api/cases/${encodeURIComponent(dealId)}/changes`),

  getKeyRisks: (dealId: string) => requestJson<KeyRisksDraft | null>(`/api/cases/${encodeURIComponent(dealId)}/key-risks`),

  draftKeyRisks: (dealId: string) =>
    requestJson<KeyRisksDraft>(`/api/cases/${encodeURIComponent(dealId)}/key-risks`, { method: "POST" }),

  decideKeyRisks: (dealId: string, draftId: string, payload: { accept: boolean; reason: string }) =>
    reviewRequest<KeyRisksDraft>(`/api/cases/${encodeURIComponent(dealId)}/key-risks/${encodeURIComponent(draftId)}/decision`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  generateExports: (dealId: string, actorId = "analyst_default") =>
    requestJson<ExportBundleSummary>(`/api/cases/${encodeURIComponent(dealId)}/exports/generate`, {
      method: "POST",
      body: JSON.stringify({ actor_id: actorId }),
    }),

  getBindingConstraints: (dealId: string) =>
    requestJson<BindingConstraints>(`/api/cases/${encodeURIComponent(dealId)}/binding-constraints`),
  getEffortLedger: (dealId: string) =>
    requestJson<EffortLedger>(`/api/cases/${encodeURIComponent(dealId)}/effort-ledger`),
  recordManualBaseline: (dealId: string, body: { minutes: string; method: string; mode: string; scope: string; notes?: string }) =>
    reviewRequest<EffortLedger>(`/api/cases/${encodeURIComponent(dealId)}/effort-ledger/baseline`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getTraceabilityAudit: (dealId: string) =>
    requestJson<TraceabilityAudit>(`/api/cases/${encodeURIComponent(dealId)}/traceability-audit`),
  getWalkthrough: (dealId: string) =>
    requestJson<Walkthrough>(`/api/cases/${encodeURIComponent(dealId)}/walkthrough`),
  getExtractionCoverage: (dealId: string) =>
    requestJson<ExtractionCoverage>(`/api/cases/${encodeURIComponent(dealId)}/extraction-coverage`),
  getMetricLineage: (dealId: string, calcId: string) =>
    requestJson<MetricLineage>(
      `/api/cases/${encodeURIComponent(dealId)}/metrics/${encodeURIComponent(calcId)}/lineage`
    ),
  reOcrField: (dealId: string, fieldId: string, actorId = "analyst_default") =>
    requestJson<ReOcrResult>(
      `/api/cases/${encodeURIComponent(dealId)}/fields/${encodeURIComponent(fieldId)}/re-ocr`,
      { method: "POST", body: JSON.stringify({ actor_id: actorId }) }
    ),
  visionFallbackField: (dealId: string, fieldId: string, actorId = "analyst_default") =>
    requestJson<VisionFallbackResult>(
      `/api/cases/${encodeURIComponent(dealId)}/fields/${encodeURIComponent(fieldId)}/vision-fallback`,
      { method: "POST", body: JSON.stringify({ actor_id: actorId }) }
    ),
};
