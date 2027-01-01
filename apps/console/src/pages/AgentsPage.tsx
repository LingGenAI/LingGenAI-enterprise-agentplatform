import { useCallback, useEffect, useMemo, useState } from "react";
import {
  agentEvents,
  createAgent,
  grantDelegation,
  issueAgentToken,
  listAgents,
  listAgentTokens,
  listDelegations,
  revokeAgentToken,
  revokeDelegation,
  transitionAgent,
  type AgentItem,
  type AgentLifecycleEvent,
  type AgentTokenItem,
  type DelegationItem,
  type IssuedDelegation,
  type IssuedToken,
  type SessionInfo,
} from "@/lib/api";
import { hasPermission } from "@/lib/permissions";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";
import { STATE_LABELS } from "./agents-constants";
import { AgentDetailCard, DelegationPanel, TokenPanel } from "./AgentsPageDetail";




const EMPTY_FORM = { name: "", description: "", cost_center: "", risk_tier: "medium" };

const EMPTY_DELEGATION_FORM = { to_agent_id: "", scope: "" };

/** 智能体花名册（Track A A0）：列表/筛选、蓝图与生命周期、登记与流转。 */

function filterAgents(
  agents: AgentItem[],
  query: string,
  stateFilter: string,
): AgentItem[] {
  const tokens = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return agents.filter((agent) => {
    if (stateFilter !== "all" && agent.lifecycle_state !== stateFilter) return false;
    if (tokens.length === 0) return true;
    const haystack = [agent.name, agent.description, agent.owner_username ?? "", agent.cost_center]
      .join(" ")
      .toLowerCase();
    return tokens.every((token) => haystack.includes(token));
  });
}

