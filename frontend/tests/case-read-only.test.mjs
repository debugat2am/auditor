import assert from "node:assert/strict";
import { test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

test("case tabs disable writes in public demos and preserve navigation", async (t) => {
  const vite = await createServer({
    server: { middlewareMode: true, ws: false, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  });
  t.after(() => vite.close());
  const { CaseDetailView } = await vite.ssrLoadModule("/src/pages/CaseDetail.tsx");
  const detail = { deal_id: "test", is_synthetic_demo: true, policy_gate_status: "PENDING" };
  for (const [activeTab, action] of Object.entries({
    vault: "Load demo documents",
    financials: "Run Decimal Calculation Engine",
    policy: "Run Policy Compliance Engine",
    scenarios: "Create Scenario",
    exports: "Generate Synchronized Export Pack",
    audit: "Log",
  })) {
    for (const readOnly of [true, false]) {
      const html = renderToStaticMarkup(createElement(CaseDetailView, { detail, activeTab, readOnly }));
      const buttons = [...html.matchAll(/<button([^>]*)>(.*?)<\/button>/gs)];
      const disabled = (label) => {
        const button = buttons.find(([, , body]) => body.includes(">" + label));
        assert.ok(button, label);
        return button[1].includes("disabled");
      };
      assert.equal(disabled(action), readOnly, activeTab);
      assert.equal(disabled("Dashboard"), false);
      if (activeTab === "vault") assert.equal(disabled("Upload &amp; Index"), readOnly);
      if (activeTab === "policy") assert.equal(/<input[^>]+type="checkbox"[^>]+disabled/.test(html), readOnly);
    }
  }
});
