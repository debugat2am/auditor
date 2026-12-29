import { BindingConstraintsCard } from "./BindingConstraintsCard";
import { StatusPill } from "./StatusPill";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";
import { humanLabel } from "../lib/labels";
import { formatCount } from "../lib/format";
import { reviewerBlockReason, useReviewer } from "../lib/useReviewer";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { CheckCircle2, GitBranch } from "lucide-react";
import { apiClient } from "../api/client";
import type { ExtractedFieldView, Phase3EvaluationSummary } from "../types/auditor";

/** A provisional or disputed price is not a bid assumption. Keep the analyst in control. */
export function confirmedCap(fields: ExtractedFieldView[]): string {
  const caps = fields.filter(f => f.field_name === "price_band_cap");
  if (caps.length !== 1) return "";
  const cap = caps[0];
  const value = cap.val_status === "OVERRIDDEN" ? cap.override_value
    : cap.val_status === "EXTRACTED" ? cap.norm_dec : null;
  const amount = value?.trim() ?? "";
  return /^\d+(?:\.\d+)?$/.test(amount) && Number.isFinite(Number(amount)) && Number(amount) > 0 ? amount : "";
}

interface ScenariosViewProps {
  readOnly: boolean;
  dealId: string;
  summary: Phase3EvaluationSummary | null;
  /** Case preparer; recorded as the scenario author unless changed. */
  defaultAuthor?: string;
  /** Extracted (or overridden) price-band cap, used to prefill the bid price. */
  defaultPrice?: string;
  onReloadAll: () => Promise<void>;
}