export default function AgentsPage({ session }: { session: SessionInfo }) {
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [query, setQuery] = useState("");
  const [stateFilter, setStateFilter] = useState("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [events, setEvents] = useState<AgentLifecycleEvent[]>([]);
  const [form, setForm] = useState(EMPTY_FORM);
  const [tokens, setTokens] = useState<AgentTokenItem[]>([]);
  const [freshToken, setFreshToken] = useState<IssuedToken | null>(null);
  const [delegations, setDelegations] = useState<DelegationItem[]>([]);
  const [freshDelegation, setFreshDelegation] = useState<IssuedDelegation | null>(null);
  const [delegationForm, setDelegationForm] = useState(EMPTY_DELEGATION_FORM);
  const { error, run } = useAuthError();
  const canManage = hasPermission(session.roles, "agents.manage");
  const canApprove = hasPermission(session.roles, "agents.approve");

  const reload = useCallback(
    () => run(async () => setAgents((await listAgents()).agents)),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const reloadTokens = useCallback(
    (agentId: string) =>
      run(async () => setTokens((await listAgentTokens(agentId)).tokens)),
    [run],
  );

  const reloadDelegations = useCallback(
    (agentId: string) =>
      run(async () => setDelegations((await listDelegations(agentId)).delegations)),
    [run],
  );

  const select = (id: string) => {
    setSelectedId(id);
    setEvents([]);
    setTokens([]);
    setFreshToken(null);
    setDelegations([]);
    setFreshDelegation(null);
    setDelegationForm(EMPTY_DELEGATION_FORM);
    void run(async () => setEvents((await agentEvents(id)).events));
    // Token/delegation listings need agents.manage: avoid a guaranteed 403.
    if (canManage) {
      void reloadTokens(id);
      void reloadDelegations(id);
    }
  };

  const withSelected = (fn: (agent: AgentItem) => Promise<void>) => () => {
    if (!selected) return;
    void run(() => fn(selected));
  };

  const submitCreate = () =>
    run(async () => {
      const created = await createAgent({
        name: form.name,
        description: form.description,
        cost_center: form.cost_center,
        risk_tier: form.risk_tier,
      });
      setForm(EMPTY_FORM);
      setAgents((await listAgents()).agents);
      setSelectedId(created.id);
      setEvents((await agentEvents(created.id)).events);
    });

  const doTransition = (agent: AgentItem, toState: string) =>
    run(async () => {
      await transitionAgent(agent.id, toState);
      setAgents((await listAgents()).agents);
      setEvents((await agentEvents(agent.id)).events);
      if (toState === "suspended" || toState === "retired") {
        // 挂起/退役即时全撤凭证与双向委托：刷新面板反映撤销。
        await reloadTokens(agent.id);
        await reloadDelegations(agent.id);
        setFreshToken(null);
        setFreshDelegation(null);
      }
    });

  const doIssueToken = withSelected(async (agent) => {
    const issued = await issueAgentToken(agent.id);
    setFreshToken(issued);
    await reloadTokens(agent.id);
  });

  const doRevokeToken = (tokenId: string) => {
    if (!selected) return;
    void run(async () => {
      await revokeAgentToken(tokenId);
      await reloadTokens(selected.id);
    });
  };

  const submitDelegation = withSelected(async (agent) => {
    const granted = await grantDelegation(agent.id, {
      to_agent_id: delegationForm.to_agent_id,
      scope: delegationForm.scope,
    });
    setFreshDelegation(granted);
    setDelegationForm(EMPTY_DELEGATION_FORM);
    await reloadDelegations(agent.id);
  });

  const doRevokeDelegation = (delegationId: string) => {
    void run(async () => {
      await revokeDelegation(delegationId);
      if (selected) await reloadDelegations(selected.id);
    });
  };

  const filtered = useMemo(
    () => filterAgents(agents, query, stateFilter),
    [agents, query, stateFilter],
  );

  const selected = agents.find((agent) => agent.id === selectedId) ?? null;

  return (
    <div>
      <PageHeader title="智能体花名册" />
      <ErrorNote message={error} />

      <div className="card">
        <div className="actions">
          <select
            className="input"
            aria-label="状态筛选"
            value={stateFilter}
            onChange={(event) => setStateFilter(event.target.value)}
          >
            <option value="all">全部状态</option>
            {Object.entries(STATE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
          <input
            className="input"
            aria-label="搜索智能体"
            placeholder="搜索名称 / 负责人 / 成本中心"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
      </div>

      <DataTable headers={["名称", "负责人", "成本中心", "风险", "最后心跳", "状态", "操作"]}>
        {filtered.map((agent) => (
          <tr key={agent.id}>
            <td>{agent.name}</td>
            <td>{agent.owner_username ?? agent.owner_id}</td>
            <td className="muted">{agent.cost_center || "—"}</td>
            <td>{agent.risk_tier}</td>
            <td className="muted">
              {agent.last_seen_at
                ? agent.last_seen_at.replace("T", " ").slice(0, 19)
                : "—"}
            </td>
            <td>
              <StatusBadge status={STATE_LABELS[agent.lifecycle_state] ?? agent.lifecycle_state} />
            </td>
            <td>
              <button className="btn secondary small" onClick={() => select(agent.id)}>
                查看
              </button>
            </td>
          </tr>
        ))}
        {filtered.length === 0 && (
          <tr>
            <td colSpan={7} className="muted">
              暂无智能体
            </td>
          </tr>
        )}
      </DataTable>

      {selected && (
        <>
          <AgentDetailCard
            agent={selected}
            session={session}
            events={events}
            canApprove={canApprove}
            onTransition={(agent, toState) => void doTransition(agent, toState)}
          />
          <TokenPanel
            freshToken={freshToken}
            tokens={tokens}
            canManage={canManage}
            isActive={selected.lifecycle_state === "active"}
            onIssue={doIssueToken}
            onRevoke={doRevokeToken}
          />
          <DelegationPanel
            freshDelegation={freshDelegation}
            delegations={delegations}
            canManage={canManage}
            isActive={selected.lifecycle_state === "active"}
            agents={agents}
            selectedId={selected.id}
            form={delegationForm}
            onFormChange={setDelegationForm}
            onSubmit={() => void submitDelegation()}
            onRevoke={doRevokeDelegation}
          />
        </>
      )}

      {canManage && (
        <div className="card" style={{ marginTop: 16 }}>
          <h2>登记智能体</h2>          <h2>登记智能体</h2>
          <form
            className="form-row"
            data-testid="agent-create-form"
            onSubmit={(event) => {
              event.preventDefault();
              void submitCreate();
            }}
          >
            <Field label="名称">
              <input
                className="input"
                required
                value={form.name}
                onChange={(event) => setForm({ ...form, name: event.target.value })}
              />
            </Field>
            <Field label="描述">
              <input
                className="input"
                value={form.description}
                onChange={(event) => setForm({ ...form, description: event.target.value })}
              />
            </Field>
            <Field label="成本中心">
              <input
                className="input"
                value={form.cost_center}
                onChange={(event) => setForm({ ...form, cost_center: event.target.value })}
              />
            </Field>
            <Field label="风险等级">
              <select
                className="input"
                value={form.risk_tier}
                onChange={(event) => setForm({ ...form, risk_tier: event.target.value })}
              >
                <option value="low">low</option>
                <option value="medium">medium</option>
                <option value="high">high</option>
              </select>
            </Field>
            <button className="btn" type="submit" style={{ alignSelf: "end" }}>
              创建
            </button>
          </form>
        </div>
      )}
    </div>
  );
}
