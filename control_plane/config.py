"""Validated configuration for the standalone control-plane service."""

from dataclasses import dataclass
from pathlib import Path

PRODUCT_NAME = "LingGenAI-enterprise-agent-platform"
VERSION = "0.1.0"
DEFAULT_DATABASE_PATH = Path("control_plane.db")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


@dataclass(frozen=True, slots=True)
class ControlPlaneConfig:
    """Runtime settings with no dependency on Hermes state or directories."""

    database_path: str | Path = DEFAULT_DATABASE_PATH
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT

    def __post_init__(self) -> None:
        if not str(self.database_path).strip():
            raise ValueError("database_path must not be empty")
        if not isinstance(self.host, str) or not self.host.strip():
            raise ValueError("host must not be empty")
        if isinstance(self.port, bool) or not isinstance(self.port, int):
            raise ValueError("port must be an integer")
        if not 1 <= self.port <= 65535:
            raise ValueError("port must be between 1 and 65535")

        object.__setattr__(self, "database_path", Path(self.database_path))
        object.__setattr__(self, "host", self.host.strip())


__all__ = [
    "DEFAULT_DATABASE_PATH",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "PRODUCT_NAME",
    "VERSION",
    "ControlPlaneConfig",
]
