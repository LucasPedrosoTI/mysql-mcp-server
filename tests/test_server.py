"""Tests for write gating in the MCP server."""

from __future__ import annotations

from pathlib import Path

import pytest

from mysql_mcp import server
from mysql_mcp.config import ServerConfig
from mysql_mcp.config_file import Connection
from mysql_mcp.mysql_client import WriteResult


def _connection(*, read_only: bool) -> Connection:
    return Connection(
        name="qa",
        host="db.example",
        port=3306,
        database="appdb",
        user="alice",
        group="QA",
        flavor="mysql",
        ssl=False,
        read_only=read_only,
        ssh_tunnel=None,
        _password="secret",
        _password_env=None,
    )


def _config(*, allow_writes: bool) -> ServerConfig:
    return ServerConfig(
        config_path=Path("/tmp/connections.toml"),
        row_limit=200,
        statement_timeout_ms=10_000,
        allow_writes=allow_writes,
    )


def test_execute_write_rejects_read_only_connection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(server, "_config", lambda: _config(allow_writes=True))
    monkeypatch.setattr(server, "_get", lambda _: _connection(read_only=True))

    def _unexpected_run_write(*args, **kwargs):
        raise AssertionError("run_write should not be called for read-only connections")

    monkeypatch.setattr(server, "run_write", _unexpected_run_write)

    with pytest.raises(ValueError, match="configured as read-only"):
        server.execute_write("qa", "UPDATE accounts SET enabled = 1")


def test_execute_write_allows_writable_connection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(server, "_config", lambda: _config(allow_writes=True))
    monkeypatch.setattr(server, "_get", lambda _: _connection(read_only=False))
    monkeypatch.setattr(
        server,
        "run_write",
        lambda *_args, **_kwargs: WriteResult(
            affected_rows=3,
            last_insert_id=None,
            duration_ms=25,
        ),
    )

    result = server.execute_write("qa", "UPDATE accounts SET enabled = 1")

    assert result == {
        "affected_rows": 3,
        "last_insert_id": None,
        "duration_ms": 25,
    }
