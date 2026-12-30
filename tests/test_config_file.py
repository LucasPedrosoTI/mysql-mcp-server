"""Tests for the TOML config file loader."""

from __future__ import annotations

from pathlib import Path

import pytest

from mysql_mcp.config_file import (
    ConfigError,
    Connection,
    SshTunnel,
    _parse_url,
    load_connections,
)


def _write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "connections.toml"
    path.write_text(body, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# URL parsing
# ---------------------------------------------------------------------------


def test_parse_url_mysql_with_user_password_db():
    fields = _parse_url("mysql://alice:s3cret@db.example:3306/foo")
    assert fields["host"] == "db.example"
    assert fields["port"] == 3306
    assert fields["database"] == "foo"
    assert fields["user"] == "alice"
    assert fields["password"] == "s3cret"
    assert fields["flavor"] == "mysql"


def test_parse_url_mariadb():
    fields = _parse_url("mariadb://localuser@localhost:3307/syncdb")
    assert fields["flavor"] == "mariadb"
    assert fields["password"] is None


def test_parse_url_defaults_port_when_missing():
    fields = _parse_url("mysql://u@host/db")
    assert fields["port"] == 3306


def test_parse_url_url_decodes_special_chars():
    fields = _parse_url("mysql://u%40svc:p%40ss@host/db")
    assert fields["user"] == "u@svc"
    assert fields["password"] == "p@ss"


def test_parse_url_rejects_non_mysql_scheme():
    with pytest.raises(ConfigError):
        _parse_url("postgres://u@host/db")


def test_parse_url_requires_hostname():
    with pytest.raises(ConfigError):
        _parse_url("mysql:///db")


# ---------------------------------------------------------------------------
# Field-form connections
# ---------------------------------------------------------------------------


def test_field_form_minimal(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.local]
        host = "localhost"
        user = "localuser"
        password = "localuser"
        """,
    )
    conns = load_connections(path)
    assert "local" in conns
    c = conns["local"]
    assert c.host == "localhost"
    assert c.port == 3306
    assert c.database is None
    assert c.user == "localuser"
    assert c.resolve_password() == "localuser"
    assert c.flavor == "mysql"


def test_field_form_full(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.qa]
        host = "db.qa"
        port = 3307
        database = "appdb"
        user = "app_qa"
        password = "x"
        group = "QA"
        flavor = "mariadb"
        read_only = true
        """,
    )
    c = load_connections(path)["qa"]
    assert c.port == 3307
    assert c.database == "appdb"
    assert c.group == "QA"
    assert c.flavor == "mariadb"
    assert c.read_only is True


def test_field_form_read_only_defaults_false(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.local]
        host = "localhost"
        user = "localuser"
        password = "localuser"
        """,
    )
    c = load_connections(path)["local"]
    assert c.read_only is False
    assert c.ssh_tunnel is None


def test_field_form_supports_ssh_tunnel(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.prod]
        host = "db.internal"
        port = 3307
        user = "app_prod"
        password = "secret"

        [connections.prod.ssh_tunnel]
        host = "bastion.example.com"
        user = "dbuser"
        port = 2222
        remote_host = "db-proxy.internal"
        remote_port = 4406
        local_host = "127.0.0.1"
        identity_file = "~/.ssh/id_ed25519"
        """,
    )
    c = load_connections(path)["prod"]
    assert c.ssh_tunnel == SshTunnel(
        host="bastion.example.com",
        port=2222,
        user="dbuser",
        remote_host="db-proxy.internal",
        remote_port=4406,
        local_host="127.0.0.1",
        _identity_file="~/.ssh/id_ed25519",
        _identity_file_env=None,
    )


def test_field_form_ssh_tunnel_defaults_remote_target_to_connection(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.prod]
        host = "db.internal"
        port = 3307
        user = "app_prod"
        password = "secret"

        [connections.prod.ssh_tunnel]
        host = "bastion.example.com"
        """,
    )
    c = load_connections(path)["prod"]
    assert c.ssh_tunnel == SshTunnel(
        host="bastion.example.com",
        port=22,
        user=None,
        remote_host="db.internal",
        remote_port=3307,
        local_host="127.0.0.1",
        _identity_file=None,
        _identity_file_env=None,
    )


def test_field_form_missing_host_fails(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.bad]
        user = "u"
        password = "p"
        """,
    )
    with pytest.raises(ConfigError, match="missing 'host'"):
        load_connections(path)


