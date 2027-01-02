import { useCallback, useEffect, useState } from "react";
import { listPolicies, savePolicy, type QuotaPolicy } from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const EMPTY: QuotaPolicy = {
  scope: "user",
  scope_id: "",
  period: "day",
  token_limit: null,
  request_limit: null,
  concurrency_limit: null,
  overflow_action: "block",
  degrade_model: null,
};

function numberOrNull(value: string): number | null {
  return value.trim() ? Number(value) : null;
}

/** 配额策略：org/role/user 三级，日/月/并发，超限阻断或降级。 */
export default function QuotaPage() {
  const [policies, setPolicies] = useState<QuotaPolicy[]>([]);
  const [form, setForm] = useState<QuotaPolicy>(EMPTY);
  const [limits, setLimits] = useState({ token: "", request: "", concurrency: "" });
  const { error, run, loading } = useAuthError();

  const reload = useCallback(() => run(() => listPolicies().then((data) => setPolicies(data.policies))), [run]);
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const set = (patch: Partial<QuotaPolicy>) => setForm((prev) => ({ ...prev, ...patch }));

  return (
    <div>
      <PageHeader title="配额策略" />
      <ErrorNote message={error} />
      <div className="card">
        <h2>设置策略</h2>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await savePolicy({
                ...form,
                token_limit: numberOrNull(limits.token),
                request_limit: numberOrNull(limits.request),
                concurrency_limit: numberOrNull(limits.concurrency),
              });
              setLimits({ token: "", request: "", concurrency: "" });
              await reload();
            });
          }}
        >
          <div className="form-row">
            <Field label="作用域">
              <select className="input" value={form.scope} onChange={(e) => set({ scope: e.target.value })}>
                <option value="user">用户</option>
                <option value="org">组织</option>
                <option value="role">角色</option>
              </select>
            </Field>
            <Field label="对象 ID（用户 ID / 组织 ID / 角色 ID）">
              <input
                className="input"
                value={form.scope_id}
                onChange={(e) => set({ scope_id: e.target.value })}
                required
              />
            </Field>
            <Field label="周期">
              <select className="input" value={form.period} onChange={(e) => set({ period: e.target.value })}>
                <option value="day">每日</option>
                <option value="month">每月</option>
                <option value="concurrent">并发</option>
              </select>
            </Field>
          </div>
          <div className="form-row">
            <Field label="Token 上限">
              <input className="input" type="number" min="1" value={limits.token} onChange={(e) => setLimits((p) => ({ ...p, token: e.target.value }))} />
            </Field>
            <Field label="请求数上限">
              <input className="input" type="number" min="1" value={limits.request} onChange={(e) => setLimits((p) => ({ ...p, request: e.target.value }))} />
            </Field>
            <Field label="并发上限">
              <input className="input" type="number" min="1" value={limits.concurrency} onChange={(e) => setLimits((p) => ({ ...p, concurrency: e.target.value }))} />
            </Field>
            <Field label="超限动作">
              <select className="input" value={form.overflow_action} onChange={(e) => set({ overflow_action: e.target.value })}>
                <option value="block">阻断（429）</option>
                <option value="degrade">降级模型</option>
              </select>
            </Field>
            {form.overflow_action === "degrade" && (
              <Field label="降级目标模型">
                <input className="input" value={form.degrade_model ?? ""} onChange={(e) => set({ degrade_model: e.target.value })} required />
              </Field>
            )}
          </div>
          <button className="btn" type="submit">
            保存策略
          </button>
        </form>
      </div>

      <DataTable loading={loading} empty={error ? "数据加载失败，请重试" : undefined} headers={["作用域", "对象", "周期", "Token", "请求数", "并发", "超限动作"]}>
        {policies.map((policy) => (
          <tr key={`${policy.scope}-${policy.scope_id}-${policy.period}`}>
            <td>{{user: "用户", org: "组织", role: "角色"}[policy.scope] ?? policy.scope}</td>
            <td className="muted">{policy.scope_id}</td>
            <td>{{day: "每日", month: "每月", concurrent: "并发"}[policy.period] ?? policy.period}</td>
            <td>{policy.token_limit ?? "不限"}</td>
            <td>{policy.request_limit ?? "不限"}</td>
            <td>{policy.concurrency_limit ?? "不限"}</td>
            <td>
              {{block: "阻断", degrade: "降级模型"}[policy.overflow_action] ?? policy.overflow_action}
              {policy.degrade_model ? ` → ${policy.degrade_model}` : ""}
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
