import { useMemo, useState } from "react";
import { ArrowRight, FilePlus2, Play, RefreshCw, ShieldAlert } from "lucide-react";
import { StatusPill } from "../components/StatusPill";
import { DisclaimerStrip } from "../components/DisclaimerStrip";
import type { CaseTab } from "../components/Layout";
import type { CaseSummary, HealthResponse, PolicyRuleSummary } from "../types/auditor";

interface DashboardProps {
  health: HealthResponse | null;
  healthError: string | null;
  cases: CaseSummary[];
  policyRules: PolicyRuleSummary[];
  loading: boolean;
  onRefresh: () => void;
  onCreateNew: () => void;
  /** Public demo mode: hide case-creation entry points (the API refuses them anyway). */
  readOnly?: boolean;
  onLaunchDemo: () => void;
  onOpenCase: (dealId: string, tab?: CaseTab) => void;
}

export function Dashboard({
  health,
  healthError,
  cases,
  policyRules,
  loading,
  onRefresh,
  onCreateNew,
  readOnly = false,
  onLaunchDemo,
  onOpenCase,
}: DashboardProps) {
  const [search, setSearch] = useState("");
  const [scopeFilter, setScopeFilter] = useState<"ALL" | "SYNTHETIC" | "NON_SYNTHETIC">("ALL");

  const totalConflicts = cases.reduce((a, c) => a + c.open_conflicts_count, 0);
  const totalOpen = cases.reduce((a, c) => a + c.open_exceptions_count, 0);

  const filteredCases = useMemo(() => {
    return cases.filter((c) => {
      if (scopeFilter === "SYNTHETIC" && !c.is_synthetic_demo) return false;
      if (scopeFilter === "NON_SYNTHETIC" && c.is_synthetic_demo) return false;
      if (search.trim()) {
        const q = search.trim().toLowerCase();
        return (
          c.issuer_name.toLowerCase().includes(q) ||
          c.deal_id.toLowerCase().includes(q) ||
          c.status.toLowerCase().includes(q) ||
          c.policy_gate_status.toLowerCase().includes(q)
        );
      }
      return true;
    });
  }, [cases, scopeFilter, search]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Deal portfolio</h1>
          <p className="page-subtitle">
            AUditor UC2 Decision-Support Workbench · Public filing citation extraction, deterministic Python Decimal math, configurable policy checks, versioned scenarios, and synchronized XLSX/DOCX/PDF/Audit deliverables.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="btn" onClick={onRefresh} disabled={loading}>
            <RefreshCw size={14} />
            <span>Refresh</span>
          </button>
          <button type="button" className="btn" onClick={onLaunchDemo} disabled={loading}>
            <Play size={14} />
            <span>Open Synthetic Demo</span>
          </button>
          {!readOnly && (
            <button type="button" className="btn btn-primary" onClick={onCreateNew} disabled={loading}>
              <FilePlus2 size={14} />
              <span>New IPO Case</span>
            </button>
          )}
        </div>
      </div>

      <DisclaimerStrip id="dashboard">
        <strong>Synthetic data only.</strong> The real AU Bank policy, exposure summary and Tonbo RHP are not in this workspace; every result here runs on <strong>Synthetic Aero Optics Ltd (DEMO)</strong>. Policy clauses stay provisional until verified.
      </DisclaimerStrip>

      {healthError && (
        <div className="banner banner-critical">
          <strong>Backend Connection Error:</strong> {healthError}. Ensure FastAPI is running on port 8000.
        </div>
      )}

      <div className="grid-3">
        <div className="card hero-card" style={{ marginBottom: 0 }}>
          <div className="card-title">Cases in portfolio</div>
          <div className="stat-value tabular">{cases.length}</div>
          <div className="stat-detail">{cases.filter((c) => c.is_synthetic_demo).length} synthetic demo</div>
        </div>
        <div className={`card hero-card ${totalConflicts > 0 ? "blocked" : ""}`} style={{ marginBottom: 0 }}>
          <div className="card-title">Open conflicts needing a decision</div>
          <div className="stat-value tabular">{totalConflicts}</div>
          <div className="stat-detail">{totalOpen} open exceptions across all deals</div>
        </div>
        <div className="card hero-card" style={{ marginBottom: 0 }}>
          <div className="card-title">Next action</div>
          <div className="stat-detail" style={{ margin: "6px 0 10px" }}>
            {cases.length === 0 ? "Open the synthetic demo or start a new IPO case." : "Open a deal below; its workspace shows the blocking items first."}
          </div>
          <button type="button" className="btn btn-cta" onClick={cases.length === 0 || readOnly ? onLaunchDemo : onCreateNew}>
            {cases.length === 0 || readOnly ? "Open synthetic demo" : "New IPO case"}
          </button>
        </div>
      </div>

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <h2 className="card-title">
            Active IPO Appraisal Cases ({filteredCases.length} of {cases.length})
          </h2>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <input
              className="input mono"
              style={{ width: 220, padding: "6px 10px" }}
              placeholder="Search issuer, ID, status..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select
              className="select"
              style={{ padding: "6px 10px" }}
              value={scopeFilter}
              onChange={(e) => setScopeFilter(e.target.value as "ALL" | "SYNTHETIC" | "NON_SYNTHETIC")}
            >
              <option value="ALL">All Cases</option>
              <option value="SYNTHETIC">Synthetic Demo Only</option>
              <option value="NON_SYNTHETIC">Non-Synthetic Cases</option>
            </select>
          </div>
        </div>

        {filteredCases.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            {cases.length === 0
              ? "No IPO appraisal cases created yet. Click 'Open Synthetic Demo' to launch Synthetic Aero Optics Ltd (DEMO), or click 'New IPO Case' to start from uploaded PDFs."
              : "No cases match the current search/filter criteria."}
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Deal Name &amp; ID</th>
                  <th>Status</th>
                  <th>Docs</th>
                  <th>Pending Fields</th>
                  <th>Conflicts</th>
                  <th>Policy Gate Status</th>
                  <th>Prepared By</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {filteredCases.map((c) => (
                  <tr key={c.deal_id}>
                    <td>
                      <strong>{c.issuer_name}</strong>
                      <div className="mono" style={{ fontSize: 11, color: "#52525b" }}>
                        {c.deal_id} · {c.segment} · {c.offer_type} · As-Of {c.appraisal_as_of_date}
                      </div>
                      {c.is_synthetic_demo && (
                        <span className="pill pill-warn" style={{ marginTop: 4 }}>
                          SYNTHETIC DEMO
                        </span>
                      )}
                    </td>
                    <td>
                      <StatusPill code={c.status} />
                      <div className="mono" style={{ fontSize: 11, marginTop: 3 }}>
                        {c.active_ver}
                      </div>
                    </td>
                    <td className="mono tabular">
                      <strong>{c.document_count}</strong>
                    </td>
                    <td className="mono tabular">
                      <strong>{c.pending_fields_count}</strong> pending
                      <div style={{ fontSize: 11, color: "#52525b" }}>
                        of {c.extracted_fields_count} tracked
                      </div>
                    </td>
                    <td className="mono tabular">
                      <span className={`pill ${c.open_conflicts_count > 0 ? "pill-err" : ""}`}>
                        {c.open_conflicts_count}
                      </span>
                      {c.open_exceptions_count > c.open_conflicts_count && (
                        <div style={{ fontSize: 11, color: "#52525b", marginTop: 2 }}>
                          {c.open_exceptions_count} open exc
                        </div>
                      )}
                    </td>
                    <td>
                      <StatusPill code={c.policy_gate_status} />
                    </td>
                    <td className="mono" style={{ fontSize: 12 }}>
                      {c.prepared_by}
                      {c.approved_by && <div style={{ color: "#52525b" }}>Appr: {c.approved_by}</div>}
                    </td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                      <div style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
                        <button
                          type="button"
                          className="btn btn-primary"
                          onClick={() => onOpenCase(c.deal_id, "overview")}
                        >
                          <span>Open Deal</span>
                          <ArrowRight size={13} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            Seeded UC2 Policy Rule Pack ({policyRules.length} Rules)
          </h2>
          <span className="pill pill-warn">
            <ShieldAlert size={12} />
            Pending AU Bank policy reconciliation
          </span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Rule ID</th>
                <th>Lifecycle Stage</th>
                <th>Clause Ref</th>
                <th>Verification</th>
                <th>Threshold / Limit</th>
                <th>UC2 Specification Summary</th>
              </tr>
            </thead>
            <tbody>
              {policyRules.map((rule) => (
                <tr key={rule.rule_id}>
                  <td className="mono">
                    <strong>{rule.rule_id}</strong>
                  </td>
                  <td className="mono">{rule.lifecycle_stage}</td>
                  <td className="mono" style={{ fontSize: 12 }}>{rule.clause_ref}</td>
                  <td>
                    <StatusPill code={rule.verified ? "PASS" : "PENDING_POLICY_VERIFICATION"} label={rule.verified ? "Verified" : "Clause not yet verified"} />
                  </td>
                  <td className="mono">{rule.threshold_expr || "Manual Review"}</td>
                  <td>{rule.uc2_verbatim_rule}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {health && (
        <details className="card system-panel">
          <summary className="card-title" style={{ cursor: "pointer" }}>System</summary>
          <div style={{ marginTop: 10, lineHeight: 1.7 }}>
            DB: <span className="mono">{health.database.table_count}/16 tables · {health.database.journal_mode.toUpperCase()} · FK {health.database.foreign_keys_enabled ? "on" : "off"}</span>
            {" · "}Seeded rules <span className="mono">{health.database.seeded_policy_rules}</span> · roles <span className="mono">{health.database.seeded_roles}</span>
            <br />
            Config: <span className="mono">{health.configs.field_catalog_count} fields · {health.configs.sot_matrix_routes} SOT routes · {health.configs.allocation_profiles.join(", ")}</span>
            <br />
            Processing: OCR <span className="mono">{health.capabilities.ocr.selected}</span> · Office <span className="mono">{health.capabilities.office.selected}</span> · LLM <span className="mono">{health.capabilities.llm.active_mode}</span> · Python <span className="mono">{health.python_version}</span>
            <br />
            Never sent to an LLM: <span className="mono">{health.capabilities.llm.restricted_tiers_blocked_externally.join(", ")}</span>
          </div>
        </details>
      )}
    </div>
  );
}
