"""First-run bootstrap: create the initial platform admin exactly once (R9.2).

Without this, a fresh deployment has no way to log in. Password precedence:
``EAP_BOOTSTRAP_ADMIN_PASSWORD`` → a generated one-time password printed to the
service log on first boot only. No-op as soon as any user exists.
"""

from __future__ import annotations

import logging
import os
import secrets
import sqlite3

from .audit import record_event
from .rbac import assign_role, create_organization, create_user
from .security import hash_password

logger = logging.getLogger(__name__)

DEFAULT_ORG = "默认组织"
DEFAULT_USERNAME = "admin"


def ensure_initial_admin(conn: sqlite3.Connection) -> dict | None:
    """Create org + platform admin when the directory is empty. Idempotent."""

    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
        return None
    org_name = os.environ.get("EAP_BOOTSTRAP_ORG", DEFAULT_ORG)
    username = os.environ.get("EAP_BOOTSTRAP_ADMIN_USERNAME", DEFAULT_USERNAME)
    password = os.environ.get("EAP_BOOTSTRAP_ADMIN_PASSWORD") or secrets.token_urlsafe(12)
    org_id = create_organization(conn, org_name)
    user_id = create_user(conn, org_id, username, password_hash=hash_password(password))
    assign_role(conn, user_id, "builtin:platform_admin")
    record_event(
        conn,
        action="user.provision",
        actor_id=user_id,
        org_id=org_id,
        target=user_id,
        detail={"source": "bootstrap"},
    )
    if not os.environ.get("EAP_BOOTSTRAP_ADMIN_PASSWORD"):
        # One-time credential handover on first boot; never logged again.
        logger.warning(
            "初始管理员已创建：组织=%s 用户名=%s 一次性密码=%s（请立即登录并修改）",
            org_name,
            username,
            password,
        )
    return {"org": org_name, "username": username, "user_id": user_id}


__all__ = ["ensure_initial_admin"]
