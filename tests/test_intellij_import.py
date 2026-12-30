"""Tests for the IntelliJ → TOML converter."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from mysql_mcp.intellij_import import import_intellij

FIXTURES = Path(__file__).parent / "fixtures"

INTELLIJ_COPY_TEXT = """
#DataSourceSettings#
#LocalDataSource: appdb_qa
#BEGIN#
<data-source source="LOCAL" name="appdb_qa" group="QA" uuid="237a4161-7d58-45eb-bd93-c88ccffe244c">
  <jdbc-driver>org.mariadb.jdbc.Driver</jdbc-driver>
  <jdbc-url>jdbc:mariadb://appdb-cluster.example.com:3416/appdb_qa</jdbc-url>
  <user-name>dbuser</user-name>
</data-source>
#END#
"""

RAW_XML = """
<application>
  <component name="dataSourceStorage" format="xml" multifile-model="true">
    <data-source source="LOCAL" name="appdb_local" group="LOCAL" uuid="aaa">
      <jdbc-driver>com.mysql.cj.jdbc.Driver</jdbc-driver>
      <jdbc-url>jdbc:mysql://localhost:3306/appdb</jdbc-url>
    </data-source>
    <data-source source="LOCAL" name="postgres_skip" group="OTHER" uuid="bbb">
      <jdbc-driver>org.postgresql.Driver</jdbc-driver>
      <jdbc-url>jdbc:postgresql://localhost:5432/foo</jdbc-url>
    </data-source>
  </component>
</application>
"""


# ---------------------------------------------------------------------------
# Inline copy text
# ---------------------------------------------------------------------------


def test_intellij_copy_text_emits_connection_header():
    out = import_intellij(INTELLIJ_COPY_TEXT)
    assert "[connections.appdb_qa]" in out


def test_intellij_copy_text_extracts_host_and_port():
    out = import_intellij(INTELLIJ_COPY_TEXT)
    assert 'host = "appdb-cluster.example.com"' in out
    assert "port = 3416" in out


def test_intellij_copy_text_extracts_database():
    out = import_intellij(INTELLIJ_COPY_TEXT)
    assert 'database = "appdb_qa"' in out


def test_intellij_copy_text_extracts_username():
    out = import_intellij(INTELLIJ_COPY_TEXT)
    assert 'user = "dbuser"' in out


def test_intellij_copy_text_writes_password_env():
    out = import_intellij(INTELLIJ_COPY_TEXT)
    assert 'password_env = "MYSQL_MCP_PWD__APPDB_QA"' in out


def test_intellij_copy_text_preserves_group():
    out = import_intellij(INTELLIJ_COPY_TEXT)
    assert 'group = "QA"' in out


def test_intellij_copy_text_marks_mariadb_flavor():
    out = import_intellij(INTELLIJ_COPY_TEXT)
    assert 'flavor = "mariadb"' in out


def test_intellij_copy_text_omits_password_value():
    out = import_intellij(INTELLIJ_COPY_TEXT)
    code_lines = [line for line in out.splitlines() if not line.lstrip().startswith("#")]
    assert not any(line.strip().startswith("password =") for line in code_lines)


# ---------------------------------------------------------------------------
# Raw XML
# ---------------------------------------------------------------------------


def test_raw_xml_includes_mysql_source():
    out = import_intellij(RAW_XML)
    assert "[connections.appdb_local]" in out


def test_raw_xml_skips_non_mysql_drivers():
    out = import_intellij(RAW_XML)
    assert "postgres_skip" not in out


def test_raw_xml_default_mysql_flavor_omits_flavor_line():
    out = import_intellij(RAW_XML)
    assert "flavor =" not in out


# ---------------------------------------------------------------------------
# File-based input
# ---------------------------------------------------------------------------


def test_xml_file_path_uses_local_xml_for_username(tmp_path: Path):
    main = tmp_path / "dataSources.xml"
    main.write_text((FIXTURES / "dataSources.xml").read_text())
    local = tmp_path / "dataSources.local.xml"
    local.write_text((FIXTURES / "dataSources.local.xml").read_text())
    out = import_intellij(str(main))
    assert 'user = "dbuser"' in out


def test_zip_file_path_round_trip(tmp_path: Path):
    zip_path = tmp_path / "settings.zip"
    main_xml = (FIXTURES / "dataSources.xml").read_text()
    local_xml = (FIXTURES / "dataSources.local.xml").read_text()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("options/dataSources.xml", main_xml)
        zf.writestr("options/dataSources.local.xml", local_xml)
    zip_path.write_bytes(buf.getvalue())
    out = import_intellij(str(zip_path))
    assert "[connections.appdb_local]" in out
    assert 'user = "localuser"' in out  # joined via uuid from local.xml


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


def test_empty_input_raises():
    with pytest.raises(ValueError, match="Empty input"):
        import_intellij("")


def test_garbage_input_raises():
    with pytest.raises(ValueError, match="Unrecognised input"):
        import_intellij("hello world")


def test_no_mysql_sources_returns_comment():
    xml = """
    <application>
      <component name="dataSourceStorage">
        <data-source name="pg" uuid="x">
          <jdbc-url>jdbc:postgresql://h/d</jdbc-url>
        </data-source>
      </component>
    </application>
    """
    out = import_intellij(xml)
    assert out.startswith("# No MySQL/MariaDB-compatible")


def test_unsupported_file_extension_raises(tmp_path: Path):
    txt = tmp_path / "settings.txt"
    txt.write_text("nope")
    with pytest.raises(ValueError, match="Unsupported file extension"):
        import_intellij(str(txt))
