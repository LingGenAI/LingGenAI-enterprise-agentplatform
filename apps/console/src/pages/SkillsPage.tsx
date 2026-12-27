import { useCallback, useEffect, useState } from "react";
import {
  bindSkill,
  listSkills,
  setSkillStatus,
  setSkillVersion,
  unbindSkill,
  uploadSkill,
  type SkillPackageItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const EMPTY_BIND = { skill_id: "", target_type: "user", target_id: "" };

function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
  return `${(bytes / 1024).toFixed(1)} KiB`;
}

function targetName(type: string): string {
  return type === "preset" ? "预设" : "用户";
}

/** 技能包：组织技能库（ZIP 上传校验、版本管理、绑定预设/用户、下发个人 agent）。 */
export default function SkillsPage() {
  const [skills, setSkills] = useState<SkillPackageItem[]>([]);
  const [pending, setPending] = useState<string[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [bindForm, setBindForm] = useState(EMPTY_BIND);
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () =>
      run(async () => {
        const result = await listSkills();
        setSkills(result.skills);
        setPending(result.pending);
      }),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="技能包" />
      <ErrorNote message={error} />
      <p className="muted">
        把 Hermes 技能（ZIP：根目录或单层目录下的 SKILL.md + scripts/ + references/ + templates/）上传到组织技能库。
        上传即校验：≤ 2 MiB、≤ 200 个文件、无符号链接/绝对路径，名称须为小写字母数字连字符。预设的「技能」按名称绑定技能包，
        也可把技能包直接绑定到用户；个人 agent 调 <code>GET /api/me/skills</code> 看本人生效技能，
        <code>GET /api/me/skills/&#123;name&#125;/download</code> 拉取当前版本 ZIP 并校验 <code>X-Skill-Sha256</code>。
      </p>
      {notice && <p className="muted">{notice}</p>}
      {pending.length > 0 && (
        <p className="muted">预设引用了尚未上传的技能包：{pending.join("、")}</p>
      )}

      <div className="card">
        <h2>上传技能包</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            if (!file) return;
            void run(async () => {
              const result = await uploadSkill(file);
              setNotice(
                `已上传 ${result.name}@${result.version}（${result.file_count} 个文件，${formatSize(result.size_bytes)}）` +
                  (result.created ? "，新建技能包。" : "，新增版本并设为当前。"),
              );
              setFile(null);
              await reload();
            });
          }}
        >
          <Field label="技能包 ZIP 文件">
            <input
              className="input"
              type="file"
              accept=".zip,application/zip"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              required
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }} disabled={!file}>
            上传
          </button>
        </form>
      </div>

      <div className="card">
        <h2>绑定技能包</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await bindSkill(bindForm.skill_id, {
                target_type: bindForm.target_type,
                target_id: bindForm.target_id,
              });
              setNotice("已绑定。");
              setBindForm({ ...EMPTY_BIND, target_type: bindForm.target_type });
              await reload();
            });
          }}
        >
          <Field label="技能包">
            <select
              className="input"
              value={bindForm.skill_id}
              onChange={(e) => setBindForm({ ...bindForm, skill_id: e.target.value })}
              required
            >
              <option value="">选择技能包…</option>
              {skills.map((skill) => (
                <option key={skill.id} value={skill.id}>
                  {skill.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="绑定到">
            <select
              className="input"
              value={bindForm.target_type}
              onChange={(e) => setBindForm({ ...bindForm, target_type: e.target.value })}
            >
              <option value="user">用户</option>
              <option value="preset">预设</option>
            </select>
          </Field>
          <Field label="目标 ID">
            <input
              className="input"
              value={bindForm.target_id}
              placeholder="用户 id（user_…）或预设 id（preset_…）"
              onChange={(e) => setBindForm({ ...bindForm, target_id: e.target.value })}
              required
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            绑定
          </button>
        </form>
      </div>

      <DataTable
        loading={loading}
        empty={error ? "数据加载失败，请重试" : undefined}
        headers={["名称", "描述", "当前版本", "大小 / 文件", "绑定", "历史版本", "状态", "操作"]}
      >
        {skills.map((skill) => (
          <tr key={skill.id}>
            <td>{skill.name}</td>
            <td className="muted">{skill.description}</td>
            <td className="muted">{skill.current_version?.version ?? "—"}</td>
            <td className="muted">
              {skill.current_version
                ? `${formatSize(skill.current_version.size_bytes)} / ${skill.current_version.file_count}`
                : "—"}
            </td>
            <td className="muted">
              {skill.bindings.presets.length === 0 && skill.bindings.users.length === 0
                ? "未绑定"
                : [
                    ...skill.bindings.presets.map((preset) => (
                      <span key={`preset-${preset.id}`}>
                        {targetName("preset")} {preset.name}{" "}
                        <button
                          className="btn secondary small"
                          onClick={() =>
                            void run(async () => {
                              await unbindSkill(skill.id, {
                                target_type: "preset",
                                target_id: preset.id,
                              });
                              await reload();
                            })
                          }
                        >
                          解绑
                        </button>{" "}
                      </span>
                    )),
                    ...skill.bindings.users.map((user) => (
                      <span key={`user-${user.id}`}>
                        {targetName("user")} {user.username}{" "}
                        <button
                          className="btn secondary small"
                          onClick={() =>
                            void run(async () => {
                              await unbindSkill(skill.id, {
                                target_type: "user",
                                target_id: user.id,
                              });
                              await reload();
                            })
                          }
                        >
                          解绑
                        </button>{" "}
                      </span>
                    )),
                  ]}
            </td>
            <td className="muted">
              {skill.versions.map((version) => (
                <span key={version.id} style={{ marginRight: 8 }}>
                  {version.version}
                  {version.is_current ? "（当前）" : " "}
                  {!version.is_current && (
                    <button
                      className="btn secondary small"
                      onClick={() =>
                        void run(async () => {
                          await setSkillVersion(skill.id, version.id);
                          setNotice(`已把 ${skill.name} 当前版本切到 ${version.version}。`);
                          await reload();
                        })
                      }
                    >
                      设为当前
                    </button>
                  )}
                </span>
              ))}
            </td>
            <td>
              <StatusBadge status={skill.status} />
            </td>
            <td>
              <button
                className="btn secondary small"
                onClick={() =>
                  void run(async () => {
                    await setSkillStatus(skill.id, skill.status === "active" ? "disabled" : "active");
                    await reload();
                  })
                }
              >
                {skill.status === "active" ? "停用" : "启用"}
              </button>
            </td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
