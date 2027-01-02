import { useCallback, useEffect, useState } from "react";
import {
  createCredential,
  listCredentials,
  setCredentialStatus,
  type CredentialItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

/** 凭证池：多 key 轮换库存、新增（配置审批流后走 202 审批）、启停与对账计数。 */
export default function CredentialsPage() {
  const [credentials, setCredentials] = useState<CredentialItem[]>([]);
  const [form, setForm] = useState({ provider: "openai", label: "", secret: "" });
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () => run(async () => setCredentials((await listCredentials()).credentials)),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="凭证池" />
      <ErrorNote message={error} />
      {notice && <p className="muted">{notice}</p>}
      <div className="card">
        <h2>添加服务凭证</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              const result = await createCredential(form);
              setForm({ provider: "openai", label: "", secret: "" });
              if (result && typeof result === "object" && "status" in result && result.status === "pending") {
                setNotice("已提交签发审批，审批通过后在「审批中心 → 我的申请」执行入库。");
              } else {
                setNotice("凭证已入库并启用。");
              }
              await reload();
            });
          }}
        >
          <Field label="Provider">
            <input className="input" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })} required />
          </Field>
          <Field label="标签">
            <input className="input" value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} required />
          </Field>
          <Field label="密钥">
            <input
              className="input"
              type="password"
              value={form.secret}
              onChange={(e) => setForm({ ...form, secret: e.target.value })}
              autoComplete="off"
              required
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            提交
          </button>
        </form>
      </div>

      <DataTable loading={loading} empty={error ? "数据加载失败，请重试" : undefined} headers={["标签", "Provider", "密钥尾号", "状态", "调用次数（对账）", "最近使用", "操作"]}>
        {credentials.map((credential) => (
          <tr key={credential.id}>
            <td>{credential.label}</td>
            <td>{credential.provider}</td>
            <td className="muted">****{credential.key_hint}</td>
            <td>
              <StatusBadge status={credential.status} />
            </td>
            <td>{credential.use_count}</td>
            <td className="muted">{credential.last_used_at ?? "—"}</td>
            <td>
              <button
                className="btn secondary small"
                onClick={() =>
                  void run(async () => {
                    await setCredentialStatus(credential.id, credential.status === "active" ? "disabled" : "active");
                    await reload();
                  })
                }
              >
                {credential.status === "active" ? "禁用" : "启用"}
              </button>
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
