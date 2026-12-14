"""Standalone LingGenAI control plane.

``config`` owns validated runtime settings, ``database`` owns SQLite connections
and migrations, ``rbac`` owns the organization directory and authorization model,
``profiles`` coordinates user/Profile lifecycle through its Hermes adapter,
``security`` holds password/token hashing, ``sessions`` owns the dashboard
session lifecycle, ``oidc`` is the SSO relying party, ``auth`` composes local
and SSO login with JIT provisioning, and ``app`` provides the FastAPI
application factory. Importing this package performs no file I/O and starts no
server.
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
