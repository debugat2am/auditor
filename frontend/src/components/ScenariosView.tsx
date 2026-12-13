import { BindingConstraintsCard } from "./BindingConstraintsCard";
import { humanLabel } from "../lib/labels";
import { useState, type FormEvent } from "react";
import { CheckCircle2, GitBranch, ShieldAlert } from "lucide-react";
import { apiClient } from "../api/client";
import type { Phase3EvaluationSummary } from "../types/auditor";

interface ScenariosViewProps {
  dealId: string;
  summary: Phase3EvaluationSummary | null;
  onReloadAll: () => Promise<void>;
}

export function ScenariosView({ dealId, summary, onReloadAll }: ScenariosViewProps) {
  const [inputMode, setInputMode] = useState<"SHARES" | "LOTS" | "ALLOTMENT_CR">("ALLOTMENT_CR");
  const [qty, setQty] = useState("5.00");
  const [observedPrice, setObservedPrice] = useState("");
  const [assumedPrice, setAssumedPrice] = useState("220");
  const [postCutoffMvmt, setPostCutoffMvmt] = useState<"UNKNOWN" | "CONFIRMED_ZERO" | "QUANTIFIED">("CONFIRMED_ZERO");
  const [mvmtCr, setMvmtCr] = useState("0");
  const [author, setAuthor] = useState("analyst_demo");
  const [notes, setNotes] = useState("Appraisal bid scenario evaluation");

  const [approveReviewer, setApproveReviewer] = useState("reviewer_demo");
  const [approveReason, setApproveReason] = useState("Verified calculations, exposure headroom, and exceptions.");
  const [ackProvisional, setAckProvisional] = useState(false);

  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const scenarios = summary?.scenarios ?? [];
  const activeScenario = summary?.active_scenario ?? null;
  const hasApprovedScenario = scenarios.some((s) => s.status === "APPROVED");

  const handleCreateScenario = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    setErr(null);
    try {
      const res = await apiClient.createScenario(dealId, {
        input_mode: inputMode,
        lots_or_shares: qty,
        assumed_price_inr: assumedPrice,
        observed_price_inr: observedPrice.trim() || undefined,
        post_cutoff_mvmt: postCutoffMvmt,
        post_cutoff_mvmt_cr: postCutoffMvmt === "QUANTIFIED" ? mvmtCr : undefined,
        author,
        notes,
      });
      setMsg(
        `Scenario v${res.active_scenario?.scenario_ver ?? "?"} (${res.active_scenario?.status ?? ""}) created. Metrics and policy checks recalculated automatically.`
      );
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to create scenario.");
    } finally {
      setBusy(false);
    }
  };

  const handleApproveScenario = async (scenarioId: string) => {
    setBusy(true);
    setMsg(null);
    setErr(null);
    try {
      await apiClient.approveScenario(dealId, scenarioId, {
        reviewer_id: approveReviewer,
        role: "REVIEWER",
        reason: approveReason,
        acknowledge_provisional_rules: ackProvisional,
      });
      setMsg(`Scenario ${scenarioId} approved and logged to Audit Trail.`);
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Approval blocked by unresolved compliance or exception gates.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="banner banner-critical">
        <ShieldAlert size={13} style={{ verticalAlign: "middle", marginRight: 6 }} />
        <strong>Non-Destructive Versioning &amp; Approval Lock:</strong> Creating or updating bid parameters always writes a new scenario version (<span className="mono">v1 -&gt; v2</span>). Editing after an <span className="mono">APPROVED</span> scenario forks <span className="mono">AWAITING_ASSESSMENT</span> while keeping earlier approved snapshots immutable. Approval remains strictly blocked whenever critical exceptions, policy <span className="mono">FAIL</span>s, or unverified clauses remain open.
      </div>

      {msg && <div className="banner">{msg}</div>}
      {err && <div className="banner banner-critical">{err}</div>}

      <div className="split-2">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              {hasApprovedScenario ? "Fork New Bid Scenario Version" : "Create Appraisal Bid Scenario"}
            </h2>
            <span className="pill">{hasApprovedScenario ? "FORKS AWAITING_ASSESSMENT" : "VERSIONED"}</span>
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
                  <option value="LOTS">Bid Lots (Multiplies Lot Size)</option>
                </select>
              </div>

              <div className="form-field">
                <label className="form-label" htmlFor="sc-qty">
                  Quantity / Ticket Size *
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
                <label className="form-label" htmlFor="sc-current">Observed / current post-listing price (INR, optional)</label>
                <input id="sc-current" className="input mono" type="number" min="0" step="any"
                  value={observedPrice} onChange={(e) => setObservedPrice(e.target.value)} />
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
                  <option value="CONFIRMED_ZERO">CONFIRMED_ZERO (Reviewer Confirmed 0)</option>
                  <option value="QUANTIFIED">QUANTIFIED (Enter Incremental INR Cr)</option>
                  <option value="UNKNOWN">UNKNOWN (Blocks Exposure Checks)</option>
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
                  Scenario Notes / Hypothesis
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
                <span>{hasApprovedScenario ? "Fork Scenario & Re-Evaluate" : "Create Scenario & Re-Evaluate"}</span>
              </button>
            </div>
          </form>
        </div>

        <BindingConstraintsCard dealId={dealId} refreshKey={summary?.active_scenario?.scenario_id} />

        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Active Scenario Impact Summary</h2>
            <span className="pill">{activeScenario ? `v${activeScenario.scenario_ver} (${activeScenario.status})` : "NONE"}</span>
          </div>
          {activeScenario ? (
            <div style={{ fontSize: 13 }}>
              <div className="mono" style={{ marginBottom: 10 }}>
                Proposed Shares: <strong>{activeScenario.proposed_shares_calc}</strong> @ INR{" "}
                <strong>{activeScenario.assumed_price_inr}</strong>
                <br />
                Quantized Allotment: <strong>INR {activeScenario.proposed_allotment_cr} Cr</strong>
                <br />
                Overall Clearance Gate: <strong title={summary?.overall_clearance_status}>{humanLabel(summary?.overall_clearance_status)}</strong>
              </div>
              <div style={{ borderTop: "1px solid #e4e4e7", paddingTop: 10 }}>
                <div className="form-label" style={{ marginBottom: 6 }}>
                  Human Approval Sign-Off Controls
                </div>
                <div className="form-grid" style={{ gap: 8 }}>
                  <input
                    className="input mono"
                    placeholder="Reviewer ID"
                    value={approveReviewer}
                    onChange={(e) => setApproveReviewer(e.target.value)}
                  />
                  <input
                    className="input"
                    placeholder="Approval Rationale *"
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
                  <span>Sandbox override: acknowledge provisional Day-1 clauses during approval test</span>
                </label>
              </div>
            </div>
          ) : (
            <div className="banner" style={{ marginBottom: 0 }}>
              Create an initial bid scenario on the left to compute ticket allotment, bank holding %, group exposure headroom, and stop-loss trigger.
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Side-by-Side Scenario Comparison Matrix ({scenarios.length} Versions)</h2>
          <span className="pill">Share-Quantized Deterministic Comparison</span>
        </div>
        {scenarios.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            No scenario versions created yet.
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Ver</th>
                  <th>Input Spec</th>
                  <th>Quantized Bid Shares</th>
                  <th>Assumed Price</th>
                  <th>Allotment (INR Cr)</th>
                  <th>Observed Price</th>
                  <th>Stop-Loss Trigger</th>
                  <th>Cutoff Mvmt</th>
                  <th>Status</th>
                  <th>Notes &amp; Author</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {scenarios.map((s) => {
                  const stopLoss = s.stop_loss_trigger_inr ? Number(s.stop_loss_trigger_inr).toFixed(2) : "—";
                  return (
                    <tr key={s.scenario_id}>
                      <td className="mono">
                        <strong>v{s.scenario_ver}</strong>
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>
                        {s.input_mode}: {s.lots_or_shares}
                      </td>
                      <td className="mono tabular">{s.proposed_shares_calc ?? "—"}</td>
                      <td className="mono tabular">INR {s.assumed_price_inr ?? "—"}</td>
                      <td className="mono tabular">
                        <strong>{s.proposed_allotment_cr ?? "—"}</strong>
                      </td>
                      <td className="mono tabular">{s.observed_price_inr == null ? "—" : `INR ${s.observed_price_inr}`}</td>
                      <td className="mono tabular">INR {stopLoss}</td>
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
                          <div style={{ fontSize: 11, color: "#52525b" }}>by {s.approved_by}</div>
                        )}
                      </td>
                      <td style={{ fontSize: 12 }}>
                        <div className="mono">{s.author}</div>
                        <div style={{ color: "#52525b" }}>{s.notes ?? "—"}</div>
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
