import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router";
import { clearToken, fetchMe, getToken, logout, type SessionInfo } from "@/lib/api";
import { canVisit, visibleNav, NAV_ENTRIES } from "@/lib/permissions";
import LoginPage from "@/pages/LoginPage";
import OrgsPage from "@/pages/OrgsPage";
import UsersPage from "@/pages/UsersPage";
import RolesPage from "@/pages/RolesPage";
import QuotaPage from "@/pages/QuotaPage";
import ReportsPage from "@/pages/ReportsPage";
import AuditPage from "@/pages/AuditPage";
import ApprovalsPage from "@/pages/ApprovalsPage";
import CredentialsPage from "@/pages/CredentialsPage";
import DevicesPage from "@/pages/DevicesPage";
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
        clearToken();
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
                canVisit(session.roles, entry.path) ? <PageFor path={entry.path} /> : <Forbidden />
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

function PageFor({ path }: { path: string }) {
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
    case "/credentials":
      return <CredentialsPage />;
    case "/devices":
      return <DevicesPage />;
    case "/license":
      return <LicensePage />;
    default:
      return <Forbidden />;
  }
}
