import { useCallback, useEffect, useState } from "react";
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

  const handleOpenCase = async (dealId: string, initialTab: CaseTab = "overview") => {
    const detail = await apiClient.getCaseDetail(dealId);
    setSelectedDetail(detail);
    setCaseTab(initialTab);
    setView("detail");
  };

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
          readOnly={health?.public_demo_mode === true}
          onLaunchDemo={() => void handleOpenSyntheticDemo()}
          onOpenCase={(id, tab) => void handleOpenCase(id, tab ?? "overview")}
        />
      )}

      {view === "create" && health?.public_demo_mode !== true && (
        <CreateCase
          onCancel={() => setView("dashboard")}
          onSubmit={handleCreateCase}
        />
      )}

      {view === "detail" && selectedDetail && (
        <CaseDetailView
          readOnly={health?.public_demo_mode === true}
          detail={selectedDetail}
          activeTab={caseTab}
          onTabChange={setCaseTab}
          onRefreshCase={() => {
            void loadBaseline();
            void handleOpenCase(selectedDetail.deal_id, caseTab);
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
