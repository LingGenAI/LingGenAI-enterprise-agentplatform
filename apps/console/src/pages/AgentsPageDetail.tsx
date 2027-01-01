import { Field } from "@/components/common";
import { DataTable, StatusBadge } from "@/components/common";
import type {
  AgentItem,
  AgentLifecycleEvent,
  AgentTokenItem,
  DelegationItem,
  IssuedDelegation,
  IssuedToken,
  SessionInfo,
} from "@/lib/api";
import { ACTION_LABELS, STATE_LABELS, TRANSITIONS } from "./agents-constants";

/** 详情卡面板（W39 拆分）：主页面只持状态，渲染归这三个组件。 */

export function AgentDetailCard({
  agent,
  session,
  events,
  canApprove,
  onTransition,
}: {
  agent: AgentItem;
  session: SessionInfo;
  events: AgentLifecycleEvent[];
  canApprove: boolean;
  onTransition: (agent: AgentItem, toState: string) => void;
}) {
  return (
    <div className="card" style={{ marginTop: 16 }} data-testid="agent-detail">
      <h2>
        {agent.name} · {STATE_LABELS[agent.lifecycle_state] ?? agent.lifecycle_state}
      </h2>
      <p className="muted">{agent.description || "（无描述）"}</p>
      <p className="muted">
        负责人：{agent.owner_username ?? agent.owner_id} · 成本中心：
        {agent.cost_center || "—"} · 风险：{agent.risk_tier} · 版本：v{agent.version}
        {agent.last_seen_at
          ? ` · 最后心跳：${agent.last_seen_at.replace("T", " ").slice(0, 19)}`
          : " · 尚无心跳"}
      </p>
      {agent.runtime_capabilities && Object.keys(agent.runtime_capabilities).length > 0 ? (
        <p className="muted" data-testid="agent-capabilities">
          能力上报：{formatCapabilities(agent.runtime_capabilities)}
        </p>
      ) : null}
      <h3>蓝图</h3>
      <pre
        className="muted"
        data-testid="agent-blueprint"
        style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}
      >
        {JSON.stringify(agent.blueprint, null, 2)}
      </pre>
      <div className="actions">
        {(TRANSITIONS[agent.lifecycle_state] ?? []).map((toState) => {
          const selfApproval = toState === "approved" && agent.owner_id === session.user_id;
          return (
            <button
              key={toState}
              className="btn small"
              disabled={!canApprove || selfApproval}
              title={selfApproval ? "审批人不能是负责人" : undefined}
              onClick={() => onTransition(agent, toState)}
            >
              {ACTION_LABELS[toState] ?? toState}
            </button>
          );
        })}
        {!canApprove && <span className="muted">需要 agents.approve 才能流转状态</span>}
      </div>
      <h3>生命周期记录</h3>
      <ul data-testid="agent-events">
        {events.map((event) => (
          <li key={event.id} className="muted">
            {event.from_state ?? "—"} → {event.to_state} · {event.actor_id}
            {event.reason ? ` · ${event.reason}` : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}

function formatCapabilities(caps: Record<string, unknown>): string {
  const parts: string[] = [];
  const models = Array.isArray(caps.models) ? (caps.models as string[]) : [];
  if (models.length > 0) parts.push(`模型 ${models.join(", ")}`);
  if (typeof caps.version === "string" && caps.version) parts.push(`版本 ${caps.version}`);
  const tools = Array.isArray(caps.tools) ? (caps.tools as string[]) : [];
  if (tools.length > 0) parts.push(`工具 ${tools.length} 项`);
  return parts.length > 0 ? parts.join(" · ") : JSON.stringify(caps);
}

export function TokenPanel({
  freshToken,
  tokens,
  canManage,
  isActive,
  onIssue,
  onRevoke,
}: {
  freshToken: IssuedToken | null;
  tokens: AgentTokenItem[];
  canManage: boolean;
  isActive: boolean;
  onIssue: () => void;
  onRevoke: (tokenId: string) => void;
}) {
  return (
    <>
      <h3>访问凭证（Agent Token）</h3>
      {freshToken && (
        <div className="card" data-testid="token-once" style={{ marginTop: 8 }}>
          <p>
            <strong>明文凭证（仅此一次显示，请立即保存）：</strong>
          </p>
          <pre data-testid="token-plaintext" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
            {freshToken.token}
          </pre>
          <p className="muted">有效期至 {freshToken.expires_at}</p>
        </div>
      )}
      <div className="actions">
        {canManage &&
          (isActive ? (
            <button className="btn small" onClick={onIssue}>
              签发凭证
            </button>
          ) : (
            <span className="muted">仅「运行中」状态的智能体可签发凭证</span>
          ))}
      </div>
      <DataTable headers={["凭证", "设备", "签发人", "过期时间", "撤销", "使用次数", "操作"]}>
        {tokens.map((token) => (
          <tr key={token.id}>
            <td className="muted">…{token.key_hint}</td>
            <td className="muted">{token.device_id || "—"}</td>
            <td className="muted">{token.issued_by}</td>
            <td className="muted">{token.expires_at}</td>
            <td>
              <StatusBadge
                status={
                  token.revoked_at ? "已撤销" : new Date(token.expires_at) > new Date() ? "有效" : "已过期"
                }
              />
            </td>
            <td className="muted">{token.use_count}</td>
            <td>
              {canManage && !token.revoked_at && (
                <button className="btn danger small" onClick={() => onRevoke(token.id)}>
                  撤销
                </button>
              )}
            </td>
          </tr>
        ))}
        {tokens.length === 0 && (
          <tr>
            <td colSpan={7} className="muted">
              暂无凭证
            </td>
          </tr>
        )}
      </DataTable>
    </>
  );
}

export function DelegationPanel({
  freshDelegation,
  delegations,
  canManage,
  isActive,
  agents,
  selectedId,
  form,
  onFormChange,
  onSubmit,
  onRevoke,
}: {
  freshDelegation: IssuedDelegation | null;
  delegations: DelegationItem[];
  canManage: boolean;
  isActive: boolean;
  agents: AgentItem[];
  selectedId: string;
  form: { to_agent_id: string; scope: string };
  onFormChange: (next: { to_agent_id: string; scope: string }) => void;
  onSubmit: () => void;
  onRevoke: (delegationId: string) => void;
}) {
  return (
    <>
      <h3>委托（OBO）</h3>
      {freshDelegation && (
        <div className="card" data-testid="delegation-once" style={{ marginTop: 8 }}>
          <p>
            <strong>委托凭证（仅此一次显示，请立即交给受托智能体）：</strong>
          </p>
          <pre data-testid="delegation-plaintext" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
            {freshDelegation.token}
          </pre>
          <p className="muted">
            授权范围 {freshDelegation.scope} · 有效期至 {freshDelegation.expires_at}
          </p>
        </div>
      )}
      {canManage && isActive && (
        <form
          className="form-row"
          data-testid="delegation-form"
          onSubmit={(event) => {
            event.preventDefault();
            onSubmit();
          }}
        >
          <Field label="受托智能体">
            <select
              className="input"
              aria-label="受托智能体"
              required
              value={form.to_agent_id}
              onChange={(event) => onFormChange({ ...form, to_agent_id: event.target.value })}
            >
              <option value="">选择…</option>
              {agents
                .filter((candidate) => candidate.id !== selectedId && candidate.lifecycle_state === "active")
                .map((candidate) => (
                  <option key={candidate.id} value={candidate.id}>
                    {candidate.name}
                  </option>
                ))}
            </select>
          </Field>
          <Field label="授权范围（动作模式，如 tool.read / tool.*）">
            <input
              className="input"
              required
              placeholder="tool.read"
              value={form.scope}
              onChange={(event) => onFormChange({ ...form, scope: event.target.value })}
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            签发委托
          </button>
        </form>
      )}
      <DataTable headers={["方向", "对方", "范围", "深度", "状态", "使用次数", "操作"]}>
        {delegations.map((delegation) => {
          const outgoing = delegation.from_agent_id === selectedId;
          return (
            <tr key={delegation.id}>
              <td>{outgoing ? "授出" : "受托"}</td>
              <td className="muted">
                {outgoing ? delegation.to_agent_id : delegation.from_agent_id}
              </td>
              <td className="muted">{delegation.scope}</td>
              <td className="muted">
                {delegation.parent_delegation_id ? `第 ${delegation.depth ?? "?"} 跳` : "根"}
              </td>
              <td>
                <StatusBadge
                  status={
                    delegation.revoked_at
                      ? "已撤销"
                      : new Date(delegation.expires_at) > new Date()
                        ? "有效"
                        : "已过期"
                  }
                />
              </td>
              <td className="muted">{delegation.use_count}</td>
              <td>
                {canManage && !delegation.revoked_at && (
                  <button className="btn danger small" onClick={() => onRevoke(delegation.id)}>
                    撤销
                  </button>
                )}
              </td>
            </tr>
          );
        })}
        {delegations.length === 0 && (
          <tr>
            <td colSpan={7} className="muted">
              暂无委托
            </td>
          </tr>
        )}
      </DataTable>
    </>
  );
}
