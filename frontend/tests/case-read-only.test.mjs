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
    // Only PC-03 is offered for clause verification; PC-09 needs annual evidence for the current bid instead.
    const verifyButtons = (policyHtml.match(/Verify clause/g) ?? []).length;
    assert.equal(verifyButtons, readOnly ? 0 : 1, ctx);
    assert.equal(policy.has("Annual evidence"), !readOnly, ctx);
    const mismatch = render(PolicyReviewView, {
      ...base, readOnly, summary: { ...summary, segment_conflict: { case: "MAINBOARD", document: "SME" } },
    });
    assert.equal(controls(mismatch).has("Use SME rules"), !readOnly, ctx);

    const scenariosHtml = render(ScenariosView, { ...base, readOnly });
    assert.match(scenariosHtml, /<option value="UNKNOWN" selected=""/);
    const scenarios = controls(scenariosHtml);
    assert.equal(scenarios.disabled("Save as new version"), readOnly, ctx);
    assert.equal(/<fieldset[^>]*disabled=""/.test(scenariosHtml), readOnly, ctx);
    assert.equal(scenarios.has("Approve"), !readOnly, ctx);
    // An approval needs the reviewer's own words, and the interface offers no way around a pending clause.
    assert.doesNotMatch(scenariosHtml, /Verified calculations, exposure headroom|Test only/);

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

test("recalculating metrics keeps the case's strict-mode setting", async () => {
  const { FinancialAnalysisView } = await vite.ssrLoadModule("/src/components/FinancialAnalysisView.tsx");
  let tree;
  renderToStaticMarkup(createElement(() => {
    tree = FinancialAnalysisView({ readOnly: false, dealId: "test", summary, onReloadAll: noop });
    return tree;
  }));
  const find = (node) => {
    if (Array.isArray(node)) return node.map(find).find(Boolean);
    if (!node?.props) return undefined;
    return node.type === "button" && JSON.stringify(node.props.children ?? "").includes("Recalculate now")
      ? node : find(node.props.children);
  };
  const sent = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (_url, init) => {
    sent.push(JSON.parse(init.body));
    return new Response(JSON.stringify(summary), { status: 200, headers: { "Content-Type": "application/json" } });
  };
  try {
    await find(tree).props.onClick();
    await new Promise((r) => setTimeout(r, 0));
  } finally {
    globalThis.fetch = realFetch;
  }
  assert.deepEqual(sent, [{}]);
});

test("a changed lot size is flagged, and only the current bid can be approved", async () => {
  const { ScenariosView } = await vite.ssrLoadModule("/src/components/ScenariosView.tsx");
  const current = { ...scenario, scenario_id: "s2", scenario_ver: 2, quantity_issue: "Saved bid is 100 shares, now 200 shares." };
  const html = render(ScenariosView, {
    readOnly: false, dealId: "test", onReloadAll: noop,
    summary: { ...summary, active_scenario: current, scenarios: [current, scenario] },
  });
  assert.match(html, /role="alert"[^>]*>Saved bid is 100 shares, now 200 shares\./);
  assert.equal((html.match(/<span>Approve<\/span>/g) ?? []).length, 1);
});

test("the annual form refuses while a file is unread, and lists every other register to set aside", async () => {
  const { AnnualLimitForm } = await vite.ssrLoadModule("/src/components/AnnualLimitForm.tsx");
  const doc = (doc_id, doc_type) => ({ doc_id, doc_type, file_name: `${doc_id}.txt`, is_active: true });
  const documents = [doc("policy", "INVESTMENT_POLICY"), doc("usage-v1", "EXPOSURE_SUMMARY"), doc("usage-v2", "EXPOSURE_SUMMARY")];
  const form = (pending_files) => render(AnnualLimitForm, {
    dealId: "test", documents, blockReason: null, onSaved: noop,
    summary: { ...summary, evidence: { revision: "abc", extracted_at: null, pending_files } },
  });
  assert.match(form(["usage-v2.txt"]), /Extract the new evidence first: usage-v2\.txt/);
  assert.equal(controls(form(["usage-v2.txt"])).has("Record evidence"), false);
  assert.equal(controls(form([])).has("Record evidence"), true);
});

