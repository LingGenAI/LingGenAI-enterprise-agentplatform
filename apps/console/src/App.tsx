import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router";
import { fetchMe, fetchNotifications, getToken, listApprovals, logout, type SessionInfo } from "@/lib/api";
import { canVisit, visibleNav, NAV_ENTRIES } from "@/lib/permissions";
import LoginPage from "@/pages/LoginPage";
import OrgsPage from "@/pages/OrgsPage";
import UsersPage from "@/pages/UsersPage";
import RolesPage from "@/pages/RolesPage";
import QuotaPage from "@/pages/QuotaPage";
import ReportsPage from "@/pages/ReportsPage";
import AuditPage from "@/pages/AuditPage";
import ApprovalsPage from "@/pages/ApprovalsPage";
import AgentsPage from "@/pages/AgentsPage";
import CandidatesPage from "@/pages/CandidatesPage";
import NotificationsPage from "@/pages/NotificationsPage";
import UserKeysPage from "@/pages/UserKeysPage";
import PolicyPage from "@/pages/PolicyPage";
import CredentialsPage from "@/pages/CredentialsPage";
import LicensePage from "@/pages/LicensePage";

function Forbidden() {
  return (
    <div className="card">
      <h2>无访问权限</h2>
      <p className="muted">当前账号没有访问此页面的权限，请联系组织管理员分配相应角色。</p>
    </div>
  );
}

export default function App() {
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [ready, setReady] = useState(false);
  const [todo, setTodo] = useState({ approvals: 0, notifications: 0 });
  const location = useLocation();
  const navigate = useNavigate();

  useEffect(() => {
    if (!getToken()) {
      Promise.resolve().then(() => setReady(true));
      return;
    }
    fetchMe()
      .then((info) => setSession(info))
      .catch(() => setSession(null))
      .finally(() => setReady(true));
  }, []);

  // W34: nav badges — pending approvals and unread notices, refreshed
  // once at boot and then every minute; a 403 (no permission) reads as 0.
  useEffect(() => {
    if (!session) return;
    let alive = true;
    const load = () => {
      listApprovals("inbox")
        .then((data) => {
          if (alive) {
            setTodo((prev) => ({
              ...prev,
              approvals: data.requests.filter((item) => item.status === "pending").length,
            }));
          }
        })
        .catch(() => undefined);
      fetchNotifications()
        .then((data) => {
          if (alive) setTodo((prev) => ({ ...prev, notifications: data.unread ?? 0 }));
        })
        .catch(() => undefined);
    };
    load();
    const timer = setInterval(load, 60_000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [session]);

  if (!ready) return null;

  const onLogin = location.pathname === "/login";
  if (!session) {
    return onLogin ? (
      <LoginPage
        onSuccess={(info) => {
          setSession(info);
          void navigate("/orgs", { replace: true });
        }}
      />
    ) : (
      <Navigate to="/login" replace />
    );
  }
  if (onLogin) return <Navigate to="/orgs" replace />;

  const signOut = () => {
    logout()
      .catch(() => undefined)
      .finally(() => {
        setSession(null);
        void navigate("/login", { replace: true });
      });
  };

  return (
    <div className="console-layout">
      <aside className="console-sidebar">
        <div className="brand">
          LingGenAI 管理台
          <small>enterprise-agent-platform</small>
        </div>
        <nav aria-label="管理导航">
          {visibleNav(session.roles).map((entry) => (
            <NavLink key={entry.path} to={entry.path}>
              {entry.label}
              {entry.path === "/approvals" && todo.approvals > 0 && (
                <span className="badge" data-testid="nav-approvals-badge">
                  {todo.approvals}
                </span>
              )}
              {entry.path === "/notifications" && todo.notifications > 0 && (
                <span className="badge" data-testid="nav-notifications-badge">
                  {todo.notifications}
                </span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div className="who">
            {session.username} · {session.roles.join(", ") || "无角色"}
          </div>
          <button className="btn secondary small" onClick={signOut}>
            退出登录
          </button>
        </div>
      </aside>

      <main className="console-main">
        <Routes>
          {/* 全量注册路由：无权限直达显示 403 页，而非重定向循环；导航仍按权限隐藏。 */}
          {NAV_ENTRIES.map((entry) => (
            <Route
              key={entry.path}
              path={entry.path}
              element={
                canVisit(session.roles, entry.path) ? (
                <PageFor path={entry.path} session={session} />
              ) : (
                <Forbidden />
              )
              }
            />
          ))}
          <Route path="/" element={<Navigate to="/orgs" replace />} />
          <Route path="*" element={<Navigate to="/orgs" replace />} />
        </Routes>
      </main>
    </div>
  );
}

function PageFor({ path, session }: { path: string; session: SessionInfo }) {
  switch (path) {
    case "/orgs":
      return <OrgsPage />;
    case "/users":
      return <UsersPage />;
    case "/roles":
      return <RolesPage />;
    case "/quota":
      return <QuotaPage />;
    case "/reports":
      return <ReportsPage />;
    case "/audit":
      return <AuditPage />;
    case "/approvals":
      return <ApprovalsPage />;
    case "/agents":
      return <AgentsPage session={session} />;
    case "/policy":
      return <PolicyPage session={session} />;
    case "/candidates":
      return <CandidatesPage />;
    case "/notifications":
      return <NotificationsPage session={session} />;
    case "/user-keys":
      return <UserKeysPage />;
    case "/credentials":
      return <CredentialsPage />;
    case "/license":
      return <LicensePage />;
    default:
      return <Forbidden />;
  }
}
