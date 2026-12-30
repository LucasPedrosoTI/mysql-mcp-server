"""FastMCP entry point. Exposes connections defined in ``connections.toml``."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .config import ServerConfig
from .config_file import ConfigError, Connection, load_connections
from .intellij_import import import_intellij as _convert_intellij
from .mysql_client import (
    QueryResult,
    WriteResult,
    run_query,
    run_write,
)
from .safety import (
    UnsafeStatementError,
    apply_limit,
    assert_read_only,
    clamp_row_limit,
)

mcp = FastMCP("mysql-mcp")


@lru_cache(maxsize=1)
def _config() -> ServerConfig:
    return ServerConfig.from_env()


def _connections() -> dict[str, Connection]:
    """Reload connections from disk on every call so file edits are picked up."""
    cfg = _config()
    try:
        return load_connections(cfg.config_path)
    except ConfigError as e:
        raise ValueError(f"Invalid {cfg.config_path}: {e}") from e


def _get(name: str) -> Connection:
    conns = _connections()
    if name not in conns:
        available = ", ".join(sorted(conns)) or "(none defined)"
        raise ValueError(
            f"Unknown connection {name!r}. Available: {available}. "
            f"Define it in {_config().config_path}."
        )
    return conns[name]


def _summarize(c: Connection) -> dict[str, Any]:
    ssh_tunnel = None
    if c.ssh_tunnel is not None:
        ssh_tunnel = {
            "host": c.ssh_tunnel.host,
            "port": c.ssh_tunnel.port,
            "user": c.ssh_tunnel.user,
            "remote_host": c.ssh_tunnel.remote_host,
            "remote_port": c.ssh_tunnel.remote_port,
        }
    return {
        "name": c.name,
        "host": c.host,
        "port": c.port,
        "database": c.database,
        "user": c.user,
        "flavor": c.flavor,
        "group": c.group,
        "read_only": c.read_only,
        "ssh_tunnel": ssh_tunnel,
    }


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool(
    annotations=ToolAnnotations(
        title="List MySQL connections",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def list_connections() -> list[dict[str, Any]]:
    """List MySQL/MariaDB connections defined in the config file."""
    return [_summarize(c) for c in _connections().values()]


@mcp.tool(
    annotations=ToolAnnotations(
        title="Describe MySQL connection",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def describe_connection(connection: str) -> dict[str, Any]:
    """Return host/port/database/user/group metadata for one connection."""
    return _summarize(_get(connection))


@mcp.tool(
    annotations=ToolAnnotations(
        title="List databases",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    )
)
def list_databases(connection: str) -> list[str]:
    """List databases (schemas) visible on the given connection."""
    cfg = _config()
    result = run_query(
        _get(connection),
        "SHOW DATABASES",
        hard_row_cap=cfg.row_limit,
        statement_timeout_ms=cfg.statement_timeout_ms,
    )
    return [next(iter(row.values())) for row in result.rows]


@mcp.tool(
    annotations=ToolAnnotations(
        title="List tables",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    )
)
def list_tables(connection: str, database: str) -> list[str]:
    """List tables in a database on the given connection."""
    cfg = _config()
    result = run_query(
        _get(connection),
        f"SHOW TABLES FROM `{database.replace('`', '')}`",
        hard_row_cap=cfg.row_limit,
        statement_timeout_ms=cfg.statement_timeout_ms,
    )
    return [next(iter(row.values())) for row in result.rows]


@mcp.tool(
    annotations=ToolAnnotations(
        title="Describe table",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    )
)
def describe_table(connection: str, database: str, table: str) -> list[dict[str, Any]]:
    """Return column definitions for a table (SHOW FULL COLUMNS)."""
    cfg = _config()
    db = database.replace("`", "")
    tbl = table.replace("`", "")
    result = run_query(
        _get(connection),
        f"SHOW FULL COLUMNS FROM `{db}`.`{tbl}`",
        hard_row_cap=cfg.row_limit,
        statement_timeout_ms=cfg.statement_timeout_ms,
    )
    return result.rows


def _format_query_result(result: QueryResult) -> dict[str, Any]:
    return {
        "columns": result.columns,
        "rows": result.rows,
        "row_count": result.row_count,
        "truncated": result.truncated,
        "duration_ms": result.duration_ms,
    }


@mcp.tool(
    annotations=ToolAnnotations(
        title="Run read-only SQL",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    )
)
def query(connection: str, sql: str, limit: int | None = None) -> dict[str, Any]:
    """Run a read-only SELECT/SHOW/DESCRIBE/EXPLAIN/USE/WITH statement.

    The statement is rejected if it isn't read-only. A LIMIT is appended when
    missing on a single SELECT/WITH statement.
    """
    cfg = _config()
    try:
        assert_read_only(sql)
    except UnsafeStatementError as e:
        raise ValueError(str(e)) from e
    capped_limit = clamp_row_limit(limit if limit is not None else cfg.row_limit)
    final_sql = apply_limit(sql, capped_limit)
    result = run_query(
        _get(connection),
        final_sql,
        hard_row_cap=capped_limit,
        statement_timeout_ms=cfg.statement_timeout_ms,
    )
    return _format_query_result(result)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Execute write SQL (DESTRUCTIVE)",
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=True,
    )
)
def execute_write(connection: str, sql: str) -> dict[str, Any]:
    """Run a single mutating statement (INSERT / UPDATE / DELETE / DDL).

    Disabled unless the server was started with ``MYSQL_MCP_ALLOW_WRITES=1``.
    The MCP client should always prompt the user for confirmation because of
    the destructiveHint annotation on this tool.
    """
    cfg = _config()
    if not cfg.allow_writes:
        raise ValueError(
            "Writes are disabled. Restart the MCP server with MYSQL_MCP_ALLOW_WRITES=1 to enable."
        )
    target = _get(connection)
    if target.read_only:
        raise ValueError(
            f"Connection {connection!r} is configured as read-only in {cfg.config_path}."
        )
    result: WriteResult = run_write(
        target,
        sql,
        statement_timeout_ms=cfg.statement_timeout_ms * 3,
    )
    return {
        "affected_rows": result.affected_rows,
        "last_insert_id": result.last_insert_id,
        "duration_ms": result.duration_ms,
    }


@mcp.tool(
    annotations=ToolAnnotations(
        title="Convert IntelliJ data source to TOML",
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
)
def import_intellij(content_or_path: str) -> str:
    """Convert IntelliJ DataGrip data source(s) into TOML for connections.toml.

    Accepts:

    * Text from IntelliJ's "Copy Settings" command (one or more
      ``#BEGIN#``/``#END#`` blocks).
    * Raw ``<data-source>`` or ``<application>`` XML.
    * A filesystem path to a Settings export ``.zip`` file.
    * A filesystem path to a ``dataSources.xml`` file.

    Returns a TOML snippet to paste into the configured connections file.
    Passwords are never copied; the output uses ``password_env``.
    """
    return _convert_intellij(content_or_path)


def main() -> None:
    """Console-script entry point. Runs the MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
