import { useState, type FormEvent } from "react";
import {
  AlertTriangle,
  Calculator,
  CheckCircle2,
  GitBranch,
  MessageSquarePlus,
  Play,
  ShieldCheck,
} from "lucide-react";
import { apiClient } from "../api/client";
import type { Phase3EvaluationSummary } from "../types/auditor";

interface Phase3PanelProps {
  dealId: string;
  summary: Phase3EvaluationSummary | null;
  onReloadAll: () => Promise<void>;
}

export function Phase3Panel({ dealId, summary, onReloadAll }: Phase3PanelProps) {
  const [strictVerify, setStrictVerify] = useState(false);
  const [inputMode, setInputMode] = useState<"SHARES" | "LOTS" | "ALLOTMENT_CR">("ALLOTMENT_CR");
  const [qty, setQty] = useState("10.00");
  const [currentPrice, setCurrentPrice] = useState("");
  const [assumedPrice, setAssumedPrice] = useState("220");
  const [postCutoffMvmt, setPostCutoffMvmt] = useState<"UNKNOWN" | "CONFIRMED_ZERO" | "QUANTIFIED">("CONFIRMED_ZERO");
  const [mvmtCr, setMvmtCr] = useState("0");
  const [author, setAuthor] = useState("analyst_default");
  const [notes, setNotes] = useState("Initial bid scenario");

  const [approveReviewer, setApproveReviewer] = useState("reviewer_default");
  const [approveReason, setApproveReason] = useState("Reviewed math, exceptions, and headroom limits.");
  const [ackProvisional, setAckProvisional] = useState(false);

  const [verifyRuleId, setVerifyRuleId] = useState<string | null>(null);
  const [verifyClauseRef, setVerifyClauseRef] = useState("Clause 4.1 (Investment Policy)");
  const [verifyReason, setVerifyReason] = useState("Verified wording against Day-1 policy document.");

  const [commentText, setCommentText] = useState("");
  const [commentAuthor, setCommentAuthor] = useState("reviewer_default");

  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const runEval = async (overrideStrict?: boolean) => {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const nextStrict = overrideStrict ?? strictVerify;
      await apiClient.evaluatePhase3(dealId, nextStrict);
      setMsg(
        `Deterministic Python Decimal evaluation completed (0 LLM calls, strict_clause_verification=${String(nextStrict)}).`
      );
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Evaluation failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateScenario = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const res = await apiClient.createScenario(dealId, {
        input_mode: inputMode,
        lots_or_shares: qty,
        assumed_price_inr: assumedPrice,
        current_price_inr: currentPrice.trim() || undefined,
        post_cutoff_mvmt: postCutoffMvmt,
        post_cutoff_mvmt_cr: postCutoffMvmt === "QUANTIFIED" ? mvmtCr : undefined,
        author,
        notes,
      });
      setMsg(
        `Scenario v${res.active_scenario?.scenario_ver ?? "?"} (${res.active_scenario?.status ?? ""}) created cleanly; metrics and policy checks recalculated.`
      );
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Scenario creation failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleApproveScenario = async (scenarioId: string) => {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      await apiClient.approveScenario(dealId, scenarioId, {
        reviewer_id: approveReviewer,
        role: "REVIEWER",
        reason: approveReason,
        acknowledge_provisional_rules: ackProvisional,
      });
      setMsg(`Scenario ${scenarioId} approved and locked in audit ledger.`);
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Scenario approval blocked.");
    } finally {
      setBusy(false);
    }
  };

  const handleVerifyRuleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!verifyRuleId) return;
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      await apiClient.verifyPolicyRule(
        verifyRuleId,
        {
          verified: true,
          clause_ref: verifyClauseRef,
          reviewer_id: approveReviewer,
          reason: verifyReason,
        },
        dealId
      );
      await apiClient.evaluatePhase3(dealId, strictVerify);
      setMsg(`Policy rule ${verifyRuleId} verified against '${verifyClauseRef}' and re-evaluated.`);
      setVerifyRuleId(null);
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to verify policy rule.");
    } finally {
      setBusy(false);
    }
  };

  const handleAddComment = async (e: FormEvent) => {
    e.preventDefault();
    if (!commentText.trim()) return;
    setBusy(true);
    setErr(null);
    try {
      await apiClient.addReviewComment(dealId, {
        target_type: "DEAL",
        target_id: dealId,
        user_id: commentAuthor,
        comment_text: commentText.trim(),
      });
      setCommentText("");
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to add review comment.");
    } finally {
      setBusy(false);
    }
  };

  const hasApprovedScenario = summary?.scenarios.some((s) => s.status === "APPROVED") ?? false;

  return (
    <div>
      <div className="banner">
        <strong>Provisional Policy &amp; Deterministic Math Guardrail:</strong>{" "}
        {summary?.provisional_policy_notice ??
          "All financial math executes in Python Decimal (prec=28, 0 LLM calls). Policy clauses marked PROVISIONAL await Day-1 Investment Policy verification."}
      </div>

      {msg && (
        <div className="banner" style={{ borderColor: "#0f172a", color: "#0f172a" }}>
          {msg}
        </div>
      )}
      {err && (
        <div className="banner" style={{ borderColor: "#991b1b", color: "#991b1b" }}>
          {err}
        </div>
      )}

      <div className="grid-3">
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">IC Clearance Gate</span>
            <ShieldCheck size={15} />
          </div>
          <div className="stat-value" style={{ fontSize: 16 }}>
            <span
              className={`pill ${
                summary?.overall_clearance_status.startsWith("READY")
                  ? "pill-dark"
                  : summary?.overall_clearance_status.includes("FAIL")
                    ? "pill-err"
                    : "pill-warn"
              }`}
            >
              {summary?.overall_clearance_status ?? "NOT_EVALUATED"}
            </span>
          </div>
          <div className="stat-detail">
            LLM Calls Used: <strong className="mono">{summary?.llm_calls_made ?? 0}</strong> · Blockers:{" "}
            <strong className="mono">{summary?.clearance_blockers.length ?? 0}</strong>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Active Bid Scenario</span>
            <GitBranch size={15} />
          </div>
          <div className="stat-value mono" style={{ fontSize: 16 }}>
            {summary?.active_scenario
              ? `v${summary.active_scenario.scenario_ver} · ${summary.active_scenario.status}`
              : "No Bid Scenario"}
          </div>
          <div className="stat-detail">
            {summary?.active_scenario ? (
              <>
                Proposed: <strong className="mono">₹{summary.active_scenario.proposed_allotment_cr} Cr</strong> (
                <span className="mono">{summary.active_scenario.proposed_shares_calc}</span> shares @ ₹
                {summary.active_scenario.assumed_price_inr})
              </>
            ) : (
              "Create a bid scenario below to test PC-05, PC-06, PC-07, and PC-08..10."
            )}
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Run Deterministic Re-Evaluation</span>
            <Calculator size={15} />
          </div>
          <label className="checkbox-row" style={{ marginBottom: 10 }}>
            <input
              type="checkbox"
              checked={strictVerify}
              onChange={(e) => {
                setStrictVerify(e.target.checked);
                void runEval(e.target.checked);
              }}
            />
            <span>Hold unverified passing rules in MANUAL_REVIEW</span>
          </label>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void runEval()}
            disabled={busy}
          >
            <Play size={14} />
            <span>Recompute Metrics &amp; Policy Gates</span>
          </button>
        </div>
      </div>

      {summary && summary.clearance_blockers.length > 0 && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              <AlertTriangle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
              Active IC Clearance Blockers ({summary.clearance_blockers.length})
            </h2>
          </div>
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, lineHeight: 1.6 }}>
            {summary.clearance_blockers.map((b, i) => (
              <li key={i}>{b}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="split-2">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              {hasApprovedScenario
                ? "Fork New Scenario Version (Preserves Approved History)"
                : "Create Investment Bid Scenario"}
            </h2>
            <span className="pill">{hasApprovedScenario ? "AWAITING_ASSESSMENT ON FORK" : "v1 / ACTIVE"}</span>
          </div>
          <form onSubmit={handleCreateScenario}>
            <div className="form-grid">
              <div className="form-field">
                <label className="form-label" htmlFor="sc-mode">
                  Bid Input Mode
                </label>
                <select
                  id="sc-mode"
                  className="select"
                  value={inputMode}
                  onChange={(e) => setInputMode(e.target.value as "SHARES" | "LOTS" | "ALLOTMENT_CR")}
                >
                  <option value="ALLOTMENT_CR">Proposed Allotment (INR Crore)</option>
                  <option value="SHARES">Exact Bid Shares</option>
                  <option value="LOTS">Bid Lots (multiplies Lot Size)</option>
                </select>
              </div>

              <div className="form-field">
                <label className="form-label" htmlFor="sc-qty">
                  Quantity / Amount *
                </label>
                <input
                  id="sc-qty"
                  className="input mono"
                  value={qty}
                  onChange={(e) => setQty(e.target.value)}
                  required
                />
              </div>

              <div className="form-field">
                <label className="form-label" htmlFor="sc-price">
                  Assumed Bid Price (INR) *
                </label>
                <input
                  id="sc-price"
                  className="input mono"
                  value={assumedPrice}
                  onChange={(e) => setAssumedPrice(e.target.value)}
                  required
                />
              </div>

              <div className="form-field">
                <label className="form-label" htmlFor="sc-current">Current post-listing price (INR, optional)</label>
                <input id="sc-current" className="input mono" type="number" min="0" step="any"
                  value={currentPrice} onChange={(e) => setCurrentPrice(e.target.value)} />
              </div>

              <div className="form-field">
                <label className="form-label" htmlFor="sc-mvmt">
                  Post-Cutoff Exposure Movement
                </label>
                <select
                  id="sc-mvmt"
                  className="select"
                  value={postCutoffMvmt}
                  onChange={(e) =>
                    setPostCutoffMvmt(e.target.value as "UNKNOWN" | "CONFIRMED_ZERO" | "QUANTIFIED")
                  }
                >
                  <option value="CONFIRMED_ZERO">CONFIRMED_ZERO (Reviewer Confirmed ₹0)</option>
                  <option value="QUANTIFIED">QUANTIFIED (Specify Incremental ₹ Cr)</option>
                  <option value="UNKNOWN">UNKNOWN (Holds Exposure Checks)</option>
                </select>
              </div>

              {postCutoffMvmt === "QUANTIFIED" && (
                <div className="form-field">
                  <label className="form-label" htmlFor="sc-mvmt-cr">
                    Incremental Movement (INR Cr)
                  </label>
                  <input
                    id="sc-mvmt-cr"
                    className="input mono"
                    value={mvmtCr}
                    onChange={(e) => setMvmtCr(e.target.value)}
                  />
                </div>
              )}

              <div className="form-field">
                <label className="form-label" htmlFor="sc-author">
                  Scenario Author
                </label>
                <input
                  id="sc-author"
                  className="input mono"
                  value={author}
                  onChange={(e) => setAuthor(e.target.value)}
                />
              </div>

              <div className="form-field full">
                <label className="form-label" htmlFor="sc-notes">
                  Scenario Rationale / Notes
                </label>
                <input
                  id="sc-notes"
                  className="input"
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                />
              </div>
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 14 }}>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                <GitBranch size={14} />
                <span>{hasApprovedScenario ? "Fork Scenario (New Version)" : "Create & Evaluate Scenario"}</span>
              </button>
            </div>
          </form>
        </div>

        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Scenario Version History ({summary?.scenarios.length ?? 0})</h2>
          </div>
          {!summary || summary.scenarios.length === 0 ? (
            <div className="banner" style={{ marginBottom: 0 }}>
              No bid scenarios created yet.
            </div>
          ) : (
            <div>
              <div style={{ marginBottom: 12, padding: 10, border: "1px solid #e2e8f0", borderRadius: 6 }}>
                <div className="form-grid" style={{ gap: 8 }}>
                  <input
                    className="input mono"
                    placeholder="Reviewer ID"
                    value={approveReviewer}
                    onChange={(e) => setApproveReviewer(e.target.value)}
                  />
                  <input
                    className="input"
                    placeholder="Approval Reason"
                    value={approveReason}
                    onChange={(e) => setApproveReason(e.target.value)}
                  />
                </div>
                <label className="checkbox-row" style={{ marginTop: 8, fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={ackProvisional}
                    onChange={(e) => setAckProvisional(e.target.checked)}
                  />
                  <span>Acknowledge provisional Day-1 clauses during sandbox approval</span>
                </label>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Ver</th>
                      <th>Ticket &amp; Shares</th>
                      <th>Cutoff Mvmt</th>
                      <th>Status</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {summary.scenarios.map((s) => (
                      <tr key={s.scenario_id}>
                        <td className="mono">
                          <strong>v{s.scenario_ver}</strong>
                        </td>
                        <td className="mono" style={{ fontSize: 12 }}>
                          ₹{s.proposed_allotment_cr} Cr
                          <div>
                            {s.proposed_shares_calc} sh @ ₹{s.assumed_price_inr}
                          </div>
                        </td>
                        <td className="mono" style={{ fontSize: 12 }}>
                          {s.post_cutoff_mvmt}
                          {s.post_cutoff_mvmt_cr ? ` (${s.post_cutoff_mvmt_cr} Cr)` : ""}
                        </td>
                        <td>
                          <span
                            className={`pill ${
                              s.status === "APPROVED"
                                ? "pill-dark"
                                : s.status === "AWAITING_ASSESSMENT"
                                  ? "pill-warn"
                                  : ""
                            }`}
                          >
                            {s.status}
                          </span>
                          {s.approved_by && (
                            <div style={{ fontSize: 11, color: "#64748b" }}>by {s.approved_by}</div>
                          )}
                        </td>
                        <td style={{ textAlign: "right" }}>
                          {(s.status === "ACTIVE" || s.status === "AWAITING_ASSESSMENT") && (
                            <button
                              type="button"
                              className="btn btn-primary"
                              disabled={busy}
                              onClick={() => void handleApproveScenario(s.scenario_id)}
                            >
                              <CheckCircle2 size={13} />
                              <span>Approve</span>
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            Policy Compliance Matrix (PC-01 to PC-10 · Pre-IC vs. Post-Listing)
          </h2>
          <span className="pill pill-warn">Configurable Provisional YAML Pack</span>
        </div>

        {verifyRuleId && (
          <form
            onSubmit={handleVerifyRuleSubmit}
            style={{
              border: "1px solid #0f172a",
              borderRadius: 6,
              padding: 12,
              marginBottom: 12,
              background: "#f8fafc",
            }}
          >
            <div className="form-label" style={{ marginBottom: 8 }}>
              Day-1 Policy Clause Verification for <strong>{verifyRuleId}</strong>
            </div>
            <div className="form-grid" style={{ gap: 10 }}>
              <input
                className="input mono"
                value={verifyClauseRef}
                onChange={(e) => setVerifyClauseRef(e.target.value)}
                placeholder="Exact Policy Clause Ref"
                required
              />
              <input
                className="input"
                value={verifyReason}
                onChange={(e) => setVerifyReason(e.target.value)}
                placeholder="Verification Rationale"
                required
              />
            </div>
            <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                Confirm Clause Verified
              </button>
              <button type="button" className="btn" onClick={() => setVerifyRuleId(null)}>
                Cancel
              </button>
            </div>
          </form>
        )}

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Check &amp; Stage</th>
                <th>Clause Governance</th>
                <th>Threshold</th>
                <th>Actual &amp; Headroom</th>
                <th>Outcome</th>
                <th>Traceable Explanation</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {(summary?.compliance_tests ?? []).map((t) => (
                <tr key={t.test_id}>
                  <td>
                    <strong className="mono">{t.rule_id}</strong>
                    <div style={{ fontSize: 11, color: "#64748b" }}>{t.lifecycle_stage}</div>
                  </td>
                  <td style={{ fontSize: 12 }}>
                    <span className={`pill ${t.is_provisional_rule ? "pill-warn" : "pill-dark"}`}>
                      {t.is_provisional_rule ? "PROVISIONAL" : "VERIFIED"}
                    </span>
                    <div className="mono" style={{ marginTop: 4 }}>
                      {t.policy_clause}
                    </div>
                  </td>
                  <td className="mono" style={{ fontSize: 12 }}>
                    {t.threshold}
                  </td>
                  <td className="mono" style={{ fontSize: 12 }}>
                    <strong>{t.actual_val ?? "—"}</strong>
                    {t.headroom && <div style={{ color: "#475569" }}>HR: {t.headroom}</div>}
                  </td>
                  <td>
                    <span
                      className={`pill ${
                        t.status_4state === "PASS"
                          ? "pill-dark"
                          : t.status_4state === "FAIL"
                            ? "pill-err"
                            : "pill-warn"
                      }`}
                    >
                      {t.status_4state}
                    </span>
                  </td>
                  <td style={{ fontSize: 12 }}>{t.explanation}</td>
                  <td>
                    {t.is_provisional_rule && (
                      <button
                        type="button"
                        className="btn"
                        onClick={() => setVerifyRuleId(t.rule_id)}
                      >
                        Verify
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            Deterministic Python Decimal Metrics ({summary?.metrics.length ?? 0})
          </h2>
          <span className="pill">Precision = 28 · ROUND_HALF_UP Display</span>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Metric Code</th>
                <th>Display Value</th>
                <th>Unrounded Decimal</th>
                <th>Period</th>
                <th>Excel Cell Target</th>
                <th>Formula &amp; Guards</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {(summary?.metrics ?? []).map((m) => (
                <tr key={m.calc_id}>
                  <td className="mono">
                    <strong>{m.metric_code}</strong>
                    <div style={{ fontSize: 11, color: "#64748b" }}>{m.formula_variant}</div>
                  </td>
                  <td className="mono tabular">
                    <strong>{m.rounded_display_str ?? "—"}</strong>{" "}
                    <span style={{ color: "#64748b" }}>{m.unit}</span>
                  </td>
                  <td className="mono" style={{ fontSize: 11 }}>
                    {m.unrounded_dec_str ?? "—"}
                  </td>
                  <td className="mono">{m.period}</td>
                  <td className="mono" style={{ fontSize: 12 }}>
                    {m.excel_cell ?? "—"}
                  </td>
                  <td className="mono" style={{ fontSize: 11 }}>
                    {m.formula}
                  </td>
                  <td>
                    <span className={`pill ${m.exc_status === "OK" ? "pill-dark" : "pill-warn"}`}>
                      {m.exc_status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="split-2">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              Reviewer Overrides History ({summary?.overrides.length ?? 0})
            </h2>
            <span className="pill">Originals Preserved Untouched</span>
          </div>
          {!summary || summary.overrides.length === 0 ? (
            <div className="banner" style={{ marginBottom: 0 }}>
              No field overrides submitted yet. Select any field in the Extraction &amp; Citations tab to override or resolve conflicts with mandatory rationale.
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Field</th>
                    <th>Original → Revised</th>
                    <th>Reviewer</th>
                    <th>Rationale &amp; Source</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.overrides.map((o) => (
                    <tr key={o.override_id}>
                      <td className="mono">
                        <strong>{o.field_name}</strong>
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>
                        {o.original_value ?? "None"} → <strong>{o.revised_value}</strong> ({o.revised_unit})
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>
                        {o.user_id} ({o.reviewer_role})
                      </td>
                      <td style={{ fontSize: 12 }}>
                        {o.reason}
                        <div className="mono" style={{ fontSize: 11, color: "#64748b" }}>
                          {o.selected_src}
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
            <h2 className="card-title">Reviewer Notes &amp; Comments ({summary?.comments.length ?? 0})</h2>
          </div>
          <form onSubmit={handleAddComment} style={{ marginBottom: 12 }}>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                className="input mono"
                style={{ width: 140 }}
                value={commentAuthor}
                onChange={(e) => setCommentAuthor(e.target.value)}
                placeholder="Reviewer ID"
              />
              <input
                className="input"
                style={{ flex: 1 }}
                value={commentText}
                onChange={(e) => setCommentText(e.target.value)}
                placeholder="Add audit-logged review comment on this deal..."
              />
              <button type="submit" className="btn btn-primary" disabled={busy}>
                <MessageSquarePlus size={14} />
                <span>Log</span>
              </button>
            </div>
          </form>
          <div style={{ fontSize: 12 }}>
            {(summary?.comments ?? []).map((c) => (
              <div
                key={c.comment_id}
                style={{
                  padding: "8px 10px",
                  border: "1px solid #e2e8f0",
                  borderRadius: 6,
                  marginBottom: 6,
                }}
              >
                <div className="mono" style={{ fontSize: 11, color: "#64748b" }}>
                  {c.user_id} · {new Date(c.created_at).toISOString()}
                </div>
                <div style={{ marginTop: 2 }}>{c.comment_text}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
