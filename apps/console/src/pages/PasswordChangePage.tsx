import { useState } from "react";
import { changePassword, fetchMe, type SessionInfo } from "@/lib/api";
import { ErrorNote, Field } from "@/components/common";

import { Brand } from "@/components/Brand";
import { Icon } from "@/components/Icon";

/**
 * Mandatory rotation gate: rendered instead of the console while the signed-in
 * account still carries must_change_password, so the one-time bootstrap
 * credential never becomes a durable shared secret.
 */
export default function PasswordChangePage({
  username,
  onSuccess,
  signOut,
}: {
  username: string;
  onSuccess: (info: SessionInfo) => void;
  signOut: () => void;
}) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [reveal, setReveal] = useState(false);
  const [busy, setBusy] = useState(false);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (next !== confirm) {
      setError("两次输入的新密码不一致，请核对后重试。");
      return;
    }
    setBusy(true);
    setError("");
    changePassword(current, next)
      .then(async () => onSuccess(await fetchMe()))
      .catch((exc) => {
        setReveal(false);
        setError(exc instanceof Error ? exc.message : "修改失败，请稍后重试。");
      })
      .finally(() => setBusy(false));
  };

  return (
    <main className="login">
      <section className="identity">
        <Brand />
        <div className="identity-caption">
          <h2>企业智能体平台</h2>
          <span>Enterprise Agent Platform</span>
        </div>
      </section>
      <section className="sign-in">
        <div className="login-card">
          <Brand />
          <div className="eyebrow">Enterprise Console</div>
          <h1>修改初始密码</h1>
          <p className="muted">
            账号 <b>{username}</b> 正在使用初始密码，修改后才能进入管理台。
          </p>
          <form method="post" onSubmit={submit}>
            <Field label="当前密码">
              <span className="input-wrap">
                <Icon name="lock" />
                <input
                  className="input"
                  type={reveal ? "text" : "password"}
                  value={current}
                  onChange={(e) => setCurrent(e.target.value)}
                  placeholder="请输入当前密码"
                  autoComplete="current-password"
                  required
                />
              </span>
            </Field>
            <div className="field">
              <label htmlFor="new-password">新密码</label>
              <span className="input-wrap">
                <Icon name="lock" />
                <input
                  id="new-password"
                  className="input"
                  type={reveal ? "text" : "password"}
                  value={next}
                  onChange={(e) => setNext(e.target.value)}
                  placeholder="设置新密码"
                  autoComplete="new-password"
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
            <Field label="确认新密码">
              <span className="input-wrap">
                <Icon name="lock" />
                <input
                  className="input"
                  type={reveal ? "text" : "password"}
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  placeholder="再次输入新密码"
                  autoComplete="new-password"
                  required
                />
              </span>
            </Field>
            <ErrorNote message={error} />
            <button className="btn primary" type="submit" disabled={busy}>
              {busy ? "提交中…" : "确认修改"} <Icon name="arrow" />
            </button>
          </form>
          <p className="login-help">
            <button type="button" className="link-btn" onClick={signOut}>
              退出登录
            </button>
          </p>
        </div>
      </section>
    </main>
  );
}
