import { useCallback, useState } from "react";
import { useNavigate } from "react-router";
import { Button } from "@nous-research/ui/ui/components/button";
import { Spinner } from "@nous-research/ui/ui/components/spinner";
import { LingGenBrand } from "@/components/LingGenBrand";
import {
  isControlPlaneConfigured,
  localLogin,
  dashboardLocalLogin,
  oidcLoginUrl,
  setControlPlaneSession,
} from "@/lib/control-plane";
import { USER_CONSOLE_TEXT as T } from "./user-console-text";

/** 品牌化企业登录页：本地账号兜底 + OIDC SSO 入口（R4、R7.1）。 */
export default function EnterpriseLoginPage() {
  const navigate = useNavigate();
  const [org, setOrg] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = useCallback(
    async (event: React.FormEvent) => {
      event.preventDefault();
      setBusy(true);
      setError("");
      try {
        if (window.__HERMES_AUTH_REQUIRED__) {
          const session = await dashboardLocalLogin(org.trim(), username.trim(), password);
          setControlPlaneSession(session.eap_control_plane_token);
        } else {
          const session = await localLogin(org.trim(), username.trim(), password);
          setControlPlaneSession(session.token);
        }
        void navigate("/usage", { replace: true });
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : T.loadFailed);
      } finally {
        setBusy(false);
      }
    },
    [org, username, password, navigate],
  );

  const startSso = useCallback(async () => {
    setBusy(true);
    setError("");
    try {
      const { authorization_url } = await oidcLoginUrl();
      window.location.assign(authorization_url);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : T.loadFailed);
      setBusy(false);
    }
  }, []);

  if (!isControlPlaneConfigured()) {
    return (
      <div className="flex min-h-dvh items-center justify-center bg-background-base p-6">
        <p className="max-w-md text-sm text-text-secondary">{T.notConfigured}</p>
      </div>
    );
  }

  return (
    <div className="flex min-h-dvh items-center justify-center bg-background-base p-6">
      <div className="w-full max-w-sm rounded-lg border border-current/15 bg-background-base p-8 shadow-sm">
        <LingGenBrand className="mb-3" />
        <h1 className="text-xl font-semibold text-text-primary">{T.brand}</h1>
        <p className="mt-1 text-sm text-text-secondary">{T.loginSubtitle}</p>
        {busy && (
          <div className="brand-loader mt-4" role="progressbar" aria-label={T.submitting}>
            <span className="brand-loader-bar" />
          </div>
        )}

        <form onSubmit={submit} className="mt-6 flex flex-col gap-4" aria-label={T.loginTitle}>
          <label className="flex flex-col gap-1 text-sm text-text-primary">
            {T.org}
            <input
              value={org}
              onChange={(event) => setOrg(event.target.value)}
              placeholder={T.orgPlaceholder}
              required
              autoComplete="organization"
              className="rounded border border-current/20 bg-transparent px-3 py-2 outline-none focus:border-midground"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm text-text-primary">
            {T.username}
            <input
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder={T.usernamePlaceholder}
              required
              autoComplete="username"
              className="rounded border border-current/20 bg-transparent px-3 py-2 outline-none focus:border-midground"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm text-text-primary">
            {T.password}
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder={T.passwordPlaceholder}
              required
              autoComplete="current-password"
              className="rounded border border-current/20 bg-transparent px-3 py-2 outline-none focus:border-midground"
            />
          </label>

          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}

          <Button type="submit" disabled={busy} className="w-full">
            {busy ? <Spinner /> : null}
            {busy ? T.submitting : T.submit}
          </Button>
          <Button type="button" ghost onClick={startSso} disabled={busy} className="w-full">
            {T.sso}
          </Button>
        </form>
      </div>
    </div>
  );
}
