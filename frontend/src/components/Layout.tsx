import { DisplayPanel } from "./DisplayPanel";
import { useState, useEffect, useRef, type ReactNode } from "react";
import {
  Activity, FileCheck2, Menu, ChevronRight,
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
import { Eye, EyeOff, KeyRound } from "lucide-react";
import { getReviewerToken, setReviewerToken, verifyReviewerToken } from "../api/client";
import { useReviewer } from "../lib/useReviewer";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";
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
  const reviewer = useReviewer();
  const [draft, setDraft] = useState(getReviewerToken);
  const [reveal, setReveal] = useState(false);
  const [status, setStatus] = useState<InlineState>(IDLE);

  const check = async (value: string) => {
    setReviewerToken(value);
    if (!value.trim()) {
      setStatus(IDLE);
      return;
    }
    setStatus({ kind: "busy", text: "Checking token…" });
    try {
      const id = await verifyReviewerToken();
      setStatus({ kind: "ok", text: `Signed in as ${id}` });
    } catch (err) {
      setStatus({ kind: "error", text: errorText(err, "Token check failed.") });
    }
  };

  return (
    <div className="sidebar-case reviewer-box">
      <label htmlFor="reviewer-token" className="reviewer-label">
        <KeyRound size={13} aria-hidden /> Reviewer sign-in
      </label>
      {/* type=text + CSS masking: password managers never offer to "save" this token. */}
      <input
        id="reviewer-token"
        name="auditor-reviewer-token"
        className={`input mono ${reveal ? "" : "masked"}`}
        type="text"
        autoComplete="off"
        autoCorrect="off"
        autoCapitalize="off"
        spellCheck={false}
        data-lpignore="true"
        data-1p-ignore="true"
        placeholder="Paste reviewer token"
        value={draft}
        onChange={(event) => {
          setDraft(event.target.value);
          setReviewerToken(event.target.value);
          setStatus(IDLE);
        }}
        onPaste={(event) => {
          const pasted = event.clipboardData.getData("text");
          event.preventDefault();
          setDraft(pasted.trim());
          void check(pasted);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter") void check(draft);
        }}
      />
      <div className="row-gap" style={{ marginTop: 6 }}>
        <button type="button" className="btn btn-sm" onClick={() => void check(draft)} disabled={!draft.trim()}>
          Check
        </button>
        <button type="button" className="btn btn-sm" onClick={() => setReveal(!reveal)} disabled={!draft}
          aria-pressed={reveal} aria-label={reveal ? "Hide token" : "Show token"}>
          {reveal ? <EyeOff size={13} /> : <Eye size={13} />}
        </button>
        {draft && (
          <button type="button" className="btn btn-sm" onClick={() => { setDraft(""); setReviewerToken(""); setStatus(IDLE); }}>
            Sign out
          </button>
        )}
      </div>
      {status.kind === "idle" ? (
        <div className="reviewer-hint">
          {reviewer.reviewerId ? `Signed in as ${reviewer.reviewerId}` : reviewer.hasToken ? "Token entered — press Check" : "Needed for overrides, resolutions, notes and approvals"}
        </div>
      ) : (
        <InlineStatus state={status} />
      )}
    </div>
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
  const [menuOpen, setMenuOpen] = useState(false);
  const menuButton = useRef<HTMLButtonElement>(null);
  const sidebar = useRef<HTMLElement>(null);
  useEffect(() => {
    if (menuOpen) sidebar.current?.querySelector("button")?.focus();
  }, [menuOpen]);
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

  const brand = (
    <div className="brand-title" aria-label="AUditor">
      <span className="brand-mark"><FileCheck2 size={25} strokeWidth={2.2} /></span>
      <span><b>AU</b>ditor</span>
    </div>
  );
  const current = activeView === "dashboard" ? "Dashboard" : activeView === "create" ? "New IPO case"
    : dealNavItems.find(item => item.tab === activeCaseTab)?.label;

  return (
    <div className={menuOpen ? "shell menu-open" : "shell"}>
      <a className="skip" href="#workspace">Skip to workspace</a>
      <aside className="sidebar" ref={sidebar} id="navigation" aria-label="Workspace navigation"
        onKeyDown={(event) => {
          if (event.key === "Escape" && menuOpen) {
            setMenuOpen(false);
            menuButton.current?.focus();
          }
        }}>
        <div className="brand-box">{brand}<div className="brand-sub">IPO appraisal workbench</div></div>
        <div className="nav-section-label">Portfolio</div>
        <button
          type="button"
          className={`nav-btn ${activeView === "dashboard" ? "active" : ""}`}
          onClick={() => { setMenuOpen(false); onNavigate("dashboard"); }}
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
            onClick={() => { setMenuOpen(false); onNavigate("create"); }}
          >
            <span className="nav-btn-left">
              <FilePlus2 size={15} />
              <span>New IPO Case</span>
            </span>
          </button>
        )}

        <div className="nav-section-label">
          Appraisal workflow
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
            aria-current={activeView === "detail" && activeCaseTab === item.tab ? "page" : undefined}
            disabled={!selectedCaseName}
            className={`nav-btn ${activeView === "detail" && activeCaseTab === item.tab ? "active" : ""}`}
            onClick={() => { setMenuOpen(false); onNavigate("detail", item.tab); }}
          >
            <span className="nav-btn-left">
              {item.icon}
              <span>{item.label}</span>
            </span>
            <span className="mono" style={{ fontSize: "0.625rem", opacity: 0.75 }}>
              {item.stepNum}
            </span>
          </button>
        ))}

        {!publicDemo && <ReviewerAccess />}

      </aside>
      <div className="main-area">
        <header className="topbar">
          <div className="topbar-meta">
            <button ref={menuButton} className="btn menu-button" aria-label="Toggle navigation" aria-controls="navigation"
              aria-expanded={menuOpen} onClick={() => setMenuOpen(!menuOpen)}><Menu size={18} /></button>
            {brand}
            <span className="crumb">IPO appraisal <ChevronRight size={14} /> <strong>{current}</strong></span>
          </div>
          <div className="topbar-meta">
            <span role="status" className={apiConnected && !healthError ? "connection online" : "connection"}>
              {healthError ? "Offline" : apiConnected ? "Connected" : health ? "Degraded" : "Connecting"}
            </span>
            <DisplayPanel />
          </div>
        </header>
        <main className="content" id="workspace" tabIndex={-1}>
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
