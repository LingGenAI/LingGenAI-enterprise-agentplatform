import { useCallback, useEffect, useState } from "react";
import { licenseStatus, activateLicense, type LicenseState } from "@/lib/api";
import { ErrorNote, Field, PageHeader } from "@/components/common";
import { useAuthError } from "./use-auth-error";

/** License 管理：离线许可激活、状态/席位视图与离线吊销边界说明（R8.2–R8.4, R8.7）。 */
export default function LicensePage() {
  const [state, setState] = useState<LicenseState | null>(null);
  const [fileText, setFileText] = useState("");
  const [notice, setNotice] = useState("");
  const { error, run } = useAuthError();

  const reload = useCallback(() => run(async () => setState(await licenseStatus())), [run]);
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="License 管理" />
      <ErrorNote message={error} />
      {notice && <p className="muted">{notice}</p>}

      {state && (
        <div className="card">
          <h2>许可状态</h2>
          <div className="cards-row">
            <div>
              <div className="metric">{state.phase}</div>
              <div className="metric-label">阶段（试用/有效/宽限期/已过期）</div>
            </div>
            <div>
              <div className="metric">
                {state.active_users} / {state.seats}
              </div>
              <div className="metric-label">已用席位 / 许可席位</div>
            </div>
            <div>
              <div className="metric">{state.valid_until ?? state.grace_until ?? state.expires_at ?? "—"}</div>
              <div className="metric-label">
                {state.phase === "grace" ? "宽限期至" : state.phase === "expired" ? "已到期" : "有效至"}
              </div>
            </div>
          </div>
          <p className="muted">
            {state.usable ? "当前可用" : "当前不可用：登录、业务 API 与模型代理已停用"}
            {state.edition ? ` · 版本 ${state.edition}` : ""}
            {state.customer ? ` · 客户：${state.customer} · 序列号 ${state.serial_no}` : ""}
            {" · "}
            {state.detail}
          </p>
        </div>
      )}

      <div className="card">
        <h2>导入许可文件（离线 Ed25519 验签）</h2>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              const result = await activateLicense(JSON.parse(fileText));
              setNotice(`许可 ${result.serial_no} 已激活（${result.seats} 席位）。`);
              setFileText("");
              await reload();
            });
          }}
        >
          <Field label="许可 JSON 内容">
            <textarea
              className="input"
              rows={6}
              value={fileText}
              onChange={(event) => setFileText(event.target.value)}
              placeholder='{"serial_no": "LG-…", "customer": "…", "seats": 50, …, "signature": "…"}'
              required
            />
          </Field>
          <button className="btn" type="submit">
            验签并激活
          </button>
        </form>
      </div>

      <div className="card">
        <h2>离线吊销边界说明</h2>
        <p className="muted">
          本产品完全离线运行，不与厂商联网。已签发的离线许可无法被实时吊销：其约束力来自许可到期日
          与席位上限。需要收回许可时，请通过缩短有效期签发替代许可，或在到期后停止续期；
          超过宽限期后系统将自动停用登录、全部业务 API、配额代理与桌面端对话工作区。
        </p>
      </div>
    </div>
  );
}
