import { useState } from "react";
import { fetchMe, loginLocal, setToken, type SessionInfo } from "@/lib/api";
import { ErrorNote, Field } from "@/components/common";

/** 管理台登录：本地账号 + 企业 SSO（R4、R7.2）。 */
export default function LoginPage({ onSuccess }: { onSuccess: (info: SessionInfo) => void }) {
  const [org, setOrg] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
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
      .catch((exc) => setError(exc instanceof Error ? exc.message : "登录失败"))
      .finally(() => setBusy(false));
  };

  return (
    <div className="login-wrap">
      <div className="login-card">
        <h1>LingGenAI 管理台</h1>
        <p className="muted">企业智能体平台管理与治理</p>
        <form onSubmit={submit}>
          <Field label="组织">
            <input
              className="input"
              value={org}
              onChange={(event) => setOrg(event.target.value)}
              placeholder="组织名称，如 Acme"
              required
            />
          </Field>
          <Field label="用户名">
            <input
              className="input"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              required
            />
          </Field>
          <Field label="密码">
            <input
              className="input"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
            />
          </Field>
          <ErrorNote message={error} />
          <button className="btn" type="submit" disabled={busy} style={{ width: "100%" }}>
            {busy ? "登录中…" : "登 录"}
          </button>
        </form>
      </div>
    </div>
  );
}
