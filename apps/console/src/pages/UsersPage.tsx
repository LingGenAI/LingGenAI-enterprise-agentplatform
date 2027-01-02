import { useCallback, useEffect, useState } from "react";
import {
  assignRole,
  createUser,
  listRoles,
  listUsers,
  resetUserPassword,
  setUserStatus,
  type ConsoleUser,
  type Role,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { roleName } from "@/lib/permissions";
import { useAuthError } from "./use-auth-error";

/** 用户与团队：开通（含独立 Profile）、禁用/恢复、角色分配、重置密码（W31）。 */
export default function UsersPage() {
  const [users, setUsers] = useState<ConsoleUser[]>([]);
  const [roles, setRoles] = useState<Role[]>([]);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [roleChoice, setRoleChoice] = useState<Record<string, string>>({});
  const [resetFor, setResetFor] = useState("");
  const [resetPassword, setResetPassword] = useState("");
  const [resetNote, setResetNote] = useState("");
  const { error, run, loading } = useAuthError();
  const reload = useCallback(
    () =>
      run(async () => {
        const [userData, roleData] = await Promise.all([listUsers(), listRoles().catch(() => null)]);
        setUsers(userData.users);
        if (roleData) setRoles(roleData.roles);
      }),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="用户与团队" />
      <ErrorNote message={error} />
      <div className="card">
        <h2>开通用户</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await createUser({ username: username.trim(), password: password || undefined });
              setUsername("");
              setPassword("");
              await reload();
            });
          }}
        >
          <Field label="用户名">
            <input className="input" value={username} onChange={(e) => setUsername(e.target.value)} required />
          </Field>
          <Field label="初始密码（可选，SSO 用户可空）">
            <input
              className="input"
              type="password"
              minLength={10}
              placeholder="至少 10 位，需含字母与数字"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            开通
          </button>
        </form>
      </div>

      <DataTable loading={loading} empty={error ? "数据加载失败，请重试" : undefined} headers={["用户名", "状态", "角色", "Profile", "操作"]}>
        {users.map((user) => (
          <tr key={user.id}>
            <td>{user.username}</td>
            <td>
              <StatusBadge status={user.status} />
            </td>
            <td>
              <div className="actions" style={{ flexWrap: "wrap" }}>
                {user.roles.map((role) => (
                  <span className="badge" key={role} title={role}>
                    {roleName(role)}
                  </span>
                ))}
                <select
                  className="input"
                  aria-label={`为 ${user.username} 选择角色`}
                  style={{ width: 150 }}
                  value={roleChoice[user.id] ?? ""}
                  onChange={(e) => setRoleChoice((prev) => ({ ...prev, [user.id]: e.target.value }))}
                >
                  <option value="">选择角色…</option>
                  {roles.map((role) => (
                    <option key={role.id} value={role.name}>
                      {roleName(role.name)}
                    </option>
                  ))}
                </select>
                <button
                  className="btn secondary small"
                  disabled={!roleChoice[user.id]}
                  onClick={() =>
                    void run(async () => {
                      await assignRole(user.id, roleChoice[user.id], "assign");
                      await reload();
                    })
                  }
                >
                  分配
                </button>
                <button
                  className="btn secondary small"
                  disabled={!roleChoice[user.id]}
                  onClick={() =>
                    void run(async () => {
                      await assignRole(user.id, roleChoice[user.id], "revoke");
                      await reload();
                    })
                  }
                >
                  移除
                </button>
              </div>
            </td>
            <td className="muted">{user.profile_id ?? "—"}</td>
            <td>
              <div className="actions" style={{ flexWrap: "wrap" }}>
                <button
                  className={user.status === "active" ? "btn danger small" : "btn secondary small"}
                  onClick={() =>
                    void run(async () => {
                      await setUserStatus(user.id, user.status === "active" ? "disabled" : "active");
                      await reload();
                    })
                  }
                >
                  {user.status === "active" ? "禁用" : "恢复"}
                </button>
                <button
                  className="btn secondary small"
                  data-testid={`reset-${user.id}`}
                  onClick={() => {
                    setResetFor(resetFor === user.id ? "" : user.id);
                    setResetPassword("");
                    setResetNote("");
                  }}
                >
                  重置密码
                </button>
                {resetFor === user.id && (
                  <span className="form-row" style={{ gap: 6 }}>
                    <input
                      className="input"
                      style={{ width: 200 }}
                      type="password"
                      minLength={10}
                      placeholder="新密码（≥10 位含字母数字）"
                      aria-label="重置密码"
                      value={resetPassword}
                      onChange={(e) => setResetPassword(e.target.value)}
                    />
                    <button
                      className="btn small"
                      disabled={resetPassword.length < 10}
                      onClick={() =>
                        void run(async () => {
                          await resetUserPassword(user.id, resetPassword);
                          setResetNote(`已重置 ${user.username} 的密码并解锁`);
                          setResetFor("");
                          setResetPassword("");
                        })
                      }
                    >
                      提交
                    </button>
                  </span>
                )}
              </div>
            </td>
          </tr>
        ))}
      </DataTable>
      {resetNote && (
        <p role="status" className="muted" data-testid="reset-note">
          {resetNote}
        </p>
      )}
    </div>
  );
}
