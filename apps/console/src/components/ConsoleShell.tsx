import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { NavLink, useLocation, useNavigate } from "react-router";
import type { SessionInfo } from "@/lib/api";
import { hasPermission, roleName, visibleNav } from "@/lib/permissions";
import { Brand, Mark } from "./Brand";
import { Icon, type Glyph } from "./Icon";

const sections: { group: string; icon: Glyph; items: Glyph[] }[] = [
  { group: "工作台", icon: "home", items: ["home", "access", "developer"] },
  {
    group: "组织与访问",
    icon: "orgs",
    items: ["orgs", "users", "roles", "user-keys", "service-accounts", "resource-grants", "devices"],
  },
  {
    group: "资源管理",
    icon: "models",
    items: ["quota", "reports", "credentials", "models", "context", "presets", "skills", "client-versions"],
  },
  {
    group: "安全与治理",
    icon: "audit",
    items: ["agents", "policy", "candidates", "approvals", "notifications", "audit", "license"],
  },
];

export const canViewHome = (roles: string[]) => hasPermission(roles, "users.manage");
export const landing = (roles: string[]) =>
  canViewHome(roles) ? "/home" : (visibleNav(roles)[0]?.path ?? "/orgs");

interface ShellProps {
  session: SessionInfo;
  signOut: () => void;
  /** path -> pending count; a missing or zero count renders no badge. */
  badges?: Record<string, number>;
  children: ReactNode;
}

interface CommandItem {
  path: string;
  label: string;
  group: string;
  icon: Glyph;
}

