import { useMemo, useState } from "react";
import { ArrowRight, Database, FilePlus2, Play, RefreshCw, ShieldAlert } from "lucide-react";
import type { ActionNotice, CaseTab, Connectivity } from "../components/Layout";
import type { CaseSummary, HealthResponse, PolicyRuleSummary } from "../types/tracenote";

interface DashboardProps {
  health: HealthResponse | null;
  connectivity: Connectivity;
  actionNotice: ActionNotice | null;
  cases: CaseSummary[];
  policyRules: PolicyRuleSummary[];
  loading: boolean;
  onRefresh: () => void;
  onCreateNew: () => void;
  onLaunchDemo: () => void;
  onOpenCase: (dealId: string, tab?: CaseTab) => void;
}

function gatePillClass(status: string): string {
  if (status.startsWith("READY") || status === "APPROVED") return "pill pill-dark";
  if (status.includes("FAIL") || status.includes("BLOCKED")) return "pill pill-err";
  return "pill pill-warn";
}

export function Dashboard({
  health,
  connectivity,
  actionNotice,
  cases,
  policyRules,
  loading,
  onRefresh,
  onCreateNew,
  onLaunchDemo,
  onOpenCase,
}: DashboardProps) {
  const [search, setSearch] = useState("");
  const [scopeFilter, setScopeFilter] = useState<"ALL" | "SYNTHETIC" | "NON_SYNTHETIC">("ALL");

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
          <h1 className="page-title">IPO Appraisal Dashboard &amp; Case Portfolio</h1>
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
          <button type="button" className="btn btn-primary" onClick={onCreateNew} disabled={loading}>
            <FilePlus2 size={14} />
            <span>New IPO Case</span>
          </button>
        </div>
      </div>

      <div className="banner banner-critical">
        <ShieldAlert size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />
        <strong>Data-Room &amp; Governance Boundary:</strong> Real AU Bank internal templates, the scanned 13-page Investment Policy, 30-Sep-2026 Exposure Summary, and complete Tonbo RHP filings are not in this workspace. All active evaluations run on cleanly labeled <strong>SYNTHETIC TEST DATA</strong> (never real Tonbo or AU Bank figures) and enforce <strong>PROVISIONAL / MANUAL_REVIEW</strong> safeguards until verified Day-1 sources are supplied.
      </div>

      {connectivity.state === "offline" && (
        <div className="banner banner-critical">
          <strong>Backend Offline:</strong> {connectivity.message}. The backend could not be reached — check that it is running and reachable.
        </div>
      )}

      {connectivity.state === "degraded" && (
        <div className="banner banner-critical">
          <strong>Backend Degraded:</strong> {connectivity.message}. The backend responded but reported a problem.
        </div>
      )}

      {connectivity.state === "read-only" && (
        <div className="banner">
          <strong>Read-Only Session:</strong> The backend is online and data is viewable. Write actions require an authorized ANALYST or REVIEWER session.
        </div>
      )}

      {actionNotice && (
        <div className={actionNotice.kind === "auth" ? "banner" : "banner banner-critical"}>
          <strong>{actionNotice.kind === "auth" ? "Authorized session required:" : "Action failed:"}</strong>{" "}
          {actionNotice.message}
        </div>
      )}

      {health && (
        <div className="grid-3">
          <div className="card" style={{ marginBottom: 0 }}>
            <div className="card-header">
              <span className="card-title">Database &amp; Governance Schema</span>
              <Database size={15} />
            </div>
            <div className="stat-value tabular">
              {health.database.table_count} / 16 Tables
            </div>
            <div className="stat-detail">
              Journal: <span className="mono">{health.database.journal_mode.toUpperCase()}</span> · FK:{" "}
              {health.database.foreign_keys_enabled ? "ON" : "OFF"}
              <br />
              Seeded Rules: <span className="tabular">{health.database.seeded_policy_rules}</span> · Roles:{" "}
              <span className="tabular">{health.database.seeded_roles}</span>
            </div>
          </div>

          <div className="card" style={{ marginBottom: 0 }}>
            <div className="card-header">
              <span className="card-title">YAML Config Packs</span>
              <span className="pill pill-warn">Day-1 Unreconciled</span>
            </div>
            <div className="stat-value tabular">
              {health.configs.field_catalog_count} Fields
            </div>
            <div className="stat-detail">
              Field-SOT Routes: <span className="tabular">{health.configs.sot_matrix_routes}</span> · Profiles:{" "}
              <span className="mono">{health.configs.allocation_profiles.join(", ")}</span>
              <br />
              Detailed Data Doc Reconciled:{" "}
              <span className="mono">{String(health.configs.field_catalog_reconciled)}</span>
            </div>
          </div>

          <div className="card" style={{ marginBottom: 0 }}>
            <div className="card-header">
              <span className="card-title">Local Processing &amp; LLM Guard</span>
              <span className="pill">{health.capabilities.llm.active_mode}</span>
            </div>
            <div className="stat-value mono" style={{ fontSize: 16 }}>
              OCR: {health.capabilities.ocr.selected} · Office: {health.capabilities.office.selected}
            </div>
            <div className="stat-detail">
              Python <span className="mono">{health.python_version}</span> · Provider:{" "}
              <span className="mono">{health.capabilities.llm.active_provider}</span>
              <br />
              Blocked Externally:{" "}
              <span className="mono">
                {health.capabilities.llm.restricted_tiers_blocked_externally.join(", ")}
              </span>
            </div>
          </div>
        </div>
      )}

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
                  <th>Appraisal Status</th>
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
                      <span className={`pill ${c.status === "APPROVED" ? "pill-dark" : ""}`}>
                        {c.status}
                      </span>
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
                      <span className={gatePillClass(c.policy_gate_status)}>{c.policy_gate_status}</span>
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
            Pending AU Bank 13-Page Policy Reconciliation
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
                    <span className={`pill ${rule.verified ? "pill-dark" : "pill-warn"}`}>
                      {rule.verified ? "VERIFIED" : "PROVISIONAL / UNVERIFIED"}
                    </span>
                  </td>
                  <td className="mono">{rule.threshold_expr || "Manual Review"}</td>
                  <td>{rule.uc2_verbatim_rule}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
