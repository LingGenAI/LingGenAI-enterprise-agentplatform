import { useState } from "react";
import {
  createResourceGrant,
  listResourceGrants,
  revokeResourceGrant,
  type ResourceGrantItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader } from "@/components/common";
import { formatGrantExpiry } from "@/components/GrantPanel";
import { useAuthError } from "./use-auth-error";

const RESOURCE_TYPES: { value: string; label: string }[] = [
  { value: "context_source", label: "知识源" },
  { value: "mcp_server", label: "MCP 服务器" },
  { value: "model", label: "模型" },
  { value: "credential", label: "组织凭证" },
  { value: "preset", label: "预设" },
  { value: "skill", label: "技能包" },
];

const TYPE_LABELS: Record<string, string> = Object.fromEntries(
  RESOURCE_TYPES.map((item) => [item.value, item.label]),
);

function levelLabel(level: string): string {
  return level === "manage" ? "管理（manage）" : "访问（access）";
}

/** 资源级授权：在模块权限之上，把单个资源授权给指定用户或团队（V1.1 B8）。 */
export default function ResourceGrantsPage() {
  const [resourceType, setResourceType] = useState("context_source");
  const [resourceId, setResourceId] = useState("");
  const [queried, setQueried] = useState<{ type: string; id: string } | null>(null);
  const [grants, setGrants] = useState<ResourceGrantItem[]>([]);
  const [principalType, setPrincipalType] = useState("user");
  const [principalId, setPrincipalId] = useState("");
  const [level, setLevel] = useState("access");
  const [expiresAt, setExpiresAt] = useState("");
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const levelLocked = queried?.type === "preset" || queried?.type === "skill";
  const effectiveLevel = levelLocked ? "manage" : level;

  const load = (type: string, id: string) =>
    run(async () => {
      const result = await listResourceGrants(type, id);
      setQueried({ type, id });
      setGrants(result.grants);
    });

  return (
    <div>
      <PageHeader title="资源授权" />
      <ErrorNote message={error} />
      <p className="muted">
        模块权限（如 context.manage）作用于整类资源；资源级授权把一个具体资源授权给某个用户或团队（用户继承所属团队及上级团队的授权）。
        <b>访问（access）</b>：越过 <code>visible_roles</code> 角色限制看到/使用该知识源、MCP 服务器或模型；对组织凭证而言，凭证一旦存在任何授权即变为白名单，只有获授权者可取用。
        <b>管理（manage）</b>：无需模块权限即可修改该资源的说明、状态或指派（预设、技能包仅支持 manage）。管理授权同时隐含访问。
      </p>
      {notice && <p className="muted">{notice}</p>}

      <div className="card">
        <h2>选择资源</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            const id = resourceId.trim();
            if (!id) return;
            void load(resourceType, id);
          }}
        >
          <Field label="资源类型">
            <select
              className="input"
              value={resourceType}
              onChange={(e) => {
                setResourceType(e.target.value);
                setLevel(e.target.value === "preset" || e.target.value === "skill" ? "manage" : "access");
              }}
            >
              {RESOURCE_TYPES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}（{item.value}）
                </option>
              ))}
            </select>
          </Field>
          <Field label="资源 ID">
            <input
              className="input"
              value={resourceId}
              onChange={(e) => setResourceId(e.target.value)}
              placeholder="如 src_… / model_… / preset id"
              required
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            查看授权
          </button>
        </form>
      </div>

      {queried && (
        <div className="card">
          <h2>
            授权列表 · {TYPE_LABELS[queried.type] ?? queried.type} <code>{queried.id}</code>
          </h2>
          <form
            className="form-row"
            onSubmit={(event) => {
              event.preventDefault();
              void run(async () => {
                await createResourceGrant({
                  resource_type: queried.type,
                  resource_id: queried.id,
                  principal_type: principalType,
                  principal_id: principalId.trim(),
                  level: effectiveLevel,
                  ...(expiresAt.trim() ? { expires_at: expiresAt.trim() } : {}),
                });
                setNotice(
                  `已授权 ${principalType === "team" ? "团队" : "用户"} ${principalId.trim()} 对 ${queried.type}:${queried.id} 的${levelLabel(effectiveLevel)}`,
                );
                setPrincipalId("");
                setExpiresAt("");
                await load(queried.type, queried.id);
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
                required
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
            <button className="btn small" type="submit" style={{ alignSelf: "end" }}>
              授权
            </button>
          </form>
          {levelLocked && <p className="muted">预设与技能包的使用授权走各自的指配表，资源级授权只支持 manage。</p>}
          <DataTable
            loading={loading}
            empty="该资源暂无资源级授权（按角色可见性生效）"
            headers={["主体", "主体类型", "级别", "到期", "授权人", "授权时间", "操作"]}
          >
            {grants.map((grant) => (
              <tr key={grant.id}>
                <td>{grant.principal_label}</td>
                <td className="muted">{grant.principal_type === "team" ? "团队" : "用户"}</td>
                <td>{levelLabel(grant.level)}</td>
                <td className="muted">{formatGrantExpiry(grant)}</td>
                <td className="muted">{grant.granted_by || "—"}</td>
                <td className="muted">{grant.created_at.slice(0, 10)}</td>
                <td>
                  <button
                    className="btn small secondary"
                    type="button"
                    onClick={() =>
                      void run(async () => {
                        await revokeResourceGrant({
                          resource_type: queried.type,
                          resource_id: queried.id,
                          principal_type: grant.principal_type,
                          principal_id: grant.principal_id,
                        });
                        setNotice(`已撤销 ${grant.principal_label} 的授权`);
                        await load(queried.type, queried.id);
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
      )}
    </div>
  );
}
