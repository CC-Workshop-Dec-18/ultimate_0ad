#!/usr/bin/env bash
# Stop the Arena user units. Does not uninstall unit files (re-run up.sh to start again).
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
OPS_DIR="$(cd "$(dirname "$_src")" && pwd)"
# shellcheck source=lib.sh
source "${OPS_DIR}/lib.sh"
arena_refuse_root
arena_load_env
arena_ensure_user_runtime || true

# Stop template instances first, then the rest of the target.
instances="$(arena_systemctl list-units 'arena-game@*.service' 'arena-runner@*.service' --all --no-legend 2>/dev/null | awk '{print $1}' || true)"
if [[ -n "$instances" ]]; then
  # shellcheck disable=SC2086
  arena_systemctl stop $instances || true
fi

arena_systemctl stop arena.target arena-backup.timer arena-backup.service \
  arena-tunnel.service arena-sync.service arena-web.service 2>/dev/null || true

echo "arena: down. Tailscale Serve HTTPS handler is off; journal logs are kept."
echo "arena: last backup dir: ${ARENA_BACKUP_DIR}"
