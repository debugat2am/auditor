import { useEffect, useState, type FormEvent } from "react";
import { apiClient } from "../api/client";
import { fieldLabel, humanLabel, humanizeText, unitLabel } from "../lib/labels";
import { formatIst } from "../lib/format";
import { reviewerBlockReason, useReviewer } from "../lib/useReviewer";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";
import { StatusPill } from "./StatusPill";
import { EvidenceLink } from "./EvidenceLink";
import type { ExtractedFieldView, EffortLedger, ExtractionCoverage, TraceabilityAudit, Walkthrough, WalkthroughStep } from "../types/auditor";

const STAGES: Array<{ title: string; kinds: WalkthroughStep["kind"][]; tone: string; hint?: string }> = [
  { title: "Sources disagree", kinds: ["CONFLICT_DETECTED"], tone: "alert", hint: "no conflicting sources were found" },
  { title: "Reviewer decides, with a reason", kinds: ["REVIEWER_DECISION", "EXCEPTION_RESOLVED"], tone: "step", hint: "a signed-in reviewer picks a source in Extraction & Evidence" },
  { title: "Numbers and checks recalculated", kinds: ["RECALCULATED"], tone: "step", hint: "runs automatically after a decision" },
  { title: "IC note and workbook regenerated", kinds: ["REGENERATED"], tone: "step", hint: "Reports & Exports → Generate pack" },
  { title: "Approval gate", kinds: ["APPROVED", "APPROVAL_GATE"], tone: "alert" },
];

function WalkStep({ s }: { s: WalkthroughStep }) {
  return (
    <div className="walk-item">
      <div className="walk-head">
        {s.kind === "APPROVAL_GATE" ? (
          <StatusPill code={s.approval_possible ? "PASS" : "BLOCKED"} label={s.approval_possible ? "Approval possible now" : "Approval blocked now"} />
        ) : s.kind === "CONFLICT_DETECTED" && s.status ? (
          <StatusPill code={s.status === "OPEN" ? "FAIL" : "RESOLVED"} label={s.status === "OPEN" ? "Still open" : "Resolved"} />
        ) : (
          <span className="stat-detail">{humanLabel(s.kind)}</span>
        )}
        {s.at && <span className="mono stat-detail">{formatIst(s.at)}</span>}
      </div>
      {s.kind !== "APPROVAL_GATE" && s.detail && <div className="stat-detail" title={s.detail}>{humanizeText(s.detail)}</div>}
      {s.candidates && s.candidates.length > 0 && (
        <ul className="walk-list">
          {s.candidates.map((c, j) => (
            <li key={j}>
              {humanLabel(String(c.doc_type ?? ""))}, page {String(c.pdf_page_index ?? "?")}: <strong className="mono">{String(c.raw_value ?? "")}</strong> {unitLabel(String(c.raw_unit ?? ""))}
            </li>
          ))}
        </ul>
      )}
      {s.kind === "REVIEWER_DECISION" && (
        <div className="stat-detail">
          By <span className="mono">{s.actor}</span>
          {s.source ? <> · source {humanizeText(s.source)}</> : null} · reason: “{s.reason}” · original value kept.
        </div>
      )}
      {s.kind === "APPROVAL_GATE" && s.blockers && s.blockers.length > 0 && (
        <ul className="walk-list">
          {s.blockers.map((b, j) => <li key={j}>{humanizeText(b)}</li>)}
        </ul>
      )}
    </div>
  );
}

const STATE_LABEL: Record<string, string> = {
  CONFLICT: "Conflict open",
  UNCITED: "Value without citation",
  PROVISIONAL: "Cited, provisional (needs reviewer)",
  MISSING: "Not found",
  NOT_APPLICABLE: "Not applicable",
};

