import { useCallback, useEffect, useState } from "react";
import {
  createServiceAccount,
  createServiceToken,
  getServiceAccounts,
  revokeServiceToken,
  setServiceAccountStatus,
  updateServiceAccount,
  type IssuedServiceToken,
  type ServiceAccountItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const EMPTY_ACCOUNT = { name: "", description: "", roles: "" };

function parseList(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function accountStatusLabel(status: string): { text: string; tone: string } {
  return status === "active"
    ? { text: "启用", tone: "ok" }
    : { text: "已停用", tone: "warn" };
}

function tokenStatusLabel(status: string): { text: string; tone: string } {
  switch (status) {
    case "active":
      return { text: "有效", tone: "ok" };
    case "revoked":
      return { text: "已吊销", tone: "warn" };
    default:
      return { text: status, tone: "warn" };
  }
}

function shortDate(value: string | null): string {
  return value ? value.slice(0, 10) : "—";
}

/** 服务账号：组织内的非人类身份，指派角色并签发/吊销网关服务令牌（eap_svc_…）。 */
export default function ServiceAccountsPage() {
  const [accounts, setAccounts] = useState<ServiceAccountItem[]>([]);
  const [form, setForm] = useState(EMPTY_ACCOUNT);
  const [roleEdits, setRoleEdits] = useState<Record<string, string>>({});
  const [tokenForms, setTokenForms] = useState<
    Record<string, { name: string; days: string; scope: string }>
  >({});
  const [revealed, setRevealed] = useState<(IssuedServiceToken & { account: string }) | null>(null);
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () =>
      run(async () => {
        setAccounts((await getServiceAccounts()).accounts);
      }),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const tokenFormFor = (id: string) =>
    tokenForms[id] ?? { name: "", days: "90", scope: "agent.use" };

  const toggleStatus = (account: ServiceAccountItem) =>
    run(async () => {
      const next = account.status === "active" ? "disabled" : "active";
      await setServiceAccountStatus(account.id, next);
      setNotice(`服务账号 ${account.name} 已${next === "active" ? "启用" : "停用（其全部令牌立即失效）"}`);
      await reload();
    });

  const saveRoles = (account: ServiceAccountItem) =>
    run(async () => {
      const roles = parseList(
        roleEdits[account.id] ?? account.roles.map((role) => role.name).join(", "),
      );
      await updateServiceAccount(account.id, { roles });
      setNotice(`服务账号 ${account.name} 的角色已更新为 ${roles.join("、") || "（无）"}`);
      await reload();
    });

  const issueToken = (account: ServiceAccountItem) =>
    run(async () => {
      const draft = tokenFormFor(account.id);
      const days = Number(draft.days);
      const issued = await createServiceToken(account.id, {
        name: draft.name.trim(),
        expires_in_days: Number.isFinite(days) && days > 0 ? days : undefined,
        scopes: [draft.scope],
      });
      setRevealed({ ...issued, account: account.name });
      setTokenForms({ ...tokenForms, [account.id]: { name: "", days: "90", scope: "agent.use" } });
      setNotice(`已为 ${account.name} 签发服务令牌「${issued.name}」（作用域 ${draft.scope}）`);
      await reload();
    });

  const revoke = (account: ServiceAccountItem, tokenId: string, tokenName: string) =>
    run(async () => {
      await revokeServiceToken(account.id, tokenId);
      setNotice(`已吊销 ${account.name} 的令牌「${tokenName}」`);
      await reload();
    });

  return (
    <div>
      <PageHeader title="服务账号" />
      <ErrorNote message={error} />
      <p className="muted">
        服务账号是组织内的非人类身份（不占用户席位、不能登录控制台），用于系统间集成。为其指派角色后签发服务令牌
        <code>eap_svc_…</code>（仅签发时显示一次）。作用域三选一（V1.2 C5）：
        <code>agent.use</code> 网关全量（模型、上下文、预设、技能、MCP 代理、平台 MCP 端点）；
        <code>agent.read</code> 网关只读（模型列表 / bootstrap / 检索 / 技能下载，不可对话推理与 MCP 工具调用）；
        <code>console.read</code> 管理面审计（审计检索 / 完整性校验 / NDJSON 导出，仍需账号角色含
        <code>audit.view</code>）。其余管理面接口仍只接受人员会话。停用服务账号会立即使其全部令牌失效。
      </p>
      {notice && <p className="muted">{notice}</p>}

      {revealed && (
        <div className="card">
          <h2>服务令牌（只显示这一次）</h2>
          <p className="muted">
            {revealed.account} 的令牌「{revealed.name}」 · 作用域 {revealed.scopes.join(", ")} · 到期{" "}
            {revealed.expires_at.slice(0, 10)}
          </p>
          <pre style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>{revealed.token}</pre>
          <button className="btn small secondary" type="button" onClick={() => setRevealed(null)}>
            我已保存，关闭
          </button>
        </div>
      )}

      <div className="card">
        <h2>新建服务账号</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              const roles = parseList(form.roles);
              await createServiceAccount({
                name: form.name.trim(),
                description: form.description.trim() || undefined,
                roles: roles.length ? roles : undefined,
              });
              setNotice(`已创建服务账号 ${form.name.trim()}（可继续签发服务令牌）`);
              setForm(EMPTY_ACCOUNT);
              await reload();
            });
          }}
        >
          <Field label="名称">
            <input
              className="input"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              placeholder="如 ci-sync"
              required
            />
          </Field>
          <Field label="说明">
            <input
              className="input"
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
              placeholder="用途（可选）"
            />
          </Field>
          <Field label="角色（可选）">
            <input
              className="input"
              value={form.roles}
              onChange={(e) => setForm({ ...form, roles: e.target.value })}
              placeholder="逗号分隔，如 user 或 builtin:user"
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            创建
          </button>
        </form>
      </div>

      {accounts.map((account) => {
        const badge = accountStatusLabel(account.status);
        const draft = tokenFormFor(account.id);
        return (
          <div className="card" key={account.id}>
            <h2>
              {account.name}{" "}
              <span className={`badge ${badge.tone}`}>{badge.text}</span>
            </h2>
            <p className="muted">
              {account.description || "（无说明）"} · 角色：
              {account.roles.length ? account.roles.map((role) => role.name).join("、") : "（无）"}
              {" "}· 最近使用：{shortDate(account.last_used_at)} · 创建于 {shortDate(account.created_at)}
            </p>
            <div className="form-row">
              <Field label="角色（逗号分隔）">
                <input
                  className="input"
                  value={roleEdits[account.id] ?? account.roles.map((role) => role.name).join(", ")}
                  onChange={(e) => setRoleEdits({ ...roleEdits, [account.id]: e.target.value })}
                />
              </Field>
              <button
                className="btn small"
                type="button"
                style={{ alignSelf: "end" }}
                onClick={() => void saveRoles(account)}
              >
                保存角色
              </button>
              <button
                className="btn small secondary"
                type="button"
                style={{ alignSelf: "end" }}
                onClick={() => void toggleStatus(account)}
              >
                {account.status === "active" ? "停用" : "启用"}
              </button>
            </div>

            <h3>服务令牌</h3>
            <DataTable
              loading={loading}
              empty="尚未签发令牌"
              headers={["令牌", "作用域", "状态", "到期", "最近使用", "操作"]}
            >
              {account.tokens.map((token) => {
                const tokenBadge = tokenStatusLabel(token.status);
                return (
                  <tr key={token.id}>
                    <td>{token.name}</td>
                    <td className="muted">{token.scopes.join(", ")}</td>
                    <td>
                      <span className={`badge ${tokenBadge.tone}`}>{tokenBadge.text}</span>
                    </td>
                    <td className="muted">{shortDate(token.expires_at)}</td>
                    <td className="muted">{shortDate(token.last_used_at)}</td>
                    <td>
                      {token.status === "active" && (
                        <button
                          className="btn small secondary"
                          type="button"
                          onClick={() => void revoke(account, token.id, token.name)}
                        >
                          吊销
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </DataTable>

            <form
              className="form-row"
              onSubmit={(event) => {
                event.preventDefault();
                void issueToken(account);
              }}
            >
              <Field label="新令牌名称">
                <input
                  className="input"
                  value={draft.name}
                  onChange={(e) =>
                    setTokenForms({ ...tokenForms, [account.id]: { ...draft, name: e.target.value } })
                  }
                  placeholder="如 sync-nightly"
                  required
                />
              </Field>
              <Field label="有效期（天）">
                <input
                  className="input"
                  style={{ width: 90 }}
                  value={draft.days}
                  inputMode="numeric"
                  onChange={(e) =>
                    setTokenForms({ ...tokenForms, [account.id]: { ...draft, days: e.target.value } })
                  }
                />
              </Field>
              <Field label="作用域">
                <select
                  className="input"
                  value={draft.scope}
                  onChange={(e) =>
                    setTokenForms({ ...tokenForms, [account.id]: { ...draft, scope: e.target.value } })
                  }
                >
                  <option value="agent.use">agent.use · 网关全量</option>
                  <option value="agent.read">agent.read · 网关只读</option>
                  <option value="console.read">console.read · 管理面审计</option>
                </select>
              </Field>
              <button className="btn small" type="submit" style={{ alignSelf: "end" }}>
                签发令牌
              </button>
            </form>
          </div>
        );
      })}
    </div>
  );
}
