import { Fragment, useState, type FormEvent } from "react";
import { ChevronDown, ChevronRight, Play, ShieldAlert, ShieldCheck } from "lucide-react";
import { apiClient } from "../api/client";
import type { Phase3EvaluationSummary } from "../types/tracenote";

interface PolicyReviewViewProps {
  dealId: string;
  summary: Phase3EvaluationSummary | null;
  onReloadAll: () => Promise<void>;
}

function outcomeBadgeClass(status: string, autoBlocked: boolean): string {
  if (status === "FAIL") return "pill pill-err";
  if (status === "PASS" && !autoBlocked) return "pill pill-dark";
  return "pill pill-warn";
}

export function PolicyReviewView({ dealId, summary, onReloadAll }: PolicyReviewViewProps) {
  const [strictVerify, setStrictVerify] = useState(false);
  const [verifyRuleId, setVerifyRuleId] = useState<string | null>(null);
  const [verifyClauseRef, setVerifyClauseRef] = useState("");
  const [verifyReason, setVerifyReason] = useState("");
  const [reviewerId, setReviewerId] = useState("reviewer_default");
  const [expandedRuleId, setExpandedRuleId] = useState<string | null>(null);
  const [noteDrafts, setNoteDrafts] = useState<Record<string, string>>({});
  const [savingNoteId, setSavingNoteId] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const handleSaveNote = async (testId: string, currentNote: string | null) => {
    const draft = noteDrafts[testId] ?? currentNote ?? "";
    setSavingNoteId(testId);
    setMsg(null);
    setErr(null);
    try {
      await apiClient.updateComplianceNote(dealId, testId, {
        reviewer_note: draft,
        reviewer_id: reviewerId.trim() || "reviewer_default",
      });
      setMsg(`Reviewer note saved for ${testId} and logged to the audit ledger.`);
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to save reviewer note.");
    } finally {
      setSavingNoteId(null);
    }
  };

  const tests = summary?.compliance_tests ?? [];
  const preIcTests = tests.filter((t) => t.lifecycle_stage === "PRE_IC");
  const postListingTests = tests.filter((t) => t.lifecycle_stage !== "PRE_IC");
  const clearance = summary?.overall_clearance_status ?? "NOT_EVALUATED";
  const blockers = summary?.clearance_blockers ?? [];

  const handleRunPolicy = async (nextStrict?: boolean) => {
    setBusy(true);
    setMsg(null);
    setErr(null);
    try {
      const flag = nextStrict ?? strictVerify;
      await apiClient.evaluatePhase3(dealId, flag);
      setMsg(
        `Deterministic Policy Engine completed (strict_clause_verification=${String(flag)}, 0 LLM calls).`
      );
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Policy evaluation failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleVerifySubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!verifyRuleId || verifyClauseRef.trim().length < 2 || verifyReason.trim().length < 3) {
      setErr("Provide an exact verified Policy clause reference and rationale (at least 3 chars).");
      return;
    }
    setBusy(true);
    setMsg(null);
    setErr(null);
    try {
      await apiClient.verifyPolicyRule(
        verifyRuleId,
        {
          verified: true,
          clause_ref: verifyClauseRef.trim(),
          reviewer_id: reviewerId.trim() || "reviewer_default",
          reason: verifyReason.trim(),
        },
        dealId
      );
      await apiClient.evaluatePhase3(dealId, strictVerify);
      setMsg(`Rule ${verifyRuleId} verified against clause '${verifyClauseRef.trim()}' and re-evaluated.`);
      setVerifyRuleId(null);
      setVerifyClauseRef("");
      setVerifyReason("");
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to verify policy clause.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="banner banner-critical">
        <ShieldAlert size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />
        <strong>Verified Rules vs. Provisional Assumptions:</strong>{" "}
        {summary?.provisional_policy_notice ??
          "All PC-01 to PC-08_10 checks evaluate deterministically from configurable rules. Any rule without Day-1 Investment Policy verification stays marked PROVISIONAL and blocks final IC clearance. TraceNote never makes or executes investment decisions."}
      </div>

      {msg && <div className="banner">{msg}</div>}
      {err && <div className="banner banner-critical">{err}</div>}

      <div className="grid-3">
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Overall IC Policy Gate</span>
            <ShieldCheck size={15} />
          </div>
          <div className="stat-value" style={{ fontSize: 15 }}>
            <span
              className={`pill ${
                clearance.startsWith("READY")
                  ? "pill-dark"
                  : clearance.includes("FAIL") || clearance.includes("BLOCKED")
                    ? "pill-err"
                    : "pill-warn"
              }`}
            >
              {clearance}
            </span>
          </div>
          <div className="stat-detail">
            Active Blockers: <strong className="mono">{blockers.length}</strong> · Provisional Rules:{" "}
            <strong className="mono">{tests.filter((t) => t.is_provisional_rule).length}</strong>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Stage A / Stage B Separation</span>
          </div>
          <div className="stat-value mono" style={{ fontSize: 16 }}>
            {preIcTests.length} Pre-IC · {postListingTests.length} Post-Listing
          </div>
          <div className="stat-detail">
            Pre-IC checks (PC-01..PC-06, PC-08_10) execute cleanly separate from Stage B stop-loss monitoring (PC-07).
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Policy Evaluation Mode</span>
          </div>
          <label className="checkbox-row" style={{ marginBottom: 10, fontSize: 12 }}>
            <input
              type="checkbox"
              checked={strictVerify}
              onChange={(e) => {
                setStrictVerify(e.target.checked);
                void handleRunPolicy(e.target.checked);
              }}
            />
            <span>Force unverified passing checks into MANUAL_REVIEW</span>
          </label>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void handleRunPolicy()}
            disabled={busy}
          >
            <Play size={14} />
            <span>{busy ? "Evaluating..." : "Run Policy Compliance Engine"}</span>
          </button>
        </div>
      </div>

      {blockers.length > 0 && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Approval Blockers Requiring Resolution ({blockers.length})</h2>
            <span className="pill pill-err">AUTO-BLOCKED</span>
          </div>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, lineHeight: 1.6 }}>
            {blockers.map((b, i) => (
              <li key={i}>{b}</li>
            ))}
          </ul>
        </div>
      )}

      {verifyRuleId && (
        <div className="card" style={{ borderColor: "#09090b" }}>
          <div className="card-header">
            <h2 className="card-title">Human Clause Verification for {verifyRuleId} (Requires Day-1 Policy Evidence)</h2>
          </div>
          <form onSubmit={handleVerifySubmit}>
            <div className="form-grid" style={{ gap: 10 }}>
              <input
                className="input mono"
                value={verifyClauseRef}
                onChange={(e) => setVerifyClauseRef(e.target.value)}
                placeholder="Exact Clause Ref & Page (e.g., Eq Policy Sec 4.2 p.6)"
                required
              />
              <input
                className="input mono"
                value={reviewerId}
                onChange={(e) => setReviewerId(e.target.value)}
                placeholder="Reviewer ID"
                required
              />
              <input
                className="input full"
                style={{ gridColumn: "1 / -1" }}
                value={verifyReason}
                onChange={(e) => setVerifyReason(e.target.value)}
                placeholder="Verification Rationale confirming exact scanned Investment Policy text *"
                required
              />
            </div>
            <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                Record Verified Clause
              </button>
              <button type="button" className="btn" onClick={() => setVerifyRuleId(null)}>
                Cancel
              </button>
            </div>
          </form>
        </div>
      )}

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Policy Compliance Matrix (Stage A Pre-IC &amp; Stage B Post-Listing)</h2>
          <span className="pill">PASS · FAIL · CONDITIONAL · MANUAL_REVIEW · BLOCKED</span>
        </div>
        {tests.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            Policy compliance has not been evaluated yet. Click <strong>Run Policy Compliance Engine</strong> above.
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Rule &amp; Stage</th>
                  <th>Rule Governance</th>
                  <th>Threshold</th>
                  <th>Actual &amp; Headroom</th>
                  <th>Status</th>
                  <th>Explanation &amp; Audit Note</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {tests.map((t) => {
                  const isOpen = expandedRuleId === t.test_id;
                  return (
                    <Fragment key={t.test_id}>
                      <tr>
                        <td>
                          <strong className="mono">{t.rule_id}</strong>
                          <div style={{ fontSize: 11, color: "#52525b" }}>{t.lifecycle_stage}</div>
                        </td>
                        <td style={{ fontSize: 12 }}>
                          <span className={`pill ${t.is_provisional_rule ? "pill-warn" : "pill-dark"}`}>
                            {t.is_provisional_rule ? "PROVISIONAL ASSUMPTION" : "VERIFIED POLICY"}
                          </span>
                          <div className="mono" style={{ marginTop: 4, fontSize: 11 }}>
                            {t.policy_clause}
                          </div>
                        </td>
                        <td className="mono" style={{ fontSize: 12 }}>
                          {t.threshold}
                        </td>
                        <td className="mono" style={{ fontSize: 12 }}>
                          <strong>{t.actual_val ?? "—"}</strong>
                          {t.headroom && <div style={{ color: "#52525b" }}>HR: {t.headroom}</div>}
                        </td>
                        <td>
                          <span className={outcomeBadgeClass(t.status_4state, t.auto_blocked_flag)}>
                            {t.status_4state}
                          </span>
                          {t.auto_blocked_flag && (
                            <div className="mono" style={{ fontSize: 10, marginTop: 3, fontWeight: 700 }}>
                              BLOCKED FOR APPROVAL
                            </div>
                          )}
                        </td>
                        <td style={{ fontSize: 12 }}>{t.explanation}</td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                          <div style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
                            <button
                              type="button"
                              className="btn"
                              onClick={() => setExpandedRuleId(isOpen ? null : t.test_id)}
                            >
                              {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                              <span>Inputs</span>
                            </button>
                            {t.is_provisional_rule && (
                              <button
                                type="button"
                                className="btn"
                                onClick={() => {
                                  setVerifyRuleId(t.rule_id);
                                  setVerifyClauseRef("");
                                  setVerifyReason("");
                                }}
                              >
                                Verify
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                      {isOpen && (
                        <tr>
                          <td colSpan={7} style={{ background: "#f8fafc", padding: 12 }}>
                            <div className="form-label" style={{ marginBottom: 6 }}>
                              Input Lineage for {t.rule_id}
                            </div>
                            <pre className="quote-box" style={{ margin: 0, maxHeight: 220, overflowY: "auto" }}>
                              {JSON.stringify(t.inputs_lineage, null, 2)}
                            </pre>
                            <div className="form-label" style={{ marginTop: 12, marginBottom: 6 }}>
                              Reviewer Note (persisted to audit ledger)
                            </div>
                            <textarea
                              className="input"
                              style={{ width: "100%", minHeight: 64, fontSize: 12 }}
                              value={noteDrafts[t.test_id] ?? t.reviewer_note ?? ""}
                              placeholder="Record reviewer rationale or follow-up for this compliance test..."
                              onChange={(e) =>
                                setNoteDrafts((prev) => ({ ...prev, [t.test_id]: e.target.value }))
                              }
                            />
                            <div style={{ marginTop: 8 }}>
                              <button
                                type="button"
                                className="btn btn-primary"
                                disabled={savingNoteId === t.test_id}
                                onClick={() => void handleSaveNote(t.test_id, t.reviewer_note)}
                              >
                                <span>{savingNoteId === t.test_id ? "Saving..." : "Save Reviewer Note"}</span>
                              </button>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
