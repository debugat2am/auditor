import { useEffect, useRef, useState } from "react";
import type { CaseTab } from "../components/Layout";
import { caseHash } from "./route";

const names: Record<CaseTab, string> = {
  overview: "Deal Workspace", audit: "Audit Trail", financials: "Financial Analysis",
  policy: "Policy Checks", extraction: "Evidence", vault: "Documents",
  scenarios: "Scenarios", exports: "Reports & Exports",
};

type Visit = {
  from: CaseTab;
  to: CaseTab;
  trigger: HTMLElement | null;
  scroll: number;
  parent?: Visit;
};

// Keep the originating panel alive during a drill-down. Only a navigation
// key enters history. Evidence, form drafts and document names stay in memory.
export function useReviewTrail(dealId: string, tab: CaseTab, navigate: (tab: CaseTab) => void) {
  const visits = useRef(new Map<string, Visit>());
  const [visit, setVisit] = useState<Visit>();
  const previous = useRef<Visit>();

  function open(to: CaseTab, trigger = document.activeElement, scroll = window.scrollY) {
    if (to === tab) return;
    const next = { from: tab, to, scroll, parent: visit,
      trigger: trigger instanceof HTMLElement ? trigger : null };
    const key = String(performance.now());
    visits.current.set(key, next);
    // The app's hash router owns ordinary tab changes and browser Back/Forward. Build the exact hash
    // it expects, so it never pushes a second entry without the review key (e.g. from "#/case/<id>").
    history.pushState({ review: key }, "", caseHash(dealId, to));
    setVisit(next);
    navigate(to);
  }

  useEffect(() => {
    const next = visits.current.get(history.state?.review);
    const prior = previous.current;
    previous.current = next;
    setVisit(next);
    if (!next && prior?.from !== tab) visits.current.clear();
    if (prior?.from !== tab || prior.parent !== next) return;
    const frame = requestAnimationFrame(() => {
      window.scrollTo({ top: prior.scroll, behavior: "instant" });
      if (prior.trigger?.isConnected) {
        prior.trigger.focus({ preventScroll: true });
        const bounds = prior.trigger.getBoundingClientRect();
        if (bounds.top < 0 || bounds.bottom > window.innerHeight) prior.trigger.scrollIntoView({ block: "center" });
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [tab]);

  function mounted(panel: CaseTab) {
    if (tab === panel) return true;
    for (let entry = visit; entry; entry = entry.parent) if (entry.from === panel) return true;
    return false;
  }

  // During Back the router has already changed tabs, but the effect above
  // hasn't run yet. Keep the parent button in layout to avoid a scroll jump.
  const current = visit?.to === tab ? visit : visit?.parent;
  return { open, mounted, backLabel: current?.to === tab ? names[current.from] : null };
}
