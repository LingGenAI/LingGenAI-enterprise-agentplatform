import { useCallback, useEffect, useState } from "react";
import { createRole, listRoles, type Role } from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader } from "@/components/common";
import { roleName } from "@/lib/permissions";
import { useAuthError } from "./use-auth-error";

const permissions: Record<string, string> = {
  "users.manage": "管理用户", "roles.manage": "管理角色", "quota.manage": "管理配额",
  "credentials.manage": "管理凭证", "audit.view": "查看审计", "approvals.handle": "处理审批",
  "license.manage": "管理许可", "agent.use": "使用智能体",
};

/** 角色权限：内置角色只读，自定义角色创建与权限点维护。 */
export default function RolesPage() {
  const [roles, setRoles] = useState<Role[]>([]);
  const [name, setName] = useState("");
  const [selected, setSelected] = useState<string[]>(["agent.use"]);
  const { error, run, loading } = useAuthError();

  const reload = useCallback(() => run(() => listRoles().then((data) => setRoles(data.roles))), [run]);
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="角色权限" />
      <ErrorNote message={error} />
      <div className="card">
        <h2>新建自定义角色</h2>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await createRole(name.trim(), selected);
              setName("");
              await reload();
            });
          }}
        >
          <Field label="角色名称">
            <input className="input" value={name} onChange={(e) => setName(e.target.value)} required />
          </Field>
          <fieldset><legend>权限点</legend>
            <div className="actions" style={{ flexWrap: "wrap" }}>
              {Object.entries(permissions).map(([permission, name]) => (
                <label key={permission} title={permission} className="badge" style={{ cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={selected.includes(permission)}
                    onChange={(e) =>
                      setSelected((prev) =>
                        e.target.checked ? [...prev, permission] : prev.filter((p) => p !== permission),
                      )
                    }
                  />{" "}
                  {name}
                </label>
              ))}
            </div>
          </fieldset>
          <button className="btn" type="submit">
            创建角色
          </button>
        </form>
      </div>

      <DataTable loading={loading} empty={error ? "数据加载失败，请重试" : undefined} headers={["角色", "类型", "权限"]}>
        {roles.map((role) => (
          <tr key={role.id}>
            <td title={role.name}>{roleName(role.name)}</td>
            <td>{role.builtin ? "内置" : "自定义"}</td>
            <td className="muted" title={role.permissions.join(", ")}>{role.permissions.map(id => permissions[id] ?? id).join("、")}</td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
