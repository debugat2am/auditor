import type { Phase3EvaluationSummary } from "../types/auditor";

// Match exact evidence IDs, including annual series. A repeated label or amount
// in a different period is not a dependency.
export function usesField(value: unknown, fieldId: string): boolean {
  if (!fieldId || !value || typeof value !== "object") return false;
  if ("field_id" in value) return value.field_id === fieldId;
  return Object.values(value).some(item => usesField(item, fieldId));
}

export function fieldImpact(summary: Phase3EvaluationSummary | null, id: string) {
  return {
    metrics: (summary?.metrics ?? []).filter(m => usesField(m.input_lineage, id)),
    rules: (summary?.compliance_tests ?? []).filter(t => usesField(t.inputs_lineage, id)),
  };
}
