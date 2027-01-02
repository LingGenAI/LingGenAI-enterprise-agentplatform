"""RBAC model: permission catalog, built-in roles, and authorization checks.

All write helpers execute SQL on the caller's connection without committing;
wrap calls in a transaction (``with conn:``) to define the commit boundary.
Read helpers return plain values so they stay trivially testable.
"""

from __future__ import annotations

import sqlite3
import uuid

#: Permission catalog (R3.3). The code is the stable contract used by the API
#: layer and the admin console; the description is operator-facing copy.
PERMISSIONS: dict[str, str] = {
    "users.manage": "用户管理：创建、修改、禁用用户及其 Profile",
    "roles.manage": "角色管理：自定义角色与角色分配",
    "quota.manage": "配额管理：维护配额策略",
    "credentials.manage": "凭证池管理：维护 Provider 凭证",
    "models.manage": "模型目录管理：维护企业模型网关的模型与上游路由",
    "context.manage": "上下文服务管理：维护知识源（上下文源）与 MCP 工具目录",
    "presets.manage": "预设模板管理：维护 Agent 预设模板与团队/用户绑定",
    "skills.manage": "技能包管理：上传技能包、版本切换与绑定预设/用户",
    "clients.manage": "客户端版本治理：维护桌面客户端发布版本、灰度/回滚与最低支持版本门禁",
    "service_accounts.manage": "服务账号管理：创建/停用组织服务账号、指派角色并签发/吊销服务令牌",
    "audit.view": "审计查看：检索与导出审计事件",
    "approvals.handle": "审批处理：处理审批请求",
    "license.manage": "License 管理：激活与查看许可",
    "agent.use": "智能体使用：会话、工具与技能调用",
    "agents.manage": "智能体注册表管理：登记与修改智能体",
    "agents.approve": "智能体审批：审批与生命周期流转",
    "context.review": "上下文候选评审：处理 ECL 候选队列",
    "policy.manage": "策略管理：维护智能体动作策略规则",
}

ALL_PERMISSIONS = frozenset(PERMISSIONS)

#: Built-in roles (R3.2). ``platform_admin`` is the only role holding
#: ``license.manage`` — licensing is a platform concern, not an org-local one.
#: Built-in roles are global (``org_id IS NULL``); custom roles belong to an org.
BUILTIN_ROLES: dict[str, frozenset[str]] = {
    "platform_admin": ALL_PERMISSIONS,
    "org_admin": frozenset(
        {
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
        }
    ),
    "auditor": frozenset({"audit.view"}),
    "user": frozenset({"agent.use"}),
}


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _builtin_role_id(name: str) -> str:
    return f"builtin:{name}"


def _validate_permissions(codes: frozenset[str] | set[str]) -> None:
    unknown = set(codes) - ALL_PERMISSIONS
    if unknown:
        raise ValueError(f"unknown permission codes: {sorted(unknown)}")


# --- Directory: organizations / teams / users -------------------------------


def create_organization(
    conn: sqlite3.Connection,
    name: str,
    *,
    org_id: str | None = None,
    status: str = "active",
) -> str:
    org_id = org_id or _new_id("org")
    conn.execute(
        "INSERT INTO organizations (id, name, status) VALUES (?, ?, ?)",
        (org_id, name, status),
    )
    return org_id


def create_team(
    conn: sqlite3.Connection,
    org_id: str,
    name: str,
    *,
    parent_id: str | None = None,
    team_id: str | None = None,
) -> str:
    """Create a root team or one child level within the same organization."""

    if parent_id is not None:
        parent = conn.execute(
            "SELECT org_id, parent_id FROM teams WHERE id = ?",
            (parent_id,),
        ).fetchone()
        if parent is None or parent[0] != org_id:
            raise ValueError("parent team must belong to the same organization")
        if parent[1] is not None:
            raise ValueError("teams support at most two levels")
    team_id = team_id or _new_id("team")
    conn.execute(
        "INSERT INTO teams (id, org_id, parent_id, name) VALUES (?, ?, ?, ?)",
        (team_id, org_id, parent_id, name),
    )
    return team_id


