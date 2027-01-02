"""SQLite schema migrations for the enterprise control plane.

The unified chain: v1-v26 are the EAP governance line (agent roster, policy,
delegations, keys, lockout); v27-v43 are the product line (model catalog,
knowledge base, service accounts, MCP, client governance) renumbered from the
remote's v12-v28 so both families apply cleanly on any prior baseline.
"""

from __future__ import annotations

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

    Migration(
        version=5,
        name="quota_proxy_and_credential_pool",
        statements=(
            """
            CREATE TABLE quota_policies (
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL,
                scope_id TEXT NOT NULL,
                period TEXT NOT NULL,
                token_limit INTEGER,
                request_limit INTEGER,
                concurrency_limit INTEGER,
                overflow_action TEXT NOT NULL DEFAULT 'block',
                degrade_model TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (scope, scope_id, period)
            )
            """,
            """
            CREATE TABLE credentials (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                provider TEXT NOT NULL,
                label TEXT NOT NULL,
                secret_ciphertext TEXT NOT NULL,
                key_hint TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                use_count INTEGER NOT NULL DEFAULT 0,
                last_used_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, provider, label)
            )
            """,
            """
            CREATE TABLE usage_records (
                id TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                org_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                requests INTEGER NOT NULL DEFAULT 1,
                tool_calls INTEGER NOT NULL DEFAULT 0,
                request_id TEXT NOT NULL UNIQUE,
                usage_source TEXT NOT NULL,
                estimated INTEGER NOT NULL DEFAULT 0,
                credential_id TEXT REFERENCES credentials(id) ON DELETE SET NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE inflight_requests (
                request_id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                model TEXT NOT NULL,
                credential_id TEXT,
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            "CREATE INDEX idx_credentials_pool ON credentials (org_id, provider, status)",
            "CREATE INDEX idx_usage_user_ts ON usage_records (user_id, ts)",
            "CREATE INDEX idx_usage_org_ts ON usage_records (org_id, ts)",
            "CREATE INDEX idx_inflight_user ON inflight_requests (user_id)",
            "CREATE INDEX idx_inflight_org ON inflight_requests (org_id)",
        ),
    ),

    Migration(
        version=6,
        name="usage_daily_aggregation",
        statements=(
            """
            CREATE TABLE usage_daily (
                org_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                model TEXT NOT NULL,
                day TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                requests INTEGER NOT NULL DEFAULT 0,
                tool_calls INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (org_id, user_id, model, day)
            )
            """,
            "CREATE INDEX idx_usage_daily_org_day ON usage_daily (org_id, day)",
            "CREATE INDEX idx_usage_daily_user_day ON usage_daily (user_id, day)",
        ),
    ),

    Migration(
        version=7,
        name="model_billing_rates",
        statements=(
            """
            CREATE TABLE model_rates (
                model TEXT PRIMARY KEY,
                input_price_per_1k REAL NOT NULL,
                output_price_per_1k REAL NOT NULL,
                currency TEXT NOT NULL DEFAULT 'USD'
            )
            """,
        ),
    ),

    Migration(
        version=8,
        name="append_only_audit_events",
        statements=(
            """
            CREATE TABLE audit_events (
                id TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                actor_id TEXT,
                org_id TEXT,
                action TEXT NOT NULL,
                target TEXT,
                detail_json TEXT NOT NULL DEFAULT '{}',
                prev_hash TEXT NOT NULL,
                hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            "CREATE INDEX idx_audit_ts ON audit_events (ts)",
            "CREATE INDEX idx_audit_actor ON audit_events (actor_id)",
            "CREATE INDEX idx_audit_org ON audit_events (org_id)",
            "CREATE INDEX idx_audit_action ON audit_events (action)",
            """
            CREATE TRIGGER audit_events_no_update BEFORE UPDATE ON audit_events
            BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END
            """,
            """
            CREATE TRIGGER audit_events_no_delete BEFORE DELETE ON audit_events
            BEGIN SELECT RAISE(ABORT, 'audit events are append-only'); END
            """,
        ),
    ),

    Migration(
        version=9,
        name="approval_workflows",
        statements=(
            """
            CREATE TABLE approval_flows (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                trigger TEXT NOT NULL,
                approver_role TEXT NOT NULL,
                timeout_seconds INTEGER NOT NULL DEFAULT 86400,
                timeout_action TEXT NOT NULL DEFAULT 'deny',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, trigger)
            )
            """,
            """
            CREATE TABLE approval_requests (
                id TEXT PRIMARY KEY,
                flow_id TEXT NOT NULL REFERENCES approval_flows(id),
                org_id TEXT NOT NULL,
                requester_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                decided_by TEXT,
                decided_at TEXT,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            "CREATE INDEX idx_approval_flows_trigger ON approval_flows (org_id, trigger)",
            "CREATE INDEX idx_approval_requests_status ON approval_requests (status)",
            "CREATE INDEX idx_approval_requests_requester ON approval_requests (requester_id)",
        ),
    ),

    Migration(
        version=10,
        name="offline_licenses",
        statements=(
            """
            CREATE TABLE licenses (
                id TEXT PRIMARY KEY,
                serial_no TEXT UNIQUE NOT NULL,
                customer TEXT NOT NULL,
                seats INTEGER NOT NULL,
                edition TEXT NOT NULL,
                issued_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                signature TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE app_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """,
        ),
    ),

    Migration(
        version=11,
        name="device_access_pairing",
        statements=(
            """
            CREATE TABLE devices (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                org_id TEXT NOT NULL,
                name TEXT NOT NULL,
                platform TEXT NOT NULL,
                token_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                paired_at TEXT NOT NULL,
                last_seen_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE device_pairing_codes (
                user_id TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE device_tasks (
                id TEXT PRIMARY KEY,
                device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                ref_id TEXT,
                summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                delivered_at TEXT
            )
            """,
            "CREATE INDEX idx_devices_user ON devices (user_id)",
            "CREATE INDEX idx_device_tasks_pending ON device_tasks (device_id, status)",
        ),
    ),

    Migration(
        version=12,
        name="trial_lifecycle",
        statements=(
            "ALTER TABLE users ADD COLUMN trial_status TEXT",
            "ALTER TABLE users ADD COLUMN trial_expires_at TEXT",
            """
            CREATE TABLE trial_invites (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                code_hash TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL DEFAULT 'user',
                trial_days INTEGER NOT NULL,
                max_uses INTEGER NOT NULL DEFAULT 1,
                used_count INTEGER NOT NULL DEFAULT 0,
                expires_at TEXT NOT NULL,
                created_by TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                revoked_at TEXT
            )
            """,
            "CREATE INDEX idx_trial_invites_org ON trial_invites (org_id)",
            "CREATE INDEX idx_users_trial_expiry ON users (trial_expires_at)",
        ),
    ),

    Migration(
        version=13,
        name="tenant_runtime_policies",
        statements=(
            """
            CREATE TABLE tenant_runtime_policies (
                scope TEXT NOT NULL,
                scope_id TEXT NOT NULL,
                backend TEXT NOT NULL DEFAULT 'docker',
                network_mode TEXT NOT NULL DEFAULT 'egress',
                enforce_egress INTEGER NOT NULL DEFAULT 1,
                cpu REAL NOT NULL DEFAULT 1.0,
                memory_mb INTEGER NOT NULL DEFAULT 2048,
                disk_mb INTEGER NOT NULL DEFAULT 10240,
                updated_by TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (scope, scope_id)
            )
            """,
            "CREATE INDEX idx_tenant_runtime_org ON tenant_runtime_policies (scope, scope_id)",
        ),
    ),

    Migration(
        version=14,
        name="agent_registry_and_context_candidates",
        statements=(
            """
            CREATE TABLE agents (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                owner_id TEXT NOT NULL REFERENCES users(id),
                sponsor_id TEXT REFERENCES users(id),
                team_id TEXT REFERENCES teams(id) ON DELETE SET NULL,
                cost_center TEXT NOT NULL DEFAULT '',
                risk_tier TEXT NOT NULL DEFAULT 'medium',
                version TEXT NOT NULL DEFAULT '0.1.0',
                lifecycle_state TEXT NOT NULL DEFAULT 'draft',
                blueprint TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            "CREATE INDEX idx_agents_org ON agents (org_id, lifecycle_state)",
            """
            CREATE TABLE agent_lifecycle_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
                org_id TEXT NOT NULL,
                from_state TEXT,
                to_state TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            "CREATE INDEX idx_agent_events_agent ON agent_lifecycle_events (agent_id)",
            """
            CREATE TABLE context_candidates (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                author_id TEXT NOT NULL REFERENCES users(id),
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'fact',
                scope TEXT NOT NULL DEFAULT 'team',
                status TEXT NOT NULL DEFAULT 'pending',
                reviewer_id TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                decided_at TEXT
            )
            """,
            "CREATE INDEX idx_context_candidates_org ON context_candidates (org_id, status)",
        ),
    ),

    Migration(
        version=15,
        name="agent_tokens_and_policy_rules",
        statements=(
            """
            CREATE TABLE agent_tokens (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                key_hint TEXT NOT NULL,
                issued_by TEXT NOT NULL REFERENCES users(id),
                device_id TEXT NOT NULL DEFAULT '',
                issued_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                last_used_at TEXT,
                use_count INTEGER NOT NULL DEFAULT 0
            )
            """,
            "CREATE INDEX idx_agent_tokens_agent ON agent_tokens (agent_id, revoked_at)",
            "CREATE INDEX idx_agent_tokens_org ON agent_tokens (org_id)",
            """
            CREATE TABLE policy_rules (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                resource TEXT NOT NULL DEFAULT '*',
                effect TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_by TEXT NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            "CREATE INDEX idx_policy_rules_org ON policy_rules (org_id, enabled)",
        ),
    ),

    Migration(
        version=16,
        name="agent_action_approvals_and_usage_agent",
        statements=(
            """
            ALTER TABLE approval_requests ADD COLUMN requester_type TEXT NOT NULL DEFAULT 'user'
            """,
            """
            ALTER TABLE approval_requests ADD COLUMN requester_agent_id TEXT REFERENCES agents(id)
            """,
            "CREATE INDEX idx_approval_requests_agent ON approval_requests (requester_agent_id)",
            "ALTER TABLE usage_records ADD COLUMN agent_id TEXT REFERENCES agents(id)",
            "CREATE INDEX idx_usage_records_agent ON usage_records (agent_id)",
        ),
    ),

    Migration(
        version=17,
        name="agent_delegations",
        statements=(
            """
            CREATE TABLE agent_delegations (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                from_agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
                to_agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                key_hint TEXT NOT NULL,
                scope TEXT NOT NULL,
                issued_by TEXT NOT NULL REFERENCES users(id),
                issued_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                last_used_at TEXT,
                use_count INTEGER NOT NULL DEFAULT 0,
                CHECK (from_agent_id <> to_agent_id)
            )
            """,
            "CREATE INDEX idx_agent_delegations_from ON agent_delegations (from_agent_id, revoked_at)",
            "CREATE INDEX idx_agent_delegations_to ON agent_delegations (to_agent_id, revoked_at)",
        ),
    ),

    Migration(
        version=18,
        name="managed_settings",
        statements=(
            """
            CREATE TABLE managed_settings (
                org_id TEXT PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
                agent_token_max_ttl INTEGER,
                delegation_max_ttl INTEGER,
                updated_by TEXT NOT NULL REFERENCES users(id),
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
        ),
    ),

    Migration(
        version=19,
        name="agent_heartbeat",
        statements=(
            "ALTER TABLE agents ADD COLUMN last_seen_at TEXT",
            "ALTER TABLE agents ADD COLUMN runtime_capabilities TEXT NOT NULL DEFAULT ''",
        ),
    ),

    Migration(
        version=20,
        name="notifications",
        statements=(
            """
            CREATE TABLE notifications (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                recipient_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,
                agent_id TEXT,
                title TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                read_at TEXT
            )
            """,
            "CREATE INDEX idx_notifications_recipient ON notifications (recipient_id, read_at)",
            "CREATE INDEX idx_notifications_org ON notifications (org_id, kind)",
        ),
    ),

    Migration(
        version=21,
        name="managed_locked_tools",
        statements=(
            "ALTER TABLE managed_settings ADD COLUMN locked_tools TEXT NOT NULL DEFAULT ''",
        ),
    ),

    Migration(
        version=22,
        name="delegation_chains",
        statements=(
            "ALTER TABLE agent_delegations ADD COLUMN parent_delegation_id TEXT "
            "REFERENCES agent_delegations(id)",
            "CREATE INDEX idx_delegations_parent ON agent_delegations (parent_delegation_id)",
        ),
    ),

    Migration(
        version=23,
        name="agent_scoped_policy_rules",
        statements=(
            "ALTER TABLE policy_rules ADD COLUMN agent_id TEXT REFERENCES agents(id) "
            "ON DELETE CASCADE",
            "CREATE INDEX idx_policy_rules_agent ON policy_rules (org_id, agent_id)",
        ),
    ),

    Migration(
        version=24,
        name="user_api_keys",
        statements=(
            """
            CREATE TABLE user_api_keys (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                key_hint TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                last_used_at TEXT,
                use_count INTEGER NOT NULL DEFAULT 0
            )
            """,
            "CREATE INDEX idx_user_api_keys_user ON user_api_keys (user_id, revoked_at)",
        ),
    ),

    Migration(
        version=25,
        name="managed_max_runtime_mode",
        statements=(
            "ALTER TABLE managed_settings ADD COLUMN max_runtime_mode TEXT "
            "NOT NULL DEFAULT ''",
        ),
    ),

    Migration(
        version=26,
        name="login_lockout",
        statements=(
            "ALTER TABLE users ADD COLUMN failed_login_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN locked_until TEXT",
        ),
    ),
    Migration(
        version=27,
        name="login_hardening",
        statements=(
            """
            ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0
            """,
            """
            CREATE TABLE login_failures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_name TEXT NOT NULL,
                username TEXT NOT NULL,
                attempted_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX idx_login_failures_key ON login_failures (org_name, username, attempted_at)",
        ),
    ),

    Migration(
        version=28,
        name="create_model_catalog",
        statements=(
            """
            CREATE TABLE models (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                display_name TEXT NOT NULL,
                provider TEXT NOT NULL,
                upstream_url TEXT NOT NULL,
                upstream_model TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            "CREATE INDEX idx_models_org_status ON models (org_id, status)",
        ),
    ),

    Migration(
        version=29,
        name="model_visibility_and_pricing",
        statements=(
            "ALTER TABLE models ADD COLUMN input_price_per_1k REAL",
            "ALTER TABLE models ADD COLUMN output_price_per_1k REAL",
            """
            CREATE TABLE model_roles (
                model_id TEXT NOT NULL REFERENCES models(id) ON DELETE CASCADE,
                role_id TEXT NOT NULL,
                PRIMARY KEY (model_id, role_id)
            )
            """,
        ),
    ),

    Migration(
        version=30,
        name="personal_access_tokens_and_user_credentials",
        statements=(
            """
            CREATE TABLE personal_access_tokens (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                org_id TEXT NOT NULL,
                name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                scopes TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_used_at TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (user_id, name)
            )
            """,
            "CREATE INDEX idx_pat_user ON personal_access_tokens (user_id)",
            """
            CREATE TABLE user_credentials (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                org_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                label TEXT NOT NULL,
                secret_ciphertext TEXT NOT NULL,
                key_hint TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                use_count INTEGER NOT NULL DEFAULT 0,
                last_used_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (user_id, provider, label)
            )
            """,
            "CREATE INDEX idx_user_credentials_user ON user_credentials (user_id, provider)",
            # usage_records.credential_id must now accept either credentials(id) or
            # user_credentials(id); SQLite cannot retarget an FK, so rebuild the
            # table without that constraint (nothing references usage_records).
            """
            CREATE TABLE usage_records_v15 (
                id TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                org_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                requests INTEGER NOT NULL DEFAULT 1,
                tool_calls INTEGER NOT NULL DEFAULT 0,
                request_id TEXT NOT NULL UNIQUE,
                usage_source TEXT NOT NULL,
                estimated INTEGER NOT NULL DEFAULT 0,
                credential_id TEXT,
                agent_id TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            INSERT INTO usage_records_v15 (
                id, ts, org_id, user_id, model, input_tokens, output_tokens, requests,
                tool_calls, request_id, usage_source, estimated, credential_id, created_at,
                agent_id
            )
            SELECT id, ts, org_id, user_id, model, input_tokens, output_tokens, requests,
                   tool_calls, request_id, usage_source, estimated, credential_id, created_at,
                   agent_id
            FROM usage_records
            """,
            "DROP TABLE usage_records",
            "ALTER TABLE usage_records_v15 RENAME TO usage_records",
            "CREATE INDEX idx_usage_user_ts ON usage_records (user_id, ts)",
            "CREATE INDEX idx_usage_org_ts ON usage_records (org_id, ts)",
        ),
    ),

    Migration(
        version=31,
        name="context_sources_and_mcp_servers",
        statements=(
            """
            CREATE TABLE context_sources (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                endpoint_url TEXT NOT NULL,
                secret_ciphertext TEXT,
                key_hint TEXT NOT NULL DEFAULT '',
                options TEXT NOT NULL DEFAULT '{}',
                visible_roles TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                use_count INTEGER NOT NULL DEFAULT 0,
                last_used_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            "CREATE INDEX idx_context_sources_org ON context_sources (org_id)",
            """
            CREATE TABLE mcp_servers (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                name TEXT NOT NULL,
                transport TEXT NOT NULL,
                endpoint TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                visible_roles TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            "CREATE INDEX idx_mcp_servers_org ON mcp_servers (org_id)",
        ),
    ),

    Migration(
        version=32,
        name="agent_presets_and_assignments",
        statements=(
            """
            CREATE TABLE agent_presets (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                system_prompt TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                skills TEXT NOT NULL DEFAULT '[]',
                tools TEXT NOT NULL DEFAULT '[]',
                quota_policy_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            "CREATE INDEX idx_agent_presets_org ON agent_presets (org_id)",
            """
            CREATE TABLE agent_preset_assignments (
                org_id TEXT NOT NULL,
                target_type TEXT NOT NULL,
                target_id TEXT NOT NULL,
                preset_id TEXT NOT NULL REFERENCES agent_presets(id) ON DELETE CASCADE,
                assigned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (org_id, target_type, target_id)
            )
            """,
            "CREATE INDEX idx_agent_preset_assignments_preset ON agent_preset_assignments (preset_id)",
        ),
    ),

    Migration(
        version=33,
        name="skill_packages_versions_and_assignments",
        statements=(
            """
            CREATE TABLE skill_packages (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                current_version_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            "CREATE INDEX idx_skill_packages_org ON skill_packages (org_id)",
            """
            CREATE TABLE skill_versions (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                package_id TEXT NOT NULL REFERENCES skill_packages(id) ON DELETE CASCADE,
                version TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                file_count INTEGER NOT NULL,
                manifest_json TEXT NOT NULL DEFAULT '{}',
                archive BLOB NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (package_id, version)
            )
            """,
            "CREATE INDEX idx_skill_versions_package ON skill_versions (package_id)",
            """
            CREATE TABLE skill_assignments (
                org_id TEXT NOT NULL,
                skill_id TEXT NOT NULL REFERENCES skill_packages(id) ON DELETE CASCADE,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (org_id, skill_id, user_id)
            )
            """,
            "CREATE INDEX idx_skill_assignments_user ON skill_assignments (org_id, user_id)",
        ),
    ),

    Migration(
        version=34,
        name="user_totp",
        statements=(
            """
            CREATE TABLE user_totp (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                org_id TEXT NOT NULL,
                secret_ciphertext TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                last_used_step INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                confirmed_at TEXT
            )
            """,
        ),
    ),

    Migration(
        version=35,
        name="client_release_governance",
        statements=(
            "ALTER TABLE devices ADD COLUMN client_version TEXT",
            "ALTER TABLE devices ADD COLUMN client_version_seen_at TEXT",
            """
            CREATE TABLE client_releases (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                version TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                canary_percent INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                download_url TEXT NOT NULL DEFAULT '',
                sha256 TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, version)
            )
            """,
            """
            CREATE TABLE client_version_policies (
                org_id TEXT PRIMARY KEY,
                min_supported_version TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            "CREATE INDEX idx_client_releases_org ON client_releases (org_id, status)",
            "CREATE INDEX idx_devices_org_version ON devices (org_id, client_version)",
        ),
    ),

    Migration(
        version=36,
        name="mcp_proxy",
        statements=(
            "ALTER TABLE mcp_servers ADD COLUMN proxy_mode TEXT NOT NULL DEFAULT 'off'",
            "ALTER TABLE mcp_servers ADD COLUMN secret_ciphertext TEXT",
            "ALTER TABLE mcp_servers ADD COLUMN key_hint TEXT NOT NULL DEFAULT ''",
            "ALTER TABLE mcp_servers ADD COLUMN read_only_tools TEXT NOT NULL DEFAULT '[]'",
            "ALTER TABLE mcp_servers ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE mcp_servers ADD COLUMN last_used_at TEXT",
        ),
    ),

    Migration(
        version=37,
        name="service_accounts",
        statements=(
            """
            CREATE TABLE service_accounts (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                created_by TEXT,
                last_used_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, name)
            )
            """,
            """
            CREATE TABLE service_account_roles (
                service_account_id TEXT NOT NULL,
                role_id TEXT NOT NULL,
                PRIMARY KEY (service_account_id, role_id)
            )
            """,
            """
            CREATE TABLE service_tokens (
                id TEXT PRIMARY KEY,
                service_account_id TEXT NOT NULL,
                org_id TEXT NOT NULL,
                name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                scopes TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_used_at TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (service_account_id, name)
            )
            """,
            "CREATE INDEX idx_service_accounts_org ON service_accounts (org_id)",
            "CREATE INDEX idx_service_tokens_sa ON service_tokens (service_account_id)",
        ),
    ),

    Migration(
        version=38,
        name="resource_grants",
        statements=(
            """
            CREATE TABLE resource_grants (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                resource_type TEXT NOT NULL,
                resource_id TEXT NOT NULL,
                principal_type TEXT NOT NULL,
                principal_id TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'access',
                granted_by TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (resource_type, resource_id, principal_type, principal_id)
            )
            """,
            "CREATE INDEX idx_resource_grants_resource ON resource_grants (org_id, resource_type, resource_id)",
            "CREATE INDEX idx_resource_grants_principal ON resource_grants (org_id, principal_type, principal_id)",
        ),
    ),

    Migration(
        version=39,
        name="builtin_knowledge_base_and_preset_context_sources",
        statements=(
            """
            CREATE TABLE kb_documents (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                title TEXT NOT NULL,
                char_count INTEGER NOT NULL,
                chunk_count INTEGER NOT NULL,
                created_by TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (org_id, source_id, title)
            )
            """,
            "CREATE INDEX idx_kb_documents_source ON kb_documents (org_id, source_id)",
            """
            CREATE TABLE kb_chunks (
                id TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                document_id TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                text TEXT NOT NULL,
                embedding BLOB NOT NULL,
                dim INTEGER NOT NULL
            )
            """,
            "CREATE INDEX idx_kb_chunks_source ON kb_chunks (org_id, source_id, document_id)",
            "ALTER TABLE agent_presets ADD COLUMN context_sources TEXT NOT NULL DEFAULT '[]'",
        ),
    ),

    Migration(
        version=40,
        name="embedding_models_and_semantic_kb_chunks",
        statements=(
            "ALTER TABLE models ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat'",
            "CREATE INDEX idx_models_org_kind ON models (org_id, kind, status)",
            "ALTER TABLE kb_chunks ADD COLUMN semantic_embedding BLOB",
            "ALTER TABLE kb_chunks ADD COLUMN semantic_dim INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE kb_chunks ADD COLUMN semantic_model TEXT",
        ),
    ),

    Migration(
        version=41,
        name="preset_mcp_servers",
        statements=(
            "ALTER TABLE agent_presets ADD COLUMN mcp_servers TEXT NOT NULL DEFAULT '[]'",
        ),
    ),

    Migration(
        version=42,
        name="resource_grants_expiry_and_resource_owner",
        statements=(
            "ALTER TABLE resource_grants ADD COLUMN expires_at TEXT",
            "CREATE INDEX idx_resource_grants_expires ON resource_grants (org_id, expires_at)",
            "ALTER TABLE agent_presets ADD COLUMN created_by TEXT",
            "ALTER TABLE skill_packages ADD COLUMN created_by TEXT",
            "ALTER TABLE context_sources ADD COLUMN created_by TEXT",
            "ALTER TABLE mcp_servers ADD COLUMN created_by TEXT",
            "ALTER TABLE models ADD COLUMN created_by TEXT",
            "ALTER TABLE credentials ADD COLUMN created_by TEXT",
        ),
    ),

    Migration(
        version=43,
        name="kb_document_content",
        statements=(
            "ALTER TABLE kb_documents ADD COLUMN content TEXT NOT NULL DEFAULT ''",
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
        """Open a connection with foreign-key enforcement, then close it.

        ``busy_timeout`` makes short writer/writer overlaps (an HTTP request
        racing the background trial sweeper) wait instead of surfacing a
        spurious ``database is locked`` error to the caller.
        """

        connection = sqlite3.connect(self._path, timeout=30)
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 30000")
            yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        """Create the metadata schema and apply each unapplied migration once."""

        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            # WAL lets readers proceed while the background sweeper writes.
            connection.execute("PRAGMA journal_mode = WAL")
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
