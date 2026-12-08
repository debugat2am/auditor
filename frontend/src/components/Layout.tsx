import type { ReactNode } from "react";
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
  ShieldCheck,
} from "lucide-react";
import type { HealthResponse } from "../types/tracenote";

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
            <ShieldCheck size={18} />
            <span>TraceNote</span>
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

        <div className="nav-section-label">
          Appraisal Workflow {selectedCaseName ? "" : "(Open Case)"}
        </div>

        {selectedCaseName && (
          <div
            style={{
              margin: "0 6px 8px 6px",
              padding: "8px 10px",
              border: "1px solid #d4d4d8",
              borderRadius: 6,
              background: "#f4f4f5",
              fontSize: 11,
            }}
          >
            <div style={{ fontWeight: 700, color: "#09090b" }}>{selectedCaseName}</div>
            {selectedCaseIsSynthetic && (
              <div className="mono" style={{ marginTop: 2, color: "#3f3f46" }}>
                [SYNTHETIC DEMO]
              </div>
            )}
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

        <div style={{ marginTop: "auto", padding: "12px 8px 0 8px", fontSize: 11, color: "#52525b", borderTop: "1px solid #e4e4e7" }}>
          Architecture Source: TraceNote Phase 3 Final Proposal · AI reads, Python calculates, Humans decide.
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-meta">
            <span className="pill">TRACENOTE · UC2 DECISION-SUPPORT WORKBENCH</span>
            <span>Number-Lock · Python Decimal · Local Policy/Exposure Isolation</span>
          </div>
          <div className="topbar-meta">
            {healthError ? (
              <span className="pill pill-err">Backend Offline: {healthError}</span>
            ) : apiConnected ? (
              <span className="pill pill-dark">
                API Online · Office: {health.capabilities.office.selected} · SQLite{" "}
                {health.database.journal_mode.toUpperCase()}
              </span>
            ) : (
              <span className="pill pill-warn">Backend Degraded</span>
            )}
          </div>
        </header>

        <main className="content">{children}</main>
      </div>
    </div>
  );
}
