import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { ErrorNote, PageHeader } from "@/components/common";
import { Icon, type Glyph } from "@/components/Icon";
import { LicenseSummary } from "@/components/LicenseSummary";
import {
  licenseStatus,
  listApprovals,
  listOrgs,
  listRoles,
  listUsers,
  searchAudit,
  type AuditEvent,
  type LicenseState,
  type SessionInfo,
} from "@/lib/api";
import { canVisit } from "@/lib/permissions";
import { useAuthError } from "./use-auth-error";

const counters = [
  { id: "orgs", title: "可见组织", read: async () => (await listOrgs()).organizations.length },
  { id: "users", title: "组织用户", read: async () => (await listUsers()).users.length },
  { id: "roles", title: "角色总数", read: async () => (await listRoles()).roles.length },
  {
    id: "approvals",
    title: "待我审批",
    read: async () =>
      (await listApprovals("inbox")).requests.filter((item) => item.status === "pending").length,
  },
] as const;

const shortcuts: [Glyph, string, string][] = [
  ["users", "开通用户", "管理成员及其角色"],
  ["quota", "配置配额", "设置用量和并发上限"],
  ["reports", "查看账单", "按模型或用户分析用量"],
  ["devices", "管理设备", "查看当前账号的配对记录"],
];

const eventNames: Record<string, string> = {
  "auth.login": "账号登录",
  "auth.logout": "账号退出",
  "org.create": "创建组织",
  "user.create": "开通用户",
  "role.create": "创建角色",
  "approval.approved": "审批通过",
  "license.activate": "激活许可",
};

function RecentActivity({ events, session }: { events: AuditEvent[] | null; session: SessionInfo }) {
  return (
    <section className="card activity">
      <div className="section-title">
        <h2>
          <Icon name="audit" />
          最近操作
        </h2>
        <Link to="/audit">
          审计日志 <Icon name="next" />
        </Link>
      </div>
      {!events?.length ? (
        <p className="muted">{events ? "当前组织暂无审计记录" : "未能获取审计记录"}</p>
      ) : (
        events.map((event) => (
          <div key={event.id} className="event">
            <span>{eventNames[event.action] ?? event.action}</span>
            <code>{eventNames[event.action] && event.action}</code>
            <span className="event-actor" title={event.actor_id ?? undefined}>
              {event.actor_id === session.user_id ? session.username : (event.actor_id ?? "系统")}
            </span>
            <time dateTime={event.ts}>
              {new Date(event.ts).toLocaleString("zh-CN", {
                month: "2-digit",
                day: "2-digit",
                hour: "2-digit",
                minute: "2-digit",
                second: "2-digit",
                hour12: false,
              })}
            </time>
          </div>
        ))
      )}
    </section>
  );
}

export default function OverviewPage({ session }: { session: SessionInfo }) {
  const { roles } = session;
  const [metrics, setMetrics] = useState<Record<string, number>>({});
  const [license, setLicense] = useState<LicenseState | null>(null);
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [busy, setBusy] = useState(true);
  const { error, run } = useAuthError();
  const showLicense = canVisit(roles, "/license");
  const showEvents = canVisit(roles, "/audit");
  const refresh = useCallback(async () => {
    setBusy(true);
    await run(async () => {
      const counts: Record<string, number> = {};
      const jobs = counters
        .filter((c) => canVisit(roles, `/${c.id}`))
        .map(async (c) => {
          counts[c.id] = await c.read();
        });
      if (showLicense)
        jobs.push(
          licenseStatus().then(setLicense, (err) => {
            setLicense(null);
            throw err;
          }),
        );
      if (showEvents)
        jobs.push(
          searchAudit({}).then(
            (result) => setEvents(result.events.slice(0, 5)),
            (err) => {
              setEvents(null);
              throw err;
            },
          ),
        );
      const results = await Promise.allSettled(jobs);
      setMetrics(counts);
      const failed = results.find((item) => item.status === "rejected");
      if (failed) throw failed.reason;
    });
    setBusy(false);
  }, [run, roles, showLicense, showEvents]);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  return (
    <div aria-busy={busy}>
      <PageHeader
        title="管理概览"
        actions={
          <button className="btn secondary" disabled={busy} onClick={() => void refresh()}>
            <Icon name="refresh" />
            {busy ? "更新中…" : "刷新"}
          </button>
        }
      />
      <ErrorNote message={error} />
      <div className="stats">
        {counters
          .filter((c) => canVisit(roles, `/${c.id}`))
          .map((c) => (
            <Link key={c.id} to={`/${c.id}`} className="stat card">
              <span>
                <Icon name={c.id} />
                {c.title}
              </span>
              <b>{busy ? "…" : (metrics[c.id]?.toLocaleString() ?? "—")}</b>
              <Icon name="next" />
            </Link>
          ))}
      </div>
      <div className="overview-grid">
        {showLicense &&
          (license ? (
            <LicenseSummary state={license} compact />
          ) : (
            <section className="card">
              <h2>软件许可</h2>
              {busy ? "正在获取许可…" : <Link to="/license">查看许可状态</Link>}
            </section>
          ))}
        <section className="card shortcuts">
          <div className="section-title">
            <h2>
              <Icon name="home" />
              常用操作
            </h2>
          </div>
          <div>
            {shortcuts
              .filter(([id]) => canVisit(roles, `/${id}`))
              .map(([id, title, note]) => (
                <Link key={id} to={`/${id}`}>
                  <Icon name={id} />
                  <span>
                    {title}
                    <small>{note}</small>
                  </span>
                </Link>
              ))}
          </div>
        </section>
      </div>
      {showEvents &&
        (busy ? (
          <p role="status">正在加载审计记录…</p>
        ) : (
          <RecentActivity events={events} session={session} />
        ))}
    </div>
  );
}
