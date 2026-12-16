import { EvidenceLink } from "./EvidenceLink";
import { fieldLabel, humanLabel, unitLabel } from "../lib/labels";

type Row = { fieldId?: unknown; key: string; label: string; value: string; detail: string };

function isEvidence(v: unknown): v is Record<string, unknown> {
  return Boolean(v) && typeof v === "object" && !Array.isArray(v) && ("field_name" in (v as object) || "value" in (v as object));
}

function evidenceRow(key: string, v: Record<string, unknown>): Row {
  const unit = unitLabel(String(v.unit ?? ""));
  const value = v.value === null || v.value === undefined ? "[DATA UNAVAILABLE]" : `${String(v.value)}${unit ? ` ${unit}` : ""}`;
  const parts = [
    v.period && v.period !== "IPO_OFFER" ? String(v.period) : null,
    v.acct_basis && v.acct_basis !== "NOT_APPLICABLE" ? humanLabel(String(v.acct_basis)) : null,
    v.overridden ? "reviewer override" : v.status ? humanLabel(String(v.status)) : null,
    v.source ? String(v.source) : null,
  ].filter(Boolean);
  return { key, fieldId: v.field_id, label: fieldLabel(String(v.field_name ?? key)), value, detail: parts.join(" · ") };
}

function plain(v: unknown): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (typeof v === "object") return Object.entries(v as Record<string, unknown>).map(([k, x]) => `${fieldLabel(k)}: ${plain(x)}`).join("; ");
  return String(v);
}

/** Render a rule's or event's input lineage as a readable table (no raw JSON, no internal row IDs). */
export function LineageTable({ data, emptyText = "No inputs recorded." }: { data: Record<string, unknown> | null | undefined; emptyText?: string }) {
  const rows: Row[] = [];
  for (const [key, v] of Object.entries(data ?? {})) {
    if (/(^|_)id$/.test(key)) continue;
    if (Array.isArray(v) && v.every(isEvidence)) {
      v.forEach((item, i) => rows.push(evidenceRow(`${key}-${i}`, item as Record<string, unknown>)));
    } else if (isEvidence(v)) {
      rows.push(evidenceRow(key, v));
    } else {
      rows.push({ key, label: fieldLabel(key), value: plain(v), detail: "" });
    }
  }
  if (rows.length === 0) return <div className="stat-detail">{emptyText}</div>;
  return (
    <table className="kv-table">
      <tbody>
        {rows.map((r) => (
          <tr key={r.key}>
            <th scope="row">{r.label}</th>
            <td className="mono">{r.value}</td>
            <td className="subtle-id">{r.detail}<EvidenceLink id={r.fieldId} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Parse an audit before/after JSON string into a flat key-value table. */
export function JsonPayloadTable({ raw }: { raw: string | null }) {
  if (!raw) return <div className="stat-detail">—</div>;
  try {
    const data = JSON.parse(raw);
    if (data && typeof data === "object" && !Array.isArray(data)) return <LineageTable data={data as Record<string, unknown>} emptyText="—" />;
    return <div className="mono wrap-anywhere">{plain(data)}</div>;
  } catch {
    return <div className="mono wrap-anywhere">{raw}</div>;
  }
}