test("disagreeing exposure files are shown side by side, and only a reviewer view can choose", async () => {
  const { PolicyReviewView } = await vite.ssrLoadModule("/src/components/PolicyReviewView.tsx");
  const options = [{ doc_id: "d1", file_name: "old.csv", value: "42.00" }, { doc_id: "d2", file_name: "new.csv", value: "49.00" }];
  const view = (readOnly) => render(PolicyReviewView, {
    dealId: "test", readOnly, onReloadAll: noop,
    summary: { ...summary, evidence: { revision: "abc", extracted_at: null, pending_files: [] }, exposure_conflict: [{ label: "Group balance (INR Cr)", options }] },
  });
  for (const text of ["old.csv", "new.csv", "42.00", "49.00", "Group balance (INR Cr)"]) assert.ok(view(false).includes(text), text);
  assert.equal(controls(view(false)).has("Use this file"), true);
  assert.equal(controls(view(true)).has("Use this file"), false);
});

test("the changes panel shows both registers and the verdict that moved", async () => {
  const { ChangesView } = await vite.ssrLoadModule("/src/components/ChangesPanel.tsx");
  const changes = {
    since: { at: "2026-12-25T10:00:00+00:00", by: "judge.one", action: "ANNUAL_LIMIT_REVIEWED", reason: "Checked" },
    documents: [{ doc_id: "d2", file_name: "usage_v2.txt", doc_type: "EXPOSURE_SUMMARY", extracted: true, replaces: null, lines: [{ page: 1, text: "Utilised: INR 199 Cr" }] }],
    verdicts: [{ rule_id: "PC-09", before: "PASS", after: "MANUAL_REVIEW", why: "Two registers disagree." }],
    reviewed_source: { file_name: "usage_v1.txt", page: 1, utilised_cr: "150", reviewer: "judge.one", lines: [{ page: 1, text: "Utilised: INR 150 Cr" }], replaced_by_new_review: false },
    conflicts: [],
  };
  const html = render(ChangesView, { changes });
  for (const text of ["INR 150 Cr", "INR 199 Cr", "PC-09", "Two registers disagree."]) assert.ok(html.includes(text), text);
  assert.equal(render(ChangesView, { changes: { ...changes, since: null } }), "");
});

