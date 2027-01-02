import { useCallback, useEffect, useState } from "react";
import {
  createModel,
  listModels,
  setModelStatus,
  type ModelItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import GrantPanel from "@/components/GrantPanel";
import { useAuthError } from "./use-auth-error";

const EMPTY_FORM = {
  name: "",
  display_name: "",
  kind: "chat",
  provider: "deepseek",
  upstream_url: "",
  upstream_model: "",
  visible_roles: "",
  input_price: "",
  output_price: "",
};

/** 模型目录：企业模型网关的服务清单——模型别名 → 上游地址/模型 + 凭证池 Provider。 */
export default function ModelsPage() {
  const [models, setModels] = useState<ModelItem[]>([]);
  const [form, setForm] = useState(EMPTY_FORM);
  const [notice, setNotice] = useState("");
  const [grantTarget, setGrantTarget] = useState<string | null>(null);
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
              const roles = form.visible_roles
                .split(",")
                .map((role) => role.trim())
                .filter(Boolean);
              const priced = form.input_price.trim() !== "" || form.output_price.trim() !== "";
              await createModel({
                name: form.name,
                display_name: form.display_name || undefined,
                provider: form.provider,
                upstream_url: form.upstream_url,
                upstream_model: form.upstream_model || undefined,
                visible_roles: roles.length ? roles : undefined,
                kind: form.kind,
                input_price_per_1k: priced
                  ? form.input_price.trim() === ""
                    ? null
                    : Number(form.input_price)
                  : undefined,
                output_price_per_1k: priced
                  ? form.output_price.trim() === ""
                    ? null
                    : Number(form.output_price)
                  : undefined,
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
          <Field label="类型">
            <select
              className="input"
              value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value })}
            >
              <option value="chat">chat（对话模型，网关 /v1/chat/completions）</option>
              <option value="embedding">embedding（向量模型，内置知识库语义检索）</option>
            </select>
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
          <Field label="可见角色（可选）">
            <input
              className="input"
              value={form.visible_roles}
              placeholder="留空=全组织可见；如 user, org_admin"
              onChange={(e) => setForm({ ...form, visible_roles: e.target.value })}
            />
          </Field>
          <Field label="输入单价（每 1K tokens，可选）">
            <input
              className="input"
              value={form.input_price}
              placeholder="如 0.002"
              onChange={(e) => setForm({ ...form, input_price: e.target.value })}
            />
          </Field>
          <Field label="输出单价（每 1K tokens，可选）">
            <input
              className="input"
              value={form.output_price}
              placeholder="如 0.008"
              onChange={(e) => setForm({ ...form, output_price: e.target.value })}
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
        headers={[
          "模型名",
          "显示名",
          "类型",
          "Provider",
          "上游模型 ID",
          "上游地址",
          "可见角色",
          "单价（每 1K 输入/输出）",
          "状态",
          "操作",
        ]}
      >
        {models.map((model) => (
          <tr key={model.id}>
            <td>{model.name}</td>
            <td>{model.display_name}</td>
            <td className="muted">{model.kind === "embedding" ? "embedding（向量）" : "chat"}</td>
            <td>{model.provider}</td>
            <td className="muted">{model.upstream_model}</td>
            <td className="muted">{model.upstream_url}</td>
            <td className="muted">
              {model.visible_roles.length ? model.visible_roles.join(", ") : "全组织"}
            </td>
            <td className="muted">
              {model.input_price_per_1k === null
                ? "—"
                : `${model.input_price_per_1k} / ${model.output_price_per_1k}`}
            </td>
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
              </button>{" "}
              <button
                className="btn secondary small"
                onClick={() => setGrantTarget(model.id)}
              >
                授权
              </button>
            </td>
          </tr>
        ))}
      </DataTable>

      {grantTarget && (
        <GrantPanel resourceType="model" resourceId={grantTarget} onClose={() => setGrantTarget(null)} />
      )}
    </div>
  );
}
