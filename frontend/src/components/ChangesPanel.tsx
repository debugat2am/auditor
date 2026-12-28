import { useEffect, useState } from "react";
import { apiClient } from "../api/client";
import { formatIst } from "../lib/format";
import { actionLabel } from "../lib/labels";
import type { CaseChanges } from "../types/auditor";
import { StatusPill } from "./StatusPill";

/** What moved since the last reviewer decision. `refreshKey` changes whenever the case is reloaded. */
export function ChangesPanel({ dealId, refreshKey }: { dealId: string; refreshKey: unknown }) {
  const [changes, setChanges] = useState<CaseChanges | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    apiClient.getChanges(dealId).then(
      (c) => live && (setChanges(c), setFailed(false)),
      () => live && setFailed(true),
    );
    return () => { live = false; };
  }, [dealId, refreshKey]);
  if (failed) return <div className="banner" role="status">Could not load what changed. Refresh to try again.</div>;
  return changes ? <ChangesView changes={changes} /> : null;
}

const Lines = ({ lines }: { lines: { page: number; text: string }[] }) => (
  <>{lines.map((l, i) => <div key={i} className="readonly-meta">“{l.text}” <span className="subtle-id">p.{l.page}</span></div>)}</>
);

export function ChangesView({ changes }: { changes: CaseChanges }) {
  const { since, documents, verdicts, reviewed_source: source, conflicts } = changes;
  if (!since || documents.length === 0) return null;
  return (
    <div className="card card-focus">
      <div className="card-header">
        <h2 className="card-title">What changed since the last decision</h2>
        <span className="stat-detail">{actionLabel(since.action)} by {since.by}, {formatIst(since.at)}</span>
      </div>
      <div className="split-2">
        <div>
          <div className="form-label">{source ? "Source the reviewer used" : "Decision"}</div>
          {source ? (
            <>
              <strong>{source.file_name}</strong>
              <Lines lines={source.lines} />
              <div className="stat-detail">Used before the bid: INR {source.utilised_cr} Cr, page {source.page}</div>
              {source.replaced_by_new_review && <div className="stat-detail">A newer review has replaced this one.</div>}
            </>
          ) : <div className="stat-detail">{since.reason}</div>}
        </div>
        <div>
          <div className="form-label">New evidence</div>
          {documents.map((d) => (
            <div key={d.doc_id} style={{ marginBottom: 8 }}>
              <strong>{d.file_name}</strong> <span className="subtle-id">{d.extracted ? "Extracted" : "Not extracted yet"}</span>
              {d.replaces && <div className="stat-detail">Replaces {d.replaces}</div>}
              <Lines lines={d.lines} />
            </div>
          ))}
        </div>
      </div>
      {verdicts.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Check</th><th>Before</th><th>Now</th><th>Why</th></tr></thead>
            <tbody>
              {verdicts.map((v) => (
                <tr key={v.rule_id}>
                  <td className="mono"><strong>{v.rule_id}</strong></td>
                  <td><StatusPill code={v.before} /></td>
                  <td><StatusPill code={v.after} /></td>
                  <td style={{ fontSize: "0.75rem" }}>{v.why}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {conflicts.length > 0 && (
        <>
          <div className="form-label" style={{ marginTop: 10 }}>All open source conflicts in this case</div>
          <ul className="plain-list">{conflicts.map((c, i) => <li key={i}>{c}</li>)}</ul>
        </>
      )}
    </div>
  );
}
