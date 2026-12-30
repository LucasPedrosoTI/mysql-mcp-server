"""Load MySQL/MariaDB connection definitions from a TOML config file.

The schema is::

    [connections.<name>]
    # field form
    host = "..."          # required (or via url=)
    port = 3306           # optional, default 3306
    database = "..."      # optional
    user = "..."          # required (or via url=)
    password = "..."      # optional - else password_env or URL-embedded
    password_env = "..."  # optional - name of env var holding the password
    group = "..."         # optional, surfaced in list_connections
    flavor = "mysql"      # optional, default mysql; auto-detected from URL
    ssl = false           # optional, set true to force TLS (e.g. for AWS RDS)
    read_only = false     # optional, block execute_write for this connection

    [connections.<name>.ssh_tunnel]
    host = "bastion.example.com"           # required
    user = "..."                       # optional
    port = 22                          # optional
    remote_host = "db.internal"        # optional, default connection host
    remote_port = 3306                 # optional, default connection port
    local_host = "127.0.0.1"           # optional
    identity_file = "~/.ssh/id_ed25519"  # optional
    identity_file_env = "SSH_KEY_PATH"    # optional

    # OR url form
    [connections.<name>]
    url = "mysql://user:pwd@host:3306/db"
    password_env = "..."

When both ``url`` and individual fields are given, individual fields win
(useful for keeping a "template" URL but overriding the database).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

DEFAULT_PORT = 3306
SUPPORTED_SCHEMES = {"mysql", "mariadb"}


class ConfigError(ValueError):
    """Raised when the config file is malformed or a connection is incomplete."""


@dataclass(frozen=True)
class SshTunnel:
    """Optional SSH tunnel used to reach a connection via a bastion host."""

    host: str
    port: int
    user: str | None
    remote_host: str
    remote_port: int
    local_host: str
    _identity_file: str | None
    _identity_file_env: str | None

    def resolve_identity_file(self) -> str | None:
        """Return the SSH key path, resolving env-var indirection if needed."""
        if self._identity_file is not None:
            return self._identity_file
        if self._identity_file_env:
            value = os.environ.get(self._identity_file_env)
            if not value:
                raise ConfigError(
                    f"SSH tunnel for host {self.host!r}: env var "
                    f"{self._identity_file_env!r} (identity_file_env) is empty or unset."
                )
            return value
        return None


@dataclass(frozen=True)
class Connection:
    """A fully-resolved connection definition (without the password baked in)."""

    name: str
    host: str
    port: int
    database: str | None
    user: str
    group: str | None
    flavor: str
    ssl: bool
    read_only: bool
    ssh_tunnel: SshTunnel | None
    # Internal fields used by ``resolve_password``; one of these must be set.
    _password: str | None
    _password_env: str | None

    def resolve_password(self) -> str:
        """Return the password, resolving env-var indirection if needed."""
        if self._password is not None:
            return self._password
        if self._password_env:
            value = os.environ.get(self._password_env)
            if not value:
                raise ConfigError(
                    f"Connection {self.name!r}: env var "
                    f"{self._password_env!r} (password_env) is empty or unset."
                )
            return value
        raise ConfigError(
            f"Connection {self.name!r}: no password configured. "
            "Set 'password' inline, embed it in the URL, or use 'password_env'."
        )


# ---------------------------------------------------------------------------
# URL parsing
# ---------------------------------------------------------------------------


def _parse_url(url: str) -> dict[str, object]:
    parsed = urlparse(url)
    if parsed.scheme.lower() not in SUPPORTED_SCHEMES:
        raise ConfigError(
            f"Unsupported URL scheme {parsed.scheme!r} in {url!r}; expected mysql:// or mariadb://"
        )
    if not parsed.hostname:
        raise ConfigError(f"URL missing hostname: {url!r}")
    database = parsed.path.lstrip("/") or None
    return {
        "host": parsed.hostname,
        "port": parsed.port or DEFAULT_PORT,
        "database": database,
        "user": unquote(parsed.username) if parsed.username else None,
        "password": unquote(parsed.password) if parsed.password else None,
        "flavor": parsed.scheme.lower(),
    }


# ---------------------------------------------------------------------------
# Connection construction
# ---------------------------------------------------------------------------


def _build_ssh_tunnel(
    connection_name: str,
    raw: object,
    *,
    default_remote_host: str,
    default_remote_port: int,
) -> SshTunnel:
    if not isinstance(raw, dict):
        raise ConfigError(f"Connection {connection_name!r}: 'ssh_tunnel' must be a TOML table")

    host = raw.get("host")
    if not host:
        raise ConfigError(f"Connection {connection_name!r}: ssh_tunnel missing 'host'")

    port_raw = raw.get("port", 22)
    remote_port_raw = raw.get("remote_port", default_remote_port)
    user = raw.get("user")
    remote_host = raw.get("remote_host") or default_remote_host
    local_host = raw.get("local_host", "127.0.0.1")
    identity_file = raw.get("identity_file")
    identity_file_env = raw.get("identity_file_env")

    try:
        port = int(port_raw)
    except (TypeError, ValueError) as e:
        raise ConfigError(
            f"Connection {connection_name!r}: ssh_tunnel 'port' must be an integer"
        ) from e

    try:
        remote_port = int(remote_port_raw)
    except (TypeError, ValueError) as e:
        raise ConfigError(
            f"Connection {connection_name!r}: ssh_tunnel 'remote_port' must be an integer"
        ) from e

    return SshTunnel(
        host=str(host),
        port=port,
        user=str(user) if user else None,
        remote_host=str(remote_host),
        remote_port=remote_port,
        local_host=str(local_host),
        _identity_file=str(identity_file) if identity_file else None,
        _identity_file_env=str(identity_file_env) if identity_file_env else None,
    )


def _build_connection(name: str, entry: object) -> Connection:
    if not isinstance(entry, dict):
        raise ConfigError(f"Connection {name!r}: entry must be a TOML table")

    url_fields: dict[str, object] = {}
    raw_url = entry.get("url")
    if raw_url:
        url_fields = _parse_url(str(raw_url))

    host = entry.get("host") or url_fields.get("host")
    port_raw = entry.get("port") or url_fields.get("port") or DEFAULT_PORT
    database = entry.get("database") or url_fields.get("database")
    user = entry.get("user") or url_fields.get("user")
    flavor = (entry.get("flavor") or url_fields.get("flavor") or "mysql").lower()
    group = entry.get("group")
    ssl = entry.get("ssl", False)
    read_only = entry.get("read_only", False)

    if not host:
        raise ConfigError(f"Connection {name!r}: missing 'host' (or supply 'url')")
    if not user:
        raise ConfigError(f"Connection {name!r}: missing 'user' (or supply it via 'url')")
    if flavor not in SUPPORTED_SCHEMES:
        raise ConfigError(f"Connection {name!r}: flavor must be one of {sorted(SUPPORTED_SCHEMES)}")
    if not isinstance(ssl, bool):
        raise ConfigError(f"Connection {name!r}: 'ssl' must be a boolean")
    if not isinstance(read_only, bool):
        raise ConfigError(f"Connection {name!r}: 'read_only' must be a boolean")

    try:
        port = int(port_raw)
    except (TypeError, ValueError) as e:
        raise ConfigError(f"Connection {name!r}: 'port' must be an integer") from e

    explicit_password = entry.get("password")
    url_password = url_fields.get("password")
    password_env = entry.get("password_env")

    if explicit_password:
        resolved_password: str | None = str(explicit_password)
        password_env_resolved: str | None = None
    elif url_password:
        resolved_password = str(url_password)
        password_env_resolved = None
    elif password_env:
        resolved_password = None
        password_env_resolved = str(password_env)
    else:
        raise ConfigError(
            f"Connection {name!r}: no password. Set 'password' inline, embed it in the URL, "
            "or set 'password_env' to the name of an env var."
        )

    ssh_tunnel_raw = entry.get("ssh_tunnel")
    ssh_tunnel = None
    if ssh_tunnel_raw is not None:
        ssh_tunnel = _build_ssh_tunnel(
            name,
            ssh_tunnel_raw,
            default_remote_host=str(host),
            default_remote_port=port,
        )

    return Connection(
        name=name,
        host=str(host),
        port=port,
        database=str(database) if database else None,
        user=str(user),
        group=str(group) if group else None,
        flavor=flavor,
        ssl=ssl,
        read_only=read_only,
        ssh_tunnel=ssh_tunnel,
        _password=resolved_password,
        _password_env=password_env_resolved,
    )


# ---------------------------------------------------------------------------
# Top-level loader
# ---------------------------------------------------------------------------


def load_connections(path: Path) -> dict[str, Connection]:
    """Load and validate the config file. Returns an empty dict if absent."""
    if not path.is_file():
        return {}
    with open(path, "rb") as f:
        data = tomllib.load(f)
    raw = data.get("connections")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError("Top-level [connections] must be a table")

    connections: dict[str, Connection] = {}
    for name, entry in raw.items():
        connections[name] = _build_connection(name, entry)
    return connections


def default_config_path() -> Path:
    """Return ``<project-root>/connections.toml`` next to ``pyproject.toml``."""
    return Path(__file__).resolve().parents[2] / "connections.toml"
