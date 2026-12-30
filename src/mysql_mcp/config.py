"""Server configuration read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .config_file import default_config_path
from .safety import DEFAULT_ROW_LIMIT, MAX_ROW_LIMIT


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class ServerConfig:
    config_path: Path
    row_limit: int
    statement_timeout_ms: int
    allow_writes: bool

    @classmethod
    def from_env(cls) -> ServerConfig:
        row_limit = _env_int("MYSQL_MCP_ROW_LIMIT", DEFAULT_ROW_LIMIT)
        row_limit = max(1, min(row_limit, MAX_ROW_LIMIT))
        custom = os.environ.get("MYSQL_MCP_CONFIG", "").strip()
        config_path = Path(custom).expanduser() if custom else default_config_path()
        return cls(
            config_path=config_path,
            row_limit=row_limit,
            statement_timeout_ms=_env_int("MYSQL_MCP_STMT_TIMEOUT_MS", 10_000),
            allow_writes=_env_bool("MYSQL_MCP_ALLOW_WRITES", default=False),
        )
