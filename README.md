# mysql-mcp-server

A minimal **MCP server over stdio** for talking to MySQL/MariaDB databases from
Cursor / Claude Desktop / Claude Code. Connections are declared in a small
TOML file; the server is read-only by default and reloads the file on every
call so edits land instantly.

- No daemon, no listening port. The MCP client spawns the process while a
  session is active and kills it when the session ends.
- Read-only by default. The single `execute_write` tool is annotated as
  destructive so the MCP client prompts for confirmation per call.
- Multiple databases per session — pick one with the `connection` argument.
- Includes an `import_intellij` tool that converts an IntelliJ DataGrip data
  source into the TOML format, so you can lift existing connections without
  retyping them.

## Why "Unix-style"?

Standard MCP runs JSON-RPC 2.0 over stdio. The process stays alive for the
duration of the MCP session (one process handles many tool calls), but it
never opens a network port and is fully owned by your IDE's lifecycle.

## Tools exposed

| Tool | Read-only | Destructive |
|---|---|---|
| `list_connections` | yes | no |
| `describe_connection` | yes | no |
| `list_databases` | yes | no |
| `list_tables` | yes | no |
| `describe_table` | yes | no |
| `query` | yes | no |
| `import_intellij` | yes | no |
| `execute_write` | no | **yes** (off unless `MYSQL_MCP_ALLOW_WRITES=1`) |

`query` rejects anything that isn't `SELECT` / `SHOW` / `DESCRIBE` / `EXPLAIN`
/ `USE` / `WITH ... SELECT`, and appends `LIMIT n` to single-statement
selects when missing.

## Installation

Requires Python 3.13 + [`uv`](https://docs.astral.sh/uv/).

```bash
cd ~/src/mysql-mcp-server
uv sync
```

This creates `.venv/bin/mysql-mcp`. You don't need to reference that path
directly though — the recommended Cursor config uses `uv run --directory`
which manages the venv for you.

## Define your connections (`connections.toml`)

Copy the template and edit:

```bash
cp connections.example.toml connections.toml
```

`connections.toml` is git-ignored so it can hold credentials safely.

Each entry under `[connections.<name>]` describes one MySQL/MariaDB target.
You can either list the fields explicitly **or** provide a single `url` —
field-level keys override anything parsed from the URL.

```toml
# Field form, password inline (fine for ephemeral local DBs).
[connections.db_local]
host = "localhost"
port = 3306                # optional, default 3306
database = "db"         # optional
user = "root"
password = "root"
group = "LOCAL"            # optional, surfaces in list_connections
read_only = false          # optional, block execute_write for this connection

# URL form, password from an env var.
[connections.db_qa]
url = "mysql://my_user@localhost:3306/db"
password_env = "MYSQL_MCP_PWD__DB_QA"
group = "QA"
read_only = true

# Mixed: URL provides defaults, fields override the database.
[connections.db_prod]
url = "mariadb://db-prod.example.com:3309/db_template"
user = "my_user"
database = "db"
password_env = "MYSQL_MCP_PWD__DB_PROD"
group = "PROD"
read_only = true

[connections.db_prod.ssh_tunnel]
host = "bastion.example.com"
user = "my_user"
# remote_host / remote_port default to the connection host/port above.
# identity_file = "~/.ssh/bastion"
# identity_file_env = "MYSQL_MCP_SSH_KEY__BASTION"
```

### Password resolution

Per connection, in order of precedence:

1. `password = "..."` literal in the TOML entry.
2. Password embedded in the `url`.
3. `password_env = "VAR_NAME"` — the env var is read **at query time** so the
   server starts even if the var is unset; the call fails clearly later.

There is no implicit `~/.my.cnf` lookup and no convention-based env var: be
explicit about where each password comes from.

### Per-connection write protection

Set `read_only = true` on any connection that should never allow
`execute_write`, even if the server was started with `MYSQL_MCP_ALLOW_WRITES=1`.
This is useful for prod or shared environments while still leaving local/dev
connections writable.

### SSH tunnels

For environments that are only reachable through a bastion host, add a
nested `[connections.<name>.ssh_tunnel]` table. The MCP will start a local
OpenSSH port-forward for that connection before opening MySQL.

Supported keys:

- `host` (required): SSH host or alias to connect to.
- `user` (optional): SSH username. If omitted, OpenSSH decides.
- `port` (optional): SSH port, default `22`.
- `remote_host` / `remote_port` (optional): destination reached from the SSH
  host. Defaults to the connection's `host` / `port`.
- `local_host` (optional): local bind host, default `127.0.0.1`.
- `identity_file` or `identity_file_env` (optional): SSH private key path.

The implementation uses the local `ssh` binary instead of a Python SSH library,
so it can reuse your existing `~/.ssh/config`, SSH agent, and bastion
setup.

### SQL flavour

Auto-detected from the URL scheme (`mysql://` or `mariadb://`) or set
`flavor = "mariadb"` explicitly in the field form. PyMySQL talks the MySQL
wire protocol that both engines (and Aurora) speak, so this only affects how
URLs are parsed.

## Configuration (env vars)

| Variable | Default | Meaning |
|---|---|---|
| `MYSQL_MCP_CONFIG` | `<repo>/connections.toml` | Path to the TOML config file |
| `MYSQL_MCP_ROW_LIMIT` | `200` | Default + hard cap on rows returned by `query` (max `5000`) |
| `MYSQL_MCP_STMT_TIMEOUT_MS` | `10000` | `MAX_EXECUTION_TIME` set on every connection |
| `MYSQL_MCP_ALLOW_WRITES` | `false` | If `1/true/yes`, enables the `execute_write` tool |

## Wire it into Cursor

Add to `~/.cursor/mcp.json` (see `examples/cursor-mcp.json`):

```json
{
  "mcpServers": {
    "mysql": {
      "command": "uv",
      "args": [
        "--directory", "/Users/<USERNAME>/src/mysql-mcp-server",
        "run", "mysql-mcp"
      ],
      "env": {
        "MYSQL_MCP_ROW_LIMIT": "200",
        "MYSQL_MCP_STMT_TIMEOUT_MS": "10000"
      }
    }
  }
}
```

`uv run --directory` resolves the project's venv (creating/syncing it on
demand), so a `git pull` that bumps deps is picked up automatically the next
time Cursor spawns the server. Restart Cursor to pick up the new MCP entry.