test("a Key risks draft always shows its origin and the excerpt beside each sentence", async () => {
  const { KeyRisksDraftView } = await vite.ssrLoadModule("/src/components/KeyRisksCard.tsx");
  const draft = {
    draft_id: "k1", origin: "AI", model_name: "model-x", status: "PENDING", note: "", reviewed_by: null, review_reason: null,
    created_at: "2026-12-25T10:00:00+00:00", current: true,
    sentences: [{ excerpt_id: "r1", sentence: "One buyer matters.", text: "One buyer is 60% of sales.", file_name: "rhp.pdf", page: 31 }],
  };
  const html = render(KeyRisksDraftView, { draft });
  for (const text of ["AI-generated", "model-x", "One buyer matters.", "One buyer is 60% of sales.", "rhp.pdf, PDF p.31"]) assert.ok(html.includes(text), text);
  assert.match(render(KeyRisksDraftView, { draft: { ...draft, origin: "TEMPLATE" } }), /no AI used/);
  assert.match(render(KeyRisksDraftView, { draft: { ...draft, current: false } }), /Out of date/);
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

test("the financial history shows each year's basis, gaps as words and the source page of a figure", async () => {
  const { FinancialHistoryCard } = await vite.ssrLoadModule("/src/components/FinancialHistoryCard.tsx");
  const cell = (text) => ({ text, source: text ? "alpha.pdf (p.4)" : "", corrected: false });
  const history = {
    columns: ["FY27", "FY28", "3MFY29"], basis: ["Standalone", "Consolidated", "Consolidated"],
    rows: [{ label: "PAT", cells: [cell("10.00"), cell(""), cell("-2.00")] }], note: "The full years are not on one basis.",
  };
  const html = render(FinancialHistoryCard, { history });
  assert.match(html, /pill-warn">Standalone/);
  assert.match(html, /title="alpha.pdf \(p.4\)">10.00/);
  assert.match(html, /Not read/);
  assert.match(html, /3MFY29<div[^>]*>interim, not annualised/);
  assert.match(html, /not on one basis/);
  const same = render(FinancialHistoryCard, { history: { ...history, basis: ["Consolidated", "Consolidated", "Consolidated"] } });
  assert.doesNotMatch(same, /pill-warn/);
});

test("timings distinguish elapsed machine work, estimates and slower reviews", async () => {
  const { EffortCard } = await vite.ssrLoadModule("/src/components/JudgingEvidence.tsx");
  const draw = (time_saved, automated = {}) => render(EffortCard, {
    dealId: "case", readOnly: true, onUpdated() {},
    ledger: { reviewer: { actions: 3, automated_events_excluded: 8 }, automated: {
      measured_runs: 1, extraction_runs: 1, total_seconds: "17.4", ...automated,
    }, time_saved },
  });
  const slower = draw({ available: true, pct_saved: "-50.0", evidence_grade: "TIMED" });
  assert.match(slower, /50% more time/);
  assert.doesNotMatch(slower, /less time|undefined/);
  assert.match(draw({ available: true, pct_saved: "0.0", evidence_grade: "TIMED" }), /No change/);
  const noPair = draw({ available: false, reason: "Tasks differ." }, {
    reading: { documents: 2, measured: 2, seconds: 91, pages: 400, ocr_pages: 3 },
    reports: { exports: 2, measured: 1, seconds: 3.45 },
  });
  for (const label of ["Tasks differ.", "400 pages (3 OCR)", "1/2 exports timed", "91.0 s", "No time-saved claim"]) {
    assert.ok(noPair.includes(label), label);
  }
});

test("the bid form does not turn an unconfirmed, disputed or malformed cap into a proposed price", async () => {
  const { confirmedCap } = await vite.ssrLoadModule("/src/components/ScenariosView.tsx");
  const cap = { field_name: "price_band_cap", raw_value: "INR 1,120", norm_dec: "1120", val_status: "EXTRACTED" };
  assert.equal(confirmedCap([cap]), "1120");
  for (const val_status of ["NEEDS_REVIEW", "CONFLICTING", "MISSING_CRITICAL", "OVERRIDDEN"]) {
    assert.equal(confirmedCap([{ ...cap, val_status }]), "");
  }
  assert.equal(confirmedCap([{ ...cap, val_status: "OVERRIDDEN", override_value: "1100" }]), "1100");
  assert.equal(confirmedCap([{ ...cap, norm_dec: "-10" }]), "");
  assert.equal(confirmedCap([cap, cap]), "");
});

test("review queue puts critical problems first and excludes inapplicable fields", async () => {
  const { ReviewQueue } = await vite.ssrLoadModule("/src/components/JudgingEvidence.tsx");
  const { InspectField } = await vite.ssrLoadModule("/src/components/EvidenceLink.tsx");
  const gaps = [
    { field: "peer_pe_ratio", state: "NOT_APPLICABLE", severity: "HIGH" },
    { field: "ordinary_item", state: "MISSING", severity: "LOW" },
    { field: "lot_size_shares", state: "PROVISIONAL", severity: "CRITICAL" },
  ];
  const fields = [{ field_name: "lot_size_shares", val_status: "NEEDS_REVIEW", field_id: "review-me" }];
  const html = renderToStaticMarkup(createElement(InspectField.Provider, {value: () => {}}, createElement(ReviewQueue, {fields, gaps})));
  assert.doesNotMatch(html, /peer_pe_ratio/);
  assert.ok(html.indexOf("lot_size_shares") < html.indexOf("ordinary_item"));
  assert.equal(html.match(/Inspect evidence/g)?.length, 1);
});
