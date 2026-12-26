import { useState } from "react";
import { fetchMe, loginLocal, setToken, type SessionInfo } from "@/lib/api";
import { ErrorNote, Field } from "@/components/common";

import { Brand, Emblem } from "@/components/Brand";
import { Icon } from "@/components/Icon";

export default function LoginPage({ onSuccess }: { onSuccess: (info: SessionInfo) => void }) {
  const [org, setOrg] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [reveal, setReveal] = useState(false);
  const [busy, setBusy] = useState(false);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    loginLocal(org.trim(), username.trim(), password)
      .then(async (session) => {
        setToken(session.token);
        onSuccess(await fetchMe());
      })
      .catch((exc) => {
        setReveal(false);
        const message = exc instanceof Error ? exc.message : "登录失败";
        setError(
          message === "invalid organization, username or password"
            ? "组织名称、用户名或密码不正确，请核对后重试。"
            : message,
        );
      })
      .finally(() => setBusy(false));
  };

  return (
    <main className="login">
      <section className="identity">
        <Brand />
        <Emblem />
        <div className="identity-caption">
          <h2>企业智能体平台</h2>
          <span>Enterprise Agent Platform</span>
        </div>
      </section>
      <section className="sign-in">
        <div className="login-card">
          <Brand />
          <div className="eyebrow">Enterprise Console</div>
          <h1>登录管理台</h1>
          <p className="muted">使用组织分配的企业账号登录。</p>
          <form method="post" onSubmit={submit}>
            <Field label="组织名称">
              <span className="input-wrap">
                <Icon name="orgs" />
                <input
                  className="input"
                  value={org}
                  onChange={(e) => setOrg(e.target.value)}
                  placeholder="请输入完整组织名称"
                  autoComplete="organization"
                  required
                />
              </span>
            </Field>
            <Field label="用户名">
              <span className="input-wrap">
                <Icon name="user" />
                <input
                  className="input"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="请输入用户名"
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
            <ErrorNote message={error} />
            <button className="btn primary" type="submit" disabled={busy}>
              {busy ? "登录中…" : "登录"} <Icon name="arrow" />
            </button>
          </form>
          <p className="login-help">忘记密码或组织名称？请联系组织管理员。</p>
        </div>
      </section>
    </main>
  );
}