## Wire it into Claude Code

The same stdio command works for [Claude Code](https://docs.claude.com/en/docs/claude-code/mcp).
You can register it via the CLI (recommended) or by editing `~/.claude.json`
directly.

### Option A: CLI (user scope, available in every project)

```bash
claude mcp add mysql \
  --scope user \
  --env MYSQL_MCP_ROW_LIMIT=200 \
  -- uv --directory /Users/<USERNAME>/src/mysql-mcp-server run mysql-mcp
```

Verify and inspect:

```bash
claude mcp list
claude mcp get mysql
```

To remove it later: `claude mcp remove mysql --scope user`.

### Option B: project scope (committed `.mcp.json`)

Run the same command with `--scope project` from the repo root where you want
the server enabled. Claude Code will create a `.mcp.json` next to your repo
that you can commit so teammates get the same MCP automatically (they'll be
prompted on first use).

### Option C: edit `~/.claude.json` by hand

```json
{
  "mcpServers": {
    "mysql": {
      "command": "uv",
      "args": [
        "--directory", "/Users/<USERNAME>/src/mysql-mcp-server",
        "run", "mysql-mcp"
      ],
      "env": {
        "MYSQL_MCP_ROW_LIMIT": "200"
      }
    }
  }
}
```

Inside a Claude Code session, run `/mcp` to see connection status and
exposed tools, and `/permissions` to manage approval behaviour for the
destructive `execute_write` tool.

## Run with Docker

The image runs the same stdio server. `connections.toml` is never baked in; mount
it read-only at `/config/connections.toml` (the image sets `MYSQL_MCP_CONFIG` to
that path).

```bash
docker build -t mysql-mcp-server:local .

docker run -i --rm \
  -v "$PWD/connections.toml:/config/connections.toml:ro" \
  -e MYSQL_MCP_PWD__DB_QA \
  mysql-mcp-server:local
```

Notes:

- Use `-i` and no `-t`; MCP speaks JSON-RPC over stdin/stdout.
- `-e VAR` (no value) forwards the host variable for each `password_env` entry.
- Behind a mirror, pass `--build-arg PYTHON_IMAGE=...`, `--build-arg UV_IMAGE=...`
  or `--build-arg UV_DEFAULT_INDEX=...`.
- `ssh_tunnel` connections need your keys and `known_hosts` inside the container:
  add `-v "$HOME/.ssh:/home/mcp/.ssh:ro"`. `BatchMode` is on, so the host key must
  already be in `known_hosts`. OpenSSH rejects a `~/.ssh/config` not owned by the
  container user (uid `10001`); if you hit that, drop the `config` file or `chown`
  a copy.

## Run with ToolHive

ToolHive needs a running Docker-compatible runtime. It only builds local paths
for Go, so this server runs from the image above. `examples/toolhive-run.sh`
builds the image and starts it as a `stdio` workload:

```bash
thv secret set MYSQL_MCP_PWD__DB_QA     # once per password_env variable
./examples/toolhive-run.sh
thv list
thv logs mysql
```

The script mounts `connections.toml` read-only, mounts `~/.ssh` only when a
connection uses `ssh_tunnel`, and maps every `password_env` variable that exists
in ToolHive's secret store to a container env var (`--secret NAME,target=NAME`),
so passwords never appear on the command line. Variables missing from the store
are skipped with a warning. Override defaults with `MYSQL_MCP_IMAGE`,
`MYSQL_MCP_NAME`, `MYSQL_MCP_CONFIG`, `MYSQL_MCP_SSH_DIR` and
`MYSQL_MCP_SKIP_BUILD=1`.

## Importing connections from IntelliJ

Rather than re-typing each data source, ask the MCP to convert it for you.
The `import_intellij` tool accepts:

- The text from IntelliJ's **right-click → Copy Settings** on a data source
  (one or more `#BEGIN#` / `#END#` blocks).
- Raw `<data-source>` or `<application>` XML.
- A path to a Settings export `.zip` (`File → Manage IDE Settings → Export Settings`).
- A path to a `dataSources.xml` file (its sibling `dataSources.local.xml` is
  picked up automatically when present, to fill in the username).

Example prompt: *"Use `import_intellij` to convert this:"* followed by the
copied text. The tool returns a TOML snippet you can paste straight into
`connections.toml`. Passwords are never copied — every emitted block uses
`password_env`, which you fill in yourself.

## Manual smoke test

Initialize the server over stdio and call `tools/list`:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"smoke","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  | uv run mysql-mcp
```

You should see a `tools/list` response listing `list_connections`, `query`,
`import_intellij`, etc.

## Running tests

```bash
uv run pytest
```

## Development

Format and lint:

```bash
uv run ruff format .
uv run ruff check .
```

Add a runtime dependency:

```bash
uv add some-package
```

Add a dev dependency:

```bash
uv add --dev some-package
```

## Limitations

- One MySQL family: PyMySQL handles MySQL, MariaDB and Aurora (Aurora-via-RDS
  uses the same wire protocol). Other engines are not supported and the
  `import_intellij` tool skips them.
- No connection pooling — each tool call opens and closes its own connection.
  Fine for the interactive workloads MCP is designed for.
