import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

// Server-side rendering never runs effects, so the case page renders with no loaded data.
// Test 1 checks the page shell in that state. Test 2 renders each tab panel with realistic
// data so that every write action is enabled exactly when the view is not read-only.

let vite;
before(async () => {
  vite = await createServer({
    server: { middlewareMode: true, ws: false, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  });
});
after(() => vite?.close());

function controls(html) {
  const buttons = [...html.matchAll(/<button([^>]*)>(.*?)<\/button>/gs)].map(([, attrs, body]) => ({
    text: body.replace(/<[^>]+>/g, "").replace(/&amp;/g, "&").trim(),
    disabled: /\sdisabled=""/.test(attrs),
  }));
  const find = (label) => buttons.find((b) => b.text.startsWith(label));
  return {
    has: (label) => Boolean(find(label)),
    disabled(label) {
      const b = find(label);
      assert.ok(b, `button "${label}" should render`);
      return b.disabled;
    },
  };
}

const render = (component, props) => renderToStaticMarkup(createElement(component, props));
const noop = async () => {};

test("case shell: navigation stays live, read-only locks writes, empty cases block data actions", async () => {
  const { CaseDetailView } = await vite.ssrLoadModule("/src/pages/CaseDetail.tsx");
  const detail = { deal_id: "test", is_synthetic_demo: true, policy_gate_status: "PENDING" };
  for (const activeTab of ["vault", "financials", "policy", "scenarios", "exports", "audit"]) {
    for (const readOnly of [true, false]) {
      const ctx = `${activeTab} readOnly=${readOnly}`;
      const html = render(CaseDetailView, { detail, activeTab, readOnly });
      const ui = controls(html);
      assert.equal(ui.disabled("Dashboard"), false, ctx);

      if (activeTab === "vault") {
        assert.equal(ui.disabled("Load demo documents"), readOnly, ctx);
        // The whole upload form (file picker, type, date, flags) is locked in read-only mode.
        assert.equal(/<fieldset[^>]*disabled=""/.test(html), readOnly, ctx);
        assert.equal(/<input[^>]+type="file"[^>]*disabled=""/.test(html), readOnly, ctx);
        // Preconditions: nothing chosen to upload, no documents to extract from.
        assert.equal(ui.disabled("Upload & index"), true, ctx);
        assert.equal(ui.disabled("Run cited extraction"), true, ctx);
      }
      if (activeTab === "financials") assert.equal(ui.disabled("Recalculate now"), true, ctx);
      if (activeTab === "policy") {
        assert.equal(ui.disabled("Re-run policy checks"), true, ctx);
        assert.equal(/<input[^>]+type="checkbox"[^>]*disabled=""/.test(html), true, ctx);
      }
      if (activeTab === "exports") assert.equal(ui.disabled("Generate pack"), true, ctx);
      if (activeTab === "scenarios") {
        assert.equal(ui.disabled("Create scenario"), readOnly, ctx);
        assert.equal(/<fieldset[^>]*disabled=""/.test(html), readOnly, ctx);
      }
      if (activeTab === "audit") assert.equal(ui.has("Add note"), !readOnly, ctx);
    }
  }
});

const metric = {
  calc_id: "c1", deal_id: "test", scenario_id: null, metric_code: "PE_AT_CAP", formula: "=IF(B2>0,A2/B2,\"N/A\")",
  formula_variant: "BASIC", input_lineage: {}, unrounded_dec_str: "42.5", rounded_display_str: "42.50", unit: "x",
  period: "FY25", stub_flag: false, parity_ok: true, excel_cell: "02_Valuation!C5", exc_status: "OK",
};
const policyTest = (rule_id) => ({
  test_id: `t-${rule_id}`, deal_id: "test", rule_id, rule_name: rule_id, scenario_id: null, lifecycle_stage: "PRE_IC",
  policy_clause: "4.2", is_provisional_rule: true, threshold: "≥ 0", actual_val: "1", headroom: null,
  status_4state: "MANUAL_REVIEW", auto_blocked_flag: false, explanation: "", inputs_lineage: {}, reviewer_note: null,
});
const scenario = {
  scenario_id: "s1", deal_id: "test", input_mode: "ALLOTMENT_CR", lots_or_shares: "5", assumed_price_inr: "220",
  proposed_shares_calc: "227273", proposed_allotment_cr: "5.00", observed_price_inr: null, stop_loss_trigger_inr: null,
  post_cutoff_mvmt: "UNKNOWN", post_cutoff_mvmt_cr: null, scenario_ver: 1, parent_scenario_id: null, author: "analyst",
  status: "ACTIVE", approved_by: null, approved_at: null, notes: null, created_at: "2026-12-16T10:00:00+00:00",
};
const summary = {
  deal_id: "test", active_scenario: scenario, scenarios: [scenario], metrics: [metric],
  compliance_tests: [policyTest("PC-03"), policyTest("PC-09")], overrides: [], comments: [],
  overall_clearance_status: "BLOCKED_MANUAL_REVIEW", clearance_blockers: [], provisional_policy_notice: "", llm_calls_made: 0,
};
const openException = {
  exception_id: "e1", deal_id: "test", category: "MISSING_MANDATORY_FIELD", severity: "CRITICAL",
  linked_entity_type: "FIELD", linked_entity_id: "f1", conflict_candidates: [], trigger_detail: "ROCE missing",
  resolution_status: "OPEN",
};

test("loaded tabs: every write action is enabled exactly when the case is not read-only", async () => {
  const { FinancialAnalysisView } = await vite.ssrLoadModule("/src/components/FinancialAnalysisView.tsx");
  const { PolicyReviewView } = await vite.ssrLoadModule("/src/components/PolicyReviewView.tsx");
  const { ScenariosView } = await vite.ssrLoadModule("/src/components/ScenariosView.tsx");
  const { Phase4Panel } = await vite.ssrLoadModule("/src/components/Phase4Panel.tsx");
  const { ReviewAuditView } = await vite.ssrLoadModule("/src/components/ReviewAuditView.tsx");
  const base = { dealId: "test", summary, onReloadAll: noop };

  for (const readOnly of [true, false]) {
    const ctx = `readOnly=${readOnly}`;

    const fin = controls(render(FinancialAnalysisView, { ...base, readOnly }));
    assert.equal(fin.disabled("Recalculate now"), readOnly, ctx);

    const policyHtml = render(PolicyReviewView, { ...base, readOnly });
    const policy = controls(policyHtml);
    assert.equal(policy.disabled("Re-run policy checks"), readOnly, ctx);
    assert.equal(/<input[^>]+type="checkbox"[^>]*disabled=""/.test(policyHtml), readOnly, ctx);
    // Only PC-03 is offered for clause verification; PC-09 never is, so it stays in manual review.
    const verifyButtons = (policyHtml.match(/Verify clause/g) ?? []).length;
    assert.equal(verifyButtons, readOnly ? 0 : 1, ctx);

    const scenariosHtml = render(ScenariosView, { ...base, readOnly });
    assert.match(scenariosHtml, /<option value="UNKNOWN" selected=""/);
    const scenarios = controls(scenariosHtml);
    assert.equal(scenarios.disabled("Save as new version"), readOnly, ctx);
    assert.equal(/<fieldset[^>]*disabled=""/.test(scenariosHtml), readOnly, ctx);
    assert.equal(scenarios.has("Approve"), !readOnly, ctx);

    const exportsUi = controls(render(Phase4Panel, { readOnly, canGenerate: true, dealId: "test", bundle: null, onBundleGenerated: noop }));
    assert.equal(exportsUi.disabled("Generate pack"), readOnly, ctx);

    const audit = controls(render(ReviewAuditView, {
      readOnly, dealId: "test", auditEvents: [], exceptions: [openException], fields: [],
      phase3Summary: summary, exportBundle: null, onJumpToExtraction: () => {}, onReloadAll: noop,
    }));
    assert.equal(audit.has("Resolve"), !readOnly, ctx);
    assert.equal(audit.has("Add note"), !readOnly, ctx);
    assert.equal(audit.disabled("Inspect evidence"), false, ctx); // navigation, never a write
  }
});

test("evidence impact follows exact field IDs across years, never labels, quotes or prefixes", async () => {
  const { fieldImpact } = await vite.ssrLoadModule("/src/lib/evidence.ts");
  const margin = { input_lineage: { profit: { field_id: "fld-1" } } };
  const check = { inputs_lineage: { series: [{ field_id: "fld-10" }, { field_id: "fld-1" }] } };
  const other = { input_lineage: { profit: { field_id: "fld-10", quote: "fld-1" } } };
  const summary = { metrics: [margin, other], compliance_tests: [check, { inputs_lineage: null }] };
  assert.deepEqual(fieldImpact(summary, "fld-1"), { metrics: [margin], rules: [check] });
  assert.deepEqual(fieldImpact(summary, "fld-2"), { metrics: [], rules: [] });
  assert.deepEqual(fieldImpact(null, "fld-1"), { metrics: [], rules: [] });
});

test("review drill-down pushes the router's exact case hash, even from a bare or encoded case URL", async () => {
  const { useReviewTrail } = await vite.ssrLoadModule("/src/lib/useReviewTrail.ts");
  const { parseHash } = await vite.ssrLoadModule("/src/lib/route.ts");
  const saved = Object.fromEntries(["history", "location", "document", "window", "HTMLElement"].map((k) => [k, globalThis[k]]));
  try {
    for (const [dealId, start] of [["deal-1", "#/case/deal-1"], ["deal-1", "#/case/deal-1/"], ["a/b c", "#/case/a%2Fb%20c/overview"]]) {
      const pushed = [];
      const navigated = [];
      Object.assign(globalThis, {
        history: { state: null, pushState: (state, _title, url) => pushed.push({ state, url }) },
        location: { hash: start },
        document: { activeElement: null },
        window: { scrollY: 0 },
        HTMLElement: class {},
      });
      let trail;
      renderToStaticMarkup(createElement(() => { trail = useReviewTrail(dealId, "overview", (t) => navigated.push(t)); return null; }));
      trail.open("policy");
      assert.equal(pushed.length, 1);
      assert.ok(pushed[0].state.review, "history entry keeps the review key");
      // The router compares location.hash with routeHash(); a mismatch would push a second, keyless entry.
      assert.deepEqual(parseHash(pushed[0].url), { view: "detail", dealId, tab: "policy" }, `from ${start}`);
      assert.deepEqual(navigated, ["policy"]);
    }
  } finally {
    for (const [k, v] of Object.entries(saved)) {
      if (v === undefined) delete globalThis[k];
      else globalThis[k] = v;
    }
  }
});

test("dashboard waits for a seeded public demo and keeps local demo creation available", async () => {
  const { Dashboard } = await vite.ssrLoadModule("/src/pages/Dashboard.tsx");
  const props = { cases: [], policyRules: [], loading: false, readOnly: true };
  const disabled = (changes) =>
    controls(render(Dashboard, { ...props, ...changes })).disabled("Open synthetic demo");
  assert.equal(disabled({}), true);
  assert.equal(disabled({ readOnly: false }), false);
  const cases = [{ deal_id: "demo", segment: "MAINBOARD", offer_type: "UNKNOWN",
    status: "DRAFT", document_count: 0, open_conflicts_count: 0, open_exceptions_count: 0, is_synthetic_demo: true }];
  assert.equal(disabled({ cases }), false);
  assert.equal(disabled({ cases, loading: true }), true);
  assert.equal(disabled({ cases, healthError: "Unavailable" }), true);
  const error = render(Dashboard, { ...props, demoError: "Demo unavailable" });
  assert.match(error, /role="alert"[^>]*>Demo unavailable/);
  assert.doesNotMatch(error, /port 8000/);
});

test("API validation errors show the message without echoing the rejected input", async (t) => {
  const { apiClient } = await vite.ssrLoadModule("/src/api/client.ts");
  t.mock.method(globalThis, "fetch", async () => Response.json({
    detail: [{ loc: ["body"], msg: "Value error, Enter a signed amount in crore.", input: { notes: "private" } }],
  }, { status: 422 }));
  await assert.rejects(apiClient.getHealth(), { message: "Enter a signed amount in crore." });
});

test("every image source goes through apiUrl so asset URLs reach the backend, not the frontend origin", async () => {
  const { readdirSync, readFileSync } = await import("node:fs");
  const { join } = await import("node:path");
  const walk = (dir) =>
    readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
      e.isDirectory() ? walk(join(dir, e.name)) : /\.tsx$/.test(e.name) ? [join(dir, e.name)] : [],
    );
  const offenders = walk("src").flatMap((file) =>
    [...readFileSync(file, "utf8").matchAll(/<img\b[^>]*?\bsrc=\{([^}]*)\}/gs)]
      .filter(([, expr]) => !/^\s*apiUrl\(/.test(expr))
      .map(([, expr]) => `${file}: src={${expr.trim()}}`),
  );
  assert.deepEqual(offenders, []);
});
