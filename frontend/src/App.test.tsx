// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const DEMO_403_DETAIL = "Write access requires an authorized ANALYST or REVIEWER session.";

const health = {
  status: "ok",
  app_name: "AUditor",
  version: "test",
  python_version: "3.12",
  database: {
    url: "sqlite://",
    journal_mode: "wal",
    foreign_keys_enabled: true,
    table_count: 16,
    tables: [],
    seeded_policy_rules: 1,
    seeded_roles: 3,
  },
  configs: {
    field_catalog_count: 10,
    field_catalog_reconciled: true,
    sot_matrix_routes: 5,
    policy_rules_yaml_count: 1,
    allocation_profiles: ["DEFAULT"],
  },
  storage: { root: "/tmp", writable: true, subdirectories: {} },
  capabilities: {
    ocr: { selected: "none", preferred: "none", python_version: "3.12", providers: {} },
    office: { preferred: "none", selected: "none", com: {}, libreoffice: {} },
    llm: {
      configured_provider: "none",
      active_provider: "none",
      active_mode: "OFFLINE",
      gemini_sdk_installed: false,
      gemini_api_key_configured: false,
      restricted_tiers_blocked_externally: [],
    },
  },
};

const syntheticCase = {
  deal_id: "DEMO-0001",
  issuer_name: "Synthetic Aero Optics Ltd (DEMO)",
  segment: "MAINBOARD",
  offer_type: "MIXED",
  appraisal_as_of_date: "2026-09-30",
  active_ver: "v1",
  status: "DRAFT",
  is_synthetic_demo: true,
  prepared_by: "analyst",
  approved_by: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  document_count: 3,
  extracted_fields_count: 20,
  pending_fields_count: 2,
  open_conflicts_count: 0,
  open_exceptions_count: 0,
  policy_gate_status: "PROVISIONAL",
};

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("App: failed synthetic-demo POST does not affect connectivity", () => {
  let container: HTMLDivElement;
  let root: Root;
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    if (method === "GET" && url.endsWith("/api/health")) return json(200, health);
    if (method === "GET" && url.endsWith("/api/cases")) return json(200, [syntheticCase]);
    if (method === "GET" && url.endsWith("/api/config/policy-rules")) return json(200, []);
    if (method === "POST" && url.endsWith("/api/cases/demo/ensure")) {
      return json(403, { detail: DEMO_403_DETAIL });
    }
    throw new Error(`Unexpected request in test: ${method} ${url}`);
  });

  beforeEach(() => {
    fetchMock.mockClear();
    vi.stubGlobal("fetch", fetchMock);
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.unstubAllGlobals();
  });

  it("403 on Open Synthetic Demo keeps 'API Online' and shows an authorization notice", async () => {
    await act(async () => {
      root.render(<App />);
    });

    // Baseline loaded: online, synthetic case listed.
    expect(container.textContent).toContain("API Online");
    expect(container.textContent).toContain(syntheticCase.issuer_name);

    const demoButton = Array.from(container.querySelectorAll("button")).find((b) =>
      b.textContent?.includes("Open Synthetic Demo"),
    );
    expect(demoButton).toBeDefined();

    await act(async () => {
      demoButton!.click();
    });

    // The 403 POST was actually issued.
    expect(
      fetchMock.mock.calls.some(
        ([u, i]) => String(u).endsWith("/api/cases/demo/ensure") && i?.method === "POST",
      ),
    ).toBe(true);

    const text = container.textContent ?? "";
    // Connectivity indicator unchanged.
    expect(text).toContain("API Online");
    expect(text).not.toContain("Backend Offline");
    expect(text).not.toContain("Backend Degraded");
    // Meaningful authorization notice.
    expect(text).toContain("Authorized session required:");
    expect(text).toContain("requires an authorized ANALYST or REVIEWER session");
    // Existing synthetic data remains visible on the dashboard.
    expect(text).toContain(syntheticCase.issuer_name);
    expect(text).toContain("SYNTHETIC DEMO");
  });
});
