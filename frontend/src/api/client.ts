import type {
  AuditEventSummary,
  CaseCreate,
  CaseDetail,
  CaseSummary,
  DocumentDetail,
  DocumentSummary,
  DocumentUploadResponse,
  ComplianceTestView,
  ExceptionView,
  ExtractedFieldView,
  ExtractionRunResponse,
  FieldsListResponse,
  HealthResponse,
  PolicyRuleSummary,
  Phase3EvaluationSummary,
  ScenarioCreate,
  FieldOverrideCreate,
  ReviewCommentView,
  ExportBundleSummary,
} from "../types/tracenote";

const rawApiBase = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");

export function apiUrl(path: string): string {
  if (!path) return path;
  if (/^https?:\/\//i.test(path)) return path;
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return rawApiBase ? `${rawApiBase}${normalized}` : normalized;
}

/**
 * Error carrying the HTTP status code of a non-OK API response, so callers can
 * distinguish authorization (401/403), client (4xx) and server (5xx) failures
 * from transport/network failures (which surface as a plain TypeError from fetch).
 */
export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export type ApiFailureKind = "auth" | "client" | "server" | "network";

/**
 * Classify a caught error WITHOUT swallowing it.
 * - "auth":    HTTP 401/403 (authorization / read-only restriction) — NOT a connectivity failure.
 * - "client":  other 4xx.
 * - "server":  5xx (backend reachable but failing).
 * - "network": no HTTP response at all (fetch threw: unreachable backend, DNS, CORS, offline).
 */
export function classifyFailure(err: unknown): ApiFailureKind {
  if (err instanceof ApiError) {
    if (err.status === 401 || err.status === 403) return "auth";
    if (err.status >= 500) return "server";
    if (err.status >= 400) return "client";
    return "server";
  }
  return "network";
}

async function parseError(res: Response): Promise<never> {
  const text = await res.text();
  let message = `HTTP ${res.status}: ${text || res.statusText}`;
  if (text) {
    try {
      const data = JSON.parse(text);
      const detail = data?.detail;
      if (typeof detail === "string") {
        message = detail;
      } else if (detail && typeof detail === "object" && typeof detail.message === "string") {
        message = detail.message;
      }
    } catch {
      // non-JSON body: keep the `HTTP <status>: <text>` fallback above
    }
  }
  throw new ApiError(message, res.status);
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(apiUrl(url), {
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!res.ok) {
    await parseError(res);
  }
  return (await res.json()) as T;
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

  evaluatePhase3: (dealId: string, strictClauseVerification = false) =>
    requestJson<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/evaluate`, {
      method: "POST",
      body: JSON.stringify({ strict_clause_verification: strictClauseVerification }),
    }),

  createScenario: (dealId: string, payload: ScenarioCreate) =>
    requestJson<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/scenarios`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  approveScenario: (
    dealId: string,
    scenarioId: string,
    payload: { reviewer_id: string; role: "REVIEWER" | "ANALYST"; reason: string }
  ) =>
    requestJson<Phase3EvaluationSummary>(
      `/api/cases/${encodeURIComponent(dealId)}/scenarios/${encodeURIComponent(scenarioId)}/approve`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  submitFieldOverride: (dealId: string, payload: FieldOverrideCreate) =>
    requestJson<Phase3EvaluationSummary>(`/api/cases/${encodeURIComponent(dealId)}/overrides`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  resolveException: (
    dealId: string,
    exceptionId: string,
    payload: { resolution_status: "RESOLVED" | "ACKNOWLEDGED"; reviewer_id: string; role: "REVIEWER" | "ANALYST"; reason: string }
  ) =>
    requestJson<Record<string, unknown>>(
      `/api/cases/${encodeURIComponent(dealId)}/exceptions/${encodeURIComponent(exceptionId)}/resolve`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  addReviewComment: (
    dealId: string,
    payload: { target_type: string; target_id: string; user_id: string; comment_text: string }
  ) =>
    requestJson<ReviewCommentView>(`/api/cases/${encodeURIComponent(dealId)}/comments`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  verifyPolicyRule: (
    ruleId: string,
    payload: { verified: boolean; clause_ref: string; reviewer_id: string; reason: string },
    dealId?: string
  ) =>
    requestJson<Record<string, unknown>>(
      `/api/config/policy-rules/${encodeURIComponent(ruleId)}/verify${dealId ? `?deal_id=${encodeURIComponent(dealId)}` : ""}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),

  reocrField: (dealId: string, fieldId: string) =>
    requestJson<ExtractedFieldView>(
      `/api/cases/${encodeURIComponent(dealId)}/fields/${encodeURIComponent(fieldId)}/re-ocr`,
      { method: "POST" }
    ),

  visionFallbackField: (dealId: string, fieldId: string) =>
    requestJson<ExtractedFieldView>(
      `/api/cases/${encodeURIComponent(dealId)}/fields/${encodeURIComponent(fieldId)}/vision-fallback`,
      { method: "POST" }
    ),

  updateComplianceNote: (
    dealId: string,
    testId: string,
    payload: { reviewer_note: string; reviewer_id: string; reason?: string }
  ) =>
    requestJson<ComplianceTestView>(
      `/api/cases/${encodeURIComponent(dealId)}/compliance/${encodeURIComponent(testId)}/note`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      }
    ),

  getLatestExportBundle: (dealId: string) =>
    requestJson<ExportBundleSummary | null>(`/api/cases/${encodeURIComponent(dealId)}/exports/latest`),

  generateExports: (dealId: string, actorId = "analyst_default") =>
    requestJson<ExportBundleSummary>(`/api/cases/${encodeURIComponent(dealId)}/exports/generate`, {
      method: "POST",
      body: JSON.stringify({ actor_id: actorId }),
    }),
};
