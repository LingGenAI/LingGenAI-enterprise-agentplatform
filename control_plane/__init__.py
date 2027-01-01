"""Standalone LingGenAI control plane.

``config`` owns validated runtime settings, ``database`` owns SQLite connections
and migrations, ``rbac`` owns the organization directory and authorization model,
``profiles`` coordinates user/Profile lifecycle through its Hermes adapter,
``security`` holds password/token hashing, ``sessions`` owns the dashboard
session lifecycle, ``oidc`` is the SSO relying party, ``auth`` composes local
and SSO login with JIT provisioning, ``credentials`` is the encrypted provider
key pool, ``quota`` holds policies and the in-flight gate, ``usage`` writes
idempotent metering detail, ``quota_proxy`` is the standalone intercepting
proxy application, and ``app`` provides the FastAPI application factory.
``invites``/``trial``/``trial_api`` own the invite-only trial lifecycle
(registration, expiry sweep, conversion), ``tenant_runtime``/
``tenant_runtime_api`` own per-tenant sandbox isolation policies and their
rollout into each user's own Profile config, ``agents``/``registry_api`` own
the agent roster and its lifecycle state machine, and ``context_candidates``
is the lightweight review queue behind ``/context/candidates``. Importing this
package performs no file I/O and starts no server.
"""

from .app import create_app
from .config import PRODUCT_NAME, VERSION, ControlPlaneConfig
from .database import Database

__all__ = [
    "PRODUCT_NAME",
    "VERSION",
    "ControlPlaneConfig",
    "Database",
    "create_app",
]
