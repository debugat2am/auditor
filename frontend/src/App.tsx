import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient } from "./api/client";
import { Layout, type ActiveView, type CaseTab } from "./components/Layout";
import { CaseDetailView } from "./pages/CaseDetail";
import { CreateCase } from "./pages/CreateCase";
import { Dashboard } from "./pages/Dashboard";
import type {
  CaseCreate,
  CaseDetail,
  CaseSummary,
  HealthResponse,
  PolicyRuleSummary,
} from "./types/auditor";

const CASE_TABS: CaseTab[] = ["overview", "vault", "extraction", "financials", "policy", "scenarios", "exports", "audit"];

type Route = { view: ActiveView; dealId?: string; tab?: CaseTab };

/** "#/case/deal-123/extraction" <-> route. Survives browser refresh and supports Back/Forward. */
function parseHash(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts[0] === "new") return { view: "create" };
  if (parts[0] === "case" && parts[1]) {
    const tab = CASE_TABS.includes(parts[2] as CaseTab) ? (parts[2] as CaseTab) : "overview";
    return { view: "detail", dealId: decodeURIComponent(parts[1]), tab };
  }
  return { view: "dashboard" };
}

function routeHash(view: ActiveView, dealId: string | undefined, tab: CaseTab): string {
  if (view === "create") return "#/new";
  if (view === "detail" && dealId) return `#/case/${encodeURIComponent(dealId)}/${tab}`;
  return "#/dashboard";
}

export function App() {
  const [view, setView] = useState<ActiveView>("dashboard");
  const [caseTab, setCaseTab] = useState<CaseTab>("overview");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [policyRules, setPolicyRules] = useState<PolicyRuleSummary[]>([]);
  const [selectedDetail, setSelectedDetail] = useState<CaseDetail | null>(null);
  const [loading, setLoading] = useState(false);

  const loadBaseline = useCallback(async () => {
    setLoading(true);
    try {
      const [h, c, r] = await Promise.all([
        apiClient.getHealth(),
        apiClient.listCases(),
        apiClient.getPolicyRules(),
      ]);
      setHealth(h);
      setCases(c);
      setPolicyRules(r);
      setHealthError(null);
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : "Failed to reach API");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBaseline();
  }, [loadBaseline]);

  const request = useRef(0);
  const handleOpenCase = useCallback(async (dealId: string, initialTab: CaseTab = "overview") => {
    const id = ++request.current;
    try {
      const detail = await apiClient.getCaseDetail(dealId);
      if (id !== request.current) return;
      setSelectedDetail(detail);
      setCaseTab(initialTab);
      setView("detail");
    } catch (err) {
      if (id !== request.current) return;
      setHealthError(err instanceof Error ? err.message : "Could not open the case.");
      setView("dashboard");
    }
  }, []);

  // Restore the route on first load / refresh, and follow Back/Forward.
  const applyingHash = useRef(false);
  const openDeal = useRef<string>();
  openDeal.current = view === "detail" ? selectedDetail?.deal_id : undefined;

  useEffect(() => {
    const apply = () => {
      const r = parseHash(window.location.hash);
      if (r.dealId && r.dealId === openDeal.current && r.tab) {
        // Back to a mounted panel must work even when the API is unavailable.
        request.current++;
        applyingHash.current = false;
        setCaseTab(r.tab);
        return;
      }
      applyingHash.current = true;
      if (r.view === "detail" && r.dealId) {
        void handleOpenCase(r.dealId, r.tab).finally(() => { applyingHash.current = false; });
      } else {
        request.current++;
        setView(r.view);
        applyingHash.current = false;
      }
    };
    apply();
    window.addEventListener("hashchange", apply);
    return () => window.removeEventListener("hashchange", apply);
  }, [handleOpenCase]);

  useEffect(() => {
    if (applyingHash.current) return;
    const target = routeHash(view, selectedDetail?.deal_id, caseTab);
    if (window.location.hash !== target) {
      history.pushState(null, "", target);
    }
  }, [view, caseTab, selectedDetail?.deal_id]);

  const handleCreateCase = async (payload: CaseCreate) => {
    const created = await apiClient.createCase(payload);
    await loadBaseline();
    await handleOpenCase(created.deal_id, "vault");
  };

  const handleOpenSyntheticDemo = async () => {
    setLoading(true);
    try {
      let demo: CaseDetail;
      if (health?.public_demo_mode === true) {
        // Public demo is read-only: open the operator-pre-seeded synthetic case via GETs only.
        const seeded = (await apiClient.listCases()).find((c) => c.is_synthetic_demo);
        if (!seeded) {
          throw new Error("The synthetic demo case has not been seeded on this deployment yet.");
        }
        demo = await apiClient.getCaseDetail(seeded.deal_id);
      } else {
        demo = await apiClient.ensureSyntheticDemo();
      }
      await loadBaseline();
      setSelectedDetail(demo);
      setCaseTab("overview");
      setView("detail");
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : "Failed to launch synthetic demo case");
    } finally {
      setLoading(false);
    }
  };

  const handleNavigate = (nextView: ActiveView, nextTab?: CaseTab) => {
    request.current++;
    setView(nextView);
    if (nextTab) {
      setCaseTab(nextTab);
    }
  };

  return (
    <Layout
      activeView={view}
      activeCaseTab={caseTab}
      onNavigate={handleNavigate}
      selectedCaseName={selectedDetail?.issuer_name ?? null}
      selectedCaseIsSynthetic={selectedDetail?.is_synthetic_demo ?? false}
      health={health}
      healthError={healthError}
    >
      {view === "dashboard" && (
        <Dashboard
          health={health}
          healthError={healthError}
          cases={cases}
          policyRules={policyRules}
          loading={loading}
          onRefresh={() => void loadBaseline()}
          onCreateNew={() => setView("create")}
          readOnly={!health || health.public_demo_mode === true}
          onLaunchDemo={() => void handleOpenSyntheticDemo()}
          onOpenCase={(id, tab) => void handleOpenCase(id, tab ?? "overview")}
        />
      )}

      {view === "create" && (!health || health.public_demo_mode) && (
        <div className="banner" role="status">
          {healthError ?? (health ? "Case creation is disabled in the public demo." : "Checking case permissions…")}
          <button type="button" className="btn" onClick={() => handleNavigate("dashboard")}>Dashboard</button>
        </div>
      )}
      {view === "create" && health && !health.public_demo_mode && (
        <CreateCase
          onCancel={() => setView("dashboard")}
          onSubmit={handleCreateCase}
        />
      )}

      {view === "detail" && selectedDetail && (
        <CaseDetailView
          key={selectedDetail.deal_id}
          readOnly={!health || health.public_demo_mode === true}
          llmMode={health?.capabilities?.llm?.active_mode ?? null}
          detail={selectedDetail}
          activeTab={caseTab}
          onTabChange={setCaseTab}
          onRefreshCase={() => {
            void loadBaseline();
            const id = selectedDetail.deal_id;
            void apiClient.getCaseDetail(id).then(detail => {
              if (openDeal.current === id) setSelectedDetail(detail);
            }).catch(() => setHealthError("Could not refresh case details."));
          }}
          onBack={() => {
            void loadBaseline();
            setView("dashboard");
          }}
        />
      )}
    </Layout>
  );
}

export default App;
