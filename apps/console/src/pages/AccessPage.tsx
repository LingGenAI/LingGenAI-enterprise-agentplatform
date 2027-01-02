import { useCallback, useEffect, useState } from "react";
import {
  createMyCredential,
  createPat,
  disableTotp,
  downloadMySkill,
  enrollTotp,
  getTotpStatus,
  verifyTotp,
  getMyPreset,
  getMySkills,
  listContextTools,
  listMyCredentials,
  listPats,
  listVisibleContextSources,
  revokePat,
  setMyCredentialStatus,
  type ContextTool,
  type CredentialItem,
  type MySkill,
  type PersonalToken,
  type PresetContent,
  type PresetSource,
  type TotpEnrollment,
  type TotpStatus,
  type VisibleContextSource,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

/** 个人接入：生成 PAT 供个人 agent 调网关，登记个人模型账号密钥（优先于组织凭证池）。 */
export default function AccessPage() {
  const [tokens, setTokens] = useState<PersonalToken[]>([]);
  const [credentials, setCredentials] = useState<CredentialItem[]>([]);
  const [contextSources, setContextSources] = useState<VisibleContextSource[]>([]);
  const [tools, setTools] = useState<ContextTool[]>([]);
  const [myPreset, setMyPreset] = useState<PresetContent | null>(null);
  const [presetSource, setPresetSource] = useState<PresetSource | null>(null);
  const [mySkills, setMySkills] = useState<MySkill[]>([]);
  const [totp, setTotp] = useState<TotpStatus | null>(null);
  const [totpEnrollment, setTotpEnrollment] = useState<TotpEnrollment | null>(null);
  const [totpCode, setTotpCode] = useState("");
  const [tokenForm, setTokenForm] = useState({ name: "", expires_in_days: 90 });
  const [issued, setIssued] = useState<{ name: string; token: string; expires_at: string } | null>(
    null,
  );
  const [credForm, setCredForm] = useState({ provider: "", label: "", secret: "" });
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () =>
      run(async () => {
        const [pat, mine, src, mcp, preset, skillList, totpState] = await Promise.all([
          listPats(),
          listMyCredentials(),
          listVisibleContextSources(),
          listContextTools(),
          getMyPreset(),
          getMySkills(),
          getTotpStatus(),
        ]);
        setTokens(pat.tokens);
        setCredentials(mine.credentials);
        setContextSources(src.sources);
        setTools(mcp.tools);
        setMyPreset(preset.preset);
        setPresetSource(preset.resolved_from);
        setMySkills(skillList.skills);
        setTotp(totpState);
      }),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  return (
    <div>
      <PageHeader title="个人接入" />
      <ErrorNote message={error} />

      <div className="card">
        <h2>访问令牌（PAT）</h2>
        <p className="muted">
          {"供个人 agent 长期调用企业模型网关：agent 里把 base_url 设为 https://<控制面地址>/api/v1，api_key 填这里生成的令牌。令牌只在创建时显示一次，过期或被吊销后立即失效。"}
        </p>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              const created = await createPat({
                name: tokenForm.name,
                expires_in_days: Number(tokenForm.expires_in_days) || 90,
              });
              setIssued({ name: created.name, token: created.token, expires_at: created.expires_at });
              setTokenForm({ name: "", expires_in_days: 90 });
              await reload();
            });
          }}
        >
          <Field label="名称">
            <input
              className="input"
              value={tokenForm.name}
              placeholder="如 laptop-agent"
              onChange={(e) => setTokenForm({ ...tokenForm, name: e.target.value })}
              required
            />
          </Field>
          <Field label="有效期（天，1–365）">
            <input
              className="input"
              type="number"
              min={1}
              max={365}
              value={tokenForm.expires_in_days}
              onChange={(e) => setTokenForm({ ...tokenForm, expires_in_days: Number(e.target.value) })}
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            生成令牌
          </button>
        </form>
        {issued && (
          <p className="muted" role="status">
            新令牌「{issued.name}」已生成（过期时间 {issued.expires_at}）。请立即复制保存，关闭后不再显示：
            <br />
            <code data-testid="issued-pat">{issued.token}</code>
          </p>
        )}
      </div>

      <DataTable
        loading={loading}
        empty={error ? "数据加载失败，请重试" : undefined}
        headers={["名称", "作用域", "状态", "创建时间", "最近使用", "过期时间", "操作"]}
      >
        {tokens.map((token) => (
          <tr key={token.id}>
            <td>{token.name}</td>
            <td>{token.scopes.join(", ")}</td>
            <td>
              <StatusBadge status={token.status} />
            </td>
            <td className="muted">{token.created_at}</td>
            <td className="muted">{token.last_used_at ?? "—"}</td>
            <td className="muted">{token.expires_at}</td>
            <td>
              {token.status === "active" ? (
                <button
                  className="btn secondary small"
                  onClick={() =>
                    void run(async () => {
                      await revokePat(token.id);
                      await reload();
                    })
                  }
                >
                  吊销
                </button>
              ) : (
                "—"
              )}
            </td>
          </tr>
        ))}
      </DataTable>

      <div className="card">
        <h2>个人模型账号</h2>
        <p className="muted">
          登记你自己的模型服务商密钥：调用模型时优先用你的个人密钥；未登记或已禁用则回退到组织凭证池。
        </p>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await createMyCredential(credForm);
              setCredForm({ provider: "", label: "", secret: "" });
              await reload();
            });
          }}
        >
          <Field label="Provider">
            <input
              className="input"
              value={credForm.provider}
              placeholder="如 deepseek"
              onChange={(e) => setCredForm({ ...credForm, provider: e.target.value })}
              required
            />
          </Field>
          <Field label="标签">
            <input
              className="input"
              value={credForm.label}
              placeholder="如 my-key"
              onChange={(e) => setCredForm({ ...credForm, label: e.target.value })}
              required
            />
          </Field>
          <Field label="密钥">
            <input
              className="input"
              type="password"
              autoComplete="off"
              value={credForm.secret}
              onChange={(e) => setCredForm({ ...credForm, secret: e.target.value })}
              required
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            保存密钥
          </button>
        </form>
      </div>

      <DataTable
        loading={loading}
        empty={error ? "数据加载失败，请重试" : undefined}
        headers={["标签", "Provider", "密钥尾号", "状态", "调用次数", "最近使用", "操作"]}
      >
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
                    await setMyCredentialStatus(
                      credential.id,
                      credential.status === "active" ? "disabled" : "active",
                    );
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

      <div className="card">
        <h2>两步验证（TOTP）</h2>
        <p className="muted">
          {"用手机验证器（Google Authenticator / Microsoft Authenticator / 微信小程序令牌等）生成 6 位动态码。启用后，本地账号与企业目录（LDAP/AD）登录都必须再填动态码，且同一动态码不可重复使用。"}
        </p>
        {totp?.enabled ? (
          <>
            <p>
              <StatusBadge status="active" /> 已启用两步验证。
            </p>
            <div className="form-row">
              <Field label="动态验证码（停用需要验证）">
                <input
                  className="input"
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  placeholder="验证器中的 6 位码"
                  inputMode="numeric"
                  maxLength={6}
                />
              </Field>
              <button
                className="btn secondary"
                type="button"
                style={{ alignSelf: "end" }}
                onClick={() =>
                  void run(async () => {
                    await disableTotp(totpCode.trim());
                    setTotpCode("");
                    await reload();
                  })
                }
              >
                停用两步验证
              </button>
            </div>
          </>
        ) : totpEnrollment ? (
          <>
            <p className="muted">
              在验证器中手动添加以下密钥（TOTP，基于时间，6 位，30 秒），或把 URI 转成二维码后扫描：
            </p>
            <p>
              密钥：<code>{totpEnrollment.secret}</code>
            </p>
            <p className="muted" style={{ wordBreak: "break-all" }}>
              URI：<code>{totpEnrollment.otpauth_uri}</code>
            </p>
            <div className="form-row">
              <Field label="输入验证器当前显示的 6 位码以确认启用">
                <input
                  className="input"
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  placeholder="6 位动态码"
                  inputMode="numeric"
                  maxLength={6}
                />
              </Field>
              <button
                className="btn"
                type="button"
                style={{ alignSelf: "end" }}
                onClick={() =>
                  void run(async () => {
                    await verifyTotp(totpCode.trim());
                    setTotpCode("");
                    setTotpEnrollment(null);
                    await reload();
                  })
                }
              >
                确认启用
              </button>
            </div>
          </>
        ) : (
          <button
            className="btn"
            type="button"
            onClick={() =>
              void run(async () => {
                setTotpEnrollment(await enrollTotp());
              })
            }
          >
            生成密钥并启用两步验证
          </button>
        )}
      </div>

      <div className="card">
        <h2>我的 Agent 预设</h2>
        <p className="muted">
          按「本人绑定 → 所属团队 → 上级团队」解析出的生效预设；个人 agent 可调{" "}
          <code>GET /api/me/preset</code> 获取同一结果。
        </p>
        {myPreset ? (
          <>
            <p>
              <strong>{myPreset.name}</strong>
              {myPreset.model && <span className="muted"> · 默认模型 {myPreset.model}</span>}
              {presetSource && (
                <span className="muted">
                  {" "}
                  · 来自{presetSource.target_type === "user" ? "用户绑定" : "团队绑定"}{" "}
                  {presetSource.target_label || presetSource.target_id}
                </span>
              )}
            </p>
            {myPreset.description && <p className="muted">{myPreset.description}</p>}
            {myPreset.skills.length > 0 && (
              <p className="muted">技能：{myPreset.skills.join("、")}</p>
            )}
            {myPreset.tools.length > 0 && <p className="muted">工具：{myPreset.tools.join("、")}</p>}
            {myPreset.system_prompt && (
              <pre style={{ whiteSpace: "pre-wrap" }}>{myPreset.system_prompt}</pre>
            )}
          </>
        ) : (
          <p className="muted">当前未绑定任何 Agent 预设。</p>
        )}
      </div>

      <div className="card">
        <h2>我的技能包</h2>
        <p className="muted">
          来自生效预设的「技能」与直接绑定到你的技能包（仅启用中）。个人 agent 调{" "}
          <code>GET /api/me/skills</code> 获取同一列表，再按{" "}
          <code>GET /api/me/skills/{"{name}"}/download</code> 拉取 ZIP 并校验返回头{" "}
          <code>X-Skill-Sha256</code>。
        </p>
        {mySkills.length === 0 ? (
          <p className="muted">当前没有可用的技能包。</p>
        ) : (
          <ul>
            {mySkills.map((skill) => (
              <li key={skill.name}>
                {skill.name} <span className="muted">v{skill.version}</span>{" "}
                <span className="muted">
                  （{skill.source === "preset" ? "预设" : "直接绑定"} · sha256{" "}
                  {skill.sha256.slice(0, 12)}…）
                </span>{" "}
                <button
                  className="btn secondary small"
                  onClick={() =>
                    void run(async () => {
                      const blob = await downloadMySkill(skill.name);
                      const url = URL.createObjectURL(blob);
                      const anchor = document.createElement("a");
                      anchor.href = url;
                      anchor.download = `${skill.name}-${skill.version}.zip`;
                      anchor.click();
                      URL.revokeObjectURL(url);
                    })
                  }
                >
                  下载 ZIP
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="card">
        <h2>可用的上下文与工具</h2>
        <p className="muted">
          组织开放给你的知识源与 MCP 工具（按角色可见）。agent 用 PAT 调{" "}
          <code>GET /api/context/sources</code> 发现知识源、<code>POST /api/context/sources/{"{id}"}/retrieve</code>{" "}
          检索企业上下文，调 <code>GET /api/context/tools</code> 查看可连接的 MCP 工具。
        </p>
        {contextSources.length === 0 && tools.length === 0 && (
          <p className="muted">暂无可用知识源或工具。</p>
        )}
        {contextSources.length > 0 && (
          <ul>
            {contextSources.map((source) => (
              <li key={source.id}>
                {source.name} <span className="muted">（{source.kind}）</span>
              </li>
            ))}
          </ul>
        )}
        {tools.length > 0 && (
          <ul>
            {tools.map((tool) => (
              <li key={tool.id}>
                {tool.name}{" "}
                <span className="muted">
                  （{tool.transport} · {tool.endpoint}）
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
