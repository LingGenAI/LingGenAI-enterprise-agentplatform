import { useCallback, useEffect, useMemo, useState } from "react";
import { useI18n } from "@/i18n";
import {
  createAgent,
  evaluatePolicy,
  fetchAgentEvents,
  fetchAgents,
  fetchMe,
  hasControlPlaneSession,
  isControlPlaneConfigured,
  transitionAgent,
  type AgentLifecycleEvent,
  type AgentView,
  type PolicyDecisionView,
} from "@/lib/control-plane";
import { filterAgents } from "@/lib/agent-lifecycle";

const EMPTY_FORM = { name: "", description: "", cost_center: "", risk_tier: "medium" };

/**
 * /agents (Track A A0 / Track W W2): the organization's agent roster with
 * lifecycle state machine. Writes are gated on the caller's effective
 * permissions from `/auth/me` (`agents.manage` / `agents.approve`); the control
 * plane enforces the same checks server-side and returns 403/404 on violations.
 */
import {
  AgentCreateForm,
  AgentDetailPanel,
  AgentListPanel,
  LoadingRow,
  PolicyProbePanel,
  RosterHeader,
  StateFilterBar,
} from "./AgentsPagePanels";

export default function AgentsPage() {
  const { t } = useI18n();
  const copy = t.agentsPage ?? {};
  const loadFailed = copy.loadFailed ?? "Could not load agents";
  const configured = isControlPlaneConfigured() && hasControlPlaneSession();

  const [agents, setAgents] = useState<AgentView[]>([]);
  const [currentUserId, setCurrentUserId] = useState("");
  const [canManage, setCanManage] = useState(false);
  const [canApprove, setCanApprove] = useState(false);
  const [loading, setLoading] = useState(configured);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [stateFilter, setStateFilter] = useState("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [events, setEvents] = useState<AgentLifecycleEvent[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [busy, setBusy] = useState<string | null>(null);
  // W10 policy self-check: a read-only "may this agent do X?" probe.
  const [probeForm, setProbeForm] = useState({ action: "", resource: "" });
  const [probeDecision, setProbeDecision] = useState<PolicyDecisionView | null>(null);
  const [probeBusy, setProbeBusy] = useState(false);
  const [probeError, setProbeError] = useState("");

  const load = useCallback(async () => {
    try {
      const [me, resp] = await Promise.all([fetchMe().catch(() => null), fetchAgents()]);
      setAgents(resp.agents ?? []);
      setCurrentUserId(me?.user_id ?? "");
      const permissions = me?.permissions ?? [];
      setCanManage(permissions.includes("agents.manage"));
      setCanApprove(permissions.includes("agents.approve"));
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : loadFailed);
    } finally {
      setLoading(false);
    }
  }, [loadFailed]);

  useEffect(() => {
    if (!configured) return;
    // Defer one macrotask so the first paint shows the loading state instead of
    // cascading a synchronous setState out of the effect body.
    const timer = setTimeout(() => {
      void load();
    }, 0);
    return () => clearTimeout(timer);
  }, [configured, load]);

  const selectAgent = useCallback((agentId: string) => {
    setSelectedId(agentId);
    setEvents([]);
    setProbeDecision(null);
    setProbeError("");
    void fetchAgentEvents(agentId)
      .then((resp) => setEvents(resp.events ?? []))
      .catch(() => setEvents([]));
  }, []);

  const refresh = useCallback(() => {
    setLoading(true);
    void load();
  }, [load]);

  const submitCreate = useCallback(async () => {
    const name = form.name.trim();
    if (!name) return;
    setBusy("create");
    try {
      const created = await createAgent({
        name,
        description: form.description,
        cost_center: form.cost_center,
        risk_tier: form.risk_tier,
      });
      setCreateOpen(false);
      setForm(EMPTY_FORM);
      await load();
      selectAgent(created.id);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : loadFailed);
    } finally {
      setBusy(null);
    }
  }, [form, load, loadFailed, selectAgent]);

  const doTransition = useCallback(
    async (agentId: string, toState: string) => {
      setBusy(`transition:${toState}`);
      try {
        await transitionAgent(agentId, toState);
        await load();
        const resp = await fetchAgentEvents(agentId);
        setEvents(resp.events ?? []);
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : loadFailed);
      } finally {
        setBusy(null);
      }
    },
    [load, loadFailed],
  );

  const submitProbe = useCallback(async () => {
    if (!selectedId || !probeForm.action.trim()) return;
    setProbeBusy(true);
    setProbeError("");
    try {
      const decision = await evaluatePolicy({
        agent_id: selectedId,
        action: probeForm.action.trim(),
        ...(probeForm.resource.trim() ? { resource: probeForm.resource.trim() } : {}),
      });
      setProbeDecision(decision);
    } catch (exc) {
      setProbeDecision(null);
      setProbeError(exc instanceof Error ? exc.message : copy.probeFailed ?? "Evaluation failed");
    } finally {
      setProbeBusy(false);
    }
  }, [copy.probeFailed, probeForm, selectedId]);

  const filtered = useMemo(
    () => filterAgents(agents, { state: stateFilter, query }),
    [agents, query, stateFilter],
  );
  const selected = agents.find((agent) => agent.id === selectedId) ?? null;

  if (!configured) {
    return (
      <div className="mx-auto w-full max-w-3xl" data-testid="agents-page">
        <h1 className="text-xl font-semibold text-text-primary">{copy.title ?? "Agent roster"}</h1>
        <p className="mt-2 text-sm text-text-secondary" data-testid="agents-not-configured">
          {copy.notConfigured ?? "Connect an enterprise control plane to manage the agent roster."}
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-4" data-testid="agents-page">
      <RosterHeader
        copy={copy}
        refreshLabel={t.inboxPage?.refresh ?? "Refresh"}
        loading={loading}
        canManage={canManage}
        onRefresh={refresh}
        onToggleCreate={() => setCreateOpen((open) => !open)}
      />

      {error ? (
        <p role="alert" className="text-sm text-red-400" data-testid="agents-error">
          {error}
        </p>
      ) : null}

      {createOpen && canManage ? (
        <AgentCreateForm
          copy={copy}
          form={form}
          busy={busy}
          onFormChange={setForm}
          onSubmit={() => void submitCreate()}
          onCancel={() => setCreateOpen(false)}
        />
      ) : null}

      <StateFilterBar
        copy={copy}
        stateFilter={stateFilter}
        query={query}
        onStateFilter={setStateFilter}
        onQuery={setQuery}
      />

      {loading ? (
        <LoadingRow />
      ) : (
        <div className="grid min-h-[18rem] grid-cols-1 gap-3 md:grid-cols-[minmax(16rem,1fr)_minmax(0,1.3fr)]">
          <section
            aria-label={copy.title ?? "Agent roster"}
            className="flex max-h-[60dvh] flex-col overflow-hidden rounded-lg border border-current/15"
          >
            <AgentListPanel
              copy={copy}
              agents={filtered}
              selectedId={selectedId}
              onSelect={selectAgent}
            />
          </section>

          <section
            aria-label={copy.selectHint ?? "Select an agent"}
            data-testid="agent-detail"
            className="flex max-h-[60dvh] flex-col gap-3 overflow-y-auto rounded-lg border border-current/15 p-4"
          >
            {!selected ? (
              <p className="text-sm text-text-tertiary">
                {copy.selectHint ?? "Select an agent to see its blueprint and lifecycle."}
              </p>
            ) : (
              <AgentDetailPanel
                copy={copy}
                agent={selected}
                events={events}
                currentUserId={currentUserId}
                canApprove={canApprove}
                busy={busy}
                onTransition={(agentId, toState) => void doTransition(agentId, toState)}
              >
                <PolicyProbePanel
                  copy={copy}
                  form={probeForm}
                  busy={probeBusy}
                  decision={probeDecision}
                  error={probeError}
                  onFormChange={setProbeForm}
                  onSubmit={() => void submitProbe()}
                />
              </AgentDetailPanel>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
