#!/usr/bin/env bash
# Build the mysql-mcp image and run it under ToolHive (stdio transport).
#
# Prerequisites: a running Docker-compatible runtime and the `thv` CLI.
#
# Passwords are never put on the command line. Every `password_env` variable
# referenced in connections.toml is looked up in ToolHive's secret store; store
# the ones you need first:
#
#   thv secret set MYSQL_MCP_PWD__DB_QA
#
# Optional environment overrides:
#   MYSQL_MCP_IMAGE        image tag to build and run   (default mysql-mcp-server:local)
#   MYSQL_MCP_NAME         ToolHive workload name       (default mysql)
#   MYSQL_MCP_CONFIG       host path to connections.toml (default <repo>/connections.toml)
#   MYSQL_MCP_SSH_DIR      host ~/.ssh to mount for ssh_tunnel (default ~/.ssh)
#   MYSQL_MCP_SKIP_BUILD   set to 1 to reuse an existing image
#   MYSQL_MCP_ROW_LIMIT, MYSQL_MCP_STMT_TIMEOUT_MS, MYSQL_MCP_ALLOW_WRITES
#                          forwarded to the server when set
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
image="${MYSQL_MCP_IMAGE:-mysql-mcp-server:local}"
name="${MYSQL_MCP_NAME:-mysql}"
config_file="${MYSQL_MCP_CONFIG:-$repo_dir/connections.toml}"
ssh_dir="${MYSQL_MCP_SSH_DIR:-$HOME/.ssh}"

if [[ ! -f "$config_file" ]]; then
  echo "Config file not found: $config_file (copy connections.example.toml first)" >&2
  exit 1
fi

if [[ "${MYSQL_MCP_SKIP_BUILD:-0}" != "1" ]]; then
  docker build --tag "$image" "$repo_dir"
fi

args=(
  --name "$name"
  --transport stdio
  --volume "$config_file:/config/connections.toml:ro"
)

# Mount ~/.ssh only when at least one connection uses an SSH tunnel.
if grep -Eq '^[[:space:]]*\[connections\.[^]]+\.ssh_tunnel\]' "$config_file" && [[ -d "$ssh_dir" ]]; then
  args+=(--volume "$ssh_dir:/home/mcp/.ssh:ro")
fi

# Forward only the settings that are explicitly set on the host.
for var in MYSQL_MCP_ROW_LIMIT MYSQL_MCP_STMT_TIMEOUT_MS MYSQL_MCP_ALLOW_WRITES; do
  if [[ -n "${!var:-}" ]]; then
    args+=(--env "$var=${!var}")
  fi
done

# Map each password_env variable to a ToolHive secret of the same name.
existing_secrets="$(thv secret list 2>/dev/null || true)"
while IFS= read -r var; do
  [[ -z "$var" ]] && continue
  if grep -qw -- "$var" <<<"$existing_secrets"; then
    args+=(--secret "$var,target=$var")
  else
    echo "Skipping $var: not in ToolHive secrets (run: thv secret set $var)" >&2
  fi
done < <(
  grep -E '^[[:space:]]*password_env[[:space:]]*=' "$config_file" |
    sed -E 's/^[^"]*"([^"]+)".*/\1/' |
    sort -u
)

thv run "${args[@]}" "$image"

echo "Started '$name'. Inspect with: thv list | thv logs $name"
