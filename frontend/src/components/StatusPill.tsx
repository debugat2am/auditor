import { AlertOctagon, CheckCircle2, Eye } from "lucide-react";
import { humanLabel, pillKindFor } from "../lib/labels";

/** Status pill whose meaning is carried by shape/icon as well as colour. */
export function StatusPill({ code, label }: { code: string | null | undefined; label?: string }) {
  const kind = pillKindFor(code);
  const text = label ?? humanLabel(code);
  const title = code ?? undefined;
  if (kind === "fail")
    return (
      <span className="pill pill-err" title={title}>
        <AlertOctagon size={11} aria-hidden /> {text}
      </span>
    );
  if (kind === "conditional")
    return (
      <span className="pill pill-warn" title={title}>
        <span className="dot" aria-hidden /> {text}
      </span>
    );
  if (kind === "pass")
    return (
      <span className="pill pill-dark" title={title}>
        <CheckCircle2 size={11} aria-hidden /> {text}
      </span>
    );
  if (kind === "review")
    return (
      <span className="pill pill-review" title={title}>
        <Eye size={11} aria-hidden /> {text}
      </span>
    );
  return (
    <span className="pill pill-info" title={title}>
      {text}
    </span>
  );
}
