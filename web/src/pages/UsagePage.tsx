import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { Button } from "@nous-research/ui/ui/components/button";
import { Spinner } from "@nous-research/ui/ui/components/spinner";
import {
  clearControlPlaneSession,
  controlPlaneToken,
  downloadMyUsageCsv,
  fetchMyQuota,
  fetchMyUsage,
  isControlPlaneConfigured,
  logout,
  type QuotaStatus,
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

/** 个人用量与配额页（R7.1）：汇总卡片 + 生效策略 + 明细 + CSV 导出。 */
export default function UsagePage() {
  const navigate = useNavigate();
  const [quota, setQuota] = useState<QuotaStatus | null>(null);
  const [usage, setUsage] = useState<UsageReport | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      const [quotaData, usageData] = await Promise.all([fetchMyQuota(), fetchMyUsage()]);
      setQuota(quotaData);
      setUsage(usageData);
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

  if (!isControlPlaneConfigured()) {
    return <p className="p-6 text-sm text-text-secondary">{T.notConfigured}</p>;
  }

  return (
    <div className="flex flex-col gap-6" data-testid="usage-page">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-semibold text-text-primary">{T.usageTitle}</h1>
        <div className="flex gap-2">
          <Button ghost onClick={() => void downloadMyUsageCsv()}>{T.exportCsv}</Button>
          <Button ghost onClick={() => void signOut()}>{T.logout}</Button>
        </div>
      </div>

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
                  </tr>
                </thead>
                <tbody>
                  {quota.policies.map((policy) => (
                    <tr
                      key={`${policy.scope}-${policy.scope_id}-${policy.period}`}
                      className="border-b border-current/10"
                    >
                      <td className="py-2 pr-4">
                        {SCOPE_LABELS[policy.scope] ?? policy.scope} ·{" "}
                        {PERIOD_LABELS[policy.period] ?? policy.period}
                      </td>
                      <td className="py-2 pr-4">
                        {policy.token_limit == null
                          ? T.unlimited
                          : `${formatTokens(policy.current_tokens ?? 0)} / ${formatTokens(policy.token_limit)}`}
                      </td>
                      <td className="py-2 pr-4">
                        {policy.request_limit == null
                          ? T.unlimited
                          : `${policy.current_requests ?? 0} / ${policy.request_limit}`}
                      </td>
                      <td className="py-2 pr-4">
                        {policy.concurrency_limit == null
                          ? T.unlimited
                          : `${policy.current_concurrency ?? 0} / ${policy.concurrency_limit}`}
                      </td>
                    </tr>
                  ))}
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
