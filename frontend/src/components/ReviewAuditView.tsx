import { Fragment, useMemo, useState, type FormEvent } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Download, History, MessageSquarePlus } from "lucide-react";
import { apiClient, apiUrl } from "../api/client";
import type {
  AuditEventSummary,
  ExceptionView,
  ExportBundleSummary,
  ExtractedFieldView,
  Phase3EvaluationSummary,
} from "../types/tracenote";

interface ReviewAuditViewProps {
  dealId: string;
  auditEvents: AuditEventSummary[];
  exceptions: ExceptionView[];
  fields: ExtractedFieldView[];
  phase3Summary: Phase3EvaluationSummary | null;
  exportBundle: ExportBundleSummary | null;
  onJumpToExtraction: (fieldId?: string) => void;
  onReloadAll: () => Promise<void>;
}

export function ReviewAuditView({
  dealId,
  auditEvents,
  exceptions,
  fields,
  phase3Summary,
  exportBundle,
  onJumpToExtraction,
  onReloadAll,
}: ReviewAuditViewProps) {
  const [reviewerId, setReviewerId] = useState("reviewer_demo");
  const [resolveReason, setResolveReason] = useState("");
  const [resolvingId, setResolvingId] = useState<string | null>(null);
  const [commentText, setCommentText] = useState("");
  const [actionFilter, setActionFilter] = useState("ALL");
  const [expandedEventId, setExpandedEventId] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const openExceptions = exceptions.filter((e) => e.resolution_status === "OPEN");
  const openNonMissing = openExceptions.filter((e) => e.category !== "MISSING_MANDATORY_FIELD");
  const missingCritical = fields.filter((f) => f.val_status === "MISSING_CRITICAL");
  const policyFailures = (phase3Summary?.compliance_tests ?? []).filter(
    (t) => t.status_4state === "FAIL" || (t.status_4state === "MANUAL_REVIEW" && t.lifecycle_stage === "PRE_IC")
  );
  const overrides = phase3Summary?.overrides ?? [];
  const comments = phase3Summary?.comments ?? [];

  const actionTypes = useMemo(
    () => Array.from(new Set(auditEvents.map((e) => e.action_type))),
    [auditEvents]
  );

  const filteredEvents = useMemo(
    () => (actionFilter === "ALL" ? auditEvents : auditEvents.filter((e) => e.action_type === actionFilter)),
    [auditEvents, actionFilter]
  );

  const handleResolveException = async (e: FormEvent, statusVal: "RESOLVED" | "ACKNOWLEDGED") => {
    e.preventDefault();
    if (!resolvingId || resolveReason.trim().length < 3) {
      setErr("Provide a rationale (at least 3 characters) before resolving or acknowledging an exception.");
      return;
    }
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      await apiClient.resolveException(dealId, resolvingId, {
        resolution_status: statusVal,
        reviewer_id: reviewerId.trim() || "reviewer_demo",
        role: "REVIEWER",
        reason: resolveReason.trim(),
      });
      setMsg(`Exception ${resolvingId} marked ${statusVal} and recorded in immutable Audit Trail.`);
      setResolvingId(null);
      setResolveReason("");
      await onReloadAll();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Failed to update exception status.");
    } finally {
      setBusy(false);
    }
  };

  const handleAddComment = async (e: FormEvent) => {
    e.preventDefault();
    if (commentText.trim().length < 2) return;
    setBusy(true);
    setErr(null);
    try {
      await apiClient.addReviewComment(dealId, {
        target_type: "DEAL",
        target_id: dealId,
        user_id: reviewerId.trim() || "reviewer_demo",
        comment_text: commentText.trim(),
      });
      setCommentText("");
      await onReloadAll();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "Failed to post comment.");
    } finally {
      setBusy(false);
    }
  };

  const csvArt = exportBundle?.artifacts.find((a) => a.key === "audit_trail_csv");
  const jsonArt = exportBundle?.artifacts.find((a) => a.key === "audit_trail_json");

  return (
    <div>
      <div className="grid-3" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Open Exceptions</div>
          <div className="stat-value tabular">{openExceptions.length}</div>
          <div className="stat-detail">
            {openNonMissing.length} non-missing · {missingCritical.length} critical missing
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Policy Failures / Blocks</div>
          <div className="stat-value tabular">{policyFailures.length}</div>
          <div className="stat-detail">
            Gate: <span className="mono">{phase3Summary?.overall_clearance_status ?? "NOT_EVALUATED"}</span>
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Reviewer Overrides</div>
          <div className="stat-value tabular">{overrides.length}</div>
          <div className="stat-detail">Originals preserved in database &amp; exports</div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Immutable Audit Events</div>
          <div className="stat-value tabular">{auditEvents.length}</div>
          <div className="stat-detail">Chronological log across all steps</div>
        </div>
      </div>

      {msg && <div className="banner" style={{ marginTop: 14 }}>{msg}</div>}
      {err && <div className="banner banner-critical" style={{ marginTop: 14 }}>{err}</div>}

      <div className="card" style={{ marginTop: 16 }}>
        <div className="card-header">
          <h2 className="card-title">
            <AlertTriangle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
            Consolidated Exception Review Queue ({openExceptions.length} Open / {exceptions.length} Total)
          </h2>
          <span className="pill">Resolutions logged with mandatory rationale</span>
        </div>

        {resolvingId && (
          <form
            onSubmit={(e) => void handleResolveException(e, "ACKNOWLEDGED")}
            style={{
              padding: 12,
              border: "1.5px solid #09090b",
              borderRadius: 6,
              background: "#f8fafc",
              marginBottom: 12,
            }}
          >
            <div className="form-label" style={{ marginBottom: 6 }}>
              Resolve / Acknowledge Exception <span className="mono">{resolvingId}</span>
            </div>
            <div className="form-grid" style={{ gap: 8 }}>
              <input
                className="input mono"
                value={reviewerId}
                onChange={(e) => setReviewerId(e.target.value)}
                placeholder="Reviewer ID"
                required
              />
              <input
                className="input"
                value={resolveReason}
                onChange={(e) => setResolveReason(e.target.value)}
                placeholder="Mandatory Reviewer Rationale *"
                required
              />
            </div>
            <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                <CheckCircle2 size={13} />
                <span>Acknowledge</span>
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={(e) => void handleResolveException(e as unknown as FormEvent, "RESOLVED")}
              >
                <span>Mark Resolved</span>
              </button>
              <button type="button" className="btn" onClick={() => setResolvingId(null)}>
                Cancel
              </button>
            </div>
          </form>
        )}

        {exceptions.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            No exceptions logged for this case yet.
          </div>
        ) : (
          <div className="table-wrap" style={{ maxHeight: 360, overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>Exception ID &amp; Category</th>
                  <th>Severity</th>
                  <th>Status</th>
                  <th>Trigger Detail</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {exceptions.map((e) => (
                  <tr key={e.exception_id}>
                    <td className="mono" style={{ fontSize: 12 }}>
                      <strong>{e.category}</strong>
                      <div style={{ color: "#52525b" }}>{e.exception_id}</div>
                    </td>
                    <td>
                      <span className={`pill ${e.severity === "CRITICAL" ? "pill-err" : "pill-warn"}`}>
                        {e.severity}
                      </span>
                    </td>
                    <td>
                      <span className={`pill ${e.resolution_status === "OPEN" ? "pill-warn" : "pill-dark"}`}>
                        {e.resolution_status}
                      </span>
                    </td>
                    <td style={{ fontSize: 12 }}>{e.trigger_detail}</td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                      {e.linked_entity_type === "FIELD" && e.resolution_status === "OPEN" && (
                        <button
                          type="button"
                          className="btn"
                          style={{ marginRight: 6 }}
                          onClick={() => onJumpToExtraction(e.linked_entity_id)}
                        >
                          Inspect Evidence
                        </button>
                      )}
                      {e.resolution_status === "OPEN" && (
                        <button
                          type="button"
                          className="btn"
                          onClick={() => {
                            setResolvingId(e.exception_id);
                            setResolveReason("");
                          }}
                        >
                          Resolve / Ack
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="split-2">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Reviewer Overrides ({overrides.length})</h2>
            <span className="pill">Original Quotes Preserved</span>
          </div>
          {overrides.length === 0 ? (
            <div className="banner" style={{ marginBottom: 0 }}>
              No manual field overrides recorded.
            </div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Field</th>
                    <th>Original -&gt; Revised</th>
                    <th>Reviewer &amp; Rationale</th>
                  </tr>
                </thead>
                <tbody>
                  {overrides.map((o) => (
                    <tr key={o.override_id}>
                      <td className="mono">
                        <strong>{o.field_name}</strong>
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>
                        {o.original_value ?? "None"} -&gt; <strong>{o.revised_value}</strong> ({o.revised_unit})
                      </td>
                      <td style={{ fontSize: 12 }}>
                        <div className="mono">
                          {o.user_id} ({o.reviewer_role})
                        </div>
                        <div>{o.reason}</div>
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
            <h2 className="card-title">Reviewer Notes ({comments.length})</h2>
          </div>
          <form onSubmit={handleAddComment} style={{ marginBottom: 12 }}>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                className="input mono"
                style={{ width: 130 }}
                value={reviewerId}
                onChange={(e) => setReviewerId(e.target.value)}
                placeholder="Reviewer ID"
              />
              <input
                className="input"
                style={{ flex: 1 }}
                value={commentText}
                onChange={(e) => setCommentText(e.target.value)}
                placeholder="Add audit-logged comment..."
              />
              <button type="submit" className="btn btn-primary" disabled={busy}>
                <MessageSquarePlus size={14} />
                <span>Log</span>
              </button>
            </div>
          </form>
          {comments.map((c) => (
            <div
              key={c.comment_id}
              style={{
                padding: "8px 10px",
                border: "1px solid #e4e4e7",
                borderRadius: 6,
                marginBottom: 6,
                fontSize: 12,
              }}
            >
              <div className="mono" style={{ fontSize: 11, color: "#52525b" }}>
                {c.user_id} · {new Date(c.created_at).toISOString()}
              </div>
              <div style={{ marginTop: 2 }}>{c.comment_text}</div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 8 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <History size={15} />
            <h2 className="card-title">Complete Immutable Audit Trail ({filteredEvents.length} Events)</h2>
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <select
              className="select"
              style={{ padding: "6px 10px" }}
              value={actionFilter}
              onChange={(e) => setActionFilter(e.target.value)}
            >
              <option value="ALL">All Actions ({auditEvents.length})</option>
              {actionTypes.map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </select>
            {csvArt && (
              <a className="btn" href={apiUrl(csvArt.download_url)} target="_blank" rel="noreferrer">
                <Download size={13} />
                <span>Audit CSV</span>
              </a>
            )}
            {jsonArt && (
              <a className="btn" href={apiUrl(jsonArt.download_url)} target="_blank" rel="noreferrer">
                <Download size={13} />
                <span>Audit JSON</span>
              </a>
            )}
          </div>
        </div>

        <div className="table-wrap" style={{ maxHeight: 460, overflowY: "auto" }}>
          <table>
            <thead>
              <tr>
                <th>Timestamp &amp; Event ID</th>
                <th>Action</th>
                <th>Actor &amp; Version</th>
                <th>Source Ref</th>
                <th>Rationale / Detail</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {filteredEvents.map((ev) => {
                const isOpen = expandedEventId === ev.event_id;
                return (
                  <Fragment key={ev.event_id}>
                    <tr>
                      <td className="mono" style={{ fontSize: 11 }}>
                        <div>{new Date(ev.ts).toISOString()}</div>
                        <div style={{ color: "#52525b" }}>{ev.event_id}</div>
                      </td>
                      <td>
                        <span className="pill pill-dark">{ev.action_type}</span>
                      </td>
                      <td className="mono" style={{ fontSize: 12 }}>
                        {ev.actor_id} ({ev.role})
                        <div style={{ color: "#52525b" }}>{ev.version_tag}</div>
                      </td>
                      <td className="mono" style={{ fontSize: 11 }}>
                        {ev.source_ref ?? "—"}
                      </td>
                      <td style={{ fontSize: 12 }}>{ev.reason ?? "—"}</td>
                      <td style={{ textAlign: "right" }}>
                        {(ev.before_json || ev.after_json) && (
                          <button
                            type="button"
                            className="btn"
                            onClick={() => setExpandedEventId(isOpen ? null : ev.event_id)}
                          >
                            {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                            <span>Payload</span>
                          </button>
                        )}
                      </td>
                    </tr>
                    {isOpen && (
                      <tr>
                        <td colSpan={6} style={{ background: "#f8fafc", padding: 10 }}>
                          <div className="split-2">
                            <div>
                              <div className="form-label">Before State</div>
                              <pre className="quote-box" style={{ margin: "4px 0 0 0" }}>
                                {ev.before_json ?? "null"}
                              </pre>
                            </div>
                            <div>
                              <div className="form-label">After State</div>
                              <pre className="quote-box" style={{ margin: "4px 0 0 0" }}>
                                {ev.after_json ?? "null"}
                              </pre>
                            </div>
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
      </div>
    </div>
  );
}
