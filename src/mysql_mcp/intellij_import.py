"""Convert IntelliJ / DataGrip data source definitions into mysql-mcp TOML.

Accepted inputs (auto-detected):

* The "Copy Settings" text from IntelliJ — one or more
  ``#DataSourceSettings#`` … ``#BEGIN#`` … ``#END#`` blocks.
* Raw ``<data-source>`` XML or a ``<application>`` document containing
  multiple ``<data-source>`` elements.
* A filesystem path to an IntelliJ Settings export ``.zip`` (we look inside
  for ``options/dataSources.xml``).
* A filesystem path to a ``dataSources.xml`` (its sibling
  ``dataSources.local.xml`` is also picked up if present).

Passwords are never copied. The output uses ``password_env`` so the user
keeps secrets out of source control.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

_JDBC_RE = re.compile(
    r"^jdbc:(?:aws-wrapper:)?(?P<flavor>mysql|mariadb)://"
    r"(?P<host>[^:/?#]+)"
    r"(?::(?P<port>\d+))?"
    r"(?:/(?P<database>[^?#]*))?",
    re.IGNORECASE,
)

_BEGIN_END_RE = re.compile(r"#BEGIN#\s*(.*?)\s*#END#", re.DOTALL)
_TOML_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_ENV_SUFFIX_RE = re.compile(r"[^A-Z0-9]+")


def _parse_jdbc(url: str) -> dict[str, object] | None:
    match = _JDBC_RE.match(url.strip())
    if match is None:
        return None
    return {
        "flavor": match.group("flavor").lower(),
        "host": match.group("host"),
        "port": int(match.group("port")) if match.group("port") else 3306,
        "database": match.group("database") or None,
    }


def _toml_key(name: str) -> str:
    if _TOML_BARE_KEY_RE.match(name):
        return name
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _env_suffix(name: str) -> str:
    return _ENV_SUFFIX_RE.sub("_", name.upper()).strip("_")


def _toml_string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _data_source_to_toml(elem: ET.Element, fallback_username: str | None) -> str | None:
    name = elem.get("name")
    if not name:
        return None

    jdbc_url_elem = elem.find("jdbc-url")
    if jdbc_url_elem is None or not (jdbc_url_elem.text or "").strip():
        return None
    parsed = _parse_jdbc(jdbc_url_elem.text.strip())
    if parsed is None:
        return None  # not MySQL/MariaDB — skip

    user_elem = elem.find("user-name")
    username: str | None = None
    if user_elem is not None and user_elem.text and user_elem.text.strip():
        username = user_elem.text.strip()
    elif fallback_username:
        username = fallback_username

    group = elem.get("group")
    env_suffix = _env_suffix(name)

    lines = [f"[connections.{_toml_key(name)}]"]
    lines.append(f"host = {_toml_string(str(parsed['host']))}")
    lines.append(f"port = {parsed['port']}")
    if parsed["database"]:
        lines.append(f"database = {_toml_string(str(parsed['database']))}")
    if username:
        lines.append(f"user = {_toml_string(username)}")
    else:
        lines.append('user = ""  # TODO: fill in')
    lines.append(f"password_env = {_toml_string(f'MYSQL_MCP_PWD__{env_suffix}')}")
    if group:
        lines.append(f"group = {_toml_string(group)}")
    if parsed["flavor"] != "mysql":
        lines.append(f"flavor = {_toml_string(str(parsed['flavor']))}")
    return "\n".join(lines) + "\n"


def _convert_elements(
    elements: list[ET.Element],
    usernames_by_name: dict[str, str],
) -> str:
    blocks: list[str] = []
    for elem in elements:
        name = elem.get("name") or ""
        block = _data_source_to_toml(elem, usernames_by_name.get(name))
        if block:
            blocks.append(block)
    if not blocks:
        return "# No MySQL/MariaDB-compatible data sources found in input.\n"
    header = (
        "# Generated from IntelliJ data sources.\n"
        '# Set the referenced env vars (or replace password_env with `password = "..."`).\n'
        "# Then drop these blocks into your connections.toml.\n\n"
    )
    return header + "\n".join(blocks)


def _usernames_from_local_xml(main_root: ET.Element, local_xml: str) -> dict[str, str]:
    """Map data-source name → user-name by joining via uuid."""
    uuid_to_name = {
        e.get("uuid"): e.get("name")
        for e in main_root.iter("data-source")
        if e.get("uuid") and e.get("name")
    }
    usernames: dict[str, str] = {}
    try:
        local_root = ET.fromstring(local_xml)
    except ET.ParseError:
        return usernames
    for elem in local_root.iter("data-source"):
        uid = elem.get("uuid")
        if not uid or uid not in uuid_to_name:
            continue
        user_elem = elem.find("user-name")
        if user_elem is not None and user_elem.text and user_elem.text.strip():
            usernames[uuid_to_name[uid]] = user_elem.text.strip()
    return usernames


def _convert_xml_pair(main_xml: str, local_xml: str | None) -> str:
    main_root = ET.fromstring(main_xml)
    elements = list(main_root.iter("data-source"))
    usernames = _usernames_from_local_xml(main_root, local_xml) if local_xml else {}
    return _convert_elements(elements, usernames)


def _read_zip(path: Path) -> tuple[str | None, str | None]:
    main_text: str | None = None
    local_text: str | None = None
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.endswith("dataSources.local.xml"):
                local_text = zf.read(info).decode("utf-8")
            elif name.endswith("dataSources.xml"):
                main_text = zf.read(info).decode("utf-8")
    return main_text, local_text


def _looks_like_path(text: str) -> bool:
    return "\n" not in text and len(text) < 4096 and Path(text).is_file()


def import_intellij(content_or_path: str) -> str:
    """Convert an IntelliJ source into TOML for ``connections.toml``.

    See the module docstring for the accepted input formats.
    """
    text = content_or_path.strip()
    if not text:
        raise ValueError("Empty input. Provide a path, IntelliJ copy text, or XML.")

    if _looks_like_path(text):
        path = Path(text)
        suffix = path.suffix.lower()
        if suffix == ".zip":
            main_text, local_text = _read_zip(path)
            if main_text is None:
                raise ValueError(f"No dataSources.xml found inside {path}")
            return _convert_xml_pair(main_text, local_text)
        if suffix == ".xml":
            main_text = path.read_text(encoding="utf-8")
            local_path = path.with_name("dataSources.local.xml")
            local_text = local_path.read_text(encoding="utf-8") if local_path.is_file() else None
            return _convert_xml_pair(main_text, local_text)
        raise ValueError(f"Unsupported file extension {suffix!r}; expected .zip or .xml")

    if "#BEGIN#" in text:
        elements: list[ET.Element] = []
        for xml_str in _BEGIN_END_RE.findall(text):
            try:
                elements.append(ET.fromstring(xml_str))
            except ET.ParseError:
                continue
        if not elements:
            raise ValueError(
                "Found #BEGIN#/#END# markers but no parseable <data-source> XML inside."
            )
        return _convert_elements(elements, {})

    if text.startswith("<"):
        try:
            root = ET.fromstring(text)
        except ET.ParseError as e:
            raise ValueError(f"Failed to parse XML: {e}") from e
        elements = [root] if root.tag == "data-source" else list(root.iter("data-source"))
        return _convert_elements(elements, {})

    raise ValueError(
        "Unrecognised input. Provide a path to a .zip/.xml file, the text from "
        "IntelliJ's 'Copy Settings' (#BEGIN#/#END# blocks), or raw <data-source> XML."
    )
