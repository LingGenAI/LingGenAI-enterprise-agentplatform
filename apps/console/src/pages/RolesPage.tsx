import { useCallback, useEffect, useState } from "react";
import { createRole, listRoles, type Role } from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const ALL_PERMISSIONS = [
  "users.manage",
  "roles.manage",
  "quota.manage",
  "credentials.manage",
  "audit.view",
  "approvals.handle",
  "license.manage",
  "agent.use",
];

/** 角色权限：内置角色只读，自定义角色创建与权限点维护。 */
export default function RolesPage() {
  const [roles, setRoles] = useState<Role[]>([]);
  const [name, setName] = useState("");
  const [selected, setSelected] = useState<string[]>(["agent.use"]);
  const { error, run } = useAuthError();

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
          <Field label="权限点">
            <div className="actions" style={{ flexWrap: "wrap" }}>
              {ALL_PERMISSIONS.map((permission) => (
                <label key={permission} className="badge" style={{ cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={selected.includes(permission)}
                    onChange={(e) =>
                      setSelected((prev) =>
                        e.target.checked ? [...prev, permission] : prev.filter((p) => p !== permission),
                      )
                    }
                  />{" "}
                  {permission}
                </label>
              ))}
            </div>
          </Field>
          <button className="btn" type="submit">
            创建角色
          </button>
        </form>
      </div>

      <DataTable headers={["角色", "类型", "权限"]}>
        {roles.map((role) => (
          <tr key={role.id}>
            <td>{role.name}</td>
            <td>{role.builtin ? "内置" : "自定义"}</td>
            <td className="muted">{role.permissions.join("、")}</td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
