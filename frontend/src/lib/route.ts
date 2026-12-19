import type { ActiveView, CaseTab } from "../components/Layout";

export const CASE_TABS: CaseTab[] = ["overview", "vault", "extraction", "financials", "policy", "scenarios", "exports", "audit"];

export type Route = { view: ActiveView; dealId?: string; tab?: CaseTab };

/** "#/case/deal-123/extraction" <-> route. Survives browser refresh and supports Back/Forward. */
export function parseHash(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts[0] === "new") return { view: "create" };
  if (parts[0] === "case" && parts[1]) {
    const tab = CASE_TABS.includes(parts[2] as CaseTab) ? (parts[2] as CaseTab) : "overview";
    return { view: "detail", dealId: decodeURIComponent(parts[1]), tab };
  }
  return { view: "dashboard" };
}

export function caseHash(dealId: string, tab: CaseTab): string {
  return `#/case/${encodeURIComponent(dealId)}/${tab}`;
}

export function routeHash(view: ActiveView, dealId: string | undefined, tab: CaseTab): string {
  if (view === "create") return "#/new";
  if (view === "detail" && dealId) return caseHash(dealId, tab);
  return "#/dashboard";
}
