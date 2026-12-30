"""Tenant runtime isolation: per-user/org sandbox policy and profile rollout (R-M1).

Every cloud tenant must execute inside its own sandbox. The Docker backend
already gives each Hermes Profile its own container identity, an egress
credential firewall and a home-directory mount guard; this module is the
control-plane half that *declares* that posture per tenant and writes it into
the tenant's own ``config.yaml`` so it cannot be silently shared away.

Two network postures are supported:
- ``egress``: outbound traffic goes through the host credential firewall
  (``proxy.enabled`` + ``enforce_on_docker``); requires ``hermes egress setup``.
- ``airgap``: ``terminal.docker_network: false`` — no container network at all,
  which needs no proxy and is the safe default for an unconfigured host.

``terminal.docker_shared_container_key`` is always pinned to ``""``: an
explicit shared key would let two tenants attach to the same container, which
is exactly the cross-tenant leak this policy exists to prevent.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path

BACKENDS = ("docker",)
NETWORK_MODES = ("egress", "airgap")
DEFAULT_CPU = 1.0
DEFAULT_MEMORY_MB = 2048
DEFAULT_DISK_MB = 10240


class RuntimePolicyError(Exception):
    """A runtime policy refusal safe to surface to the caller."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class RuntimePolicy:
    """The isolation posture a tenant's sandbox must run with."""

    backend: str = "docker"
    network_mode: str = "egress"
    enforce_egress: bool = True
    cpu: float = DEFAULT_CPU
    memory_mb: int = DEFAULT_MEMORY_MB
    disk_mb: int = DEFAULT_DISK_MB

    def to_dict(self) -> dict:
        return asdict(self)


def _validate(policy: RuntimePolicy) -> None:
    if policy.backend not in BACKENDS:
        raise RuntimePolicyError(
            f"backend must be one of {BACKENDS}: cloud tenants require a container sandbox"
        )
    if policy.network_mode not in NETWORK_MODES:
        raise RuntimePolicyError(f"network_mode must be one of {NETWORK_MODES}")
    if not isinstance(policy.cpu, (int, float)) or isinstance(policy.cpu, bool) or policy.cpu <= 0:
        raise RuntimePolicyError("cpu must be a positive number")
    for name in ("memory_mb", "disk_mb"):
        value = getattr(policy, name)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise RuntimePolicyError(f"{name} must be a positive integer")
    if policy.memory_mb < 128:
        raise RuntimePolicyError("memory_mb must be at least 128")


def _coerce(data: dict) -> RuntimePolicy:
    allowed = {field for field in RuntimePolicy.__dataclass_fields__}
    unknown = set(data) - allowed
    if unknown:
        raise RuntimePolicyError(f"unknown runtime policy fields: {sorted(unknown)}")
    policy = RuntimePolicy(
        backend=data.get("backend", "docker"),
        network_mode=data.get("network_mode", "egress"),
        enforce_egress=bool(data.get("enforce_egress", True)),
        cpu=data.get("cpu", DEFAULT_CPU),
        memory_mb=data.get("memory_mb", DEFAULT_MEMORY_MB),
        disk_mb=data.get("disk_mb", DEFAULT_DISK_MB),
    )
    _validate(policy)
    return policy


