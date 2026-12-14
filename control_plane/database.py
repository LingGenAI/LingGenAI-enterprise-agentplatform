"""SQLite connections and idempotent schema migrations."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .rbac import seed_rbac


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


MIGRATIONS = (
    Migration(
        version=1,
        name="create_organizations",
        statements=(
            """
            CREATE TABLE organizations (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
        ),
    ),
    Migration(
        version=2,
        name="create_rbac",
        statements=(
            """
            ALTER TABLE organizations ADD COLUMN status TEXT NOT NULL DEFAULT 'active'
            """,
            """
            CREATE TABLE teams (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                parent_id TEXT REFERENCES teams(id) ON DELETE SET NULL,
                name TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                team_id TEXT REFERENCES teams(id) ON DELETE SET NULL,
                subject TEXT,
                username TEXT NOT NULL,
                password_hash TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                profile_id TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, username),
                UNIQUE (org_id, subject)
            )
            """,
            """
            CREATE TABLE roles (
                id TEXT PRIMARY KEY,
                org_id TEXT REFERENCES organizations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                builtin INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE UNIQUE INDEX idx_roles_org_name ON roles (org_id, name) WHERE org_id IS NOT NULL
            """,
            """
            CREATE UNIQUE INDEX idx_roles_builtin_name ON roles (name) WHERE org_id IS NULL
            """,
            """
            CREATE TABLE permissions (
                code TEXT PRIMARY KEY,
                description TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE role_permissions (
                role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                permission_code TEXT NOT NULL REFERENCES permissions(code) ON DELETE CASCADE,
                PRIMARY KEY (role_id, permission_code)
            )
            """,
            """
            CREATE TABLE user_roles (
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                role_id TEXT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
                PRIMARY KEY (user_id, role_id)
            )
            """,
            "CREATE INDEX idx_teams_org ON teams (org_id)",
            "CREATE INDEX idx_users_org ON users (org_id)",
            "CREATE INDEX idx_users_team ON users (team_id)",
            "CREATE INDEX idx_user_roles_role ON user_roles (role_id)",
            "CREATE INDEX idx_role_permissions_perm ON role_permissions (permission_code)",
        ),
    ),
    Migration(
        version=3,
        name="bind_profiles_and_revoke_sessions",
        statements=(
            """
            CREATE UNIQUE INDEX idx_users_profile
            ON users (profile_id) WHERE profile_id IS NOT NULL
            """,
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                idp TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            "CREATE INDEX idx_sessions_user ON sessions (user_id)",
        ),
    ),
    Migration(
        version=4,
        name="oidc_login_requests",
        statements=(
            """
            CREATE TABLE oidc_requests (
                state TEXT PRIMARY KEY,
                nonce TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
        ),
    ),
)

_SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""


class Database:
    """A file-backed SQLite metadata store with short-lived connections."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection with foreign-key enforcement, then close it."""

        connection = sqlite3.connect(self._path)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        """Create the metadata schema and apply each unapplied migration once."""

        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            with connection:
                connection.execute(_SCHEMA_MIGRATIONS_DDL)
                for migration in MIGRATIONS:
                    self._apply_migration(connection, migration)
                seed_rbac(connection)

    def check(self) -> None:
        """Prove database reachability by executing a real SQLite query."""

        with self.connect() as connection:
            connection.execute("SELECT 1").fetchone()

    @staticmethod
    def _apply_migration(connection: sqlite3.Connection, migration: Migration) -> None:
        applied = connection.execute(
            "SELECT 1 FROM schema_migrations WHERE version = ?",
            (migration.version,),
        ).fetchone()
        if applied is not None:
            return

        for statement in migration.statements:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
            (migration.version, migration.name),
        )


__all__ = ["MIGRATIONS", "Database", "Migration"]
