import { useEffect, type ReactNode } from "react";
import {
  Activity,
  Calculator,
  ClipboardCheck,
  FileOutput,
  FilePlus2,
  FileSearch,
  FolderKanban,
  FolderOpen,
  GitBranch,
  History,
} from "lucide-react";
import { setReviewerToken } from "../api/client";
import type { HealthResponse } from "../types/auditor";

export type ActiveView = "dashboard" | "create" | "detail";
export type CaseTab =
  | "overview"
  | "vault"
  | "extraction"
  | "financials"
  | "policy"
  | "scenarios"
  | "exports"
  | "audit";

interface LayoutProps {
  activeView: ActiveView;
  activeCaseTab: CaseTab;
  onNavigate: (view: ActiveView, tab?: CaseTab) => void;
  selectedCaseName: string | null;
  selectedCaseIsSynthetic?: boolean;
  health: HealthResponse | null;
  healthError: string | null;
  children: ReactNode;
}

function ReviewerAccess() {
  useEffect(() => () => setReviewerToken(""), []);
  return (
    <label className="sidebar-case">
      Reviewer token
      <input className="input" type="password" autoComplete="off"
        placeholder="Required for review actions"
        onChange={(event) => setReviewerToken(event.target.value)} />
    </label>
  );
}

export function Layout({
  activeView,
  activeCaseTab,
  onNavigate,
  selectedCaseName,
  selectedCaseIsSynthetic = false,
  health,
  healthError,
  children,
}: LayoutProps) {
  const apiConnected = health !== null && health.status === "ok";
  const publicDemo = health?.public_demo_mode === true;

  const dealNavItems: Array<{ tab: CaseTab; label: string; icon: ReactNode; stepNum: string }> = [
    { tab: "overview", label: "Deal Workspace", icon: <Activity size={15} />, stepNum: "01" },
    { tab: "vault", label: "Documents", icon: <FolderOpen size={15} />, stepNum: "02" },
    { tab: "extraction", label: "Extraction & Evidence", icon: <FileSearch size={15} />, stepNum: "03" },
    { tab: "financials", label: "Financial Analysis", icon: <Calculator size={15} />, stepNum: "04" },
    { tab: "policy", label: "Policy Checks", icon: <ClipboardCheck size={15} />, stepNum: "05" },
    { tab: "scenarios", label: "Scenarios", icon: <GitBranch size={15} />, stepNum: "06" },
    { tab: "exports", label: "Reports & Exports", icon: <FileOutput size={15} />, stepNum: "07" },
    { tab: "audit", label: "Audit Trail", icon: <History size={15} />, stepNum: "08" },
  ];

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand-box">
          <div className="brand-title">
            <svg className="brand-mark" viewBox="0 0 32 32" role="img" aria-label="AUditor mark">
              <rect width="32" height="32" rx="9" fill="#fff" />
              <path d="M8 23 L16 8 L24 23" fill="none" stroke="#69266B" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M12 18.5 H20" stroke="#E6661F" strokeWidth="3" strokeLinecap="round" />
            </svg>
            <span>AUditor</span>
          </div>
          <div className="brand-sub">
            AU Small Finance Bank · DCM IPO Note &amp; Investment Working Automation
          </div>
        </div>

        <div className="nav-section-label">Portfolio &amp; Intake</div>
        <button
          type="button"
          className={`nav-btn ${activeView === "dashboard" ? "active" : ""}`}
          onClick={() => onNavigate("dashboard")}
        >
          <span className="nav-btn-left">
            <FolderKanban size={15} />
            <span>Dashboard</span>
          </span>
        </button>

        {!publicDemo && (
          <button
            type="button"
            className={`nav-btn ${activeView === "create" ? "active" : ""}`}
            onClick={() => onNavigate("create")}
          >
            <span className="nav-btn-left">
              <FilePlus2 size={15} />
              <span>New IPO Case</span>
            </span>
          </button>
        )}

        <div className="nav-section-label">
          Appraisal Workflow {selectedCaseName ? "" : "(Open Case)"}
        </div>

        {selectedCaseName && (
          <div className="sidebar-case">
            <div style={{ fontWeight: 700 }}>{selectedCaseName}</div>
            {selectedCaseIsSynthetic && <div className="mono" style={{ marginTop: 2 }}>[SYNTHETIC DEMO]</div>}
          </div>
        )}

        {dealNavItems.map((item) => (
          <button
            key={item.tab}
            type="button"
            disabled={!selectedCaseName}
            className={`nav-btn ${activeView === "detail" && activeCaseTab === item.tab ? "active" : ""}`}
            onClick={() => onNavigate("detail", item.tab)}
          >
            <span className="nav-btn-left">
              {item.icon}
              <span>{item.label}</span>
            </span>
            <span className="mono" style={{ fontSize: 10, opacity: 0.75 }}>
              {item.stepNum}
            </span>
          </button>
        ))}

        {activeView === "detail" && !publicDemo && <ReviewerAccess />}

        <div className="sidebar-note">
          Architecture Source: AUditor Phase 3 Final Proposal · AI reads, Python calculates, Humans decide.
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-meta">
            <span className="pill">AUDITOR · UC2 DECISION-SUPPORT WORKBENCH</span>
            <span>Number-Lock · Python Decimal · Local Policy/Exposure Isolation</span>
          </div>
          <div className="topbar-meta">
            {healthError ? (
              <span className="pill pill-err">Backend Offline: {healthError}</span>
            ) : apiConnected ? (
              <span className="pill">
                API Online · Office: {health.capabilities.office.selected} · SQLite{" "}
                {health.database.journal_mode.toUpperCase()}
              </span>
            ) : (
              <span className="pill pill-warn">Backend Degraded</span>
            )}
          </div>
        </header>

        <main className="content">
          {publicDemo && (
            <div className="strip" role="status">
              <span>
                <strong>Public read-only demo.</strong> Only the synthetic case <strong>Synthetic Aero Optics Ltd (DEMO)</strong> is
                shown. Uploads, edits, overrides, scenario approvals, policy verification and export generation are disabled on
                the server. Do not enter real or confidential information.
              </span>
            </div>
          )}
          {children}
        </main>
      </div>
    </div>
  );
}
