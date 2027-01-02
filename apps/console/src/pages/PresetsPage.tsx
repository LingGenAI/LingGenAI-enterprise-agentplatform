import { useCallback, useEffect, useState } from "react";
import {
  assignPreset,
  createPreset,
  listPresets,
  setPresetStatus,
  unassignPreset,
  type AgentPresetItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import GrantPanel from "@/components/GrantPanel";
import { useAuthError } from "./use-auth-error";

const EMPTY_PRESET = {
  name: "",
  description: "",
  system_prompt: "",
  model: "",
  skills: "",
  tools: "",
  context_sources: "",
  mcp_servers: "",
  quota_policy_id: "",
};

const EMPTY_ASSIGN = { preset_id: "", target_type: "team", target_id: "" };

function splitList(raw: string): string[] {
  return raw
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function targetName(type: string): string {
  return type === "user" ? "用户" : "团队";
}

/** 预设模板：Agent 预设（系统提示词 / 默认模型 / 技能 / 工具 / 配额引用）+ 团队与用户绑定。 */
export default function PresetsPage() {
  const [presets, setPresets] = useState<AgentPresetItem[]>([]);
  const [form, setForm] = useState(EMPTY_PRESET);
  const [assignForm, setAssignForm] = useState(EMPTY_ASSIGN);
  const [notice, setNotice] = useState("");
  const [grantTarget, setGrantTarget] = useState<string | null>(null);
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () => run(async () => setPresets((await listPresets()).presets)),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="预设模板" />
      <ErrorNote message={error} />
      <p className="muted">
        Agent 预设把系统提示词、默认模型（模型目录中的网关别名）、技能、工具与配额策略引用打包成模板，
        指派给团队或用户：每个目标只挂一个预设（重新指派即替换）；用户生效预设按「本人绑定 → 所属团队 →
        上级团队」解析，停用的预设自动跳过；新建用户自动继承所属团队的预设。个人 agent 可调{" "}
        <code>GET /api/me/preset</code> 获取本人生效预设。
      </p>
      {notice && <p className="muted">{notice}</p>}

      <div className="card">
        <h2>登记预设</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await createPreset({
                name: form.name,
                description: form.description || undefined,
                system_prompt: form.system_prompt || undefined,
                model: form.model || undefined,
                skills: splitList(form.skills),
                tools: splitList(form.tools),
                context_sources: splitList(form.context_sources),
                mcp_servers: splitList(form.mcp_servers),
                quota_policy_id: form.quota_policy_id || undefined,
              });
              setForm(EMPTY_PRESET);
              setNotice("预设已登记并对本组织启用。");
              await reload();
            });
          }}
        >
          <Field label="名称">
            <input
              className="input"
              value={form.name}
              placeholder="如 产线助手"
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              required
            />
          </Field>
          <Field label="描述（可选）">
            <input
              className="input"
              value={form.description}
              placeholder="面向产线员工的默认助理"
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </Field>
          <Field label="默认模型（可选）">
            <input
              className="input"
              value={form.model}
              placeholder="模型目录中的模型名，如 deepseek-chat"
              onChange={(e) => setForm({ ...form, model: e.target.value })}
            />
          </Field>
          <Field label="技能（逗号分隔）">
            <input
              className="input"
              value={form.skills}
              placeholder="如 mes-sop, report"
              onChange={(e) => setForm({ ...form, skills: e.target.value })}
            />
          </Field>
          <Field label="工具（逗号分隔）">
            <input
              className="input"
              value={form.tools}
              placeholder="如 terminal, files, web"
              onChange={(e) => setForm({ ...form, tools: e.target.value })}
            />
          </Field>
          <Field label="挂载知识源（逗号分隔）">
            <input
              className="input"
              value={form.context_sources}
              placeholder="知识源 id，如 src_…（内置知识库与外部检索源均可），生效预设经 /api/me/preset 解析返回"
              onChange={(e) => setForm({ ...form, context_sources: e.target.value })}
            />
          </Field>
          <Field label="挂载 MCP 服务（逗号分隔）">
            <input
              className="input"
              value={form.mcp_servers}
              placeholder="MCP 服务 id，如 mcp_…（生效预设经 /api/me/preset 返回 resolved_mcp_servers）"
              onChange={(e) => setForm({ ...form, mcp_servers: e.target.value })}
            />
          </Field>
          <Field label="配额策略 ID（可选）">
            <input
              className="input"
              value={form.quota_policy_id}
              placeholder="本组织配额策略 id（quota_…）"
              onChange={(e) => setForm({ ...form, quota_policy_id: e.target.value })}
            />
          </Field>
          <Field label="系统提示词">
            <textarea
              className="input"
              rows={3}
              value={form.system_prompt}
              placeholder="你是产线助手，回答前先检索 SOP。"
              onChange={(e) => setForm({ ...form, system_prompt: e.target.value })}
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            登记
          </button>
        </form>
      </div>

      <div className="card">
        <h2>指派预设</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await assignPreset(assignForm.preset_id, {
                target_type: assignForm.target_type,
                target_id: assignForm.target_id,
              });
              setAssignForm({ ...EMPTY_ASSIGN, target_type: assignForm.target_type });
              setNotice("已指派；同一目标原有绑定已被替换。");
              await reload();
            });
          }}
        >
          <Field label="预设">
            <select
              className="input"
              value={assignForm.preset_id}
              onChange={(e) => setAssignForm({ ...assignForm, preset_id: e.target.value })}
              required
            >
              <option value="">选择预设…</option>
              {presets.map((preset) => (
                <option key={preset.id} value={preset.id}>
                  {preset.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="目标类型">
            <select
              className="input"
              value={assignForm.target_type}
              onChange={(e) => setAssignForm({ ...assignForm, target_type: e.target.value })}
            >
              <option value="team">团队</option>
              <option value="user">用户</option>
            </select>
          </Field>
          <Field label="目标 ID">
            <input
              className="input"
              value={assignForm.target_id}
              placeholder="团队 id（team_…）或用户 id（user_…）"
              onChange={(e) => setAssignForm({ ...assignForm, target_id: e.target.value })}
              required
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            指派
          </button>
        </form>
      </div>

      <DataTable
        loading={loading}
        empty={error ? "数据加载失败，请重试" : undefined}
        headers={[
          "名称",
          "描述",
          "默认模型",
          "技能",
          "工具",
          "知识源",
          "MCP 服务",
          "配额引用",
          "绑定",
          "状态",
          "操作",
        ]}
      >
        {presets.map((preset) => (
          <tr key={preset.id}>
            <td>{preset.name}</td>
            <td className="muted">{preset.description}</td>
            <td className="muted">{preset.model || "—"}</td>
            <td className="muted">{preset.skills.length ? preset.skills.join(", ") : "—"}</td>
            <td className="muted">{preset.tools.length ? preset.tools.join(", ") : "—"}</td>
            <td className="muted">
              {(preset.context_sources ?? []).length
                ? (preset.context_sources ?? []).join(", ")
                : "—"}
            </td>
            <td className="muted">
              {(preset.mcp_servers ?? []).length ? (preset.mcp_servers ?? []).join(", ") : "—"}
            </td>
            <td className="muted">{preset.quota_policy_id || "—"}</td>
            <td className="muted">
              {preset.assignments.length === 0
                ? "未绑定"
                : preset.assignments.map((assignment) => (
                    <span key={`${assignment.target_type}-${assignment.target_id}`}>
                      {targetName(assignment.target_type)}{" "}
                      {assignment.target_label || assignment.target_id}{" "}
                      <button
                        className="btn secondary small"
                        onClick={() =>
                          void run(async () => {
                            await unassignPreset(preset.id, {
                              target_type: assignment.target_type,
                              target_id: assignment.target_id,
                            });
                            await reload();
                          })
                        }
                      >
                        解绑
                      </button>{" "}
                    </span>
                  ))}
            </td>
            <td>
              <StatusBadge status={preset.status} />
            </td>
            <td>
              <button
                className="btn secondary small"
                onClick={() =>
                  void run(async () => {
                    await setPresetStatus(
                      preset.id,
                      preset.status === "active" ? "disabled" : "active",
                    );
                    await reload();
                  })
                }
              >
                {preset.status === "active" ? "停用" : "启用"}
              </button>{" "}
              <button
                className="btn secondary small"
                onClick={() => setGrantTarget(preset.id)}
              >
                授权
              </button>
            </td>
          </tr>
        ))}
      </DataTable>

      {grantTarget && (
        <GrantPanel resourceType="preset" resourceId={grantTarget} onClose={() => setGrantTarget(null)} />
      )}
    </div>
  );
}
