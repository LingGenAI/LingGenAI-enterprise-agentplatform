"""Behavior contracts for organizations, roles, and permission checks."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from control_plane import Database
from control_plane.rbac import (
    assign_role,
    create_organization,
    create_role,
    create_team,
    create_user,
    has_permission,
    revoke_role,
    user_permissions,
    user_role_names,
)


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    database = Database(tmp_path / "control-plane.db")
    database.initialize()
    with database.connect() as conn, conn:
        yield conn


def _builtin_role_id(conn: sqlite3.Connection, name: str) -> str:
    row = conn.execute(
        "SELECT id FROM roles WHERE name = ? AND org_id IS NULL AND builtin = 1",
        (name,),
    ).fetchone()
    assert row is not None
    return row[0]


def test_builtin_roles_have_distinct_permission_boundaries(
    connection: sqlite3.Connection,
) -> None:
    org_id = create_organization(connection, "Acme")
    users = {
        role: create_user(connection, org_id, role)
        for role in ("platform_admin", "org_admin", "auditor", "user")
    }
    for role, user_id in users.items():
        assign_role(connection, user_id, _builtin_role_id(connection, role))

    assert has_permission(connection, users["platform_admin"], "license.manage")
    assert has_permission(connection, users["org_admin"], "users.manage")
    assert not has_permission(connection, users["org_admin"], "license.manage")
    assert has_permission(connection, users["auditor"], "audit.view")
    assert not has_permission(connection, users["auditor"], "agent.use")
    assert has_permission(connection, users["user"], "agent.use")
    assert not has_permission(connection, users["user"], "audit.view")


def test_custom_roles_union_permissions_and_revoke_cleanly(
    connection: sqlite3.Connection,
) -> None:
    org_id = create_organization(connection, "Acme")
    user_id = create_user(connection, org_id, "operator")
    assign_role(connection, user_id, _builtin_role_id(connection, "user"))
    role_id = create_role(
        connection,
        "operations",
        org_id=org_id,
        permissions={"audit.view", "users.manage"},
    )

    assign_role(connection, user_id, role_id)
    assign_role(connection, user_id, role_id)

    assert user_permissions(connection, user_id) == {
        "agent.use",
        "audit.view",
        "users.manage",
    }
    assert user_role_names(connection, user_id) == ["operations", "user"]

    revoke_role(connection, user_id, role_id)
    assert user_permissions(connection, user_id) == {"agent.use"}


def test_two_level_teams_and_users_stay_inside_their_organization(
    connection: sqlite3.Connection,
) -> None:
    acme = create_organization(connection, "Acme")
    other = create_organization(connection, "Other")
    root_id = create_team(connection, acme, "Engineering")
    child_id = create_team(connection, acme, "Platform", parent_id=root_id)
    other_root = create_team(connection, other, "Sales")

    user_id = create_user(connection, acme, "alice", team_id=child_id)
    row = connection.execute(
        "SELECT org_id, team_id FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    assert row == (acme, child_id)

    with pytest.raises(ValueError, match="at most two levels"):
        create_team(connection, acme, "Too deep", parent_id=child_id)
    with pytest.raises(ValueError, match="same organization"):
        create_team(connection, acme, "Wrong parent", parent_id=other_root)
    with pytest.raises(ValueError, match="same organization"):
        create_user(connection, acme, "mallory", team_id=other_root)


def test_custom_roles_cannot_cross_organization_boundaries(
    connection: sqlite3.Connection,
) -> None:
    acme = create_organization(connection, "Acme")
    other = create_organization(connection, "Other")
    user_id = create_user(connection, acme, "alice")
    foreign_role = create_role(
        connection,
        "other-admin",
        org_id=other,
        permissions={"users.manage"},
    )

    with pytest.raises(ValueError, match="user's organization"):
        assign_role(connection, user_id, foreign_role)
    assert user_permissions(connection, user_id) == set()


def test_custom_roles_require_an_org_and_known_permissions(
    connection: sqlite3.Connection,
) -> None:
    with pytest.raises(ValueError, match="must belong to an organization"):
        create_role(connection, "global-custom", permissions={"agent.use"})

    org_id = create_organization(connection, "Acme")
    with pytest.raises(ValueError, match="unknown permission codes"):
        create_role(connection, "broken", org_id=org_id, permissions={"not.real"})

    assert connection.execute("SELECT COUNT(*) FROM roles WHERE org_id = ?", (org_id,)).fetchone()[0] == 0
