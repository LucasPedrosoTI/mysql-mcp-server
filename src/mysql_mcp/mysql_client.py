"""Thin PyMySQL wrapper that opens a fresh connection per call.

The MCP server is short-lived (it lives only while the MCP client is using
it) and opening a MySQL connection is cheap, so we don't bother pooling.
"""

from __future__ import annotations

import socket
import ssl as _ssl
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pymysql
from pymysql.cursors import DictCursor

from .config_file import Connection, SshTunnel


def _build_ssl_context() -> _ssl.SSLContext:
    """TLS context that does not validate certs.

    Suitable for AWS RDS / Aurora dev access where shipping the AWS CA bundle
    isn't justified. The connection is still encrypted in transit.
    """
    ctx = _ssl.SSLContext(_ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = _ssl.CERT_NONE
    return ctx


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    duration_ms: int


@dataclass
class WriteResult:
    affected_rows: int
    last_insert_id: int | None
    duration_ms: int


@dataclass(frozen=True)
class ConnectionEndpoint:
    host: str
    port: int


def _pick_local_port(bind_host: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((bind_host, 0))
        return int(sock.getsockname()[1])


def _build_ssh_command(
    tunnel: SshTunnel,
    *,
    local_port: int,
) -> list[str]:
    destination = tunnel.host if not tunnel.user else f"{tunnel.user}@{tunnel.host}"
    command = [
        "ssh",
        "-N",
        "-T",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "ServerAliveInterval=30",
        "-L",
        f"{tunnel.local_host}:{local_port}:{tunnel.remote_host}:{tunnel.remote_port}",
    ]
    if tunnel.port != 22:
        command.extend(["-p", str(tunnel.port)])
    identity_file = tunnel.resolve_identity_file()
    if identity_file:
        command.extend(["-i", identity_file])
    command.append(destination)
    return command


def _wait_for_tunnel_ready(
    process: subprocess.Popen[str],
    *,
    host: str,
    port: int,
    timeout_ms: int,
) -> None:
    deadline = time.monotonic() + (timeout_ms / 1000)
    while time.monotonic() < deadline:
        if process.poll() is not None:
            stderr = (process.stderr.read() if process.stderr else "").strip()
            detail = f" SSH said: {stderr}" if stderr else ""
            raise RuntimeError(f"SSH tunnel exited before becoming ready.{detail}")
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"SSH tunnel to {host}:{port} did not become ready within {timeout_ms} ms.")


def _stop_tunnel(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


@contextmanager
def _resolve_connection_endpoint(
    connection: Connection,
    *,
    statement_timeout_ms: int,
) -> Iterator[ConnectionEndpoint]:
    if connection.ssh_tunnel is None:
        yield ConnectionEndpoint(host=connection.host, port=connection.port)
        return

    local_port = _pick_local_port(connection.ssh_tunnel.local_host)
    process = subprocess.Popen(
        _build_ssh_command(connection.ssh_tunnel, local_port=local_port),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_tunnel_ready(
            process,
            host=connection.ssh_tunnel.local_host,
            port=local_port,
            timeout_ms=max(statement_timeout_ms, 5_000),
        )
        yield ConnectionEndpoint(host=connection.ssh_tunnel.local_host, port=local_port)
    finally:
        _stop_tunnel(process)


@contextmanager
def open_connection(
    connection: Connection,
    *,
    statement_timeout_ms: int = 10_000,
) -> Iterator[pymysql.connections.Connection]:
    password = connection.resolve_password()
    extra: dict[str, Any] = {}
    if connection.ssl:
        extra["ssl"] = _build_ssl_context()
    with _resolve_connection_endpoint(
        connection,
        statement_timeout_ms=statement_timeout_ms,
    ) as endpoint:
        conn = pymysql.connect(
            host=endpoint.host,
            port=endpoint.port,
            user=connection.user,
            password=password,
            database=connection.database,
            charset="utf8mb4",
            autocommit=False,
            local_infile=False,
            connect_timeout=10,
            read_timeout=max(statement_timeout_ms // 1000, 5),
            write_timeout=max(statement_timeout_ms // 1000, 5),
            cursorclass=DictCursor,
            **extra,
        )
        try:
            with conn.cursor() as setup:
                setup.execute("SET SESSION MAX_EXECUTION_TIME = %s", (statement_timeout_ms,))
            yield conn
        finally:
            conn.close()


def run_query(
    connection: Connection,
    sql: str,
    *,
    hard_row_cap: int,
    statement_timeout_ms: int = 10_000,
) -> QueryResult:
    started = time.monotonic()
    with (
        open_connection(connection, statement_timeout_ms=statement_timeout_ms) as conn,
        conn.cursor() as cursor,
    ):
        cursor.execute(sql)
        rows = cursor.fetchmany(hard_row_cap + 1)
        columns = [d[0] for d in cursor.description] if cursor.description else []
        truncated = len(rows) > hard_row_cap
        if truncated:
            rows = rows[:hard_row_cap]
    duration_ms = int((time.monotonic() - started) * 1000)
    return QueryResult(
        columns=columns,
        rows=list(rows),
        row_count=len(rows),
        truncated=truncated,
        duration_ms=duration_ms,
    )


def run_write(
    connection: Connection,
    sql: str,
    *,
    statement_timeout_ms: int = 30_000,
) -> WriteResult:
    started = time.monotonic()
    with open_connection(connection, statement_timeout_ms=statement_timeout_ms) as conn:
        with conn.cursor() as cursor:
            cursor.execute(sql)
            affected = cursor.rowcount
            last_id = cursor.lastrowid
        conn.commit()
    duration_ms = int((time.monotonic() - started) * 1000)
    return WriteResult(
        affected_rows=affected,
        last_insert_id=last_id if last_id else None,
        duration_ms=duration_ms,
    )
