import { useCallback, useEffect, useState } from "react";
import { listOrgUserKeys, revokeOrgUserKey, type AdminUserKeyItem } from "@/lib/api";
import { DataTable, ErrorNote, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

/** 用户密钥治理（W26）：组织全量用户 API key 视图与合规撤销。 */
export default function UserKeysPage() {
  const [keys, setKeys] = useState<AdminUserKeyItem[]>([]);
  const [busyId, setBusyId] = useState("");
  const { error, run } = useAuthError();

  const reload = useCallback(
    () => run(async () => setKeys((await listOrgUserKeys()).keys)),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const revoke = (keyId: string) =>
    void run(async () => {
      setBusyId(keyId);
      try {
        await revokeOrgUserKey(keyId);
        await reload();
      } finally {
        setBusyId("");
      }
    });

  return (
    <div>
      <PageHeader title="用户密钥" />
      <ErrorNote message={error} />
      <p className="muted">
        组织内全部用户程序化访问凭证（明文永不回显）；撤销立即生效，审计记录执行管理员。
      </p>
      <DataTable headers={["用户", "名称", "指纹", "创建", "到期", "使用次数", "状态", "操作"]}>
        {keys.map((key) => (
          <tr key={key.id}>
            <td>
              {key.username}
              <span className="muted" title={key.user_id}>（{key.user_id.slice(0, 12)}…）</span>
            </td>
            <td>{key.name}</td>
            <td className="muted">…{key.key_hint}</td>
            <td className="muted">{key.created_at.replace("T", " ").slice(0, 19)}</td>
            <td className="muted">{key.expires_at.replace("T", " ").slice(0, 19)}</td>
            <td className="muted">{key.use_count}</td>
            <td>
              <StatusBadge
                status={
                  key.revoked_at
                    ? "已撤销"
                    : new Date(key.expires_at) > new Date()
                      ? "有效"
                      : "已过期"
                }
              />
            </td>
            <td>
              {!key.revoked_at && (
                <button
                  className="btn danger small"
                  disabled={busyId === key.id}
                  data-testid="key-revoke"
                  onClick={() => revoke(key.id)}
                >
                  撤销
                </button>
              )}
            </td>
          </tr>
        ))}
        {keys.length === 0 && (
          <tr>
            <td colSpan={8} className="muted">
              组织内尚未签发任何用户密钥
            </td>
          </tr>
        )}
      </DataTable>
    </div>
  );
}
