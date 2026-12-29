import { StatusPill } from "./StatusPill";
import { LineageTable } from "./LineageTable";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";
import { Fragment, useEffect, useState, type FormEvent } from "react";
import { ChevronDown, ChevronRight, Download, RefreshCw, ShieldCheck } from "lucide-react";
import { apiClient, apiUrl } from "../api/client";
import { humanLabel } from "../lib/labels";
import { reviewerBlockReason, useReviewer } from "../lib/useReviewer";
import type { DocumentSummary, Phase3EvaluationSummary } from "../types/auditor";
import { AnnualLimitForm } from "./AnnualLimitForm";
import { ExposureSourceFix } from "./ExposureSourceFix";
import { SegmentFix } from "./SegmentFix";

interface PolicyReviewViewProps {
  readOnly: boolean;
  dealId: string;
  summary: Phase3EvaluationSummary | null;
  documents?: DocumentSummary[];
  onReloadAll: () => Promise<void>;
}

const BALANCE_RULES = new Set(["PC-04", "PC-05", "PC-06", "PC-08", "PC-10"]);

export function PolicyReviewView({ readOnly, dealId, summary, documents = [], onReloadAll }: PolicyReviewViewProps) {
  // Strict mode is stored on the case, so exports and approvals evaluate the same way as this view.
  const [strictVerify, setStrictVerify] = useState(summary?.strict_clause_verification ?? false);
  useEffect(() => setStrictVerify(summary?.strict_clause_verification ?? false), [summary?.strict_clause_verification]);
  const [verifyRuleId, setVerifyRuleId] = useState<string | null>(null);
  const [verifyClauseRef, setVerifyClauseRef] = useState("");
  const [verifyReason, setVerifyReason] = useState("");
  const [expandedRuleId, setExpandedRuleId] = useState<string | null>(null);
  const [runStatus, setRunStatus] = useState<InlineState>(IDLE);
  const [verifyStatus, setVerifyStatus] = useState<InlineState>(IDLE);
  const [annualOpen, setAnnualOpen] = useState(false);
  const reviewer = useReviewer();
  const reviewBlock = reviewerBlockReason(reviewer, readOnly);

  const tests = summary?.compliance_tests ?? [];
  const preIcTests = tests.filter((t) => t.lifecycle_stage === "PRE_IC");
  const postListingTests = tests.filter((t) => t.lifecycle_stage !== "PRE_IC");
  // These rules compare the bid with the bank's own balances, which no public filing holds.
  const needBalances = tests.filter((t) => BALANCE_RULES.has(t.rule_id) && t.status_4state === "MANUAL_REVIEW").map((t) => t.rule_id);
  const clearance = summary?.overall_clearance_status ?? "NOT_EVALUATED";
  const blockers = summary?.clearance_blockers ?? [];
  const provisionalCount = tests.filter((t) => t.is_provisional_rule).length;

  const handleRunPolicy = async (nextStrict?: boolean) => {
    setRunStatus({ kind: "busy", text: "Re-running policy checks…" });
    try {
      const flag = nextStrict ?? strictVerify;
      await apiClient.evaluatePhase3(dealId, nextStrict);
      setRunStatus({ kind: "ok", text: `Policy checks re-run${flag ? " in strict mode" : ""}. No AI involved.` });
      await onReloadAll();
    } catch (e) {
      setRunStatus({ kind: "error", text: errorText(e, "Policy evaluation failed.") });
    }
  };

  const handleVerifySubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (readOnly) return;
    if (!verifyRuleId || verifyClauseRef.trim().length < 2 || verifyReason.trim().length < 3) {
      setVerifyStatus({ kind: "error", text: "Enter the exact clause reference and a rationale (at least 3 characters)." });
      return;
    }
    if (reviewBlock) {
      setVerifyStatus({ kind: "error", text: reviewBlock });
      return;
    }
    setVerifyStatus({ kind: "busy", text: "Recording verification…" });
    try {
      await apiClient.verifyPolicyRule(
        verifyRuleId,
        { verified: true, clause_ref: verifyClauseRef.trim(), reason: verifyReason.trim() },
        dealId
      );
      await apiClient.evaluatePhase3(dealId);
      setVerifyStatus({ kind: "ok", text: `${verifyRuleId} verified against “${verifyClauseRef.trim()}” and re-evaluated.` });
      setVerifyRuleId(null);
      setVerifyClauseRef("");
      setVerifyReason("");
      await onReloadAll();
    } catch (err) {
      setVerifyStatus({ kind: "error", text: errorText(err, "Could not record the verification.") });
    }
  };

  return (
    <div>
      <div className="strip" role="note">
        <span>
          {summary?.provisional_policy_notice ??
            "Checks PC-01 to PC-10 run deterministically from the configured rule pack. A rule without verified policy text stays provisional and blocks IC clearance. AUditor never makes the investment decision."}
        </span>
      </div>

      <div className="grid-3">
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">IC policy gate</span>
            <ShieldCheck size={15} />
          </div>
          <div className="stat-value" style={{ fontSize: "0.9375rem" }}>
            <StatusPill code={clearance} />
          </div>
          <div className="stat-detail">
            Blocking conditions: <strong className="mono">{blockers.length}</strong> · Rules pending verification:{" "}
            <strong className="mono">{provisionalCount}</strong>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Stages</span>
          </div>
          <div className="stat-value" style={{ fontSize: "1rem" }}>
            {preIcTests.length} pre-IC · {postListingTests.length} post-listing
          </div>
          <div className="stat-detail">
            Pre-IC checks gate approval; the post-listing stop-loss (PC-07) is monitored after allotment.
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Evaluation</span>
          </div>
          <label className="checkbox-row" style={{ marginBottom: 10, fontSize: "0.75rem" }}>
            <input
              type="checkbox"
              checked={strictVerify}
              disabled={readOnly || tests.length === 0}
              onChange={(e) => {
                setStrictVerify(e.target.checked);
                void handleRunPolicy(e.target.checked);
              }}
            />
            <span>Strict mode: treat passes on unverified clauses as manual review</span>
          </label>
          <button
            type="button"
            className="btn"
            onClick={() => void handleRunPolicy()}
            disabled={readOnly || runStatus.kind === "busy" || tests.length === 0}
            title={tests.length === 0 ? "Run extraction first; checks run automatically after it" : undefined}
          >
            <RefreshCw size={14} />
            <span>Re-run policy checks</span>
          </button>
          <InlineStatus state={runStatus} />
        </div>
      </div>

      {blockers.length > 0 && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">What blocks IC approval ({blockers.length})</h2>
            <StatusPill code="BLOCKED" label="Approval blocked" />
          </div>
          <ul className="plain-list">
            {blockers.map((b, i) => (
              <li key={i}>{b}</li>
            ))}
          </ul>
        </div>
      )}

      {needBalances.length > 0 && (
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Bank figures needed for {needBalances.join(", ")}</h2>
            <a className="btn btn-sm" href={apiUrl("/api/exposure-template")} download>
              <Download size={13} />
              <span>Exposure template (Excel)</span>
            </a>
          </div>
          <p className="stat-detail" style={{ margin: 0 }}>
            These limits compare the bid with the bank's own balances. Fill in the rows you know, upload the file under Documents as an
            exposure summary and run the extraction. An empty row keeps its rule in manual review. The file is never sent to an AI service.
          </p>
        </div>
      )}

      {summary?.segment_conflict && !readOnly && (
        <SegmentFix dealId={dealId} conflict={summary.segment_conflict} blockReason={reviewBlock} onSaved={onReloadAll} />
      )}

      {summary?.exposure_conflict?.length && summary.evidence && !readOnly ? (
        <ExposureSourceFix key={summary.evidence.revision} dealId={dealId} conflict={summary.exposure_conflict}
          revision={summary.evidence.revision} blockReason={reviewBlock} onSaved={onReloadAll} />
      ) : null}

      {annualOpen && summary && !readOnly && (
        <AnnualLimitForm dealId={dealId} summary={summary} documents={documents} blockReason={reviewBlock} onSaved={onReloadAll} />
      )}

      {verifyRuleId && (
        <div className="card card-focus">
          <div className="card-header">
            <h2 className="card-title">Verify the policy clause for {verifyRuleId}</h2>
          </div>
          <form onSubmit={handleVerifySubmit}>
            <div className="form-grid" style={{ gap: 10 }}>
              <label className="form-field">
                <span className="form-label">Clause reference and page *</span>
                <input
                  className="input mono"
                  value={verifyClauseRef}
                  onChange={(e) => setVerifyClauseRef(e.target.value)}
                  placeholder="e.g. Equity policy §4.2, p.6"
                  required
                />
              </label>
              <label className="form-field full">
                <span className="form-label">Rationale *</span>
                <input
                  className="input"
                  value={verifyReason}
                  onChange={(e) => setVerifyReason(e.target.value)}
                  placeholder="What you checked in the investment policy text"
                  required
                />
              </label>
            </div>
            <div className="form-actions">
              <button type="submit" className="btn btn-primary" disabled={readOnly || verifyStatus.kind === "busy"} title={reviewBlock ?? undefined}>
                Record verification
              </button>
              <button type="button" className="btn" onClick={() => { setVerifyRuleId(null); setVerifyStatus(IDLE); }}>
                Cancel
              </button>
            </div>
            <InlineStatus state={verifyStatus} />
          </form>
        </div>
      )}

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Policy compliance matrix</h2>
        </div>
        {tests.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            Policy checks have not run for this case yet. They run automatically after cited extraction (step 03).
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Rule</th>
                  <th>Requirement</th>
                  <th>Actual</th>
                  <th>Verdict</th>
                  <th>Why</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {tests.map((t) => {
                  const isOpen = expandedRuleId === t.test_id;
                  const shownStatus = t.status_4state === "PASS" && t.auto_blocked_flag ? "MANUAL_REVIEW" : t.status_4state;
                  return (
                    <Fragment key={t.test_id}>
                      <tr>
                        <td>
                          <strong className="mono">{t.rule_id}</strong>
                          <div className="subtle-id">{humanLabel(t.lifecycle_stage)}</div>
                          <div className="subtle-id">{t.is_provisional_rule ? "Clause pending verification" : `Verified · ${t.policy_clause}`}</div>
                        </td>
                        <td style={{ fontSize: "0.75rem" }}>
                          {t.rule_name && <div><strong>{t.rule_name}</strong></div>}
                          <span className="mono">{t.threshold}</span>
                        </td>
                        <td className="mono" style={{ fontSize: "0.75rem" }}>
                          <strong>{t.actual_val ?? "—"}</strong>
                          {t.headroom && <div className="subtle-id">Headroom: {t.headroom}</div>}
                        </td>
                        <td>
                          <StatusPill code={shownStatus} />
                          {t.auto_blocked_flag && <div className="subtle-id">Blocks approval</div>}
                        </td>
                        <td style={{ fontSize: "0.75rem" }}>{t.explanation}</td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                          <div className="row-gap" style={{ justifyContent: "flex-end" }}>
                            <button
                              type="button"
                              className="btn btn-sm"
                              aria-expanded={isOpen}
                              onClick={() => setExpandedRuleId(isOpen ? null : t.test_id)}
                            >
                              {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                              <span>Inputs</span>
                            </button>
                            {t.rule_id === "PC-09" && !readOnly && (
                              <button type="button" className="btn btn-sm" aria-expanded={annualOpen}
                                title={reviewBlock ?? "Record the approved limit and the amount used, with pages"}
                                onClick={() => setAnnualOpen(!annualOpen)}>
                                Annual evidence
                              </button>
                            )}
                            {t.is_provisional_rule && t.rule_id !== "PC-09" && !t.policy_clause.startsWith("vii,") && !readOnly && (
                              <button
                                type="button"
                                className="btn btn-sm"
                                title={reviewBlock ?? "Record the verified policy clause for this rule"}
                                onClick={() => {
                                  setVerifyRuleId(t.rule_id);
                                  setVerifyClauseRef("");
                                  setVerifyReason("");
                                  setVerifyStatus(IDLE);
                                }}
                              >
                                Verify clause
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                      {isOpen && (
                        <tr className="detail-row">
                          <td colSpan={6}>
                            <div className="form-label" style={{ marginBottom: 6 }}>
                              Inputs used for {t.rule_id}
                            </div>
                            <LineageTable data={t.inputs_lineage} />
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
