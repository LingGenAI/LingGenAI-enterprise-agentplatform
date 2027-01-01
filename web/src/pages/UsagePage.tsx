import { useCallback, useEffect, useState } from "react";
import { Fragment } from "react";
import { useNavigate } from "react-router";
import { Button } from "@nous-research/ui/ui/components/button";
import { Spinner } from "@nous-research/ui/ui/components/spinner";
import {
  changePassword,
  clearControlPlaneSession,
  controlPlaneToken,
  downloadMyUsageCsv,
  fetchMe,
  fetchMyQuota,
  fetchMyUsage,
  isControlPlaneConfigured,
  listMySessions,
  logout,
  requestQuotaRaise,
  revokeMySession,
  type QuotaPolicyView,
  type QuotaStatus,
  type SessionItem,
  type UsageReport,
} from "@/lib/control-plane";
import { USER_CONSOLE_TEXT as T } from "./user-console-text";

const SCOPE_LABELS: Record<string, string> = {
  org: T.scopeOrg,
  role: T.scopeRole,
  user: T.scopeUser,
};
const PERIOD_LABELS: Record<string, string> = {
  day: T.periodDay,
  month: T.periodMonth,
  concurrent: T.periodConcurrent,
};

function formatTokens(value: number): string {
  return value.toLocaleString("zh-CN");
}

/** W34: the consumption tone for a limited quota column (null = calm). */
function quotaTone(
  current: number | null | undefined,
  limit: number | null,
): "near" | "over" | null {
  if (limit == null || limit <= 0) return null;
  const used = current ?? 0;
  if (used >= limit) return "over";
  if (used / limit >= 0.8) return "near";
  return null;
}

function QuotaCell({
  current,
  limit,
  render,
}: {
  current: number | null | undefined;
  limit: number | null;
  render: (current: number, limit: number) => string;
}) {
  const tone = quotaTone(current, limit);
  return (
    <span className="inline-flex items-center gap-2">
      <span>{limit == null ? T.unlimited : render(current ?? 0, limit)}</span>
      {tone === "near" && (
        <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[11px] text-amber-500" data-testid="quota-near">
          {T.quotaNearLimit}
        </span>
      )}
      {tone === "over" && (
        <span className="rounded bg-red-500/15 px-1.5 py-0.5 text-[11px] text-red-500" data-testid="quota-over">
          {T.quotaOverLimit}
        </span>
      )}
    </span>
  );
}

type RaiseForm = {
  token_limit: string;
  request_limit: string;
  concurrency_limit: string;
  overflow_action: string;
  degrade_model: string;
};

function raiseFormFrom(policy: QuotaPolicyView): RaiseForm {
  return {
    token_limit: policy.token_limit == null ? "" : String(policy.token_limit),
    request_limit: policy.request_limit == null ? "" : String(policy.request_limit),
    concurrency_limit:
      policy.concurrency_limit == null ? "" : String(policy.concurrency_limit),
    overflow_action: policy.overflow_action,
    degrade_model: policy.degrade_model ?? "",
  };
}

function raisePayloadFrom(
  policy: QuotaPolicyView,
  form: RaiseForm,
): {
  scope: "user" | "org";
  scope_id: string;
  period: "day" | "month" | "concurrent";
  token_limit: number | null;
  request_limit: number | null;
  concurrency_limit: number | null;
  overflow_action: "block" | "degrade";
  degrade_model: string | null;
} {
  const numberOr = (raw: string): number | null =>
    raw.trim() === "" ? null : Number.parseInt(raw, 10);
  return {
    scope: policy.scope as "user" | "org",
    scope_id: policy.scope_id,
    period: policy.period as "day" | "month" | "concurrent",
    token_limit: numberOr(form.token_limit),
    request_limit: numberOr(form.request_limit),
    concurrency_limit: numberOr(form.concurrency_limit),
    overflow_action: form.overflow_action as "block" | "degrade",
    degrade_model: form.overflow_action === "degrade" ? form.degrade_model.trim() : null,
  };
}

