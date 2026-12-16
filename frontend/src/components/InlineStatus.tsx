import { AlertTriangle, CheckCircle2, Loader2 } from "lucide-react";

export type InlineState =
  | { kind: "idle" }
  | { kind: "busy"; text: string }
  | { kind: "ok"; text: string }
  | { kind: "error"; text: string };

export const IDLE: InlineState = { kind: "idle" };

/** Feedback rendered right next to the control that triggered it (never only at the top of the page). */
export function InlineStatus({ state }: { state: InlineState }) {
  if (state.kind === "idle") return null;
  const Icon = state.kind === "busy" ? Loader2 : state.kind === "ok" ? CheckCircle2 : AlertTriangle;
  return (
    <div
      className={`inline-status inline-status-${state.kind}`}
      role={state.kind === "error" ? "alert" : "status"}
      aria-live="polite"
    >
      <Icon size={13} aria-hidden className={state.kind === "busy" ? "spin" : undefined} />
      <span>{state.text}</span>
    </div>
  );
}

export function errorText(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}
