import { useEffect, useState } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router";
import { clearToken, fetchMe, getToken, logout, type SessionInfo } from "@/lib/api";
import { canVisit, NAV_ENTRIES } from "@/lib/permissions";
import { ConsoleShell, canViewHome, landing } from "@/components/ConsoleShell";
import OverviewPage from "@/pages/OverviewPage";
import LoginPage from "@/pages/LoginPage";
import PasswordChangePage from "@/pages/PasswordChangePage";
import OrgsPage from "@/pages/OrgsPage";
import UsersPage from "@/pages/UsersPage";
import RolesPage from "@/pages/RolesPage";
import QuotaPage from "@/pages/QuotaPage";
import ReportsPage from "@/pages/ReportsPage";
import AuditPage from "@/pages/AuditPage";
import ApprovalsPage from "@/pages/ApprovalsPage";
import CredentialsPage from "@/pages/CredentialsPage";
import ModelsPage from "@/pages/ModelsPage";
import ContextPage from "@/pages/ContextPage";
import PresetsPage from "@/pages/PresetsPage";
import SkillsPage from "@/pages/SkillsPage";
import ClientVersionsPage from "@/pages/ClientVersionsPage";
import ServiceAccountsPage from "@/pages/ServiceAccountsPage";
import ResourceGrantsPage from "@/pages/ResourceGrantsPage";
import DeveloperPage from "@/pages/DeveloperPage";
import DevicesPage from "@/pages/DevicesPage";
import AccessPage from "@/pages/AccessPage";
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

  if (!ready)
    return (
      <div className="boot" role="status">
        正在验证登录状态…
      </div>
    );

  const onLogin = location.pathname === "/login";
  if (!session) {
    return onLogin ? (
      <LoginPage
        onSuccess={(info) => {
          setSession(info);
          void navigate(landing(info.roles), { replace: true });
        }}
      />
    ) : (
      <Navigate to="/login" replace />
    );
  }
  if (onLogin) return <Navigate to={landing(session.roles)} replace />;

  const signOut = () => {
    logout()
      .catch(() => undefined)
      .finally(() => {
        clearToken();
        setSession(null);
        void navigate("/login", { replace: true });
      });
  };

  // 初始密码强制轮换：未完成前整个管理台不可用。
  if (session.must_change_password) {
    return (
      <PasswordChangePage
        username={session.username}
        onSuccess={(info) => setSession(info)}
        signOut={signOut}
      />
    );
  }

  return (
    <ConsoleShell session={session} signOut={signOut}>
      <Routes>
        <Route
          path="/home"
          element={canViewHome(session.roles) ? <OverviewPage session={session} /> : <Forbidden />}
        />
        {/* 全量注册路由：无权限直达显示 403 页，而非重定向循环；导航仍按权限隐藏。 */}
        {NAV_ENTRIES.map((entry) => (
          <Route
            key={entry.path}
            path={entry.path}
            element={
              canVisit(session.roles, entry.path) ? (
                <PageFor path={entry.path} roles={session.roles} />
              ) : (
                <Forbidden />
              )
            }
          />
        ))}
        <Route path="/" element={<Navigate to={landing(session.roles)} replace />} />
        <Route path="*" element={<Navigate to={landing(session.roles)} replace />} />
      </Routes>
    </ConsoleShell>
  );
}

function PageFor({ path, roles }: { path: string; roles: string[] }) {
  switch (path) {
    case "/orgs":
      return <OrgsPage writable={roles.includes("platform_admin")} />;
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
    case "/models":
      return <ModelsPage />;
    case "/context":
      return <ContextPage />;
    case "/presets":
      return <PresetsPage />;
    case "/skills":
      return <SkillsPage />;
    case "/client-versions":
      return <ClientVersionsPage />;
    case "/service-accounts":
      return <ServiceAccountsPage />;
    case "/resource-grants":
      return <ResourceGrantsPage />;
    case "/developer":
      return <DeveloperPage />;
    case "/devices":
      return <DevicesPage />;
    case "/access":
      return <AccessPage />;
    case "/license":
      return <LicensePage />;
    default:
      return <Forbidden />;
  }
}
