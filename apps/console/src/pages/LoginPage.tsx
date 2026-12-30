import { useEffect, useState } from "react";
import {
  fetchAuthMethods,
  fetchMe,
  loginLdap,
  loginLocal,
  setToken,
  type AuthMethods,
  type SessionInfo,
} from "@/lib/api";
import { ErrorNote, Field } from "@/components/common";

import { Brand, Emblem } from "@/components/Brand";
import { Icon } from "@/components/Icon";

function friendlyError(message: string): string {
  if (message === "invalid organization, username or password") {
    return "组织名称、用户名或密码不正确，请核对后重试。";
  }
  if (message === "invalid or missing TOTP code") {
    return "动态验证码不正确或缺失：该账号已启用两步验证，请输入验证器中的 6 位码。";
  }
  return message;
}

const highlights = [
  { icon: "models", title: "统一模型网关", text: "组织模型目录、凭证池与配额一处管理" },
  { icon: "context", title: "企业上下文工程", text: "知识源、MCP 工具与技能包按角色下发" },
  { icon: "roles", title: "私有化与审计", text: "数据不出企业边界，操作全程留痕" },
] as const;

export default function LoginPage({ onSuccess }: { onSuccess: (info: SessionInfo) => void }) {
  const [mode, setMode] = useState<"local" | "ldap">("local");
  const [methods, setMethods] = useState<AuthMethods | null>(null);
  const [org, setOrg] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [otp, setOtp] = useState("");
  const [error, setError] = useState("");
  const [reveal, setReveal] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    fetchAuthMethods()
      .then((result) => {
        if (!active) return;
        setMethods(result);
        if (result.ldap && !result.local_login_enabled) setMode("ldap");
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  const usingLdap = mode === "ldap" && Boolean(methods?.ldap);
  const ldapOnly = Boolean(methods?.ldap && !methods.local_login_enabled);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    const login = usingLdap ? loginLdap : loginLocal;
    login(org.trim(), username.trim(), password, otp.trim())
      .then(async (session) => {
        setToken(session.token);
        onSuccess(await fetchMe());
      })
      .catch((exc) => {
        setReveal(false);
        setError(friendlyError(exc instanceof Error ? exc.message : "登录失败"));
      })
      .finally(() => setBusy(false));
  };

  return (
    <main className="login">
      <section className="identity">
        <div className="identity-orbs" aria-hidden="true">
          <span className="orb orb-a" />
          <span className="orb orb-b" />
          <span className="orb orb-c" />
        </div>
        <Brand />
        <Emblem />
        <div className="identity-lead">
          <div className="identity-caption">
            <h2>企业智能体平台</h2>
            <span>Enterprise Agent Platform</span>
          </div>
          <ul className="identity-points">
            {highlights.map((item) => (
              <li key={item.title}>
                <Icon name={item.icon} />
                <div>
                  <strong>{item.title}</strong>
                  <small>{item.text}</small>
                </div>
              </li>
            ))}
          </ul>
          <p className="identity-foot">
            <span className="live-dot" aria-hidden="true" />
            私有化部署 · 数据全程留在企业边界内
          </p>
        </div>
      </section>
      <section className="sign-in">
        <div className="login-card">
          <Brand />
          <div className="eyebrow">Enterprise Console</div>
          <h1>登录管理台</h1>
          <p className="muted">
            {usingLdap ? "使用企业目录（LDAP / AD）账号登录。" : "使用组织分配的企业账号登录。"}
          </p>
          {methods?.ldap && !ldapOnly && (
            <div className="login-modes" role="tablist" aria-label="登录方式">
              <button
                type="button"
                className={`btn small ${usingLdap ? "secondary" : ""}`}
                aria-pressed={!usingLdap}
                onClick={() => setMode("local")}
              >
                本地账号
              </button>
              <button
                type="button"
                className={`btn small ${usingLdap ? "" : "secondary"}`}
                aria-pressed={usingLdap}
                onClick={() => setMode("ldap")}
              >
                企业目录（LDAP/AD）
              </button>
            </div>
          )}
          <form method="post" onSubmit={submit}>
            <Field label={usingLdap ? "组织名称（可留空）" : "组织名称"}>
              <span className="input-wrap">
                <Icon name="orgs" />
                <input
                  className="input"
                  value={org}
                  onChange={(e) => setOrg(e.target.value)}
                  placeholder={
                    usingLdap
                      ? methods?.ldap_default_org
                        ? `留空使用默认组织：${methods.ldap_default_org}`
                        : "留空使用管理员配置的默认组织"
                      : "请输入完整组织名称"
                  }
                  autoComplete="organization"
                  required={!usingLdap}
                />
              </span>
            </Field>
            <Field label={usingLdap ? "目录账号（AD 用户名 / UPN）" : "用户名"}>
              <span className="input-wrap">
                <Icon name="user" />
                <input
                  className="input"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder={usingLdap ? "请输入企业目录账号" : "请输入用户名"}
                  autoComplete="username"
                  required
                />
              </span>
            </Field>
            <div className="field">
              <label htmlFor="login-password">密码</label>
              <span className="input-wrap">
                <Icon name="lock" />
                <input
                  id="login-password"
                  className="input"
                  type={reveal ? "text" : "password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="请输入密码"
                  autoComplete="current-password"
                  required
                />
                <button
                  className="icon-btn"
                  type="button"
                  aria-label={reveal ? "隐藏密码" : "显示密码"}
                  onClick={() => setReveal(!reveal)}
                >
                  <Icon name={reveal ? "hidden" : "eye"} />
                </button>
              </span>
            </div>
            <Field label="动态验证码（已启用两步验证时填写）">
              <span className="input-wrap">
                <Icon name="lock" />
                <input
                  className="input"
                  value={otp}
                  onChange={(e) => setOtp(e.target.value)}
                  placeholder="验证器 6 位动态码，未启用可留空"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                />
              </span>
            </Field>
            <ErrorNote message={error} />
            <button className="btn primary" type="submit" disabled={busy}>
              <span>{busy ? "登录中…" : "登录"}</span> <Icon name="arrow" />
            </button>
          </form>
          <p className="login-help">
            {usingLdap
              ? "使用企业目录账号；忘记目录密码请联系 IT 服务台。"
              : "忘记密码或组织名称？请联系组织管理员。"}
          </p>
        </div>
      </section>
    </main>
  );
}
