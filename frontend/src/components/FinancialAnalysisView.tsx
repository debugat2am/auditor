import { FinancialHistoryCard } from "./FinancialHistoryCard";
import { LineageChain } from "./LineageChain";
import { StatusPill } from "./StatusPill";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";
import { Fragment, useState } from "react";
import { Calculator, ChevronDown, ChevronRight, RefreshCw } from "lucide-react";
import { apiClient } from "../api/client";
import { humanLabel, metricLabel } from "../lib/labels";
import { formatWithUnit } from "../lib/format";
import type { CalculatedMetricView, Phase3EvaluationSummary } from "../types/auditor";

interface FinancialAnalysisViewProps {
  readOnly: boolean;
  dealId: string;
  summary: Phase3EvaluationSummary | null;
  onReloadAll: () => Promise<void>;
}

/** A guard is the engine refusing to invent a number (missing / conflicting / non-positive input). */
function metricState(m: CalculatedMetricView): { code: string; label: string } {
  if (m.exc_status === "OK") return { code: "PASS", label: "Calculated" };
  if (m.exc_status === "SELF_RECONCILE_MISMATCH") return { code: "FAIL", label: "Mismatch" };
  if (m.exc_status === "DIFFERENT_DENOMINATOR") return { code: "MANUAL_REVIEW", label: "Different definition" };
  return { code: "MANUAL_REVIEW", label: "Guarded (N/A)" };
}

export function FinancialAnalysisView({ readOnly, dealId, summary, onReloadAll }: FinancialAnalysisViewProps) {
  const [status, setStatus] = useState<InlineState>(IDLE);
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const metrics = summary?.metrics ?? [];
  const okCount = metrics.filter((m) => m.exc_status === "OK").length;
  const mismatchCount = metrics.filter((m) => m.exc_status === "SELF_RECONCILE_MISMATCH").length;
  const guardedCount = metrics.length - okCount - mismatchCount;

  const handleRecompute = async () => {
    setStatus({ kind: "busy", text: "Recalculating…" });
    try {
      const res = await apiClient.evaluatePhase3(dealId);
      setStatus({ kind: "ok", text: `${res.metrics.length} metrics recalculated in Python Decimal (no AI involved).` });
      await onReloadAll();
    } catch (e) {
      setStatus({ kind: "error", text: errorText(e, "Recalculation failed.") });
    }
  };

  return (
    <div>
      <div className="strip" role="note">
        <span>
          Every figure is computed in Python <span className="mono">Decimal</span> (28-digit precision) and rounded only for
          display. Missing, conflicting or non-positive inputs produce <strong>N/A with a reason</strong>, never a silent zero.
        </span>
      </div>

      <div className="grid-3">
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Calculated metrics</span>
            <Calculator size={15} />
          </div>
          <div className="stat-value tabular">{metrics.length}</div>
          <div className="stat-detail">
            Calculated: <strong className="mono">{okCount}</strong> · Guarded: <strong className="mono">{guardedCount}</strong> ·
            Mismatches: <strong className="mono">{mismatchCount}</strong>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Precision</span>
          </div>
          <div className="stat-value" style={{ fontSize: "1rem" }}>
            Decimal, 28 digits
          </div>
          <div className="stat-detail">
            Rounding: half-up, at display only · AI calls in calculations:{" "}
            <strong className="mono">{summary?.llm_calls_made ?? 0}</strong>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Recalculate</span>
          </div>
          <div className="stat-detail" style={{ marginBottom: 10 }}>
            Applies the latest reviewer overrides and the active scenario. Runs automatically after every change.
          </div>
          <button
            type="button"
            className="btn"
            onClick={() => void handleRecompute()}
            disabled={readOnly || status.kind === "busy" || metrics.length === 0}
            title={metrics.length === 0 ? "Run extraction first" : undefined}
          >
            <RefreshCw size={14} />
            <span>Recalculate now</span>
          </button>
          <InlineStatus state={status} />
        </div>
      </div>

      {summary?.financial_history && <FinancialHistoryCard history={summary.financial_history} />}

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Financial and valuation metrics</h2>
          <span className="stat-detail">Open “Why this number?” for inputs, formula and source pages</span>
        </div>

        {metrics.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            No metrics yet. They are calculated automatically after cited extraction (step 03).
          </div>
        ) : (
          <div className="table-wrap">
            <table className="metrics-table">
              <thead>
                <tr>
                  <th>Metric</th>
                  <th className="num">Value</th>
                  <th>Period</th>
                  <th>Workbook cell</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {metrics.map((m) => {
                  const isOpen = expandedId === m.calc_id;
                  const st = metricState(m);
                  return (
                    <Fragment key={m.calc_id}>
                      <tr>
                        <td>
                          <strong>{metricLabel(m.metric_code)}</strong>
                          <div className="subtle-id mono">{m.metric_code}</div>
                        </td>
                        <td className="num mono">
                          <strong>{formatWithUnit(m.rounded_display_str, m.unit)}</strong>
                        </td>
                        <td>{m.period === "IPO_OFFER" ? "Offer" : humanLabel(m.period)}</td>
                        <td className="mono subtle-id">{m.excel_cell ?? "—"}</td>
                        <td>
                          <StatusPill code={st.code} label={st.label} />
                        </td>
                        <td style={{ textAlign: "right" }}>
                          <button
                            type="button"
                            className="btn btn-sm"
                            aria-expanded={isOpen}
                            onClick={() => setExpandedId(isOpen ? null : m.calc_id)}
                          >
                            {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                            <span>Why this number?</span>
                          </button>
                        </td>
                      </tr>
                      {isOpen && (
                        <tr className="detail-row">
                          <td colSpan={6}>
                            <dl className="kv">
                              <dt>Unrounded value</dt>
                              <dd className="mono wrap-anywhere">{m.unrounded_dec_str ?? "N/A (guarded)"}</dd>
                              <dt>Workbook formula</dt>
                              <dd className="mono wrap-anywhere">{m.formula}</dd>
                              {m.formula_variant && (<><dt>Basis</dt><dd>{m.formula_variant.replace(/_/g, " ").toLowerCase()}</dd></>)}
                            </dl>
                            <LineageChain dealId={dealId} calcId={m.calc_id} />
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
