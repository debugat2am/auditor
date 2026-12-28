import { useState } from "react";
import { apiClient } from "../api/client";
import type { ExposureConflict } from "../types/auditor";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";

interface ExposureSourceFixProps {
  dealId: string;
  conflict: ExposureConflict[];
  revision: string;
  blockReason: string | null;
  onSaved: () => Promise<void>;
}

/** Exposure files disagree, or one file gives two values for an item. No figure is used until that is settled. */
export function ExposureSourceFix({ dealId, conflict, revision, blockReason, onSaved }: ExposureSourceFixProps) {
  const columns = conflict[0]?.options ?? [];
  const files = columns.filter((f, i) => columns.findIndex((o) => o.doc_id === f.doc_id) === i);
  const [docId, setDocId] = useState("");
  const [reason, setReason] = useState("");
  const [state, setState] = useState<InlineState>(IDLE);

  const apply = async () => {
    if (blockReason) return setState({ kind: "error", text: blockReason });
    if (!docId || reason.trim().length < 3) return setState({ kind: "error", text: "Choose the file that governs and say why." });
    setState({ kind: "busy", text: "Recording the choice and re-running checks…" });
    try {
      await apiClient.chooseExposureSource(dealId, { doc_id: docId, evidence_revision: revision, reason: reason.trim() });
      await onSaved();
    } catch (err) {
      setState({ kind: "error", text: errorText(err, "Could not record the choice.") });
    }
  };

  return (
    <div className="card card-focus">
      <div className="card-header"><h2 className="card-title">{files.length > 1 ? "Exposure files disagree" : "The exposure file contradicts itself"}</h2></div>
      <p className="stat-detail">
        These figures are not used by any check, ticket size or report until {files.length > 1
          ? "a reviewer chooses the governing file. A file that gives two values for one item cannot be chosen; upload a corrected one."
          : "the file is corrected and uploaded as a replacement on the Documents page."}
      </p>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Figure</th>{columns.map((f, i) => <th key={i}>{f.file_name}</th>)}</tr></thead>
          <tbody>
            {conflict.map((c) => (
              <tr key={c.label}><td>{c.label}</td>{c.options.map((o, i) => <td key={i} className="mono">{o.value}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
      {files.length > 1 && <div className="form-grid" style={{ gap: 10, marginTop: 10 }}>
        <label className="form-field">
          <span className="form-label">Governing file *</span>
          <select className="select" value={docId} onChange={(e) => setDocId(e.target.value)}>
            <option value="">Choose a file</option>
            {files.map((f) => <option key={f.doc_id} value={f.doc_id}>{f.file_name}</option>)}
          </select>
        </label>
        <label className="form-field">
          <span className="form-label">Reason *</span>
          <input className="input" value={reason} placeholder="Why this file governs" onChange={(e) => setReason(e.target.value)} />
        </label>
      </div>}
      {files.length > 1 && <div className="form-actions">
        <button type="button" className="btn btn-primary" disabled={state.kind === "busy"} title={blockReason ?? undefined} onClick={() => void apply()}>
          Use this file
        </button>
      </div>}
      <InlineStatus state={state} />
    </div>
  );
}
