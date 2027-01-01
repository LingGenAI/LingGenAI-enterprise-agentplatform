import { useCallback, useEffect, useState } from "react";
import {
  createRule,
  deleteRule,
  fetchManagedSettings,
  listAgents,
  listRules,
  putManagedSettings,
  toggleRule,
  type AgentItem,
  type ManagedSettings,
  type PolicyRuleItem,
  type SessionInfo,
} from "@/lib/api";
import { hasPermission } from "@/lib/permissions";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const EFFECT_LABELS: Record<string, string> = {
  allow: "允许",
  ask: "需审批",
  block: "禁止",
};

const EMPTY_FORM = {
  name: "",
  action: "",
  resource: "",
  effect: "allow",
  description: "",
  agent_id: "",
};/** 策略规则（W5/W6 策略引擎的管理面）+ 组织管控（W11 managed limits）。 */
export default function PolicyPage({ session }: { session: SessionInfo }) {
  const [rules, setRules] = useState<PolicyRuleItem[]>([]);
  const [form, setForm] = useState(EMPTY_FORM);
  const [agents, setAgents] = useState<AgentItem[]>([]);
  const [managed, setManaged] = useState<ManagedSettings | null>(null);
  const [managedForm, setManagedForm] = useState({
    token: "",
    delegation: "",
    locked: "",
    mode: "",
  });
  const { error, run } = useAuthError();
  const canManage = hasPermission(session.roles, "policy.manage");

  const reload = useCallback(
    () => run(async () => setRules((await listRules()).rules)),
    [run],
  );
  const reloadManaged = useCallback(
    () =>
      run(async () => {
        const settings = await fetchManagedSettings();
        setManaged(settings);
        setManagedForm({
          token: String(settings.agent_token_max_ttl),
          delegation: String(settings.delegation_max_ttl),
          locked: (settings.locked_tools ?? []).join(", "),
          mode: settings.max_runtime_mode ?? "",
        });
      }),
    [run],
  );
  const reloadAgents = useCallback(
    () => run(async () => setAgents((await listAgents()).agents)),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
    if (canManage) {
      void Promise.resolve().then(reloadManaged);
      void Promise.resolve().then(reloadAgents);
    }
  }, [reload, reloadManaged, reloadAgents, canManage]);

  const act = (action: () => Promise<unknown>) =>
    void run(async () => {
      await action();
      await reload();
    });

  const submit = () =>
    run(async () => {
      await createRule({
        name: form.name,
        action: form.action,
        effect: form.effect,
        resource: form.resource.trim() || "*",
        description: form.description,
        ...(form.agent_id ? { agent_id: form.agent_id } : {}),
      });
      setForm(EMPTY_FORM);
      await reload();
    });

  const submitManaged = () =>
    run(async () => {
      const token = Number.parseInt(managedForm.token, 10);
      const delegation = Number.parseInt(managedForm.delegation, 10);
      const locked = managedForm.locked
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean);
      const updated = await putManagedSettings({
        ...(Number.isFinite(token) ? { agent_token_max_ttl: token } : {}),
        ...(Number.isFinite(delegation) ? { delegation_max_ttl: delegation } : {}),
        ...(locked.length >= 0 && managedForm.locked.trim() !== "" ? { locked_tools: locked } : {}),
        max_runtime_mode: managedForm.mode,  // the dropdown is save-as-shown ('' = no ceiling)
      });
      setManaged(updated);
    });

  return (
    <div>
      <PageHeader title="策略规则" />
      <ErrorNote message={error} />
      <p className="muted">
        动作模式支持精确（tool.read）或尾部通配（tool.*）；未匹配任何规则的动作默认
        <strong>禁止</strong>（fail-closed）。「需审批」由 agent.action 审批流受理。
      </p>

      <DataTable headers={["名称", "动作", "资源", "判定", "作用域", "状态", "操作"]}>
        {rules.map((rule) => (
          <tr key={rule.id}>
            <td>{rule.name}</td>
            <td className="muted">{rule.action}</td>
            <td className="muted">{rule.resource}</td>
            <td>
              <StatusBadge status={EFFECT_LABELS[rule.effect] ?? rule.effect} />
            </td>
            <td className="muted">
              {rule.agent_id
                ? (agents.find((agent) => agent.id === rule.agent_id)?.name ??
                  rule.agent_id)
                : "组织"}
            </td>
            <td>
              <StatusBadge
                status={rule.enabled ? "启用" : "停用"}
              />
            </td>
            <td>
              <div className="actions">
                {canManage && (
                  <>
                    <button
                      className="btn secondary small"
                      onClick={() => act(() => toggleRule(rule.id, !rule.enabled))}
                    >
                      {rule.enabled ? "停用" : "启用"}
                    </button>
                    <button
                      className="btn danger small"
                      onClick={() => act(() => deleteRule(rule.id))}
                    >
                      删除
                    </button>
                  </>
                )}
              </div>
            </td>
          </tr>
        ))}
        {rules.length === 0 && (
          <tr>
            <td colSpan={7} className="muted">
              暂无规则——所有智能体动作当前默认禁止
            </td>
          </tr>
        )}
      </DataTable>

      {canManage && managed && (
        <div className="card" style={{ marginTop: 16 }}>
          <h2>组织管控（凭证时长上限）</h2>
          <p className="muted">
            新签发的智能体凭证与委托将被收紧到该上限（只能调低，不能超过默认 3600 秒）。
            {!managed.configured && " 当前为默认值。"}
          </p>
          <form
            className="form-row"
            data-testid="managed-form"
            onSubmit={(event) => {
              event.preventDefault();
              void submitManaged();
            }}
          >
            <Field label="凭证 TTL 上限（秒）">
              <input
                className="input"
                type="number"
                min={1}
                max={3600}
                required
                aria-label="凭证 TTL 上限"
                value={managedForm.token}
                onChange={(event) =>
                  setManagedForm({ ...managedForm, token: event.target.value })
                }
              />
            </Field>
            <Field label="委托 TTL 上限（秒）">
              <input
                className="input"
                type="number"
                min={1}
                max={3600}
                required
                aria-label="委托 TTL 上限"
                value={managedForm.delegation}
                onChange={(event) =>
                  setManagedForm({ ...managedForm, delegation: event.target.value })
                }
              />
            </Field>
            <Field label="锁定工具集（逗号分隔，空=未锁定）">
              <input
                className="input"
                aria-label="锁定工具集"
                placeholder="Read, Grep"
                value={managedForm.locked}
                onChange={(event) =>
                  setManagedForm({ ...managedForm, locked: event.target.value })
                }
              />
            </Field>
            <Field label="运行模式上限（W29）">
              <select
                className="input"
                aria-label="运行模式上限"
                value={managedForm.mode}
                onChange={(event) =>
                  setManagedForm({ ...managedForm, mode: event.target.value })
                }
              >
                <option value="">不限制</option>
                <option value="default">default（逐工具确认）</option>
                <option value="acceptEdits">acceptEdits（自动接受编辑）</option>
                <option value="bypassPermissions">bypassPermissions（跳过确认）</option>
              </select>
            </Field>
            <button className="btn" type="submit" style={{ alignSelf: "end" }}>
              保存
            </button>
          </form>
        </div>
      )}

      {canManage && (
        <div className="card" style={{ marginTop: 16 }}>
          <h2>新增规则</h2>
          <form
            className="form-row"
            data-testid="rule-create-form"
            onSubmit={(event) => {
              event.preventDefault();
              void submit();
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
            <Field label="动作（精确或尾部 *）">
              <input
                className="input"
                required
                placeholder="tool.write"
                value={form.action}
                onChange={(event) => setForm({ ...form, action: event.target.value })}
              />
            </Field>
            <Field label="资源（留空 = 不限）">
              <input
                className="input"
                placeholder="repo:acme 或留空"
                value={form.resource}
                onChange={(event) => setForm({ ...form, resource: event.target.value })}
              />
            </Field>
            <Field label="判定">
              <select
                className="input"
                aria-label="判定"
                value={form.effect}
                onChange={(event) => setForm({ ...form, effect: event.target.value })}
              >
                <option value="allow">allow（允许）</option>
                <option value="ask">ask（需审批）</option>
                <option value="block">block（禁止）</option>
              </select>
            </Field>
            <Field label="适用智能体（默认组织级）">
              <select
                className="input"
                aria-label="适用智能体"
                value={form.agent_id}
                onChange={(event) =>
                  setForm({ ...form, agent_id: event.target.value })
                }
              >
                <option value="">组织级（全部智能体）</option>
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.id}>
                    {agent.name}
                  </option>
                ))}
              </select>
            </Field>
            <button className="btn" type="submit" style={{ alignSelf: "end" }}>
              创建
            </button>
          </form>
        </div>
      )}
      {!canManage && <p className="muted">需要 policy.manage 权限才能维护策略规则</p>}
    </div>
  );
}
