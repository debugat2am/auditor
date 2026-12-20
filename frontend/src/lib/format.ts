/** Display formatting shared across screens. Values are never re-computed here, only presented. */

/** Parse an API timestamp. Older payloads omit the offset; those are UTC by construction. */
export function parseApiTs(ts: string): Date {
  const hasOffset = /([zZ]|[+-]\d{2}:?\d{2})$/.test(ts);
  return new Date(hasOffset ? ts : `${ts}Z`);
}

const IST = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

/** "16 Dec 2026, 18:48:42 IST" */
export function formatIst(ts: string | null | undefined): string {
  if (!ts) return "—";
  const d = parseApiTs(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return `${IST.format(d)} IST`;
}

/** Group digits Indian-style for share counts: 2,27,273. Non-numeric input is returned unchanged. */
export function formatCount(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  return n.toLocaleString("en-IN", { maximumFractionDigits: 0 });
}

/** Show a rounded display string with its unit in banker form ("₹4,009.75 Cr", "28.85%", "76.17x"). */
export function formatWithUnit(display: string | null | undefined, unit: string | null | undefined): string {
  if (display === null || display === undefined || display === "") return "—";
  const n = Number(display);
  if (!Number.isFinite(n)) return display;
  const grouped = n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  switch ((unit ?? "").toUpperCase()) {
    case "INR_CRORE":
      return `₹${grouped} Cr`;
    case "INR":
      return `₹${grouped}`;
    case "PERCENT":
      return `${grouped}%`;
    case "RATIO":
      return `${grouped}x`;
    case "SHARES":
      return formatCount(display);
    default:
      return unit ? `${display} ${unit}` : display;
  }
}
