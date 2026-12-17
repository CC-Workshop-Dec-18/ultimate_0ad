#!/usr/bin/env bash
# One command after a graphical login: install user units and start the Arena stack.
# Usage: ./ops/up.sh [--web-only] [--dry-run]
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
arena_warn_git_ssh

WEB_ONLY=0
DRY=0
for arg in "$@"; do
  case "$arg" in
    --web-only) WEB_ONLY=1 ;;
    --dry-run)  DRY=1 ;;
    -h|--help)
      sed -n '2,3p' "$0"
      echo "Starts systemd --user units from ops/systemd/. See ops/README.md."
      exit 0
      ;;
    *)
      echo "usage: $0 [--web-only] [--dry-run]" >&2
      exit 2
      ;;
  esac
done

CFG="$(arena_config_dir)"
UNIT_DST="$(arena_units_dir)"
REPO="$ARENA_ROOT"

# The GitHub/Linear poller is optional; with no command, arena-sync would fail every 5 s.
BASE_UNITS="arena-web.service arena-tunnel.service arena-backup.timer"
if [[ -n "${ARENA_SYNC_CMD:-}" ]]; then
  BASE_UNITS="arena-web.service arena-sync.service arena-tunnel.service arena-backup.timer"
fi
# The team watcher (prompt tournament) only when the team engineers are in use.
if [[ "${ARENA_TEAM_WATCHER:-0}" == "1" ]]; then
  BASE_UNITS="${BASE_UNITS} arena-team-watcher.timer"
fi

install_units() {
  mkdir -p "$CFG" "$UNIT_DST" "${HOME}/.local/share/arena/backups"
  chmod 700 "$CFG"

  printf 'ARENA_ROOT=%s\n' "$REPO" > "${CFG}/arena-root.env"
  chmod 600 "${CFG}/arena-root.env"

  if [[ ! -f "${CFG}/env" ]]; then
    cp "${OPS_DIR}/env.example" "${CFG}/env"
    chmod 600 "${CFG}/env"
    echo "arena: wrote ${CFG}/env from env.example (edit commands and tokens there)."
  fi

  ln -sfn "${OPS_DIR}/bin" "${CFG}/bin"

  local f
  for f in "${OPS_DIR}/systemd/"*; do
    [[ -f "$f" ]] || continue
    install -m 644 "$f" "${UNIT_DST}/$(basename "$f")"
  done
}

start_stack() {
  arena_ensure_user_runtime
  arena_systemctl daemon-reload
  # shellcheck disable=SC2086
  arena_systemctl start ${BASE_UNITS}
  [[ -n "${ARENA_SYNC_CMD:-}" ]] || echo "arena: ARENA_SYNC_CMD empty; not starting arena-sync (optional)."

  if [[ "$WEB_ONLY" -eq 1 ]]; then
    echo "arena: --web-only; skipping game and runner."
    return
  fi

  if ! arena_engine_is_headless && ! arena_have_display; then
    echo "arena: no graphical display at DISPLAY=${DISPLAY:-unset}." >&2
    echo "arena: starting web/sync/tunnel/backup only. Re-run without --web-only on the desktop." >&2
    echo "arena: or export DISPLAY=:0 after the GPU session is up." >&2
    return
  fi

  local m
  # shellcheck disable=SC2086
  for m in ${ARENA_MATCHES}; do
    echo "arena: starting match ${m} (rl-interface 127.0.0.1:$(arena_rl_port "$m"))"
    arena_systemctl start "arena-game@${m}.service" "arena-runner@${m}.service"
  done
  # Practice lane: a second, headless engine; the main runner drives it (no runner unit of its own).
  if [[ "${ARENA_SCRIMMAGE:-0}" == "1" ]]; then
    echo "arena: starting practice engine ${ARENA_SCRIMMAGE_MATCH:-B} (headless, nice ${ARENA_SCRIMMAGE_NICE:-10}, rl-interface 127.0.0.1:$(arena_rl_port "${ARENA_SCRIMMAGE_MATCH:-B}"))"
    arena_systemctl start "arena-game@${ARENA_SCRIMMAGE_MATCH:-B}.service"
  fi
}

echo "arena: repo $REPO"
echo "arena: matches ${ARENA_MATCHES}  tunnel ${ARENA_TUNNEL_MODE}  web ${ARENA_WEB_HOST}:${ARENA_WEB_PORT}"

if [[ "$DRY" -eq 1 ]]; then
  echo "arena: dry-run; would install units to ${UNIT_DST} and start:"
  echo "  ${BASE_UNITS}"
  if [[ "$WEB_ONLY" -eq 0 ]]; then
    local_matches=""
    # shellcheck disable=SC2086
    for m in ${ARENA_MATCHES}; do
      local_matches+=" arena-game@${m}.service arena-runner@${m}.service"
    done
    [[ "${ARENA_SCRIMMAGE:-0}" == "1" ]] && local_matches+=" arena-game@${ARENA_SCRIMMAGE_MATCH:-B}.service (practice lane)"
    echo "  ${local_matches# }"
  fi
  exit 0
fi

install_units
start_stack
echo "arena: up. Check with: ${OPS_DIR}/status.sh"
echo "arena: logs: journalctl --user -u arena-web -u 'arena-game@*' -f"
echo "arena: Tailscale URL after serve is healthy: https://<desktop>.<tailnet>.ts.net"
