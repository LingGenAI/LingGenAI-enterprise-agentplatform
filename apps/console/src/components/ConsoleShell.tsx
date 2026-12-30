import { useEffect, useRef, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router";
import type { SessionInfo } from "@/lib/api";
import { hasPermission, roleName, visibleNav } from "@/lib/permissions";
import { Brand, Mark } from "./Brand";
import { Icon, type Glyph } from "./Icon";

const groups: Record<string, Glyph[]> = {
  工作台: ["home", "access", "developer"],
  组织与访问: ["orgs", "users", "roles", "service-accounts", "resource-grants", "devices"],
  资源管理: ["quota", "reports", "credentials", "models", "context", "presets", "skills", "client-versions"],
  安全与治理: ["approvals", "audit", "license"],
};

export const canViewHome = (roles: string[]) => hasPermission(roles, "users.manage");
export const landing = (roles: string[]) =>
  canViewHome(roles) ? "/home" : (visibleNav(roles)[0]?.path ?? "/orgs");

interface ShellProps {
  session: SessionInfo;
  signOut: () => void;
  children: ReactNode;
}

export function ConsoleShell({ session, signOut, children }: ShellProps) {
  const { pathname } = useLocation();
  const drawer = useRef<HTMLDialogElement>(null);
  const entries = new Map(visibleNav(session.roles).map((item) => [item.path, item.label]));
  if (canViewHome(session.roles)) entries.set("/home", "管理概览");
  const close = () => drawer.current?.close();
  useEffect(() => {
    const desktop = window.matchMedia?.("(min-width: 1041px)");
    desktop?.addEventListener("change", close);
    return () => desktop?.removeEventListener("change", close);
  }, []);
  const title = entries.get(pathname) ?? "访问控制";
  const navigation = (
    <div className="rail">
      <div className="rail-head">
        <span className="rail-brand">
          <Mark />
          <Brand />
        </span>
        <button className="icon-btn compact-only" onClick={close} aria-label="关闭导航">
          <Icon name="close" />
        </button>
      </div>
      <nav aria-label="管理导航">
        {Object.entries(groups).map(([group, paths]) => {
          const items = paths.filter((id) => entries.has(`/${id}`));
          if (!items.length) return null;
          return (
            <section key={group}>
              <h2>{group}</h2>
              {items.map((id) => (
                <NavLink key={id} to={`/${id}`} onClick={close}>
                  <Icon name={id} />
                  {entries.get(`/${id}`)}
                </NavLink>
              ))}
            </section>
          );
        })}
      </nav>
      <div className="profile">
        <span className="avatar">{Array.from(session.username)[0]?.toUpperCase()}</span>
        <div>
          <strong>{session.username}</strong>
          <small>{session.roles.map(roleName).join(" · ") || "无角色"}</small>
        </div>
        <button className="icon-btn" onClick={signOut} aria-label="退出登录" title="退出登录">
          <Icon name="logout" />
        </button>
      </div>
    </div>
  );
  return (
    <div className="console-layout">
      <aside className="console-sidebar">{navigation}</aside>
      <dialog
        className="drawer"
        aria-label="管理菜单"
        ref={drawer}
        onClick={(e) => {
          if (e.currentTarget === e.target) close();
        }}
      >
        {navigation}
      </dialog>
      <div className="workspace">
        <header className="topbar">
          <button
            className="icon-btn compact-only"
            onClick={() => drawer.current?.showModal()}
            aria-label="打开导航"
          >
            <Icon name="menu" />
          </button>
          <span className="crumb">企业管理台</span>
          <Icon name="next" />
          <strong>{title}</strong>
          <span className="auth-source">
            <span className="live-dot" aria-hidden="true" />
            <Icon name="roles" />
            {session.idp === "local" ? "本地账号" : "企业单点登录"}
          </span>
        </header>
        <main className="console-main" key={pathname}>
          {children}
        </main>
      </div>
    </div>
  );
}