/** 个人用量与配额页（R7.1）：汇总卡片 + 生效策略 + 明细 + CSV 导出 + 自助提额（W24）。 */
export default function UsagePage() {
  const navigate = useNavigate();
  const [quota, setQuota] = useState<QuotaStatus | null>(null);
  const [usage, setUsage] = useState<UsageReport | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [myUserId, setMyUserId] = useState("");
  const [raiseKey, setRaiseKey] = useState("");
  const [raiseForm, setRaiseForm] = useState<RaiseForm | null>(null);
  const [raiseBusy, setRaiseBusy] = useState(false);
  const [raiseDone, setRaiseDone] = useState("");
  const [raiseError, setRaiseError] = useState("");
  const [showPasswordForm, setShowPasswordForm] = useState(false);
  const [passwordForm, setPasswordForm] = useState({ current: "", next: "" });
  const [passwordBusy, setPasswordBusy] = useState(false);
  const [passwordNote, setPasswordNote] = useState<
    { kind: "ok" | "error"; text: string } | null
  >(null);
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [currentSessionId, setCurrentSessionId] = useState("");

  const load = useCallback(async () => {
    try {
      const [quotaData, usageData] = await Promise.all([fetchMyQuota(), fetchMyUsage()]);
      setQuota(quotaData);
      setUsage(usageData);
      fetchMe()
        .then((me) => {
          setMyUserId(me.user_id);
          setCurrentSessionId(me.session_id ?? "");
        })
        .catch(() => undefined);
      listMySessions()
        .then((data) => setSessions(data.sessions))
        .catch(() => undefined);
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

  const reload = useCallback(() => {
    // Spinner/error resets live in the event handler, not synchronously in an effect.
    setLoading(true);
    setError("");
    void load();
  }, [load]);

  useEffect(() => {
    if (!controlPlaneToken()) {
      void navigate("/login", { replace: true });
      return;
    }
    // Schedule outside the synchronous effect path (oxlint set-state-in-effect).
    void Promise.resolve().then(load);
  }, [load, navigate]);

  const signOut = useCallback(async () => {
    await logout().catch(() => undefined);
    clearControlPlaneSession();
    void navigate("/login", { replace: true });
  }, [navigate]);

  const canSelfRaise = (policy: QuotaPolicyView): boolean =>
    (policy.scope === "user" && policy.scope_id === myUserId) ||
    (policy.scope === "org" && myUserId !== "");

  const openRaise = (policy: QuotaPolicyView) => {
    setRaiseKey(`${policy.scope}-${policy.scope_id}-${policy.period}`);
    setRaiseForm(raiseFormFrom(policy));
    setRaiseDone("");
    setRaiseError("");
  };

  const submitRaise = (policy: QuotaPolicyView) => {
    if (!raiseForm) return;
    const payload = raisePayloadFrom(policy, raiseForm);
    if (payload.overflow_action === "degrade" && !payload.degrade_model) {
      setRaiseError(T.raiseDegradeModelRequired);
      return;
    }
    setRaiseBusy(true);
    setRaiseError("");
    requestQuotaRaise(payload)
      .then((created) => {
        setRaiseDone(`${T.raiseSubmitted}：${created.id}`);
        setRaiseForm(null);
        setRaiseKey("");
      })
      .catch((exc: unknown) => {
        setRaiseError(exc instanceof Error ? exc.message : T.raiseFailed);
      })
      .finally(() => setRaiseBusy(false));
  };

  const submitPassword = () => {
    if (!passwordForm.current || !passwordForm.next) return;
    setPasswordBusy(true);
    setPasswordNote(null);
    changePassword({
      current_password: passwordForm.current,
      new_password: passwordForm.next,
    })
      .then(() => {
        setPasswordNote({ kind: "ok", text: T.changePasswordDone });
        setPasswordForm({ current: "", next: "" });
      })
      .catch((exc: unknown) => {
        setPasswordNote({
          kind: "error",
          text: exc instanceof Error ? exc.message : T.changePasswordFailed,
        });
      })
      .finally(() => setPasswordBusy(false));
  };

  const kickSession = (sessionId: string) => {
    revokeMySession(sessionId)
      .then(() => {
        if (sessionId === currentSessionId) {
          // Kicking the session we are riding is a logout.
          clearControlPlaneSession();
          void navigate("/login", { replace: true });
          return;
        }
        return listMySessions().then((data) => setSessions(data.sessions));
      })
      .catch(() => undefined);
  };

  if (!isControlPlaneConfigured()) {
    return <p className="p-6 text-sm text-text-secondary">{T.notConfigured}</p>;
  }

  return (
    <div className="flex flex-col gap-6" data-testid="usage-page">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-semibold text-text-primary">{T.usageTitle}</h1>
        <div className="flex gap-2">
          <Button ghost onClick={() => void navigate("/api-keys")}>{T.apiKeyManage}</Button>
          <Button ghost onClick={() => setShowPasswordForm((open) => !open)}>
            {T.changePassword}
          </Button>
          <Button ghost onClick={() => void downloadMyUsageCsv()}>{T.exportCsv}</Button>
          <Button ghost onClick={() => void signOut()}>{T.logout}</Button>
        </div>
      </div>

      {showPasswordForm && (
        <section
          className="rounded-lg border border-current/15 p-4"
          data-testid="password-form"
        >
          <h2 className="mb-2 text-sm font-medium text-text-primary">
            {T.changePasswordTitle}
          </h2>
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex flex-col gap-1 text-xs text-text-secondary">
              {T.currentPassword}
              <input
                className="w-44 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
                type="password"
                value={passwordForm.current}
                onChange={(event) =>
                  setPasswordForm({ ...passwordForm, current: event.target.value })
                }
                data-testid="current-password"
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-text-secondary">
              {T.newPassword}
              <input
                className="w-56 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
                type="password"
                minLength={10}
                value={passwordForm.next}
                onChange={(event) =>
                  setPasswordForm({ ...passwordForm, next: event.target.value })
                }
                data-testid="new-password"
              />
            </label>
            <Button
              size="sm"
              disabled={passwordBusy}
              onClick={() => void submitPassword()}
              data-testid="password-submit"
            >
              {T.changePasswordSubmit}
            </Button>
            <Button size="sm" ghost onClick={() => setShowPasswordForm(false)}>
              {T.raiseCancel}
            </Button>
          </div>
          {passwordNote && (
            <p
              role={passwordNote.kind === "error" ? "alert" : "status"}
              className={
                passwordNote.kind === "error"
                  ? "mt-2 text-xs text-red-400"
                  : "mt-2 text-xs text-emerald-500"
              }
              data-testid="password-note"
            >
              {passwordNote.text}
            </p>
          )}
        </section>
      )}

      <section>
        <h2 className="mb-2 text-sm font-medium text-text-primary">
          {T.sessionsTitle}
        </h2>
        <p className="mb-2 text-xs text-text-secondary">{T.sessionsHint}</p>
        {sessions.length === 0 ? (
          <p className="text-sm text-text-secondary">{T.sessionsEmpty}</p>
        ) : (
          <table className="w-full text-sm" data-testid="session-table">
            <thead>
              <tr className="border-b border-current/15 text-left text-text-secondary">
                <th className="py-2 pr-4">会话</th>
                <th className="py-2 pr-4">登录方式</th>
                <th className="py-2 pr-4">创建</th>
                <th className="py-2 pr-4">到期</th>
                <th className="py-2 pr-4" />
              </tr>
            </thead>
            <tbody>
              {sessions.map((item) => (
                <tr key={item.id} className="border-b border-current/10">
                  <td className="py-2 pr-4 font-mono text-xs text-text-secondary">
                    {item.id.slice(0, 12)}…
                    {item.id === currentSessionId && (
                      <span className="ml-2 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[11px] text-emerald-500">
                        {T.sessionCurrent}
                      </span>
                    )}
                  </td>
                  <td className="py-2 pr-4 text-text-secondary">{item.idp}</td>
                  <td className="py-2 pr-4 text-text-secondary">
                    {item.created_at.replace("T", " ").slice(0, 19)}
                  </td>
                  <td className="py-2 pr-4 text-text-secondary">
                    {item.expires_at.replace("T", " ").slice(0, 19)}
                  </td>
                  <td className="py-2 pr-4 text-right">
                    <Button
                      size="sm"
                      ghost
                      onClick={() => kickSession(item.id)}
                      data-testid="session-kick"
                    >
                      {T.sessionKick}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {loading && (
        <div className="flex items-center gap-2 text-sm text-text-secondary" aria-busy="true">
          <Spinner /> 加载中…
        </div>
      )}
      {error && (
        <div role="alert" className="flex items-center gap-3 text-sm text-destructive">
          {error}
          <Button ghost onClick={reload}>{T.retry}</Button>
        </div>
      )}

      {quota && (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <UsageCard
              title={T.today}
              tokens={quota.today.tokens}
              requests={quota.today.requests}
            />
            <UsageCard
              title={T.thisMonth}
              tokens={quota.month.tokens}
              requests={quota.month.requests}
            />
          </div>

          <section>
            <h2 className="mb-2 text-sm font-medium text-text-primary">{T.quotaPolicies}</h2>
            {raiseDone && (
              <p role="status" className="mb-2 text-sm text-emerald-500" data-testid="raise-done">
                {raiseDone}
              </p>
            )}
            {quota.policies.length === 0 ? (
              <p className="text-sm text-text-secondary">{T.noQuota}</p>
            ) : (
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-current/15 text-left text-text-secondary">
                    <th className="py-2 pr-4">{T.quotaPolicies}</th>
                    <th className="py-2 pr-4">{T.tokenLimit}</th>
                    <th className="py-2 pr-4">{T.requestLimit}</th>
                    <th className="py-2 pr-4">{T.concurrencyLimit}</th>
                    <th className="py-2 pr-4" />
                  </tr>
                </thead>
                <tbody>
                  {quota.policies.map((policy) => {
                    const rowKey = `${policy.scope}-${policy.scope_id}-${policy.period}`;
                    return (
                      <Fragment key={rowKey}>
                        <tr className="border-b border-current/10">
                          <td className="py-2 pr-4">
                            {SCOPE_LABELS[policy.scope] ?? policy.scope} ·{" "}
                            {PERIOD_LABELS[policy.period] ?? policy.period}
                          </td>
                          <td className="py-2 pr-4">
                            <QuotaCell
                              current={policy.current_tokens}
                              limit={policy.token_limit}
                              render={(c, l) => `${formatTokens(c)} / ${formatTokens(l)}`}
                            />
                          </td>
                          <td className="py-2 pr-4">
                            <QuotaCell
                              current={policy.current_requests}
                              limit={policy.request_limit}
                              render={(c, l) => `${c} / ${l}`}
                            />
                          </td>
                          <td className="py-2 pr-4">
                            <QuotaCell
                              current={policy.current_concurrency}
                              limit={policy.concurrency_limit}
                              render={(c, l) => `${c} / ${l}`}
                            />
                          </td>
                          <td className="py-2 pr-4 text-right">
                            {myUserId && canSelfRaise(policy) ? (
                              <Button
                                size="sm"
                                ghost
                                onClick={() => openRaise(policy)}
                                data-testid="raise-button"
                              >
                                {T.raiseQuota}
                              </Button>
                            ) : (
                              <span className="text-xs text-text-tertiary">{T.raiseRoleHint}</span>
                            )}
                          </td>
                        </tr>
                        {raiseKey === rowKey && raiseForm && (
                          <tr className="border-b border-current/10" data-testid="raise-form-row">
                            <td colSpan={5} className="py-3">
                              <div className="flex flex-col gap-2">
                                <div className="text-xs text-text-secondary">{T.raiseTitle}</div>
                                <div className="flex flex-wrap items-center gap-2">
                                  <label className="flex items-center gap-1 text-xs text-text-secondary">
                                    {T.tokenLimit}
                                    <input
                                      className="w-28 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
                                      data-testid="raise-token-limit"
                                      type="number"
                                      min={1}
                                      value={raiseForm.token_limit}
                                      onChange={(event) =>
                                        setRaiseForm({ ...raiseForm, token_limit: event.target.value })
                                      }
                                    />
                                  </label>
                                  <label className="flex items-center gap-1 text-xs text-text-secondary">
                                    {T.requestLimit}
                                    <input
                                      className="w-24 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
                                      data-testid="raise-request-limit"
                                      type="number"
                                      min={1}
                                      value={raiseForm.request_limit}
                                      onChange={(event) =>
                                        setRaiseForm({ ...raiseForm, request_limit: event.target.value })
                                      }
                                    />
                                  </label>
                                  <label className="flex items-center gap-1 text-xs text-text-secondary">
                                    {T.concurrencyLimit}
                                    <input
                                      className="w-20 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
                                      data-testid="raise-concurrency-limit"
                                      type="number"
                                      min={1}
                                      value={raiseForm.concurrency_limit}
                                      onChange={(event) =>
                                        setRaiseForm({ ...raiseForm, concurrency_limit: event.target.value })
                                      }
                                    />
                                  </label>
                                  <label className="flex items-center gap-1 text-xs text-text-secondary">
                                    {T.raiseOverflowAction}
                                    <select
                                      className="rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
                                      data-testid="raise-overflow-action"
                                      value={raiseForm.overflow_action}
                                      onChange={(event) =>
                                        setRaiseForm({ ...raiseForm, overflow_action: event.target.value })
                                      }
                                    >
                                      <option value="block">{T.raiseOverflowBlock}</option>
                                      <option value="degrade">{T.raiseOverflowDegrade}</option>
                                    </select>
                                  </label>
                                  {raiseForm.overflow_action === "degrade" && (
                                    <label className="flex items-center gap-1 text-xs text-text-secondary">
                                      {T.raiseDegradeModel}
                                      <input
                                        className="w-40 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
                                        data-testid="raise-degrade-model"
                                        value={raiseForm.degrade_model}
                                        onChange={(event) =>
                                          setRaiseForm({ ...raiseForm, degrade_model: event.target.value })
                                        }
                                      />
                                    </label>
                                  )}
                                  <Button
                                    size="sm"
                                    disabled={raiseBusy}
                                    onClick={() => submitRaise(policy)}
                                    data-testid="raise-submit"
                                  >
                                    {T.raiseSubmit}
                                  </Button>
                                  <Button
                                    size="sm"
                                    ghost
                                    onClick={() => {
                                      setRaiseForm(null);
                                      setRaiseKey("");
                                      setRaiseError("");
                                    }}
                                  >
                                    {T.raiseCancel}
                                  </Button>
                                </div>
                                {raiseError && (
                                  <p role="alert" className="text-xs text-red-400" data-testid="raise-error">
                                    {raiseError}
                                  </p>
                                )}
                              </div>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            )}
          </section>
        </>
      )}

      {usage && (
        <section>
          <h2 className="mb-2 text-sm font-medium text-text-primary">{T.usageDetail}</h2>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-current/15 text-left text-text-secondary">
                <th className="py-2 pr-4">{T.inputTokens}</th>
                <th className="py-2 pr-4">{T.outputTokens}</th>
                <th className="py-2 pr-4">{T.requests}</th>
                <th className="py-2 pr-4">{T.toolCalls}</th>
                <th className="py-2 pr-4">{T.cost}</th>
              </tr>
            </thead>
            <tbody>
              {usage.rows.map((row) => (
                <tr key={row.key} className="border-b border-current/10">
                  <td className="py-2 pr-4">{formatTokens(row.input_tokens)}</td>
                  <td className="py-2 pr-4">{formatTokens(row.output_tokens)}</td>
                  <td className="py-2 pr-4">{row.requests}</td>
                  <td className="py-2 pr-4">{row.tool_calls}</td>
                  <td className="py-2 pr-4">
                    {row.cost == null ? "—" : `${row.cost} ${usage.currency}`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {usage.estimated_requests > 0 && (
            <p className="mt-2 text-xs text-text-secondary">
              {T.estimatedNote}：{formatTokens(usage.estimated_tokens)} Token /{" "}
              {usage.estimated_requests} 次请求
            </p>
          )}
        </section>
      )}
    </div>
  );
}

function UsageCard({
  title,
  tokens,
  requests,
}: {
  title: string;
  tokens: number;
  requests: number;
}) {
  return (
    <div className="rounded-lg border border-current/15 p-4">
      <div className="text-sm text-text-secondary">{title}</div>
      <div className="mt-1 text-2xl font-semibold text-text-primary">{formatTokens(tokens)}</div>
      <div className="text-xs text-text-secondary">
        {T.tokens} · {requests} {T.requests}
      </div>
    </div>
  );
}
