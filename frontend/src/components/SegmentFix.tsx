import { useState } from "react";
import { apiClient } from "../api/client";
import { humanLabel } from "../lib/labels";
import { IDLE, InlineStatus, errorText, type InlineState } from "./InlineStatus";

interface SegmentFixProps {
  dealId: string;
  conflict: { case: string; document: string };
  blockReason: string | null;
  onSaved: () => Promise<void>;
}

/** The segment selects the Mainboard or SME rule pack, so a reviewer must settle a mismatch. */
export function SegmentFix({ dealId, conflict, blockReason, onSaved }: SegmentFixProps) {
  const [reason, setReason] = useState("");
  const [state, setState] = useState<InlineState>(IDLE);

  const apply = async () => {
    if (blockReason) return setState({ kind: "error", text: blockReason });
    if (reason.trim().length < 3) return setState({ kind: "error", text: "Enter where the document states the segment." });
    setState({ kind: "busy", text: "Changing the segment and re-running checks…" });
    try {
      await apiClient.changeSegment(dealId, { segment: conflict.document as "MAINBOARD" | "SME", reason: reason.trim() });
      await onSaved();
    } catch (err) {
      setState({ kind: "error", text: errorText(err, "Could not change the segment.") });
    }
  };

  return (
    <div className="card card-focus">
      <div className="card-header"><h2 className="card-title">Case segment does not match the offer document</h2></div>
      <p className="stat-detail">
        This case uses {humanLabel(conflict.case)} rules. The offer document says {humanLabel(conflict.document)}. If the document
        was misread, correct the IPO segment value under extraction instead.
      </p>
      <input className="input" aria-label="Reason for changing the segment" placeholder="Where the document states it *"
        value={reason} onChange={(e) => setReason(e.target.value)} />
      <div className="form-actions">
        <button type="button" className="btn btn-primary" disabled={state.kind === "busy"} title={blockReason ?? undefined}
          onClick={() => void apply()}>
          Use {humanLabel(conflict.document)} rules
        </button>
      </div>
      <InlineStatus state={state} />
    </div>
  );
}