def upsert_policy(
    conn: sqlite3.Connection,
    *,
    scope: str,
    scope_id: str,
    actor_id: str,
    **fields,
) -> RuntimePolicy:
    """Store a user-level override or an org-level default for one tenant scope."""

    if scope not in ("user", "org"):
        raise RuntimePolicyError("scope must be user or org")
    if scope == "user":
        owner = conn.execute("SELECT org_id FROM users WHERE id = ?", (scope_id,)).fetchone()
        if owner is None:
            raise RuntimePolicyError("user not found", status_code=404)
    else:
        org = conn.execute("SELECT id FROM organizations WHERE id = ?", (scope_id,)).fetchone()
        if org is None:
            raise RuntimePolicyError("organization not found", status_code=404)
    policy = _coerce(fields)
    conn.execute(
        """
        INSERT INTO tenant_runtime_policies
            (scope, scope_id, backend, network_mode, enforce_egress, cpu, memory_mb, disk_mb, updated_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (scope, scope_id) DO UPDATE SET
            backend = excluded.backend,
            network_mode = excluded.network_mode,
            enforce_egress = excluded.enforce_egress,
            cpu = excluded.cpu,
            memory_mb = excluded.memory_mb,
            disk_mb = excluded.disk_mb,
            updated_by = excluded.updated_by,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            scope,
            scope_id,
            policy.backend,
            policy.network_mode,
            int(policy.enforce_egress),
            policy.cpu,
            policy.memory_mb,
            policy.disk_mb,
            actor_id,
        ),
    )
    return policy


def delete_policy(conn: sqlite3.Connection, *, scope: str, scope_id: str) -> bool:
    cursor = conn.execute(
        "DELETE FROM tenant_runtime_policies WHERE scope = ? AND scope_id = ?",
        (scope, scope_id),
    )
    return cursor.rowcount > 0


def effective_policy(conn: sqlite3.Connection, user_id: str) -> RuntimePolicy | None:
    """User override first, then the org default; ``None`` when nothing is declared."""

    row = conn.execute(
        """
        SELECT u.org_id, p.backend, p.network_mode, p.enforce_egress, p.cpu, p.memory_mb, p.disk_mb
        FROM users u
        LEFT JOIN tenant_runtime_policies p ON p.scope = 'user' AND p.scope_id = u.id
        WHERE u.id = ?
        """,
        (user_id,),
    ).fetchone()
    if row is None:
        raise RuntimePolicyError("user not found", status_code=404)
    if row[1] is not None:
        return _policy_from_row(row[1:])
    default = conn.execute(
        """
        SELECT backend, network_mode, enforce_egress, cpu, memory_mb, disk_mb
        FROM tenant_runtime_policies WHERE scope = 'org' AND scope_id = ?
        """,
        (row[0],),
    ).fetchone()
    return _policy_from_row(default) if default is not None else None


def _policy_from_row(row) -> RuntimePolicy:
    return RuntimePolicy(
        backend=row[0],
        network_mode=row[1],
        enforce_egress=bool(row[2]),
        cpu=row[3],
        memory_mb=row[4],
        disk_mb=row[5],
    )


def list_policies(conn: sqlite3.Connection, org_id: str) -> list[dict]:
    """Org default plus every user override belonging to that organization."""

    rows = conn.execute(
        """
        SELECT p.scope, p.scope_id, p.backend, p.network_mode, p.enforce_egress,
               p.cpu, p.memory_mb, p.disk_mb
        FROM tenant_runtime_policies p
        WHERE (p.scope = 'org' AND p.scope_id = ?)
           OR (p.scope = 'user' AND p.scope_id IN (SELECT id FROM users WHERE org_id = ?))
        ORDER BY p.scope, p.scope_id
        """,
        (org_id, org_id),
    ).fetchall()
    return [
        {
            "scope": row[0],
            "scope_id": row[1],
            "policy": _policy_from_row(row[2:]).to_dict(),
        }
        for row in rows
    ]


def profile_config_fragment(policy: RuntimePolicy) -> dict:
    """The ``config.yaml`` section that enforces this posture for one Profile."""

    terminal = {
        "backend": policy.backend,
        "container_cpu": policy.cpu,
        "container_memory": policy.memory_mb,
        "container_disk": policy.disk_mb,
        # An air-gapped tenant gets no container network at all.
        "docker_network": policy.network_mode == "egress",
        # Never let a tenant opt into another tenant's container.
        "docker_shared_container_key": "",
    }
    fragment: dict = {"terminal": terminal}
    if policy.network_mode == "egress":
        # Half-configured egress fails closed at container-create time.
        fragment["proxy"] = {
            "enabled": True,
            "enforce_on_docker": policy.enforce_egress,
        }
    return fragment


def _deep_merge(base: dict, overlay: dict) -> dict:
    merged = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def apply_to_profile(conn: sqlite3.Connection, user_id: str) -> dict | None:
    """Roll the effective policy into the user's Profile config when this host
    owns the Profile filesystem.

    Two deployment shapes share this module:
    - full tree (tests / self-hosted with Hermes): writes the fragment into the
      Profile's own ``config.yaml`` through the raw-read + atomic write seam, so
      unreadable configs fail closed and existing settings survive;
    - slim enterprise-server (``RegistryProfileAdapter``, no server-side Profile
      filesystem, and no ``hermes_cli`` import): returns the fragment with
      ``mode: policy-only`` for the client runtime to apply.

    Returns ``None`` when no policy is declared.
    """

    policy = effective_policy(conn, user_id)
    if policy is None:
        return None
    row = conn.execute("SELECT profile_id FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or row[0] is None:
        raise RuntimePolicyError("user has no bound Profile", status_code=409)
    fragment = profile_config_fragment(policy)
    try:
        from hermes_cli.config import atomic_config_write, read_user_config_raw

        from .profiles import default_profile_adapter
    except ImportError:
        return {"mode": "policy-only", "fragment": fragment}
    try:
        profile_path = default_profile_adapter().path(row[0])
    except (RuntimeError, ValueError):
        # Registry-mode control plane: profiles live with the client runtimes.
        return {"mode": "policy-only", "fragment": fragment}
    config_path = Path(profile_path) / "config.yaml"
    existing = read_user_config_raw(config_path)
    merged = _deep_merge(dict(existing), fragment)
    atomic_config_write(config_path, merged)
    return {"mode": "profile-config", "fragment": fragment}


def isolation_report(conn: sqlite3.Connection, user_id: str) -> dict:
    """The tenant-facing view: which posture applies and whether it is enforced."""

    row = conn.execute(
        "SELECT profile_id, org_id FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if row is None:
        raise RuntimePolicyError("user not found", status_code=404)
    policy = effective_policy(conn, user_id)
    return {
        "user_id": user_id,
        "org_id": row[1],
        "profile_id": row[0],
        "policy": policy.to_dict() if policy else None,
        "enforced": policy is not None,
        "container_scope": "per-profile" if policy is not None else "unmanaged",
        "shared_containers_allowed": False,
    }


__all__ = [
    "BACKENDS",
    "NETWORK_MODES",
    "RuntimePolicy",
    "RuntimePolicyError",
    "apply_to_profile",
    "delete_policy",
    "effective_policy",
    "isolation_report",
    "list_policies",
    "profile_config_fragment",
    "upsert_policy",
]
