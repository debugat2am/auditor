import { useCallback, useEffect, useState } from "react";
import { apiClient, classifyFailure } from "./api/client";
import {
  Layout,
  type ActionNotice,
  type ActiveView,
  type CaseTab,
  type Connectivity,
} from "./components/Layout";
import { CaseDetailView } from "./pages/CaseDetail";
import { CreateCase } from "./pages/CreateCase";
import { Dashboard } from "./pages/Dashboard";
import type {
  CaseCreate,
  CaseDetail,
  CaseSummary,
  HealthResponse,
  PolicyRuleSummary,
} from "./types/tracenote";

const messageOf = (err: unknown, fallback: string): string =>
  err instanceof Error ? err.message : fallback;

export function App() {
  const [view, setView] = useState<ActiveView>("dashboard");
  const [caseTab, setCaseTab] = useState<CaseTab>("overview");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [connectivity, setConnectivity] = useState<Connectivity>({ state: "connecting" });
  const [actionNotice, setActionNotice] = useState<ActionNotice | null>(null);
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [policyRules, setPolicyRules] = useState<PolicyRuleSummary[]>([]);
  const [selectedDetail, setSelectedDetail] = useState<CaseDetail | null>(null);
  const [loading, setLoading] = useState(false);

  const loadBaseline = useCallback(async () => {
    setLoading(true);
    try {
      // The health probe is the sole connectivity signal.
      const h = await apiClient.getHealth();
      setHealth(h);
      if (h.status !== "ok") {
        setConnectivity({ state: "degraded", message: `health status: ${h.status}` });
        return;
      }
      // Health is OK (200). Read baseline is separate: a 401/403 here is a
      // read-only authorization restriction, NOT a connectivity failure.
      try {
        const [c, r] = await Promise.all([apiClient.listCases(), apiClient.getPolicyRules()]);
        setCases(c);
        setPolicyRules(r);
        setConnectivity({ state: "online" });
      } catch (readErr) {
        const kind = classifyFailure(readErr);
        if (kind === "auth") {
          setConnectivity({ state: "read-only" });
        } else if (kind === "server") {
          setConnectivity({ state: "degraded", message: messageOf(readErr, "server error") });
        } else if (kind === "network") {
          setConnectivity({ state: "offline", message: messageOf(readErr, "failed to reach API") });
        } else {
          setConnectivity({ state: "degraded", message: messageOf(readErr, "request failed") });
        }
      }
    } catch (err) {
      // Health probe itself failed.
      const kind = classifyFailure(err);
      if (kind === "auth") {
        setConnectivity({ state: "read-only" });
      } else if (kind === "server") {
        setConnectivity({ state: "degraded", message: messageOf(err, "server error") });
      } else {
        setConnectivity({ state: "offline", message: messageOf(err, "failed to reach API") });
      }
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
    setActionNotice(null);
    try {
      const demo = await apiClient.ensureSyntheticDemo();
      await loadBaseline();
      setSelectedDetail(demo);
      setCaseTab("overview");
      setView("detail");
    } catch (err) {
      // A failed demo-ensure WRITE must never flip the connectivity indicator to
      // "Backend Offline". Surface it as a distinct, non-connectivity notice.
      const kind = classifyFailure(err);
      if (kind === "auth") {
        setActionNotice({
          kind: "auth",
          message:
            "Launching the synthetic demo requires an authorized ANALYST or REVIEWER session. Existing synthetic data remains viewable below.",
        });
      } else if (kind === "network") {
        setActionNotice({
          kind: "error",
          message: "Could not reach the backend to launch the synthetic demo. Check connectivity and retry.",
        });
      } else {
        setActionNotice({
          kind: "error",
          message: messageOf(err, "Failed to launch synthetic demo case."),
        });
      }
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
      connectivity={connectivity}
    >
      {view === "dashboard" && (
        <Dashboard
          health={health}
          connectivity={connectivity}
          actionNotice={actionNotice}
          cases={cases}
          policyRules={policyRules}
          loading={loading}
          onRefresh={() => void loadBaseline()}
          onCreateNew={() => setView("create")}
          onLaunchDemo={() => void handleOpenSyntheticDemo()}
          onOpenCase={(id, tab) => void handleOpenCase(id, tab ?? "overview")}
        />
      )}

      {view === "create" && (
        <CreateCase
          onCancel={() => setView("dashboard")}
          onSubmit={handleCreateCase}
        />
      )}

      {view === "detail" && selectedDetail && (
        <CaseDetailView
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
