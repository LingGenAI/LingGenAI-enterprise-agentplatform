import { useCallback, useEffect, useState } from "react";
import { licenseStatus, activateLicense, type LicenseState } from "@/lib/api";
import { ErrorNote, Field, PageHeader } from "@/components/common";
import { LicenseSummary } from "@/components/LicenseSummary";
import { Icon } from "@/components/Icon";
import { useAuthError } from "./use-auth-error";

/** License 管理：离线许可激活、状态/席位视图与离线吊销边界说明（R8.2–R8.4, R8.7）。 */
export default function LicensePage() {
  const [state, setState] = useState<LicenseState | null>(null);
  const [fileText, setFileText] = useState("");
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(() => run(async () => setState(await licenseStatus())), [run]);
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="软件许可" />
      <ErrorNote message={error} />
      {notice && (
        <p className="success" role="status">
          {notice}
        </p>
      )}
      <div className="license-layout">
        <div>
          {state ? <LicenseSummary state={state} /> : loading && <p role="status">正在读取许可状态…</p>}
          <div className="card note">
            <h2>
              <Icon name="roles" />
              离线验签
            </h2>
            <p className="muted">
              控制面使用厂商公钥在本地验签，不与厂商联网。新许可激活后替换当前授权，席位不叠加。
            </p>
            <p className="muted">
              已签发的文件无法远程吊销。超过宽限期后，登录、业务接口、模型代理和桌面对话将暂停使用。
            </p>
          </div>
        </div>
        <div className="card import-license">
          <h2>激活或更新许可</h2>
          <form
            onSubmit={(event) => {
              event.preventDefault();
              setNotice("");
              void run(async () => {
                let document: unknown;
                try {
                  document = JSON.parse(fileText);
                } catch {
                  throw new Error("无法解析 JSON，请检查许可文件内容。");
                }
                if (!document || typeof document !== "object" || Array.isArray(document))
                  throw new Error("请导入完整的许可 JSON 对象。");
                const result = await activateLicense(document as Record<string, unknown>);
                setNotice(`许可 ${result.serial_no} 已激活（${result.seats} 席位）。`);
                setFileText("");
                await reload();
              });
            }}
          >
            <label className="upload">
              <Icon name="upload" />
              选择许可文件 <small>JSON · 最大 64 KiB</small>
              <input
                type="file"
                accept=".json,application/json"
                disabled={loading}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (!file) return;
                  e.target.value = "";
                  setNotice("");
                  setFileText("");
                  void run(async () => {
                    if (file.size > 65536) throw new Error("许可文件不能超过 64 KiB。");
                    setFileText(await file.text());
                  });
                }}
              />
            </label>
            <Field label="许可 JSON 内容">
              <textarea
                className="input"
                rows={8}
                value={fileText}
                disabled={loading}
                onChange={(e) => {
                  setNotice("");
                  setFileText(e.target.value);
                }}
                placeholder="选择文件后会在这里显示原文，也可以直接粘贴。"
                required
              />
            </Field>
            <button className="btn" type="submit" disabled={loading || !fileText.trim()}>
              <Icon name="license" />
              验签并激活
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
