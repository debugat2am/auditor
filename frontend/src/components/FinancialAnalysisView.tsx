import { Fragment, useState } from "react";
import { Calculator, ChevronDown, ChevronRight, Play } from "lucide-react";
import { apiClient } from "../api/client";
import type { Phase3EvaluationSummary } from "../types/tracenote";

interface FinancialAnalysisViewProps {
  dealId: string;
  summary: Phase3EvaluationSummary | null;
  onReloadAll: () => Promise<void>;
}

export function FinancialAnalysisView({ dealId, summary, onReloadAll }: FinancialAnalysisViewProps) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [expandedLineageId, setExpandedLineageId] = useState<string | null>(null);

  const metrics = summary?.metrics ?? [];
  const okCount = metrics.filter((m) => m.exc_status === "OK").length;
  const guardedCount = metrics.filter((m) => m.exc_status !== "OK").length;

  const handleRecompute = async () => {
    setBusy(true);
    setMsg(null);
    setErr(null);
    try {
      const res = await apiClient.evaluatePhase3(dealId, false);
      setMsg(
        `Deterministic Python Decimal engine executed (${res.metrics.length} metrics calculated, prec=28, 0 LLM calls).`
      );
      await onReloadAll();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to run deterministic calculations.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="banner banner-critical">
        <strong>Deterministic Calculation Engine (Zero Floating-Point &amp; Zero LLM Math):</strong> All figures calculate in Python <span className="mono">Decimal(prec=28)</span> using unrounded normalized values, rounding strictly at display (<span className="mono">ROUND_HALF_UP</span>). Missing inputs, cross-basis shifts (<span className="mono">STANDALONE</span> vs. <span className="mono">CONSOLIDATED</span>), stub annualisations, and zero/negative denominators are explicitly blocked — never silently invented or coerced to zero.
      </div>

      {msg && <div className="banner">{msg}</div>}
      {err && <div className="banner banner-critical">{err}</div>}

      <div className="grid-3">
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Calculated Metrics</span>
            <Calculator size={15} />
          </div>
          <div className="stat-value tabular">{metrics.length} Metrics</div>
          <div className="stat-detail">
            OK: <strong className="mono">{okCount}</strong> · Guarded / Mismatch:{" "}
            <strong className="mono">{guardedCount}</strong>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Arithmetic Precision &amp; Parity</span>
          </div>
          <div className="stat-value mono" style={{ fontSize: 16 }}>
            Decimal(prec=28)
          </div>
          <div className="stat-detail">
            Display Rounding: <span className="mono">ROUND_HALF_UP</span> · LLM Calls:{" "}
            <strong className="mono">{summary?.llm_calls_made ?? 0}</strong>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-header">
            <span className="card-title">Recompute From Verified Inputs</span>
          </div>
          <div className="stat-detail" style={{ marginBottom: 10 }}>
            Applies all approved overrides and active scenario parameters deterministically.
          </div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void handleRecompute()}
            disabled={busy}
          >
            <Play size={14} />
            <span>{busy ? "Computing..." : "Run Decimal Calculation Engine"}</span>
          </button>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Financial, Valuation &amp; Scenario Calculations with Formula Lineage</h2>
          <span className="pill">Expand any row to verify input provenance</span>
        </div>

        {metrics.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            No calculated metrics stored yet. Run extraction in Step 03 and click <strong>Run Decimal Calculation Engine</strong>.
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Metric Code &amp; Variant</th>
                  <th>Display Value</th>
                  <th>Unrounded Decimal</th>
                  <th>Period</th>
                  <th>Excel Cell Target</th>
                  <th>Formula</th>
                  <th>Guard Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {metrics.map((m) => {
                  const isOpen = expandedLineageId === m.calc_id;
                  return (
                    <Fragment key={m.calc_id}>
                      <tr>
                        <td className="mono">
                          <strong>{m.metric_code}</strong>
                          <div style={{ fontSize: 11, color: "#52525b" }}>{m.formula_variant}</div>
                        </td>
                        <td className="mono tabular">
                          <strong>{m.rounded_display_str ?? "N/A"}</strong>{" "}
                          <span style={{ color: "#52525b" }}>{m.unit}</span>
                        </td>
                        <td className="mono" style={{ fontSize: 11 }}>
                          {m.unrounded_dec_str ?? "N/A (Blocked)"}
                        </td>
                        <td className="mono">{m.period}</td>
                        <td className="mono" style={{ fontSize: 12 }}>
                          {m.excel_cell ?? "—"}
                        </td>
                        <td className="mono" style={{ fontSize: 11 }}>
                          {m.formula}
                        </td>
                        <td>
                          <span
                            className={`pill ${
                              m.exc_status === "OK"
                                ? "pill-dark"
                                : m.exc_status === "SELF_RECONCILE_MISMATCH"
                                  ? "pill-err"
                                  : "pill-warn"
                            }`}
                          >
                            {m.exc_status}
                          </span>
                        </td>
                        <td style={{ textAlign: "right" }}>
                          <button
                            type="button"
                            className="btn"
                            onClick={() => setExpandedLineageId(isOpen ? null : m.calc_id)}
                          >
                            {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                            <span>Lineage</span>
                          </button>
                        </td>
                      </tr>
                      {isOpen && (
                        <tr>
                          <td colSpan={8} style={{ background: "#f8fafc", padding: 12 }}>
                            <div className="form-label" style={{ marginBottom: 6 }}>
                              Input Lineage for <span className="mono">{m.metric_code}</span> ({m.period})
                            </div>
                            <pre className="quote-box" style={{ margin: 0, maxHeight: 240, overflowY: "auto" }}>
                              {JSON.stringify(m.input_lineage, null, 2)}
                            </pre>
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
