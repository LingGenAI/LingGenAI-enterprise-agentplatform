/** 前端权限模型：与 control_plane/rbac.py 的权限目录一一对应（R7.3）。 */

export type Permission =
  | "users.manage"
  | "roles.manage"
  | "quota.manage"
  | "credentials.manage"
  | "models.manage"
  | "context.manage"
  | "presets.manage"
  | "skills.manage"
  | "clients.manage"
  | "service_accounts.manage"
  | "audit.view"
  | "approvals.handle"
  | "license.manage"
  | "agent.use"
  | "agents.manage"
  | "agents.approve"
  | "context.review"
  | "policy.manage";

const ADMIN_BASE: readonly Permission[] = [
  "users.manage",
  "roles.manage",
  "quota.manage",
  "credentials.manage",
  "models.manage",
  "context.manage",
  "presets.manage",
  "skills.manage",
  "clients.manage",
  "service_accounts.manage",
  "audit.view",
  "approvals.handle",
  "agent.use",
  "agents.manage",
  "agents.approve",
  "context.review",
  "policy.manage",
];

/** 与后端 BUILTIN_ROLES 保持一致的角色→权限映射。 */
export const ROLE_PERMISSIONS: Record<string, readonly Permission[]> = {
  platform_admin: [...ADMIN_BASE, "license.manage"],
  org_admin: ADMIN_BASE,  auditor: ["audit.view"],
  user: ["agent.use"],
};

/** 权限并集：任一持有角色含该权限即视为拥有（与后端 has_permission 一致）。 */
export function hasPermission(roles: readonly string[], permission: Permission): boolean {
  return roles.some((role) => ROLE_PERMISSIONS[role]?.includes(permission));
}

export function isPlatformAdmin(roles: readonly string[]): boolean {
  return roles.includes("platform_admin");
}

const roleNames: Record<string, string> = {
  platform_admin: "平台管理员", org_admin: "组织管理员", auditor: "审计员", user: "普通用户",
};

export function roleName(name: string) {
  return Object.hasOwn(roleNames, name) ? roleNames[name] : name;
}

export interface NavEntry {
  path: string;
  label: string;
  permission: Permission;
  /** 额外可进入该页的权限（任一满足即可），例如审批人也能看花名册。 */
  orPermissions?: readonly Permission[];
  platformOnly?: boolean;
}

/** 管理台导航：每项声明所需权限，无权限即不显示（后端仍独立强制校验）。 */
export const NAV_ENTRIES: readonly NavEntry[] = [
  { path: "/access", label: "个人接入", permission: "agent.use" },
  { path: "/developer", label: "对外 API", permission: "agent.use" },
  { path: "/orgs", label: "组织管理", permission: "users.manage" },
  { path: "/users", label: "用户与团队", permission: "users.manage" },
  { path: "/user-keys", label: "用户密钥", permission: "users.manage" },  { path: "/devices", label: "设备管理", permission: "users.manage" },  { path: "/roles", label: "角色权限", permission: "roles.manage" },
  { path: "/quota", label: "配额策略", permission: "quota.manage" },
  { path: "/reports", label: "用量与账单", permission: "quota.manage" },
  { path: "/audit", label: "审计日志", permission: "audit.view" },
  { path: "/approvals", label: "审批中心", permission: "approvals.handle" },
  {
    path: "/agents",
    label: "智能体花名册",
    permission: "agents.manage",
    orPermissions: ["agents.approve"],
  },
  { path: "/policy", label: "策略规则", permission: "policy.manage" },
  { path: "/candidates", label: "上下文候选", permission: "context.review" },
  { path: "/notifications", label: "治理通知", permission: "agent.use" },
  { path: "/credentials", label: "凭证池", permission: "credentials.manage" },
  { path: "/models", label: "模型目录", permission: "models.manage" },
  { path: "/context", label: "上下文服务", permission: "context.manage" },
  { path: "/presets", label: "预设模板", permission: "presets.manage" },
  { path: "/skills", label: "技能包", permission: "skills.manage" },
  { path: "/client-versions", label: "客户端版本", permission: "clients.manage" },
  { path: "/service-accounts", label: "服务账号", permission: "service_accounts.manage" },
  { path: "/resource-grants", label: "资源授权", permission: "users.manage" },
  { path: "/license", label: "软件许可", permission: "license.manage", platformOnly: true },
];

function entryAllowed(roles: readonly string[], entry: NavEntry): boolean {
  if (entry.platformOnly && !isPlatformAdmin(roles)) return false;
  if (hasPermission(roles, entry.permission)) return true;
  return (entry.orPermissions ?? []).some((permission) => hasPermission(roles, permission));
}

export function visibleNav(roles: readonly string[]): NavEntry[] {
  return NAV_ENTRIES.filter((entry) => entryAllowed(roles, entry));
}

/** 路由级访问判定：无权限页面显示 403 说明而非白屏或数据泄露。 */
export function canVisit(roles: readonly string[], path: string): boolean {
  const entry = NAV_ENTRIES.find((item) => item.path === path);
  if (!entry) return true;
  return entryAllowed(roles, entry);
}