export function ScenariosView({ readOnly, dealId, summary, defaultAuthor = "analyst_default", defaultPrice = "", onReloadAll }: ScenariosViewProps) {
  const [inputMode, setInputMode] = useState<"SHARES" | "LOTS" | "ALLOTMENT_CR">("ALLOTMENT_CR");
  const [qty, setQty] = useState("5.00");
  const [observedPrice, setObservedPrice] = useState("");
  const [assumedPrice, setAssumedPrice] = useState(defaultPrice);
  const priceTouched = useRef(false);
  const [postCutoffMvmt, setPostCutoffMvmt] = useState<"UNKNOWN" | "CONFIRMED_ZERO" | "QUANTIFIED">("UNKNOWN");
  const [mvmtCr, setMvmtCr] = useState("");
  const [author, setAuthor] = useState(defaultAuthor);
  const [notes, setNotes] = useState("");

  const [approveReason, setApproveReason] = useState("");
  const [createStatus, setCreateStatus] = useState<InlineState>(IDLE);
  const [approveStatus, setApproveStatus] = useState<{ id: string; state: InlineState } | null>(null);
  const reviewer = useReviewer();
  const reviewBlock = reviewerBlockReason(reviewer, readOnly);

  // Prefill the bid price with the cap once it is known, unless the analyst already typed one.
  useEffect(() => {
    if (!priceTouched.current) setAssumedPrice(defaultPrice);
  }, [defaultPrice]);

  const scenarios = summary?.scenarios ?? [];
  const activeScenario = summary?.active_scenario ?? null;
  const hasApprovedScenario = scenarios.some((s) => s.status === "APPROVED");

  const handleCreateScenario = async (e: FormEvent) => {
    e.preventDefault();
    if (readOnly) return;
    if (!assumedPrice.trim()) {
      setCreateStatus({ kind: "error", text: "Enter the assumed bid price (the price-band cap is used when it has been extracted)." });
      return;
    }
    setCreateStatus({ kind: "busy", text: "Creating scenario and recalculating…" });
    try {
      const res = await apiClient.createScenario(dealId, {
        input_mode: inputMode,
        lots_or_shares: qty,
        assumed_price_inr: assumedPrice.trim(),
        observed_price_inr: observedPrice.trim() || undefined,
        post_cutoff_mvmt: postCutoffMvmt,
        post_cutoff_mvmt_cr: postCutoffMvmt === "QUANTIFIED" ? mvmtCr : undefined,
        author: author.trim() || defaultAuthor,
        notes: notes.trim() || "Appraisal bid scenario",
      });
      setCreateStatus({
        kind: "ok",
        text: `Scenario v${res.active_scenario?.scenario_ver ?? "?"} created (${humanLabel(res.active_scenario?.status)}). Metrics and policy checks recalculated.`,
      });
      await onReloadAll();
    } catch (err) {
      setCreateStatus({ kind: "error", text: errorText(err, "Could not create the scenario.") });
    }
  };

  const handleApproveScenario = async (scenarioId: string) => {
    if (reviewBlock) {
      setApproveStatus({ id: scenarioId, state: { kind: "error", text: reviewBlock } });
      return;
    }
    if (approveReason.trim().length < 3) {
      setApproveStatus({ id: scenarioId, state: { kind: "error", text: "Enter what you checked before approving." } });
      return;
    }
    setApproveStatus({ id: scenarioId, state: { kind: "busy", text: "Re-checking every gate before approval…" } });
    try {
      await apiClient.approveScenario(dealId, scenarioId, {
        reason: approveReason.trim(),
      });
      setApproveStatus({ id: scenarioId, state: { kind: "ok", text: "Scenario approved and recorded in the audit trail." } });
      await onReloadAll();
    } catch (err) {
      setApproveStatus({ id: scenarioId, state: { kind: "error", text: errorText(err, "Approval blocked.") } });
    }
  };

  return (
    <div>
      <div className="strip" role="note">
        <span>
          Each change creates a new scenario version; earlier versions are kept. An approved scenario is never edited:
          changing it creates a new version for reassessment. Approval stays blocked while critical exceptions, failed
          checks or unverified clauses remain.
        </span>
      </div>

      <div className="split-2">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">{hasApprovedScenario ? "New version of the approved scenario" : "Bid scenario"}</h2>
          </div>
          <form onSubmit={handleCreateScenario}>
            <fieldset disabled={readOnly} className="plain-fieldset">
              <div className="form-grid">
                <div className="form-field">
                  <label className="form-label" htmlFor="sc-mode">Size the bid by</label>
                  <select
                    id="sc-mode"
                    className="select"
                    value={inputMode}
                    onChange={(e) => setInputMode(e.target.value as "SHARES" | "LOTS" | "ALLOTMENT_CR")}
                  >
                    <option value="ALLOTMENT_CR">Maximum amount (INR Cr)</option>
                    <option value="SHARES">Number of shares</option>
                    <option value="LOTS">Number of lots</option>
                  </select>
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="sc-qty">
                    {inputMode === "ALLOTMENT_CR" ? "Maximum amount (INR Cr) *" : inputMode === "SHARES" ? "Shares *" : "Lots *"}
                  </label>
                  <input id="sc-qty" className="input mono" inputMode="decimal" value={qty} onChange={(e) => setQty(e.target.value)} required />
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="sc-price">Assumed bid price (INR) *</label>
                  <input
                    id="sc-price"
                    className="input mono"
                    inputMode="decimal"
                    value={assumedPrice}
                    onChange={(e) => { priceTouched.current = true; setAssumedPrice(e.target.value); }}
                    required
                  />
                  {defaultPrice ? <span className="subtle-id">Price-band cap: INR {defaultPrice}</span>
                    : <span className="stat-detail">No confirmed cap. Enter a scenario assumption or verify the price in Extraction.</span>}
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="sc-current">Current market price after listing (optional)</label>
                  <input id="sc-current" className="input mono" type="number" min="0" step="any"
                    value={observedPrice} onChange={(e) => setObservedPrice(e.target.value)} />
                </div>

                <div className="form-field">
                  <label className="form-label" htmlFor="sc-mvmt">Exposure change since the snapshot</label>
                  <select
                    id="sc-mvmt"
                    className="select"
                    value={postCutoffMvmt}
                    onChange={(e) => setPostCutoffMvmt(e.target.value as "UNKNOWN" | "CONFIRMED_ZERO" | "QUANTIFIED")}
                  >
                    <option value="CONFIRMED_ZERO">Confirmed nil</option>
                    <option value="QUANTIFIED">Known amount (enter INR Cr)</option>
                    <option value="UNKNOWN">Not confirmed (blocks exposure checks)</option>
                  </select>
                </div>

                {postCutoffMvmt === "QUANTIFIED" && (
                  <div className="form-field">
                    <label className="form-label" htmlFor="sc-mvmt-cr">Change in exposure (INR Cr)</label>
                    <input id="sc-mvmt-cr" required placeholder="e.g. 2.5 or -1.25" className="input mono" value={mvmtCr} onChange={(e) => setMvmtCr(e.target.value)} />
                  </div>
                )}

                <div className="form-field">
                  <label className="form-label" htmlFor="sc-author">Prepared by</label>
                  <input id="sc-author" className="input mono" value={author} onChange={(e) => setAuthor(e.target.value)} />
                </div>

                <div className="form-field full">
                  <label className="form-label" htmlFor="sc-notes">Notes</label>
                  <input id="sc-notes" className="input" placeholder="Hypothesis for this bid (optional)" value={notes} onChange={(e) => setNotes(e.target.value)} />
                </div>
              </div>
              <div className="form-actions">
                <button type="submit" className="btn btn-primary" disabled={readOnly || createStatus.kind === "busy"}>
                  <GitBranch size={14} />
                  <span>{scenarios.length ? "Save as new version" : "Create scenario"}</span>
                </button>
              </div>
            </fieldset>
            <InlineStatus state={createStatus} />
          </form>
        </div>

        <BindingConstraintsCard dealId={dealId} refreshKey={summary?.active_scenario?.scenario_id} />
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Scenario versions ({scenarios.length})</h2>
          {activeScenario && <span className="stat-detail">Current: v{activeScenario.scenario_ver} · gate: {humanLabel(summary?.overall_clearance_status)}</span>}
        </div>
        {activeScenario?.quantity_issue && <div className="banner" role="alert">{activeScenario.quantity_issue}</div>}
        {scenarios.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            No scenario yet. Create one above to compute the allotment, bank holding, exposure headroom and stop-loss trigger.
          </div>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Version</th>
                    <th>Input</th>
                    <th className="num">Shares</th>
                    <th className="num">Bid price</th>
                    <th className="num">Allotment</th>
                    <th className="num">Stop-loss trigger</th>
                    <th>Exposure change</th>
                    <th>Status</th>
                    <th>Prepared by</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {scenarios.map((s) => {
                    const stopLoss = s.stop_loss_trigger_inr ? `₹${Number(s.stop_loss_trigger_inr).toFixed(2)}` : "—";
                    const isCurrent = s.scenario_id === activeScenario?.scenario_id;
                    const canApprove = isCurrent && (s.status === "ACTIVE" || s.status === "AWAITING_ASSESSMENT");
                    return (
                      <tr key={s.scenario_id}>
                        <td className="mono"><strong>v{s.scenario_ver}</strong></td>
                        <td style={{ fontSize: "0.75rem" }}>{humanLabel(s.input_mode)}: <span className="mono">{s.lots_or_shares}</span></td>
                        <td className="num mono">
                          {formatCount(s.proposed_shares_calc)}
                          {s.quantity_issue && <div className="subtle-id">Out of date</div>}
                        </td>
                        <td className="num mono">{s.assumed_price_inr ? `₹${s.assumed_price_inr}` : "—"}</td>
                        <td className="num mono"><strong>{s.proposed_allotment_cr ? `₹${Number(s.proposed_allotment_cr).toFixed(2)} Cr` : "—"}</strong></td>
                        <td className="num mono">{stopLoss}</td>
                        <td style={{ fontSize: "0.75rem" }}>
                          {humanLabel(s.post_cutoff_mvmt)}
                          {s.post_cutoff_mvmt_cr ? ` (₹${s.post_cutoff_mvmt_cr} Cr)` : ""}
                        </td>
                        <td>
                          <StatusPill code={s.status} />
                          {s.approved_by && <div className="subtle-id">by {s.approved_by}</div>}
                        </td>
                        <td style={{ fontSize: "0.75rem" }}>
                          <div className="mono">{s.author}</div>
                          {s.notes && <div className="subtle-id">{s.notes}</div>}
                        </td>
                        <td style={{ textAlign: "right", minWidth: 120 }}>
                          {canApprove && !readOnly && (
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={approveStatus?.id === s.scenario_id && approveStatus.state.kind === "busy"}
                              title={reviewBlock ?? "Approve after every gate is re-checked"}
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
            {approveStatus && <InlineStatus state={approveStatus.state} />}
            {!readOnly && activeScenario && (
              <div className="subpanel">
                <div className="form-label">Approval (reviewer only)</div>
                <input
                  className="input"
                  aria-label="Approval rationale"
                  placeholder="Approval rationale *"
                  value={approveReason}
                  onChange={(e) => setApproveReason(e.target.value)}
                />
                <div className="stat-detail" style={{ marginTop: 8 }}>
                  The reviewer is signed in. The preparer's name is typed in, so this record does not prove that two people were involved.
                </div>
                {reviewBlock && <div className="reviewer-hint">{reviewBlock}</div>}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