def create_user(
    conn: sqlite3.Connection,
    org_id: str,
    username: str,
    *,
    team_id: str | None = None,
    subject: str | None = None,
    password_hash: str | None = None,
    status: str = "active",
    profile_id: str | None = None,
    user_id: str | None = None,
) -> str:
    if team_id is not None:
        team_org = conn.execute(
            "SELECT org_id FROM teams WHERE id = ?",
            (team_id,),
        ).fetchone()
        if team_org is None or team_org[0] != org_id:
            raise ValueError("user team must belong to the same organization")
    user_id = user_id or _new_id("user")
    conn.execute(
        """
        INSERT INTO users (id, org_id, team_id, subject, username, password_hash, status, profile_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, org_id, team_id, subject, username, password_hash, status, profile_id),
    )
    return user_id


# --- Roles and assignments --------------------------------------------------


def create_role(
    conn: sqlite3.Connection,
    name: str,
    *,
    org_id: str | None = None,
    permissions: frozenset[str] | set[str] = frozenset(),
    role_id: str | None = None,
    builtin: bool = False,
) -> str:
    """Create an org-local custom role or a global built-in role."""

    if org_id is None and not builtin:
        raise ValueError("custom roles must belong to an organization")
    if org_id is not None and builtin:
        raise ValueError("built-in roles must be global")
    _validate_permissions(permissions)
    role_id = role_id or _new_id("role")
    conn.execute(
        "INSERT INTO roles (id, org_id, name, builtin) VALUES (?, ?, ?, ?)",
        (role_id, org_id, name, 1 if builtin else 0),
    )
    for code in sorted(permissions):
        conn.execute(
            "INSERT INTO role_permissions (role_id, permission_code) VALUES (?, ?)",
            (role_id, code),
        )
    return role_id


def assign_role(conn: sqlite3.Connection, user_id: str, role_id: str) -> None:
    """Assign a global built-in or a custom role from the user's own org."""

    user = conn.execute("SELECT org_id FROM users WHERE id = ?", (user_id,)).fetchone()
    role = conn.execute(
        "SELECT org_id, builtin FROM roles WHERE id = ?",
        (role_id,),
    ).fetchone()
    if user is None or role is None:
        raise ValueError("user and role must exist")
    role_org, builtin = role
    if role_org is not None and role_org != user[0]:
        raise ValueError("custom role must belong to the user's organization")
    if role_org is None and not builtin:
        raise ValueError("only built-in roles may be global")
    conn.execute(
        "INSERT OR IGNORE INTO user_roles (user_id, role_id) VALUES (?, ?)",
        (user_id, role_id),
    )


def revoke_role(conn: sqlite3.Connection, user_id: str, role_id: str) -> None:
    conn.execute(
        "DELETE FROM user_roles WHERE user_id = ? AND role_id = ?",
        (user_id, role_id),
    )


def seed_rbac(conn: sqlite3.Connection) -> None:
    """Insert the permission catalog and built-in roles. Idempotent."""

    for code, description in PERMISSIONS.items():
        conn.execute(
            "INSERT OR IGNORE INTO permissions (code, description) VALUES (?, ?)",
            (code, description),
        )
    for name, permissions in BUILTIN_ROLES.items():
        role_id = _builtin_role_id(name)
        conn.execute(
            "INSERT OR IGNORE INTO roles (id, org_id, name, builtin) VALUES (?, NULL, ?, 1)",
            (role_id, name),
        )
        for code in sorted(permissions):
            conn.execute(
                "INSERT OR IGNORE INTO role_permissions (role_id, permission_code) VALUES (?, ?)",
                (role_id, code),
            )


# --- Authorization checks ---------------------------------------------------


def user_permissions(conn: sqlite3.Connection, user_id: str) -> frozenset[str]:
    """Union of every permission granted through the user's or service account's roles."""

    rows = conn.execute(
        """
        SELECT DISTINCT rp.permission_code
        FROM user_roles ur
        JOIN role_permissions rp ON rp.role_id = ur.role_id
        WHERE ur.user_id = ?
        UNION
        SELECT DISTINCT rp.permission_code
        FROM service_account_roles sar
        JOIN role_permissions rp ON rp.role_id = sar.role_id
        WHERE sar.service_account_id = ?
        """,
        (user_id, user_id),
    ).fetchall()
    return frozenset(row[0] for row in rows)


def has_permission(conn: sqlite3.Connection, principal_id: str, code: str) -> bool:
    """Permission check for either a user id or a service account id."""

    return code in user_permissions(conn, principal_id)


def user_role_names(conn: sqlite3.Connection, user_id: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT r.name FROM user_roles ur
        JOIN roles r ON r.id = ur.role_id
        WHERE ur.user_id = ?
        UNION
        SELECT r.name FROM service_account_roles sar
        JOIN roles r ON r.id = sar.role_id
        WHERE sar.service_account_id = ?
        ORDER BY 1
        """,
        (user_id, user_id),
    ).fetchall()
    return [row[0] for row in rows]


__all__ = [
    "ALL_PERMISSIONS",
    "BUILTIN_ROLES",
    "PERMISSIONS",
    "assign_role",
    "create_organization",
    "create_role",
    "create_team",
    "create_user",
    "has_permission",
    "revoke_role",
    "seed_rbac",
    "user_permissions",
    "user_role_names",
]
