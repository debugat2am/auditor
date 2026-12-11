// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { CaseDetail } from "../types/tracenote";
import { CaseDetailView } from "./CaseDetail";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DEAL_ID = "deal-593e4498ea";
const EXPORT_403_DETAIL =
  "Export deliverables contain restricted-confidentiality data and require an authorized session.";

const detail = {
  deal_id: DEAL_ID,
  issuer_name: "Synthetic Aero Optics Ltd (DEMO)",
  segment: "MAINBOARD",
  offer_type: "MIXED",
  appraisal_as_of_date: "2026-10-15",
  active_ver: "v2.0",
  status: "DRAFT",
  is_synthetic_demo: true,
  prepared_by: "analyst_demo",
  approved_by: null,
  created_at: "2026-12-09T10:00:00Z",
  updated_at: "2026-12-09T10:00:00Z",
  document_count: 5,
  extracted_fields_count: 82,
  pending_fields_count: 27,
  open_conflicts_count: 0,
  open_exceptions_count: 28,
  policy_gate_status: "BLOCKED_POLICY_FAIL",
  recent_audit_events: [],
  seeded_policy_rules_count: 8,
  exceptions_count: 29,
} as unknown as CaseDetail;

const docs = Array.from({ length: 5 }, (_, i) => ({
  doc_id: `doc-${i}`,
  deal_id: DEAL_ID,
  file_name: `synthetic_doc_${i}.pdf`,
  doc_type: "RHP",
  source_tier: 1,
  version_dt: "2026-10-01",
  source_owner: "synthetic_demo_generator",
  confidentiality: "PUBLIC_FILING",
  local_only_isolated: false,
  sha256: `${i}`.repeat(64),
  supersedes_doc_id: null,
  is_active: true,
  is_synthetic_doc: true,
  page_count: 1,
  ocr_pages_count: 0,
  digital_pages_count: 1,
  retrieval_ts: "2026-10-01T00:00:00Z",
  ingest_ts: "2026-12-09T10:00:00Z",
}));

const fieldsResponse = {
  coverage: {
    total_catalog_fields: 70,
    critical_catalog_fields: 20,
    populated_catalog_fields: 55,
    populated_pct: 78.6,
    cited_populated_fields: 55,
    cited_pct: 100,
  },
  fields: Array.from({ length: 82 }, (_, i) => ({
    field_id: `fld-${i}`,
    deal_id: DEAL_ID,
    domain: "issuer_profile",
    val_status: "EXTRACTED",
  })),
};

const phase3 = {
  deal_id: DEAL_ID,
  active_scenario: null,
  scenarios: [],
  metrics: [],
  compliance_tests: [],
  overall_clearance_status: "BLOCKED_POLICY_FAIL",
};

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type ExportMode = "forbidden" | "server-error" | "network-error";

function makeFetch(exportMode: ExportMode) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (method !== "GET") throw new Error(`Unexpected write request in test: ${method} ${url}`);
    const base = `/api/cases/${DEAL_ID}`;
    if (url.endsWith(`${base}/documents`)) return json(200, docs);
    if (url.endsWith(`${base}/fields`)) return json(200, fieldsResponse);
    if (url.endsWith(`${base}/exceptions`)) return json(200, []);
    if (url.endsWith(`${base}/phase3`)) return json(200, phase3);
    if (url.endsWith(`${base}/audit-events`)) return json(200, []);
    if (url.endsWith(`${base}/exports/latest`)) {
      if (exportMode === "forbidden") return json(403, { detail: EXPORT_403_DETAIL });
      if (exportMode === "server-error") return json(500, { detail: "Internal Server Error" });
      throw new TypeError("Failed to fetch");
    }
    throw new Error(`Unexpected request in test: ${method} ${url}`);
  });
}

describe("CaseDetailView workspace load with a clearance-gated export lookup", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  async function renderWorkspace(exportMode: ExportMode) {
    const fetchMock = makeFetch(exportMode);
    vi.stubGlobal("fetch", fetchMock);
    await act(async () => {
      root.render(
        <CaseDetailView
          detail={detail}
          activeTab="overview"
          onTabChange={() => {}}
          onRefreshCase={() => {}}
          onBack={() => {}}
        />,
      );
    });
    return fetchMock;
  }

  it("403 on exports/latest: other five responses populate the workspace; exports stay 'Not Run'", async () => {
    const fetchMock = await renderWorkspace("forbidden");

    // The restricted export lookup was actually attempted.
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith("/exports/latest"))).toBe(true);

    const text = container.textContent ?? "";
    // 5 documents: header, Documents tab, coverage card.
    expect(text).toContain("Docs: 5");
    expect(text).toContain("Documents (5)");
    expect(text).toContain("5 Docs");
    // 82 fields: Extraction & Evidence tab count.
    expect(text).toContain("Extraction & Evidence (82)");
    // Export status unchanged: no visible bundle.
    expect(text).toContain("Not Run");
    expect(text).toContain("Reports & Exports (0)");
    // No false error banner.
    expect(text).not.toContain(EXPORT_403_DETAIL);
    expect(text).not.toContain("Backend Offline");
    expect(text).not.toContain("Failed to load workspace data");
  });

  it.each([
    ["server-error", "Internal Server Error"],
    ["network-error", "Failed to fetch"],
  ] as const)("%s on exports/latest is NOT suppressed: error banner is shown", async (mode, message) => {
    await renderWorkspace(mode);
    const banners = Array.from(container.querySelectorAll(".banner-critical")).map((b) => b.textContent);
    expect(banners).toContain(message);
  });
});
