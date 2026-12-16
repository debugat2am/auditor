import { EvidenceLink } from "./EvidenceLink";
import { useEffect, useState } from "react";
import { apiClient } from "../api/client";
import { StatusPill } from "./StatusPill";
import type { MetricLineage } from "../types/auditor";
import { fieldLabel, unitLabel } from "../lib/labels";

/** "Why this number?" — source crop → quote → value → formula → policy check → IC Note sentence. */
export function LineageChain({ dealId, calcId }: { dealId: string; calcId: string }) {
  const [data, setData] = useState<MetricLineage | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    setData(null);
    setErr(null);
    apiClient.getMetricLineage(dealId, calcId).then(result => {
      if (active) setData(result);
    }).catch(e => { if (active) setErr(e instanceof Error ? e.message : "Failed"); });
    return () => { active = false; };
  }, [dealId, calcId]);
  if (err) return <div className="inline-error">{err}</div>;
  if (!data) return <div className="stat-detail">Loading lineage…</div>;
  return (
    <ol className="lineage" style={{ margin: 0, paddingLeft: 18, fontSize: "0.75rem", lineHeight: 1.6 }}>
      <li>
        <strong>Source &amp; extracted values</strong>
        {data.inputs.length === 0 && <div className="stat-detail">No cited inputs: the engine refused to calculate (see reason above).</div>}
        {data.inputs.map((i, idx) => (
          <div key={idx} style={{ margin: "6px 0" }}>
            <span>{fieldLabel(String(i.input))}</span> = <strong className="mono">{String(i.value ?? "—")}</strong> {unitLabel(String(i.unit ?? ""))}
            {i.pdf_page_index != null && <span className="mono"> · p.{String(i.pdf_page_index)}</span>}
            <EvidenceLink id={i.field_id} />
            {typeof i.verbatim_quote === "string" && i.verbatim_quote && <div className="quote-box" style={{ marginTop: 4 }}>{i.verbatim_quote}</div>}
            {typeof i.crop_uri === "string" && i.crop_uri && (
              <div className="stat-detail">Cropped evidence stored</div>
            )}
          </div>
        ))}
      </li>
      <li><strong>Formula</strong> <span className="mono">{data.formula}</span></li>
      <li>
        <strong>Result</strong> <span className="mono">{data.value ?? "N/A"} {data.unit}</span>
        {data.excel_cell && <span className="mono"> · cell {data.excel_cell}</span>}
      </li>
      <li>
        <strong>Policy checks sharing inputs</strong>{" "}
        {data.policy_checks.length === 0 ? <span className="stat-detail">none recorded</span> : data.policy_checks.map((t) => (
          <span key={t.rule_id} style={{ marginRight: 6 }}><span className="mono">{t.rule_id}</span> <StatusPill code={t.status} /></span>
        ))}
      </li>
      <li><strong>Calculation summary</strong><div className="stat-detail">{data.ic_note_sentence}</div></li>
      <li className="stat-detail">AI used in this calculation: {data.llm_used ? "yes" : "no"}</li>
    </ol>
  );
}
