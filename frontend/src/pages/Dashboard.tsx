import { useMemo, useState } from "react";
import { ArrowRight, FilePlus2, Play, RefreshCw, FolderOpen, GitBranch, ClipboardList, Search, ShieldCheck } from "lucide-react";
import { StatusPill } from "../components/StatusPill";
import { humanLabel } from "../lib/labels";

import type { CaseTab } from "../components/Layout";
import type { CaseSummary, HealthResponse, PolicyRuleSummary } from "../types/auditor";

interface DashboardProps {
  health: HealthResponse | null;
  healthError: string | null;
  demoError?: string | null;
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
  demoError,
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

  const demoPending = readOnly && !cases.some((c) => c.is_synthetic_demo);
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
            Track IPO appraisals, evidence gaps and review decisions.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button type="button" className="btn" title="Refresh portfolio" aria-label="Refresh portfolio" onClick={onRefresh} disabled={loading}>
            <RefreshCw size={14} />
          </button>
          <button type="button" className="btn" onClick={onLaunchDemo} disabled={loading || demoPending || !!healthError}>
            <Play size={14} />
            <span>Open synthetic demo</span>
          </button>
          {!readOnly && (
            <button type="button" className="btn btn-primary" onClick={onCreateNew} disabled={loading}>
              <FilePlus2 size={14} />
              <span>New IPO case</span>
            </button>
          )}
        </div>
      </div>

      {demoError && !healthError && <div role="alert" className="banner banner-critical">{demoError}</div>}

      {healthError && (
        <div className="banner banner-critical">
          <strong>Portfolio unavailable.</strong> {healthError}
        </div>
      )}

      <div className="grid-3 metrics">
        {[
          { label: "Appraisal cases", count: cases.length, icon: FolderOpen },
          { label: "Open conflicts", count: totalConflicts, icon: GitBranch },
          { label: "Open exceptions", count: totalOpen, icon: ClipboardList },
        ].map(({ label, count, icon: Icon }) => (
          <div className="card metric" key={label}>
            <span className="metric-icon"><Icon size={21} /></span>
            <div><div className="stat-detail">{label}</div><div className="stat-value">{count}</div></div>
          </div>
        ))}
      </div>

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <h2 className="card-title">
            IPO cases <span className="pill pill-info">{filteredCases.length}</span>
          </h2>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <input
              className="input" aria-label="Search cases"
              style={{ width: 220, padding: "6px 10px" }}
              placeholder="Search issuer, ID or status"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select
              className="select" aria-label="Filter cases"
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
          <div className="empty-cases">
            {cases.length ? <Search size={26} /> : <FolderOpen size={28} />}
            <h3>{loading ? "Loading cases…" : cases.length ? "No matching cases" : "No cases yet"}</h3>
            {cases.length ? (
              <button className="btn" onClick={() => { setSearch(""); setScopeFilter("ALL"); }}>Clear filters</button>
            ) : (
              <span>{readOnly ? "The demo case is awaiting setup. Refresh the portfolio once it is available." : "Start a new IPO case or explore the synthetic demo."}</span>
            )}
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Issuer</th>
                  <th>Status</th>
                  <th>Docs</th>
                  <th>Fields</th>
                  <th>Conflicts</th>
                  <th>Policy gate</th>
                  <th>Prepared by</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {filteredCases.map((c) => (
                  <tr key={c.deal_id}>
                    <td>
                      <strong>{c.issuer_name}</strong>
                      <div className="mono" style={{ fontSize: "0.6875rem", color: "#52525b" }}>
                        {c.deal_id} · {humanLabel(c.segment)}{c.offer_type !== "UNKNOWN" ? ` · ${humanLabel(c.offer_type)}` : ""} · cut-off {c.appraisal_as_of_date}
                      </div>
                      {c.is_synthetic_demo && (
                        <span className="pill pill-warn" style={{ marginTop: 4 }}>
                          SYNTHETIC DEMO
                        </span>
                      )}
                    </td>
                    <td>
                      <StatusPill code={c.status} />
                      <div className="mono" style={{ fontSize: "0.6875rem", marginTop: 3 }}>
                        {c.active_ver}
                      </div>
                    </td>
                    <td className="mono tabular">
                      <strong>{c.document_count}</strong>
                    </td>
                    <td className="mono tabular">
                      {c.extracted_fields_count === 0 ? <span className="subtle-id">Not extracted</span> : (<>
                      <strong>{c.pending_fields_count}</strong> need review
                      <div className="subtle-id">of {c.extracted_fields_count} fields</div></>)}
                    </td>
                    <td className="mono tabular">
                      <span className={`pill ${c.open_conflicts_count > 0 ? "pill-err" : ""}`}>
                        {c.open_conflicts_count}
                      </span>
                      {c.open_exceptions_count > c.open_conflicts_count && (
                        <div style={{ fontSize: "0.6875rem", color: "#52525b", marginTop: 2 }}>
                          {c.open_exceptions_count} open exceptions
                        </div>
                      )}
                    </td>
                    <td>
                      <StatusPill code={c.document_count === 0 ? "PENDING_INTAKE" : c.policy_gate_status} />
                    </td>
                    <td className="mono" style={{ fontSize: "0.75rem" }}>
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
                          <span>Open case</span>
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

      <div className="card rules">
        <div className="card-header">
          <h2 className="card-title"><ShieldCheck size={18} /> Policy rules</h2>
          <span className="pill pill-info">
            {policyRules.filter(rule => rule.verified).length} of {policyRules.length} verified
          </span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Rule ID</th>
                <th>Stage</th>
                <th>Clause</th>
                <th>Verification</th>
                <th>Threshold</th>
                <th>Requirement</th>
              </tr>
            </thead>
            <tbody>
              {policyRules.map((rule) => (
                <tr key={rule.rule_id}>
                  <td className="mono">
                    <strong>{rule.rule_id}</strong>
                  </td>
                  <td className="mono">{rule.lifecycle_stage === "PRE_IC" ? "Pre-IC" : "Post-listing"}</td>
                  <td className="mono" style={{ fontSize: "0.75rem" }}>{rule.verified ? rule.clause_ref : "Pending"}</td>
                  <td>
                    <StatusPill code={rule.verified ? "PASS" : "PENDING_POLICY_VERIFICATION"} label={rule.verified ? "Verified" : "Provisional"} />
                  </td>
                  <td className="mono">{rule.threshold_expr || "Manual review"}</td>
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