export function ConsoleShell({ session, signOut, badges, children }: ShellProps) {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const drawer = useRef<HTMLDialogElement>(null);
  const palette = useRef<HTMLDialogElement>(null);
  const [openGroup, setOpenGroup] = useState<string | null>(null);
  const [pinned, setPinned] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);

  const entries = new Map(visibleNav(session.roles).map((item) => [item.path, item.label]));
  if (canViewHome(session.roles)) entries.set("/home", "管理概览");
  const close = () => drawer.current?.close();

  const navSections = useMemo(
    () =>
      sections
        .map((section) => ({
          ...section,
          links: section.items
            .filter((id) => entries.has(`/${id}`))
            .map((id) => ({ id, path: `/${id}`, label: entries.get(`/${id}`) as string })),
        }))
        .filter((section) => section.links.length > 0),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [session.roles],
  );

  const commands: CommandItem[] = useMemo(
    () =>
      navSections.flatMap((section) =>
        section.links.map((link) => ({
          path: link.path,
          label: link.label,
          group: section.group,
          icon: link.id,
        })),
      ),
    [navSections],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      (cmd) => cmd.label.toLowerCase().includes(q) || cmd.group.toLowerCase().includes(q),
    );
  }, [commands, query]);

  const activeGroup = navSections.find((section) =>
    section.links.some((link) => link.path === pathname),
  )?.group;
  const title = entries.get(pathname) ?? "访问控制";

  // Route change: dismiss flyout / profile menu.
  useEffect(() => {
    setOpenGroup(null);
    setPinned(false);
    setMenuOpen(false);
  }, [pathname]);

  // Desktop drawer auto-close (existing behaviour).
  useEffect(() => {
    const desktop = window.matchMedia?.("(min-width: 1041px)");
    desktop?.addEventListener("change", close);
    return () => desktop?.removeEventListener("change", close);
  }, []);

  const openPalette = () => {
    setQuery("");
    setCursor(0);
    palette.current?.showModal();
  };

  // Global ⌘K / Ctrl+K toggles the command palette.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (palette.current?.open) palette.current.close();
        else openPalette();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Profile menu: dismiss on outside pointer.
  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: PointerEvent) => {
      if (!(e.target instanceof Element) || !e.target.closest(".profile-wrap")) setMenuOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [menuOpen]);

  const groupActive = (group: string) => openGroup === group;
  const dismissFlyout = () => {
    if (!pinned) setOpenGroup(null);
  };

  const onPaletteKey = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setCursor((c) => Math.min(c + 1, filtered.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setCursor((c) => Math.max(c - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      const item = filtered[cursor];
      if (item) {
        palette.current?.close();
        navigate(item.path);
      }
    }
  };

  const drawerNav = (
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
        {navSections.map((section) => (
          <section key={section.group}>
            <h2>{section.group}</h2>
            {section.links.map((link) => (
              <NavLink key={link.id} to={link.path} onClick={close}>
                <Icon name={link.id} />
                {link.label}
                {(badges?.[link.path] ?? 0) > 0 && (
                  <span className="badge" data-testid={`nav-${link.id}-badge`}>
                    {badges?.[link.path]}
                  </span>
                )}
              </NavLink>
            ))}
          </section>
        ))}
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
      <aside className="console-sidebar">
        <nav className="navbar" aria-label="管理导航" onMouseLeave={dismissFlyout}>
          <span className="navbar-brand" title="湛卢企业智能体平台">
            <Mark />
          </span>
          <ul className="navbar-groups">
            {navSections.map((section) => {
              const open = groupActive(section.group);
              const containsActive = activeGroup === section.group;
              return (
                <li key={section.group}>
                  <button
                    type="button"
                    className={`nav-btn${containsActive ? " active" : ""}`}
                    aria-expanded={open}
                    aria-haspopup="true"
                    onMouseEnter={() => setOpenGroup(section.group)}
                    onClick={() => {
                      if (open && pinned) {
                        setOpenGroup(null);
                        setPinned(false);
                      } else {
                        setOpenGroup(section.group);
                        setPinned(true);
                      }
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Escape" && open) {
                        setOpenGroup(null);
                        setPinned(false);
                      }
                    }}
                  >
                    <Icon name={section.icon} />
                  </button>
                  <div
                    className={open ? "flyout open" : "flyout"}
                    role="menu"
                    aria-label={section.group}
                    aria-hidden={!open}
                    inert={!open}
                  >
                    <h2>{section.group}</h2>
                    {section.links.map((link) => (
                      <NavLink
                        key={link.id}
                        to={link.path}
                        role="menuitem"
                        className={link.path === pathname ? "active" : undefined}
                        onClick={() => {
                          setOpenGroup(null);
                          setPinned(false);
                        }}
                      >
                        <Icon name={link.id} />
                        {link.label}
                        {(badges?.[link.path] ?? 0) > 0 && (
                          <span className="badge" data-testid={`nav-${link.id}-badge`}>
                            {badges?.[link.path]}
                          </span>
                        )}
                      </NavLink>
                    ))}
                  </div>
                </li>
              );
            })}
          </ul>
          <div className="navbar-foot">
            <button
              type="button"
              className="nav-btn subtle"
              onClick={openPalette}
              aria-label="打开命令面板"
              title="搜索页面（⌘K）"
            >
              <Icon name="search" />
            </button>
          </div>
        </nav>
      </aside>
      <dialog
        className="drawer"
        aria-label="管理菜单"
        ref={drawer}
        onClick={(e) => {
          if (e.currentTarget === e.target) close();
        }}
      >
        {drawerNav}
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
          <button type="button" className="search-pill" onClick={openPalette}>
            <Icon name="search" />
            <span>搜索或跳转页面…</span>
            <span className="kbd" aria-hidden="true">⌘K</span>
          </button>
          <span className="auth-source">
            <span className="live-dot" aria-hidden="true" />
            <Icon name="roles" />
            {session.idp === "local" ? "本地账号" : "企业单点登录"}
          </span>
          <span className="profile-wrap">
            <button
              type="button"
              className="profile-chip"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((v) => !v)}
            >
              <span className="avatar">{Array.from(session.username)[0]?.toUpperCase()}</span>
              <strong>{session.username}</strong>
              <Icon name="next" />
            </button>
            {menuOpen && (
              <div className="profile-menu" role="menu">
                <div className="profile-menu-head">
                  <span className="avatar">{Array.from(session.username)[0]?.toUpperCase()}</span>
                  <div>
                    <strong>{session.username}</strong>
                    <small>{session.roles.map(roleName).join(" · ") || "无角色"}</small>
                  </div>
                </div>
                <button type="button" role="menuitem" onClick={signOut}>
                  <Icon name="logout" />
                  退出登录
                </button>
              </div>
            )}
          </span>
        </header>
        <main className="console-main" key={pathname}>
          {children}
        </main>
      </div>
      <dialog className="palette" aria-label="命令面板" ref={palette}>
        <div className="palette-input">
          <Icon name="search" />
          <input
            autoFocus
            value={query}
            placeholder="搜索页面名称或分组…"
            onChange={(e) => {
              setQuery(e.target.value);
              setCursor(0);
            }}
            onKeyDown={onPaletteKey}
          />
        </div>
        <ul className="palette-list">
          {filtered.map((cmd, index) => (
            <li key={cmd.path}>
              <button
                type="button"
                className={index === cursor ? "selected" : undefined}
                onMouseEnter={() => setCursor(index)}
                onClick={() => {
                  palette.current?.close();
                  navigate(cmd.path);
                }}
              >
                <Icon name={cmd.icon} />
                <span>{cmd.label}</span>
                <small>{cmd.group}</small>
              </button>
            </li>
          ))}
          {filtered.length === 0 && <li className="palette-empty">没有匹配的页面</li>}
        </ul>
        <footer className="palette-foot">
          <span>
            <span className="kbd">↑</span>
            <span className="kbd">↓</span> 选择
          </span>
          <span>
            <span className="kbd">Enter</span> 跳转
          </span>
          <span>
            <span className="kbd">Esc</span> 关闭
          </span>
        </footer>
      </dialog>
    </div>
  );
}
