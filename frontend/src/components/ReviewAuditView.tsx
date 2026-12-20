import { StatusPill } from "./StatusPill";
import { JsonPayloadTable } from "./LineageTable";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";
import { actionLabel, fieldLabel, humanLabel, humanizeText } from "../lib/labels";
import { formatIst } from "../lib/format";
import { reviewerBlockReason, useReviewer } from "../lib/useReviewer";
import { Fragment, useMemo, useState, type FormEvent } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Download, History, MessageSquarePlus } from "lucide-react";
import { apiClient, apiUrl } from "../api/client";
import type {
  AuditEventSummary,
  ExceptionView,
  ExportBundleSummary,
  ExtractedFieldView,
  Phase3EvaluationSummary,
} from "../types/auditor";

interface ReviewAuditViewProps {
  readOnly: boolean;
  dealId: string;
  auditEvents: AuditEventSummary[];
  exceptions: ExceptionView[];
  fields: ExtractedFieldView[];
  phase3Summary: Phase3EvaluationSummary | null;
  exportBundle: ExportBundleSummary | null;
  onJumpToExtraction: (fieldId?: string) => void;
  onReloadAll: () => Promise<void>;
}

type AuditEventRow = AuditEventSummary & { before_json?: string | null; after_json?: string | null };

export function ReviewAuditView({
  readOnly,
  dealId,
  auditEvents,
  exceptions,
  fields,
  phase3Summary,
  exportBundle,
  onJumpToExtraction,
  onReloadAll,
}: ReviewAuditViewProps) {
  const [resolveReason, setResolveReason] = useState("");
  const [resolvingId, setResolvingId] = useState<string | null>(null);
  const [resolveStatus, setResolveStatus] = useState<InlineState>(IDLE);
  const [lastResolved, setLastResolved] = useState<string | null>(null);
  const [commentText, setCommentText] = useState("");
  const [commentStatus, setCommentStatus] = useState<InlineState>(IDLE);
  const [actionFilter, setActionFilter] = useState("ALL");
  const [showResolved, setShowResolved] = useState(false);
  const [expandedEventId, setExpandedEventId] = useState<string | null>(null);
  const reviewer = useReviewer();
  const reviewBlock = reviewerBlockReason(reviewer, readOnly);

  const fieldNameById = useMemo(() => new Map(fields.map((f) => [f.field_id, f.field_name])), [fields]);
  const openExceptions = exceptions.filter((e) => e.resolution_status === "OPEN");
  const openCritical = openExceptions.filter((e) => e.severity === "CRITICAL");
  const shownExceptions = showResolved ? exceptions : openExceptions;
  const blockingChecks = (phase3Summary?.compliance_tests ?? []).filter(
    (t) => t.status_4state === "FAIL" || (t.status_4state === "MANUAL_REVIEW" && t.lifecycle_stage === "PRE_IC")
  );
  const overrides = phase3Summary?.overrides ?? [];
  const comments = phase3Summary?.comments ?? [];

  const actionTypes = useMemo(() => Array.from(new Set(auditEvents.map((e) => e.action_type))).sort(), [auditEvents]);
  const filteredEvents = useMemo(
    () => (actionFilter === "ALL" ? auditEvents : auditEvents.filter((e) => e.action_type === actionFilter)) as AuditEventRow[],
    [auditEvents, actionFilter]
  );

  const handleResolveException = async (statusVal: "RESOLVED" | "ACKNOWLEDGED") => {
    if (readOnly || !resolvingId) return;
    if (resolveReason.trim().length < 3) {
      setResolveStatus({ kind: "error", text: "Enter a rationale (at least 3 characters)." });
      return;
    }
    if (reviewBlock) {
      setResolveStatus({ kind: "error", text: reviewBlock });
      return;
    }
    setResolveStatus({ kind: "busy", text: "Saving decision…" });
    try {
      await apiClient.resolveException(dealId, resolvingId, {
        resolution_status: statusVal,
        reason: resolveReason.trim(),
      });
      setLastResolved(`Exception ${humanLabel(statusVal).toLowerCase()} and recorded in the audit trail.`);
      setResolvingId(null);
      setResolveReason("");
      setResolveStatus(IDLE);
      await onReloadAll();
    } catch (ex) {
      setResolveStatus({ kind: "error", text: errorText(ex, "Could not update the exception.") });
    }
  };

  const handleAddComment = async (e: FormEvent) => {
    e.preventDefault();
    if (readOnly) return;
    if (commentText.trim().length < 2) {
      setCommentStatus({ kind: "error", text: "Write a note first." });
      return;
    }
    if (reviewBlock) {
      setCommentStatus({ kind: "error", text: reviewBlock });
      return;
    }
    setCommentStatus({ kind: "busy", text: "Saving note…" });
    try {
      await apiClient.addReviewComment(dealId, { target_type: "DEAL", target_id: dealId, comment_text: commentText.trim() });
      setCommentText("");
      setCommentStatus({ kind: "ok", text: "Note saved to the audit trail." });
      await onReloadAll();
    } catch (ex) {
      setCommentStatus({ kind: "error", text: errorText(ex, "Could not save the note.") });
    }
  };

  const csvArt = exportBundle?.artifacts.find((a) => a.key === "audit_trail_csv");
  const jsonArt = exportBundle?.artifacts.find((a) => a.key === "audit_trail_json");

  // A missing mandatory field can only be resolved once it has a value; until then it can be acknowledged.
  const resolving = exceptions.find((e) => e.exception_id === resolvingId);
  const resolvingField = resolving?.linked_entity_type === "FIELD" ? fields.find((f) => f.field_id === resolving.linked_entity_id) : undefined;
  const stillMissing = resolving?.category === "MISSING_MANDATORY_FIELD" && !!resolvingField
    && resolvingField.val_status.startsWith("MISSING_") && resolvingField.override_value == null;
  const resolveForm = (
    <div className="subpanel" role="group" aria-label="Resolve exception">
      <label className="form-field">
        <span className="form-label">Rationale for this decision *</span>
        <input
          className="input"
          autoFocus
          value={resolveReason}
          onChange={(e) => setResolveReason(e.target.value)}
          placeholder="What you checked and why this is acceptable"
        />
      </label>
      <div className="form-actions" style={{ justifyContent: "flex-start" }}>
        <button type="button" className="btn btn-primary btn-sm" disabled={resolveStatus.kind === "busy" || stillMissing}
          title={stillMissing ? "The field still has no value. Add a reviewer override with its source, or acknowledge the gap." : reviewBlock ?? "Mark the issue fixed"}
          onClick={() => void handleResolveException("RESOLVED")}>
          <CheckCircle2 size={13} />
          <span>Mark resolved</span>
        </button>
        <button type="button" className="btn btn-sm" disabled={resolveStatus.kind === "busy"} title={reviewBlock ?? "Accept the issue as known, with rationale"}
          onClick={() => void handleResolveException("ACKNOWLEDGED")}>
          Acknowledge
        </button>
        <button type="button" className="btn btn-sm" onClick={() => { setResolvingId(null); setResolveStatus(IDLE); }}>
          Cancel
        </button>
      </div>
      {stillMissing && <div className="reviewer-hint">This mandatory field has no value yet. Acknowledging discloses the gap; it stays an approval blocker until a value is recorded.</div>}
      {reviewBlock && resolveStatus.kind === "idle" && <div className="reviewer-hint">{reviewBlock}</div>}
      <InlineStatus state={resolveStatus} />
    </div>
  );

  return (
    <div>
      <div className="grid-3" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))" }}>
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Open exceptions</div>
          <div className="stat-value tabular">{openExceptions.length}</div>
          <div className="stat-detail">{openCritical.length} critical</div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Checks blocking approval</div>
          <div className="stat-value tabular">{blockingChecks.length}</div>
          <div className="stat-detail">
            <StatusPill code={phase3Summary?.overall_clearance_status ?? "NOT_EVALUATED"} />
          </div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Reviewer overrides</div>
          <div className="stat-value tabular">{overrides.length}</div>
          <div className="stat-detail">Original values kept in the database and exports</div>
        </div>

        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Audit events</div>
          <div className="stat-value tabular">{auditEvents.length}</div>
          <div className="stat-detail">Append-only, newest first</div>
        </div>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <div className="card-header">
          <h2 className="card-title">
            <AlertTriangle size={14} style={{ verticalAlign: "middle", marginRight: 6 }} />
            Exception queue ({openExceptions.length} open of {exceptions.length})
          </h2>
          <label className="checkbox-row" style={{ fontSize: "0.75rem" }}>
            <input type="checkbox" checked={showResolved} onChange={(e) => setShowResolved(e.target.checked)} />
            <span>Show resolved</span>
          </label>
        </div>
        {lastResolved && <InlineStatus state={{ kind: "ok", text: lastResolved }} />}

        {shownExceptions.length === 0 ? (
          <div className="banner" style={{ marginBottom: 0 }}>
            {exceptions.length === 0 ? "No exceptions recorded for this case yet." : "No open exceptions."}
          </div>
        ) : (
          <div className="table-wrap" style={{ maxHeight: 460, overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>Exception</th>
                  <th>Severity</th>
                  <th>Status</th>
                  <th>Detail</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {shownExceptions.map((e) => {
                  const fieldName = e.linked_entity_type === "FIELD" ? fieldNameById.get(e.linked_entity_id) : undefined;
                  return (
                    <Fragment key={e.exception_id}>
                      <tr className={resolvingId === e.exception_id ? "row-selected" : undefined}>
                        <td style={{ fontSize: "0.75rem" }}>
                          <strong title={e.category}>{humanLabel(e.category)}</strong>
                          {fieldName && <div>{fieldLabel(fieldName)}</div>}
                          <div className="subtle-id mono">{e.exception_id}</div>
                        </td>
                        <td><StatusPill code={e.severity} /></td>
                        <td><StatusPill code={e.resolution_status === "OPEN" ? "PENDING" : e.resolution_status} label={humanLabel(e.resolution_status)} /></td>
                        <td style={{ fontSize: "0.75rem" }} title={e.trigger_detail}>{humanizeText(e.trigger_detail)}</td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                          <div className="row-gap" style={{ justifyContent: "flex-end" }}>
                            {e.linked_entity_type === "FIELD" && (
                              <button type="button" className="btn btn-sm" onClick={() => onJumpToExtraction(e.linked_entity_id)}>
                                Inspect evidence
                              </button>
                            )}
                            {e.resolution_status === "OPEN" && !readOnly && (
                              <button
                                type="button"
                                className="btn btn-sm"
                                aria-expanded={resolvingId === e.exception_id}
                                title={reviewBlock ?? undefined}
                                onClick={() => {
                                  setResolvingId(resolvingId === e.exception_id ? null : e.exception_id);
                                  setResolveReason("");
                                  setResolveStatus(IDLE);
                                  setLastResolved(null);
                                }}
                              >
                                Resolve…
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                      {resolvingId === e.exception_id && (
                        <tr className="detail-row">
                          <td colSpan={5}>{resolveForm}</td>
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

      <div className="split-2">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Reviewer overrides ({overrides.length})</h2>
          </div>
          {overrides.length === 0 ? (
            <div className="banner" style={{ marginBottom: 0 }}>No overrides recorded.</div>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Field</th>
                    <th>Original → revised</th>
                    <th>Reviewer and rationale</th>
                  </tr>
                </thead>
                <tbody>
                  {overrides.map((o) => (
                    <tr key={o.override_id}>
                      <td><strong>{fieldLabel(o.field_name)}</strong></td>
                      <td className="mono" style={{ fontSize: "0.75rem" }}>
                        {o.original_value ?? "none"} → <strong>{o.revised_value}</strong> {o.revised_unit}
                      </td>
                      <td style={{ fontSize: "0.75rem" }}>
                        <div className="mono">{o.user_id}</div>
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
            <h2 className="card-title">Reviewer notes ({comments.length})</h2>
          </div>
          {!readOnly && (
            <form onSubmit={handleAddComment} style={{ marginBottom: 12 }}>
              <div className="row-gap">
                <input
                  className="input"
                  style={{ flex: 1 }}
                  aria-label="Reviewer note"
                  value={commentText}
                  onChange={(e) => { setCommentText(e.target.value); if (commentStatus.kind !== "busy") setCommentStatus(IDLE); }}
                  placeholder="Add a note to the audit trail"
                />
                <button type="submit" className="btn btn-primary" disabled={commentStatus.kind === "busy"} title={reviewBlock ?? undefined}>
                  <MessageSquarePlus size={14} />
                  <span>Add note</span>
                </button>
              </div>
              {reviewBlock && commentStatus.kind === "idle" && <div className="reviewer-hint">{reviewBlock}</div>}
              <InlineStatus state={commentStatus} />
            </form>
          )}
          {comments.length === 0 && <div className="stat-detail">No notes yet.</div>}
          {comments.map((c) => (
            <div key={c.comment_id} className="note">
              <div className="subtle-id">{c.user_id} · {formatIst(c.created_at)}</div>
              <div style={{ marginTop: 2 }}>{c.comment_text}</div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 8 }}>
          <div className="row-gap">
            <History size={15} />
            <h2 className="card-title">Audit trail ({filteredEvents.length} events)</h2>
          </div>
          <div className="row-gap">
            <select className="select" aria-label="Filter events" value={actionFilter} onChange={(e) => setActionFilter(e.target.value)}>
              <option value="ALL">All events ({auditEvents.length})</option>
              {actionTypes.map((a) => (
                <option key={a} value={a}>{actionLabel(a)}</option>
              ))}
            </select>
            {exportBundle?.stale_since && <span className="pill pill-warn">Downloads predate case changes</span>}
            {csvArt && (
              <a className="btn btn-sm" href={apiUrl(csvArt.download_url)} target="_blank" rel="noreferrer">
                <Download size={13} /> <span>CSV</span>
              </a>
            )}
            {jsonArt && (
              <a className="btn btn-sm" href={apiUrl(jsonArt.download_url)} target="_blank" rel="noreferrer">
                <Download size={13} /> <span>JSON</span>
              </a>
            )}
          </div>
        </div>

        <div className="table-wrap" style={{ maxHeight: 520, overflowY: "auto" }}>
          <table>
            <thead>
              <tr>
                <th>Time (IST)</th>
                <th>Event</th>
                <th>By</th>
                <th>Detail</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {filteredEvents.map((ev) => {
                const isOpen = expandedEventId === ev.event_id;
                const hasPayload = Boolean(ev.before_json || ev.after_json);
                return (
                  <Fragment key={ev.event_id}>
                    <tr>
                      <td style={{ fontSize: "0.75rem", whiteSpace: "nowrap" }}>{formatIst(ev.ts)}</td>
                      <td>
                        <strong style={{ fontSize: "0.8125rem" }}>{actionLabel(ev.action_type)}</strong>
                        <div className="subtle-id mono">{ev.action_type}</div>
                      </td>
                      <td style={{ fontSize: "0.75rem" }}>
                        <div className="mono">{ev.actor_id}</div>
                        <div className="subtle-id">{humanLabel(ev.role)} · v{ev.version_tag.replace(/^v/, "")}</div>
                      </td>
                      <td style={{ fontSize: "0.75rem" }}>
                        {ev.reason ? humanizeText(ev.reason) : "—"}
                        {ev.source_ref && <div className="subtle-id mono wrap-anywhere">{ev.source_ref}</div>}
                      </td>
                      <td style={{ textAlign: "right" }}>
                        {hasPayload && (
                          <button type="button" className="btn btn-sm" aria-expanded={isOpen} onClick={() => setExpandedEventId(isOpen ? null : ev.event_id)}>
                            {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                            <span>Details</span>
                          </button>
                        )}
                      </td>
                    </tr>
                    {isOpen && (
                      <tr className="detail-row">
                        <td colSpan={5}>
                          <div className="split-2">
                            <div>
                              <div className="form-label">Before</div>
                              <JsonPayloadTable raw={ev.before_json ?? null} />
                            </div>
                            <div>
                              <div className="form-label">After</div>
                              <JsonPayloadTable raw={ev.after_json ?? null} />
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
