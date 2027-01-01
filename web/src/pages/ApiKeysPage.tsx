import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { Button } from "@nous-research/ui/ui/components/button";
import { Spinner } from "@nous-research/ui/ui/components/spinner";
import {
  clearControlPlaneSession,
  controlPlaneToken,
  isControlPlaneConfigured,
  issueUserKey,
  listUserKeys,
  revokeUserKey,
  type IssuedUserKeyView,
  type UserKeyItem,
} from "@/lib/control-plane";
import { USER_CONSOLE_TEXT as T } from "./user-console-text";

/** API 密钥页（W25）：自助签发/撤销程序化访问凭证，明文仅显示一次。 */
export default function ApiKeysPage() {
  const navigate = useNavigate();
  const [keys, setKeys] = useState<UserKeyItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [ttlDays, setTtlDays] = useState("30");
  const [busy, setBusy] = useState(false);
  const [fresh, setFresh] = useState<IssuedUserKeyView | null>(null);
  const [copied, setCopied] = useState(false);
  const [formError, setFormError] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await listUserKeys();
      setKeys(data.keys);
    } catch (exc) {
      if (exc instanceof Error && "status" in exc && exc.status === 401) {
        clearControlPlaneSession();
        void navigate("/login", { replace: true });
        return;
      }
      setError(exc instanceof Error ? exc.message : T.loadFailed);
    } finally {
      setLoading(false);
    }
  }, [navigate]);

  useEffect(() => {
    if (!controlPlaneToken()) {
      void navigate("/login", { replace: true });
      return;
    }
    // Schedule outside the synchronous effect path (oxlint set-state-in-effect).
    void Promise.resolve().then(load);
  }, [load, navigate]);

  const submit = () => {
    const days = Number.parseInt(ttlDays, 10);
    if (!name.trim()) {
      setFormError(T.apiKeyName);
      return;
    }
    if (!Number.isFinite(days) || days < 1 || days > 90) {
      setFormError(T.apiKeyTtlInvalid);
      return;
    }
    setBusy(true);
    setFormError("");
    issueUserKey({ name: name.trim(), ttl_seconds: days * 86400 })
      .then((issued) => {
        setFresh(issued);
        setCopied(false);
        setName("");
        setTtlDays("30");
        return load();
      })
      .catch((exc: unknown) => {
        setFormError(exc instanceof Error ? exc.message : T.loadFailed);
      })
      .finally(() => setBusy(false));
  };

  const revoke = (keyId: string) => {
    setBusy(true);
    revokeUserKey(keyId)
      .then(() => load())
      .catch((exc: unknown) => {
        setError(exc instanceof Error ? exc.message : T.loadFailed);
      })
      .finally(() => setBusy(false));
  };

  const copy = () => {
    if (!fresh) return;
    void navigator.clipboard?.writeText(fresh.token).then(() => setCopied(true));
  };

  if (!isControlPlaneConfigured()) {
    return <p className="p-6 text-sm text-text-secondary">{T.notConfigured}</p>;
  }

  return (
    <div className="flex flex-col gap-6" data-testid="api-keys-page">
      <h1 className="text-lg font-semibold text-text-primary">{T.apiKeysTitle}</h1>
      <p className="text-sm text-text-secondary">{T.apiKeysHint}</p>
      {error && (
        <div role="alert" className="text-sm text-red-400">
          {error}
          <Button ghost size="sm" onClick={() => void load()}>{T.retry}</Button>
        </div>
      )}

      {fresh && (
        <div
          role="status"
          className="rounded-lg border border-amber-500/40 bg-amber-500/5 p-4"
          data-testid="key-plaintext"
        >
          <div className="text-sm font-medium text-text-primary">
            {T.apiKeyPlaintext}：{fresh.name}
          </div>
          <div className="mt-2 flex items-center gap-3">
            <code className="min-w-0 flex-1 truncate rounded bg-current/10 px-2 py-1 font-mono text-xs text-text-primary">
              {fresh.token}
            </code>
            <Button size="sm" ghost onClick={copy}>
              {copied ? T.apiKeyCopied : T.apiKeyCopy}
            </Button>
          </div>
          <div className="mt-2 text-xs text-text-secondary">
            {T.apiKeyExpires}：{fresh.expires_at.replace("T", " ").slice(0, 19)}
          </div>
        </div>
      )}

      <section className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-xs text-text-secondary">
          {T.apiKeyName}
          <input
            className="w-48 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
            placeholder={T.apiKeyNamePlaceholder}
            value={name}
            onChange={(event) => setName(event.target.value)}
            data-testid="key-name"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-secondary">
          {T.apiKeyTtlDays}
          <input
            className="w-32 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
            type="number"
            min={1}
            max={90}
            value={ttlDays}
            onChange={(event) => setTtlDays(event.target.value)}
            data-testid="key-ttl"
          />
        </label>
        <Button disabled={busy} onClick={submit} data-testid="key-issue">
          {T.apiKeyIssue}
        </Button>
        {formError && (
          <p role="alert" className="text-xs text-red-400" data-testid="key-form-error">
            {formError}
          </p>
        )}
      </section>

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-text-secondary" aria-busy="true">
          <Spinner />
        </div>
      ) : (
        <section>
          {keys.length === 0 ? (
            <p className="text-sm text-text-secondary">{T.apiKeyNoKeys}</p>
          ) : (
            <table className="w-full text-sm" data-testid="key-table">
              <thead>
                <tr className="border-b border-current/15 text-left text-text-secondary">
                  <th className="py-2 pr-4">{T.apiKeyName}</th>
                  <th className="py-2 pr-4">{T.apiKeyCreated}</th>
                  <th className="py-2 pr-4">{T.apiKeyExpires}</th>
                  <th className="py-2 pr-4">{T.apiKeyLastUsed}</th>
                  <th className="py-2 pr-4">{T.apiKeyUseCount}</th>
                  <th className="py-2 pr-4" />
                </tr>
              </thead>
              <tbody>
                {keys.map((key) => (
                  <tr key={key.id} className="border-b border-current/10">
                    <td className="py-2 pr-4">
                      <div className="text-text-primary">{key.name}</div>
                      <div className="text-xs text-text-tertiary">…{key.key_hint}</div>
                    </td>
                    <td className="py-2 pr-4 text-text-secondary">
                      {key.created_at.replace("T", " ").slice(0, 19)}
                    </td>
                    <td className="py-2 pr-4 text-text-secondary">
                      {key.expires_at.replace("T", " ").slice(0, 19)}
                    </td>
                    <td className="py-2 pr-4 text-text-secondary">
                      {key.revoked_at
                        ? T.apiKeyRevoked
                        : key.last_used_at
                          ? key.last_used_at.replace("T", " ").slice(0, 19)
                          : "—"}
                    </td>
                    <td className="py-2 pr-4 text-text-secondary">{key.use_count}</td>
                    <td className="py-2 pr-4 text-right">
                      {!key.revoked_at && (
                        <Button
                          size="sm"
                          ghost
                          disabled={busy}
                          onClick={() => revoke(key.id)}
                          data-testid="key-revoke"
                        >
                          {T.apiKeyRevoke}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </div>
  );
}
