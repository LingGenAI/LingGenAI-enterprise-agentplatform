import { useCallback, useEffect, useState } from "react";
import { createOrg, listOrgs, setOrgStatus, type Org } from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

/** 组织管理：列表、新建、启停（platform_admin 写操作由后端强制）。 */
export default function OrgsPage({ writable }: { writable: boolean }) {
  const [orgs, setOrgs] = useState<Org[]>([]);
  const [name, setName] = useState("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(() => run(() => listOrgs().then((data) => setOrgs(data.organizations))), [run]);
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="组织管理" />
      <ErrorNote message={error} />
      {writable && <div className="card">
        <h2>新建组织</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await createOrg(name.trim());
              setName("");
              await reload();
            });
          }}
        >
          <Field label="组织名称">
            <input className="input" placeholder="请输入组织全称" value={name} onChange={(e) => setName(e.target.value)} required />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            创建
          </button>
        </form>
      </div>}
      <DataTable loading={loading} empty={error ? "数据加载失败，请重试" : undefined} headers={["组织名称", "组织 ID", "状态", ...(writable ? ["操作"] : [])]}>
        {orgs.map((org) => (
          <tr key={org.id}>
            <td>{org.name}</td>
            <td className="muted">{org.id}</td>
            <td>
              <StatusBadge status={org.status} />
            </td>
            {writable && <td>
              <button
                className="btn secondary small"
                onClick={() =>
                  void run(async () => {
                    await setOrgStatus(org.id, org.status === "active" ? "disabled" : "active");
                    await reload();
                  })
                }
              >
                {org.status === "active" ? "禁用" : "启用"}
              </button>
            </td>}
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
