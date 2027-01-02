import { useCallback, useEffect, useState } from "react";
import {
  createResourceGrant,
  listResourceGrants,
  revokeResourceGrant,
  type ResourceGrantItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field } from "@/components/common";
import { useAuthError } from "@/pages/use-auth-error";

const TYPE_LABELS: Record<string, string> = {
  context_source: "知识源",
  mcp_server: "MCP 服务器",
  model: "模型",
  credential: "组织凭证",
  preset: "预设",
  skill: "技能包",
};

export function formatGrantExpiry(grant: Pick<ResourceGrantItem, "expires_at" | "expired">): string {
  if (!grant.expires_at) return "永久";
  const stamp = grant.expires_at.replace("T", " ").replace("Z", " UTC");
  return grant.expired ? `${stamp}（已过期）` : stamp;
}

interface GrantPanelProps {
  resourceType: string;
  resourceId: string;
  onClose?: () => void;
}

/** 资源页内嵌的授权面板：查看 / 授予（可带到期时间）/ 撤销单个资源的资源级授权（V1.2 C3）。 */
export default function GrantPanel({ resourceType, resourceId, onClose }: GrantPanelProps) {
  const [grants, setGrants] = useState<ResourceGrantItem[]>([]);
  const [principalType, setPrincipalType] = useState("user");
  const [principalId, setPrincipalId] = useState("");
  const [level, setLevel] = useState("access");
  const [expiresAt, setExpiresAt] = useState("");
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const levelLocked = resourceType === "preset" || resourceType === "skill";
  const effectiveLevel = levelLocked ? "manage" : level;

  const reload = useCallback(
    () =>
      run(async () => {
        const result = await listResourceGrants(resourceType, resourceId);
        setGrants(result.grants);
      }),
    [run, resourceType, resourceId],
  );

  useEffect(() => {
    void reload();
  }, [reload]);

  return (
    <div className="card">
      <h2>
        资源授权 · {TYPE_LABELS[resourceType] ?? resourceType} <code>{resourceId}</code>
        {onClose && (
          <button
            className="btn secondary small"
            type="button"
            style={{ marginLeft: 12 }}
            onClick={onClose}
          >
            关闭
          </button>
        )}
      </h2>
      <ErrorNote message={error} />
      {notice && <p className="muted">{notice}</p>}
      <p className="muted">
        <b>访问（access）</b>：越过 visible_roles 看到/使用该资源（组织凭证一旦有任何未过期授权即变为白名单）。
        <b>管理（manage）</b>：无需模块权限即可管理该资源（预设与技能包仅支持 manage）。到期时间留空表示永久；
        到期后授权自动失效，但仍保留在列表中并标记「已过期」。
      </p>
      <form
        className="form-row"
        onSubmit={(event) => {
          event.preventDefault();
          const principal = principalId.trim();
          if (!principal) return;
          void run(async () => {
            await createResourceGrant({
              resource_type: resourceType,
              resource_id: resourceId,
              principal_type: principalType,
              principal_id: principal,
              level: effectiveLevel,
              ...(expiresAt.trim() ? { expires_at: expiresAt.trim() } : {}),
            });
            setNotice(`已授权 ${principalType === "team" ? "团队" : "用户"} ${principal}`);
            setPrincipalId("");
            setExpiresAt("");
            await reload();
          });
        }}
      >
        <Field label="主体类型">
          <select
            className="input"
            value={principalType}
            onChange={(e) => setPrincipalType(e.target.value)}
          >
            <option value="user">用户（user）</option>
            <option value="team">团队（team）</option>
          </select>
        </Field>
        <Field label="主体 ID">
          <input
            className="input"
            value={principalId}
            onChange={(e) => setPrincipalId(e.target.value)}
            placeholder="用户 id 或团队 id"
          />
        </Field>
        <Field label="级别">
          <select
            className="input"
            value={effectiveLevel}
            disabled={levelLocked}
            onChange={(e) => setLevel(e.target.value)}
          >
            <option value="access">访问（access）</option>
            <option value="manage">管理（manage）</option>
          </select>
        </Field>
        <Field label="到期时间（ISO-8601，可空）">
          <input
            className="input"
            value={expiresAt}
            onChange={(e) => setExpiresAt(e.target.value)}
            placeholder="如 2027-06-30T18:00:00+08:00"
          />
        </Field>
        <button className="btn small" type="submit">
          授权
        </button>
      </form>
      <DataTable
        loading={loading}
        empty="该资源暂无资源级授权（按角色可见性生效）"
        headers={["主体", "主体类型", "级别", "到期", "授权人", "操作"]}
      >
        {grants.map((grant) => (
          <tr key={grant.id}>
            <td>{grant.principal_label}</td>
            <td className="muted">{grant.principal_type === "team" ? "团队" : "用户"}</td>
            <td>{grant.level === "manage" ? "管理（manage）" : "访问（access）"}</td>
            <td className="muted">{formatGrantExpiry(grant)}</td>
            <td className="muted">{grant.granted_by || "—"}</td>
            <td>
              <button
                className="btn small secondary"
                type="button"
                onClick={() =>
                  void run(async () => {
                    await revokeResourceGrant({
                      resource_type: resourceType,
                      resource_id: resourceId,
                      principal_type: grant.principal_type,
                      principal_id: grant.principal_id,
                    });
                    setNotice(`已撤销 ${grant.principal_label} 的授权`);
                    await reload();
                  })
                }
              >
                撤销
              </button>
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