def test_field_form_missing_user_fails(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.bad]
        host = "h"
        password = "p"
        """,
    )
    with pytest.raises(ConfigError, match="missing 'user'"):
        load_connections(path)


def test_field_form_missing_password_fails(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.bad]
        host = "h"
        user = "u"
        """,
    )
    with pytest.raises(ConfigError, match="no password"):
        load_connections(path)


# ---------------------------------------------------------------------------
# URL-form connections
# ---------------------------------------------------------------------------


def test_url_form(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.qa]
        url = "mysql://alice:s3cret@db.example:3416/appdb"
        """,
    )
    c = load_connections(path)["qa"]
    assert c.host == "db.example"
    assert c.port == 3416
    assert c.user == "alice"
    assert c.database == "appdb"
    assert c.resolve_password() == "s3cret"


def test_url_form_with_field_overrides(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.qa]
        url = "mysql://alice:default@db.example/foo"
        database = "bar"
        password = "override"
        """,
    )
    c = load_connections(path)["qa"]
    assert c.database == "bar"
    assert c.resolve_password() == "override"


def test_url_form_password_env_used_when_no_inline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APPDB_QA_PWD", "from-env")
    path = _write(
        tmp_path,
        """
        [connections.qa]
        url = "mysql://alice@db.example/appdb"
        password_env = "APPDB_QA_PWD"
        """,
    )
    c = load_connections(path)["qa"]
    assert c.resolve_password() == "from-env"


# ---------------------------------------------------------------------------
# password_env semantics
# ---------------------------------------------------------------------------


def test_password_env_resolved_lazily(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("MISSING_PWD", raising=False)
    path = _write(
        tmp_path,
        """
        [connections.x]
        host = "h"
        user = "u"
        password_env = "MISSING_PWD"
        """,
    )
    # Loading does NOT raise even though the env var is missing.
    c = load_connections(path)["x"]
    with pytest.raises(ConfigError, match="MISSING_PWD"):
        c.resolve_password()


def test_password_env_picked_up_at_resolve_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("LATE_PWD", raising=False)
    path = _write(
        tmp_path,
        """
        [connections.x]
        host = "h"
        user = "u"
        password_env = "LATE_PWD"
        """,
    )
    c = load_connections(path)["x"]
    monkeypatch.setenv("LATE_PWD", "now-set")
    assert c.resolve_password() == "now-set"


# ---------------------------------------------------------------------------
# Loader behaviour
# ---------------------------------------------------------------------------


def test_load_connections_returns_empty_when_file_absent(tmp_path: Path):
    assert load_connections(tmp_path / "nope.toml") == {}


def test_load_connections_returns_empty_when_no_connections_table(tmp_path: Path):
    path = _write(tmp_path, "# nothing here\n")
    assert load_connections(path) == {}


def test_load_multiple_connections(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.a]
        host = "ha"
        user = "u"
        password = "p"

        [connections.b]
        host = "hb"
        user = "u"
        password = "p"
        """,
    )
    conns = load_connections(path)
    assert set(conns) == {"a", "b"}


def test_invalid_flavor_rejected(tmp_path: Path):
    path = _write(
        tmp_path,
        """
        [connections.x]
        host = "h"
        user = "u"
        password = "p"
        flavor = "postgres"
        """,
    )
    with pytest.raises(ConfigError, match="flavor"):
        load_connections(path)


def test_resolve_password_returns_inline_when_set(tmp_path: Path):
    c = Connection(
        name="x",
        host="h",
        port=3306,
        database=None,
        user="u",
        group=None,
        flavor="mysql",
        ssl=False,
        read_only=False,
        ssh_tunnel=None,
        _password="literal",
        _password_env=None,
    )
    assert c.resolve_password() == "literal"
