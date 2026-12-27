import { useCallback, useEffect, useState } from "react";
import {
  createModel,
  listModels,
  setModelStatus,
  type ModelItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const EMPTY_FORM = {
  name: "",
  display_name: "",
  provider: "deepseek",
  upstream_url: "",
  upstream_model: "",
};

/** 模型目录：企业模型网关的服务清单——模型别名 → 上游地址/模型 + 凭证池 Provider。 */
export default function ModelsPage() {
  const [models, setModels] = useState<ModelItem[]>([]);
  const [form, setForm] = useState(EMPTY_FORM);
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () => run(async () => setModels((await listModels()).models)),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="模型目录" />
      <ErrorNote message={error} />
      <p className="muted">
        目录即企业模型网关的服务清单：客户端以「模型名」调用 <code>/api/v1/chat/completions</code>，
        网关按条目路由到上游地址、换用该条目的凭证池 Provider 取密钥并计入用量。
      </p>
      {notice && <p className="muted">{notice}</p>}
      <div className="card">
        <h2>添加模型</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await createModel({
                name: form.name,
                display_name: form.display_name || undefined,
                provider: form.provider,
                upstream_url: form.upstream_url,
                upstream_model: form.upstream_model || undefined,
              });
              setForm(EMPTY_FORM);
              setNotice("模型已登记并对本组织启用。");
              await reload();
            });
          }}
        >
          <Field label="模型名（网关别名）">
            <input
              className="input"
              value={form.name}
              placeholder="deepseek-chat"
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              required
            />
          </Field>
          <Field label="显示名">
            <input
              className="input"
              value={form.display_name}
              placeholder="DeepSeek Chat"
              onChange={(e) => setForm({ ...form, display_name: e.target.value })}
            />
          </Field>
          <Field label="Provider（凭证池）">
            <input
              className="input"
              value={form.provider}
              onChange={(e) => setForm({ ...form, provider: e.target.value })}
              required
            />
          </Field>
          <Field label="上游地址">
            <input
              className="input"
              value={form.upstream_url}
              placeholder="https://api.deepseek.com/v1/chat/completions"
              onChange={(e) => setForm({ ...form, upstream_url: e.target.value })}
              required
            />
          </Field>
          <Field label="上游模型 ID">
            <input
              className="input"
              value={form.upstream_model}
              placeholder="留空则与模型名相同"
              onChange={(e) => setForm({ ...form, upstream_model: e.target.value })}
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            登记
          </button>
        </form>
      </div>

      <DataTable
        loading={loading}
        empty={error ? "数据加载失败，请重试" : undefined}
        headers={["模型名", "显示名", "Provider", "上游模型 ID", "上游地址", "状态", "操作"]}
      >
        {models.map((model) => (
          <tr key={model.id}>
            <td>{model.name}</td>
            <td>{model.display_name}</td>
            <td>{model.provider}</td>
            <td className="muted">{model.upstream_model}</td>
            <td className="muted">{model.upstream_url}</td>
            <td>
              <StatusBadge status={model.status} />
            </td>
            <td>
              <button
                className="btn secondary small"
                onClick={() =>
                  void run(async () => {
                    await setModelStatus(
                      model.id,
                      model.status === "active" ? "disabled" : "active",
                    );
                    await reload();
                  })
                }
              >
                {model.status === "active" ? "停用" : "启用"}
              </button>
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