export function ReviewQueue({ gaps, fields }: { gaps: ExtractionCoverage["gaps"]; fields: ExtractedFieldView[] }) {
  const pending = gaps.filter(g => g.state !== "NOT_APPLICABLE")
    .sort((a, b) => Number(b.severity === "CRITICAL") - Number(a.severity === "CRITICAL"));
  const excluded = gaps.length - pending.length;
  const actions: Record<string, string> = {
    MISSING: "Supply a source",
    UNCITED: "Check the citation",
    CONFLICT: "Compare the sources",
    PROVISIONAL: "Verify against a primary source",
  };
  return (
    <>
      {excluded > 0 && <p className="stat-detail">{excluded} inapplicable fields excluded from this queue.</p>}
      {pending.length > 0 && <div className="table-wrap" style={{ marginTop: 10 }}>
        <table>
          <thead>
            <tr><th>Field</th><th>Priority</th><th>State</th><th>Next step</th></tr>
          </thead>
          <tbody>
            {pending.map(g => {
              const target = fields.find(f => f.field_name === g.field && (
                g.state === "CONFLICT" ? f.val_status === "CONFLICTING" :
                g.state === "PROVISIONAL" ? f.val_status === "NEEDS_REVIEW" :
                g.state === "MISSING" ? f.val_status.startsWith("MISSING_") :
                !!f.raw_value && (!f.pdf_page_index || !f.verbatim_quote)
              ));
              return (
                <tr key={g.field}>
                  <td title={g.field}>{fieldLabel(g.field)}<div className="stat-detail">{humanLabel(g.domain)}</div></td>
                  <td><StatusPill code={g.severity} /></td>
                  <td>{STATE_LABEL[g.state] ?? g.state}</td>
                  <td>{actions[g.state]} <EvidenceLink id={target?.field_id} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>}
    </>
  );
}

/** Evidence for the judging criteria, computed from recorded data only. */
export function JudgingEvidence({ fields, dealId, readOnly, refreshKey }: { fields: ExtractedFieldView[]; dealId: string; readOnly: boolean; refreshKey: unknown }) {
  const [walk, setWalk] = useState<Walkthrough | null>(null);
  const [cov, setCov] = useState<ExtractionCoverage | null>(null);
  const [ledger, setLedger] = useState<EffortLedger | null>(null);
  const [trace, setTrace] = useState<TraceabilityAudit | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [showGaps, setShowGaps] = useState(false);

  useEffect(() => {
    setLoadErr(null);
    Promise.all([apiClient.getWalkthrough(dealId), apiClient.getExtractionCoverage(dealId), apiClient.getEffortLedger(dealId), apiClient.getTraceabilityAudit(dealId)])
      .then(([w, c, l, t]) => {
        setTrace(t);
        setWalk(w);
        setCov(c);
        setLedger(l);
      })
      .catch((e) => setLoadErr(errorText(e, "Could not load the evidence panels.")));
  }, [dealId, refreshKey]);

  if (loadErr) return <div className="banner banner-critical">{loadErr}</div>;
  if (!walk || !cov || !ledger || !trace) return <div className="card stat-detail">Loading evidence…</div>;

  return (
    <div>
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Correction walkthrough (replayed from the audit trail)</h2>
          <span className="pill pill-info">Read-only replay</span>
        </div>
        <p className="stat-detail" style={{ marginTop: 0 }}>
          Every step below is a stored record: the conflicting sources, the reviewer's decision with its reason, the
          recalculation and the live approval gate. Nothing is simulated.
        </p>
        <ol className="walkthrough">
          {STAGES.map((stage, n) => {
            const recorded = walk.steps.filter((x) => stage.kinds.includes(x.kind));
            return (
              <li key={stage.title} className={`walk-step walk-${stage.tone}${recorded.length ? "" : " walk-empty"}`}>
                <div className="walk-head">
                  <strong>{n + 1} · {stage.title}</strong>
                  {!recorded.length && <span className="stat-detail">Not recorded yet{stage.hint ? ` — ${stage.hint}` : ""}</span>}
                </div>
                {recorded.map((s, i) => <WalkStep key={i} s={s} />)}
              </li>
            );
          })}
        </ol>
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Extraction coverage (mandatory fields)</h2>
          <StatusPill code="PENDING" label="Coverage, not accuracy" />
        </div>
        <div className="grid-3" style={{ marginBottom: 10 }}>
          <div>
            <div className="stat-value tabular">{cov.raw_coverage}</div>
            <div className="stat-detail">Populated with a citation or a reviewer decision, of all mandatory fields</div>
          </div>
          <div>
            <div className="stat-value tabular">{cov.eligible_coverage}</div>
            <div className="stat-detail">Same, excluding fields recorded as not applicable</div>
          </div>
          <div>
            <div className="stat-value tabular">
              {cov.counts.MISSING + cov.counts.UNCITED + cov.counts.CONFLICT + (cov.counts.PROVISIONAL ?? 0)}
            </div>
            <div className="stat-detail">
              Gaps: {cov.counts.MISSING} not found · {cov.counts.CONFLICT} conflict · {cov.counts.UNCITED} uncited
              {(cov.counts.PROVISIONAL ?? 0) > 0 ? ` · ${cov.counts.PROVISIONAL} provisional` : ""}
            </div>
          </div>
        </div>
        <div className="stat-detail">{cov.accuracy.reason}</div>
        <button type="button" className="btn" style={{ marginTop: 10 }} onClick={() => setShowGaps((v) => !v)} aria-expanded={showGaps}>
          {showGaps ? "Hide" : "Show"} review queue ({cov.gaps.length - cov.counts.NOT_APPLICABLE})
        </button>
        {showGaps && <ReviewQueue gaps={cov.gaps} fields={fields} />}
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Independent citation re-check</h2>
          {(trace.values.FAIL ?? 0) + (trace.metrics.FAIL ?? 0) === 0 ? (
            <StatusPill code="PASS" label="No failures" />
          ) : (
            <StatusPill code="FAIL" label={`${(trace.values.FAIL ?? 0) + (trace.metrics.FAIL ?? 0)} failed`} />
          )}
        </div>
        <div className="grid-3" style={{ marginBottom: 10 }}>
          <div>
            <div className="stat-value tabular">{trace.values.PASS ?? 0}/{trace.values.total}</div>
            <div className="stat-detail">Values the IC Note can use whose quote and value were found again on the stored page (or set by a reviewer with a reason)</div>
          </div>
          <div>
            <div className="stat-value tabular">{trace.metrics.PASS ?? 0}/{trace.metrics.total}</div>
            <div className="stat-detail">Calculated metrics whose every input passed the re-check</div>
          </div>
          <div>
            <div className="stat-value tabular">{trace.failures.length}</div>
            <div className="stat-detail">Items needing attention</div>
          </div>
        </div>
        <div className="stat-detail">{trace.method}</div>
        {trace.failures.length > 0 && (
          <ul className="walk-list" style={{ marginTop: 8 }}>
            {trace.failures.map((f, i) => (
              <li key={i}>
                <strong>{f.field ? fieldLabel(f.field) : f.metric}</strong> ({humanLabel(f.period)}): {f.reason ?? humanLabel(f.status)}
              </li>
            ))}
          </ul>
        )}
      </div>

      <EffortCard dealId={dealId} readOnly={readOnly} ledger={ledger} onUpdated={setLedger} />
    </div>
  );
}

function timingText(t: EffortLedger["manual_baseline"]): string {
  if (!t) return "Not recorded";
  return `${t.method === "STOPWATCH_TIMED" ? "Stopwatch-timed" : "Self-reported estimate"} by ${t.measured_by}: ${t.scope}`;
}

function runtime(seconds: number | string | null | undefined): string {
  if (seconds == null) return "—";
  return Number(seconds) < 0.1 ? "<0.1 s" : `${Number(seconds).toFixed(1)} s`;
}

export function EffortCard({
  dealId,
  readOnly,
  ledger,
  onUpdated,
}: {
  dealId: string;
  readOnly: boolean;
  ledger: EffortLedger;
  onUpdated: (l: EffortLedger) => void;
}) {
  const reviewer = useReviewer();
  const block = reviewerBlockReason(reviewer, readOnly);
  const [minutes, setMinutes] = useState("");
  const [mode, setMode] = useState("MANUAL");
  const [method, setMethod] = useState("STOPWATCH_TIMED");
  const [scope, setScope] = useState("");
  const [notes, setNotes] = useState("");
  const [status, setStatus] = useState<InlineState>(IDLE);
  const ts = ledger.time_saved;
  const { reading, reports, measured_runs, extraction_runs, total_seconds } = ledger.automated;
  const delta = ts.available ? Number(ts.pct_saved) : 0;
  const difference = delta === 0 ? "No change" : `${Math.abs(delta)}% ${delta > 0 ? "less" : "more"} time`;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setStatus({ kind: "busy", text: "Recording timing…" });
    try {
      onUpdated(await apiClient.recordManualBaseline(dealId, { minutes, method, mode, scope, notes: notes || undefined }));
      setStatus({ kind: "ok", text: "Timing recorded in the audit trail." });
      setMinutes("");
      setNotes("");
    } catch (err) {
      setStatus({ kind: "error", text: errorText(err, "Could not record the timing.") });
    }
  };

  return (
    <div className="card">
      <div className="card-header">
        <h2 className="card-title">Time and effort ledger</h2>
        {ts.available ? (
          <StatusPill code={ts.evidence_grade === "TIMED" && delta > 0 ? "PASS" : "PENDING"} label={`${difference} · ${ts.evidence_grade === "TIMED" ? "timed" : "estimate"}`} />
        ) : (
          <StatusPill code="PENDING" label="No time-saved claim" />
        )}
      </div>
      <div className="grid-3" style={{ marginBottom: 10 }}>
        <div>
          <div className="stat-value tabular">{ledger.manual_baseline ? `${ledger.manual_baseline.minutes} min` : "—"}</div>
          <div className="stat-detail">Manual process · {timingText(ledger.manual_baseline)}</div>
        </div>
        <div>
          <div className="stat-value tabular">{ledger.tool_timing ? `${ledger.tool_timing.minutes} min` : "—"}</div>
          <div className="stat-detail">With AUditor · {timingText(ledger.tool_timing)}</div>
        </div>
        <div>
          <div className="stat-value tabular">{ledger.reviewer.actions}</div>
          <div className="stat-detail">Recorded reviewer actions · {ledger.reviewer.automated_events_excluded} automated events excluded</div>
        </div>
      </div>
      <div className="stat-detail" style={{ marginBottom: 16 }}>{ts.available ? ts.basis : ts.reason}</div>
      <h3 className="card-title">Machine time across this case</h3>
      <div className="grid-3" style={{ margin: "10px 0" }}>
        <div>
          <div className="stat-value tabular">{runtime(reading?.seconds)}</div>
          <div className="stat-detail">Document reading{reading && ` · ${reading.measured}/${reading.documents} files timed · ${reading.pages} pages (${reading.ocr_pages} OCR)`}</div>
        </div>
        <div>
          <div className="stat-value tabular">{runtime(total_seconds)}</div>
          <div className="stat-detail">Extraction · {measured_runs}/{extraction_runs} runs timed</div>
        </div>
        <div>
          <div className="stat-value tabular">{runtime(reports?.seconds)}</div>
          <div className="stat-detail">Workbook, note and exceptions{reports && ` · ${reports.measured}/${reports.exports} exports timed`}</div>
        </div>
      </div>
      <div className="stat-detail" style={{ marginBottom: 16 }}>
        Includes repeats. Excludes upload transfer, final audit files and human review. A dash means no recorded time.
      </div>

      <form onSubmit={submit} className="form-grid" aria-label="Record a timing">
        <div className="form-field">
          <label className="form-label" htmlFor="bl-mode">What was timed</label>
          <select id="bl-mode" className="select" value={mode} onChange={(e) => setMode(e.target.value)} disabled={Boolean(block)}>
            <option value="MANUAL">The manual process (without AUditor)</option>
            <option value="TOOL_ASSISTED">The same work with AUditor</option>
          </select>
        </div>
        <div className="form-field">
          <label className="form-label" htmlFor="bl-min">Minutes</label>
          <input id="bl-min" className="input" type="number" min="1" step="1" required value={minutes} onChange={(e) => setMinutes(e.target.value)} disabled={Boolean(block)} />
        </div>
        <div className="form-field">
          <label className="form-label" htmlFor="bl-method">How it was measured</label>
          <select id="bl-method" className="select" value={method} onChange={(e) => setMethod(e.target.value)} disabled={Boolean(block)}>
            <option value="STOPWATCH_TIMED">Timed with a stopwatch</option>
            <option value="SELF_REPORTED_ESTIMATE">Self-reported estimate</option>
          </select>
        </div>
        <div className="form-field">
          <label className="form-label" htmlFor="bl-scope">Scope of work (use the same wording for both timings)</label>
          <input id="bl-scope" className="input" required minLength={3} placeholder="e.g. IC note sections 1–8 from the same five documents" value={scope} onChange={(e) => setScope(e.target.value)} disabled={Boolean(block)} />
        </div>
        <div className="form-field full">
          <label className="form-label" htmlFor="bl-notes">Notes (optional)</label>
          <input id="bl-notes" className="input" value={notes} onChange={(e) => setNotes(e.target.value)} disabled={Boolean(block)} />
        </div>
        <div className="form-field full">
          <button type="submit" className="btn btn-primary" disabled={Boolean(block) || status.kind === "busy"} title={block ?? undefined}>
            Record timing
          </button>
          {block && <div className="stat-detail">{block}</div>}
          <InlineStatus state={status} />
        </div>
      </form>
    </div>
  );
}
