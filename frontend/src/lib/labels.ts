/** Human labels for raw backend enums. The raw code is always kept for tooltips. */
const LABELS: Record<string, string> = {
  BLOCKED_POLICY_FAIL: "Blocked: policy check failed",
  BLOCKED_OPEN_CRITICAL: "Blocked: open critical items",
  BLOCKED_MANUAL_REVIEW: "Blocked: manual review needed",
  READY_FOR_IC_REVIEW: "Ready for IC review",
  PENDING_DAY_1_POLICY_VERIFICATION: "Clause not yet verified",
  PENDING_POLICY_VERIFICATION: "Clause not yet verified",
  MANUAL_REVIEW: "Manual review",
  CONDITIONAL: "Conditional",
  PASS: "Pass",
  FAIL: "Fail",
  CRITICAL: "Critical",
  HIGH: "High",
  MEDIUM: "Medium",
  LOW: "Low",
  OPEN: "Open",
  RESOLVED: "Resolved",
  DRAFT: "Draft",
  CONFLICTING_SOURCE_VALUES: "Conflicting sources",
  MISSING_MANDATORY_FIELD: "Missing mandatory field",
  POLICY_BREACH_OR_AMBIGUITY: "Policy breach or ambiguity",
  UNSUPPORTED_CALCULATION: "Calculation does not reconcile",
  SELF_RECONCILE_MISMATCH: "Printed vs computed mismatch",
};

export function humanLabel(code: string | null | undefined): string {
  if (!code) return "—";
  if (LABELS[code]) return LABELS[code];
  const t = code.replace(/_/g, " ").toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

export type PillKind = "fail" | "conditional" | "pass" | "review" | "info";

export function pillKindFor(code: string | null | undefined): PillKind {
  const c = (code ?? "").toUpperCase();
  if (c === "FAIL" || c === "CRITICAL" || c.startsWith("BLOCKED")) return "fail";
  if (c === "CONDITIONAL" || c === "HIGH" || c.startsWith("PENDING")) return "conditional";
  if (c === "PASS" || c.startsWith("READY") || c === "RESOLVED" || c === "DONE") return "pass";
  if (c.includes("REVIEW")) return "review";
  return "info";
}
