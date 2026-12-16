import { useEffect, useState } from "react";
import { apiClient } from "../api/client";
import { StatusPill } from "./StatusPill";
import type { BindingConstraints } from "../types/auditor";

export function BindingConstraintsCard({ dealId, refreshKey }: { dealId: string; refreshKey: unknown }) {
  const [data, setData] = useState<BindingConstraints | null>(null);
  useEffect(() => {
    apiClient.getBindingConstraints(dealId).then(setData).catch(() => setData(null));
  }, [dealId, refreshKey]);
  if (!data) return null;
  return (
    <div className="card">
      <div className="card-header">
        <h2 className="card-title">How large can this ticket be?</h2>
        <StatusPill code="PENDING_POLICY_VERIFICATION" label="Indicative" />
      </div>
      {data.binding_rule_id ? (
        <p style={{ margin: "0 0 10px", fontSize: "0.8125rem" }}>
          The tightest rule is <strong className="mono">{data.binding_rule_id}</strong>: the largest allotment that keeps every
          check from failing is <strong className="mono">{data.max_ticket_display}</strong>.
        </p>
      ) : (
        <div className="banner">{data.notice}</div>
      )}
      <div className="table-wrap">
        <table>
          <thead><tr><th>Rule</th><th>Largest ticket</th><th>Working</th></tr></thead>
          <tbody>
            {data.constraints.map((c) => (
              <tr key={c.rule_id}>
                <td><strong className="mono">{c.rule_id}</strong> <span className="stat-detail">{c.label}</span></td>
                <td className="mono">
                  {c.max_ticket_display} {c.rule_id === data.binding_rule_id && <span className="pill pill-info">binding</span>}
                  {c.already_breached && <span className="pill pill-err">already breached</span>}
                </td>
                <td className="stat-detail">{c.basis}{c.note ? ` — ${c.note}` : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {data.binding_rule_id && <div className="stat-detail" style={{ marginTop: 8 }}>{data.notice}</div>}
    </div>
  );
}
