import { useMemo } from "react";
import type { ExtractedFieldView, Phase3EvaluationSummary } from "../types/auditor";
import { fieldImpact } from "../lib/evidence";
import { formatWithUnit } from "../lib/format";
import { metricLabel, unitLabel } from "../lib/labels";
import { StatusPill } from "./StatusPill";

export function EvidenceImpact({ field, summary }: {
  field: ExtractedFieldView;
  summary: Phase3EvaluationSummary | null;
}) {
  const { metrics, rules } = useMemo(() => fieldImpact(summary, field.field_id), [summary, field.field_id]);
  if (!metrics.length && !rules.length) return null;
  return (
    <section className="impact" aria-label="Where this value is used">
      <strong>Where this value is used</strong>
      <div className="impact-value">
        {field.period !== "IPO_OFFER" && <span>{field.period}</span>}
        <b>{field.override_value ?? field.raw_value ?? "Unavailable"} {unitLabel(field.override_unit ?? field.raw_unit)}</b>
        {field.override_value != null && <span>Reviewer override</span>}
      </div>
      {rules.map(t => <div className="impact-row" key={t.test_id}>
        <span>{t.rule_id} · {t.rule_name}</span><StatusPill code={t.status_4state} />
      </div>)}
      {metrics.map(m => <div className="impact-row" key={m.calc_id}>
        <span>{metricLabel(m.metric_code)} {m.period !== "IPO_OFFER" && m.period}</span>
        <strong>{formatWithUnit(m.rounded_display_str, m.unit)}</strong>
      </div>)}
      <small>Direct inputs recorded in the latest calculation and policy checks.</small>
    </section>
  );
}
