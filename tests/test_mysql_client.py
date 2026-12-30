"""Tests for SSH tunnel helpers in the MySQL client."""

from __future__ import annotations

from mysql_mcp.config_file import SshTunnel
from mysql_mcp.mysql_client import _build_ssh_command


def test_build_ssh_command_uses_defaults():
    tunnel = SshTunnel(
        host="bastion.example.com",
        port=22,
        user=None,
        remote_host="db.internal",
        remote_port=3306,
        local_host="127.0.0.1",
        _identity_file=None,
        _identity_file_env=None,
    )

    command = _build_ssh_command(tunnel, local_port=44123)

    assert command == [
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
        "127.0.0.1:44123:db.internal:3306",
        "bastion.example.com",
    ]


def test_build_ssh_command_includes_user_port_and_identity():
    tunnel = SshTunnel(
        host="bastion.example.com",
        port=2222,
        user="dbuser",
        remote_host="db-proxy.internal",
        remote_port=4406,
        local_host="127.0.0.1",
        _identity_file="~/.ssh/id_ed25519",
        _identity_file_env=None,
    )

    command = _build_ssh_command(tunnel, local_port=44123)

    assert command == [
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
        "127.0.0.1:44123:db-proxy.internal:4406",
        "-p",
        "2222",
        "-i",
        "~/.ssh/id_ed25519",
        "dbuser@bastion.example.com",
    ]
