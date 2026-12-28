import { useEffect, useState } from "react";
import { apiClient } from "../api/client";
import { reviewerBlockReason, useReviewer } from "../lib/useReviewer";
import type { KeyRisksDraft } from "../types/auditor";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";

export function KeyRisksCard({ dealId, readOnly, onDecided }: { dealId: string; readOnly: boolean; onDecided?: () => Promise<void> }) {
  const [draft, setDraft] = useState<KeyRisksDraft | null>(null);
  const [reason, setReason] = useState("");
  const [state, setState] = useState<InlineState>(IDLE);
  const block = reviewerBlockReason(useReviewer(), readOnly);
  useEffect(() => {
    apiClient.getKeyRisks(dealId).then(setDraft, () => setState({ kind: "error", text: "Could not load the Key risks draft." }));
  }, [dealId]);

  const run = async (busy: string, call: () => Promise<KeyRisksDraft>, done: string) => {
    setState({ kind: "busy", text: busy });
    try {
      setDraft(await call());
      setReason("");
      setState({ kind: "ok", text: done });
    } catch (e) {
      setState({ kind: "error", text: errorText(e, "That did not work.") });
    }
  };
  const decide = async (accept: boolean) => {
    if (block) return setState({ kind: "error", text: block });
    if (!draft || reason.trim().length < 3) return setState({ kind: "error", text: "Enter what you checked." });
    await run("Recording your decision…", () => apiClient.decideKeyRisks(dealId, draft.draft_id, { accept, reason: reason.trim() }),
      accept ? "Accepted. The next pack will include it." : "Rejected. It will not be exported.");
    await onDecided?.();
  };

  return (
    <div className="card">
      <div className="card-header">
        <h2 className="card-title">Key risks paragraph</h2>
        {!readOnly && (
          <button type="button" className="btn btn-sm" disabled={state.kind === "busy"}
            onClick={() => void run("Drafting from cited excerpts…", () => apiClient.draftKeyRisks(dealId), "Draft ready for review.")}>
            {draft ? "Draft again" : "Draft from cited risks"}
          </button>
        )}
      </div>
      {draft ? <KeyRisksDraftView draft={draft} /> : (
        <p className="stat-detail">Each sentence is tied to one page of the public offer document. A reviewer accepts it before it is exported.</p>
      )}
      {draft?.status === "PENDING" && draft.current && !readOnly && (
        <div className="subpanel">
          <input className="input" aria-label="Key risks review reason" placeholder="What you checked *" value={reason} onChange={(e) => setReason(e.target.value)} />
          <div className="form-actions">
            <button type="button" className="btn" title={block ?? undefined} onClick={() => void decide(false)}>Reject</button>
            <button type="button" className="btn btn-primary" title={block ?? undefined} onClick={() => void decide(true)}>Accept for the note</button>
          </div>
        </div>
      )}
      <InlineStatus state={state} />
    </div>
  );
}

export function KeyRisksDraftView({ draft }: { draft: KeyRisksDraft }) {
  const status = !draft.current ? "Out of date: the evidence changed" : draft.status === "PENDING" ? "Waiting for review"
    : `${draft.status === "ACCEPTED" ? "Accepted" : "Rejected"} by ${draft.reviewed_by}`;
  return (
    <>
      <div className="row-gap" style={{ marginBottom: 8 }}>
        <span className={`pill ${draft.origin === "AI" ? "pill-warn" : ""}`}>
          {draft.origin === "AI" ? `AI-generated · ${draft.model_name}` : "Template · no AI used"}
        </span>
        <span className="stat-detail">{status}</span>
      </div>
      {draft.note && <p className="stat-detail">{draft.note}</p>}
      <div className="table-wrap">
        <table>
          <thead><tr><th>Sentence for the note</th><th>Source excerpt</th></tr></thead>
          <tbody>
            {draft.sentences.map((s) => (
              <tr key={s.excerpt_id}>
                <td>{s.sentence}</td>
                <td>“{s.text}”<div className="subtle-id">{s.file_name}, PDF p.{s.page}</div></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
