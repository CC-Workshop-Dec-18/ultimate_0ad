#!/usr/bin/env bash
# Show unit state, tunnel, last backup, and room-network hints. Never prints secret values.
set +e
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
OPS_DIR="$(cd "$(dirname "$_src")" && pwd)"
# shellcheck source=lib.sh
source "${OPS_DIR}/lib.sh"
arena_refuse_root
arena_load_env
arena_ensure_user_runtime 2>/dev/null

ok() { printf '  %-12s %s\n' "$1" "$2"; }

echo "Arena status  repo=$ARENA_ROOT"
echo "  user=$(id -un)  display=${DISPLAY:-unset}  tunnel=${ARENA_TUNNEL_MODE}"
if arena_have_display; then
  ok display "ok (${DISPLAY})"
else
  ok display "MISSING — game units need the GPU session"
fi

echo
echo "units:"
units=(arena-web.service arena-sync.service arena-tunnel.service arena-backup.timer)
# shellcheck disable=SC2086
for m in ${ARENA_MATCHES}; do
  units+=("arena-game@${m}.service" "arena-runner@${m}.service")
done
for u in "${units[@]}"; do
  state="$(arena_systemctl is-active "$u" 2>/dev/null || echo unknown)"
  enabled="$(arena_systemctl is-enabled "$u" 2>/dev/null || echo n/a)"
  printf '  %-28s %-12s %s\n' "$u" "$state" "$enabled"
done

echo
echo "web:"
if command -v curl >/dev/null 2>&1; then
  code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 2 "http://${ARENA_WEB_HOST}:${ARENA_WEB_PORT}/" 2>/dev/null || echo down)"
  ok "http://${ARENA_WEB_HOST}:${ARENA_WEB_PORT}/" "$code"
else
  ok curl "not installed; skip local health check"
fi

echo
echo "tunnel:"
if command -v tailscale >/dev/null 2>&1; then
  tailscale status --json >/dev/null 2>&1
  ts_self="$(tailscale status --self 2>/dev/null | head -n 2 | tr '\n' ' ')"
  ok tailscale "${ts_self:-unknown}"
  echo "  serve:"
  tailscale serve status 2>/dev/null | sed 's/^/    /' || echo "    (no serve status)"
else
  ok tailscale "not on PATH (desktop install still needed)"
fi
if [[ "${ARENA_TUNNEL_MODE}" == "cloudflare" ]]; then
  if [[ -f "${HOME}/.config/arena/cloudflare-approved" ]]; then
    ok cloudflare "approval file present (still workshop-only)"
  else
    ok cloudflare "BLOCKED — no Mason approval file"
  fi
fi

echo
echo "database:"
if [[ -f "$ARENA_DB" ]]; then
  ok db "$ARENA_DB ($(du -h "$ARENA_DB" | awk '{print $1}'))"
else
  ok db "not created yet ($ARENA_DB)"
fi
if [[ -d "$ARENA_BACKUP_DIR" ]]; then
  last="$(ls -1t "$ARENA_BACKUP_DIR"/arena-*.db 2>/dev/null | head -n 1 || true)"
  count="$(ls -1 "$ARENA_BACKUP_DIR"/arena-*.db 2>/dev/null | wc -l | tr -d ' ')"
  ok backups "${count} files in $ARENA_BACKUP_DIR"
  [[ -n "$last" ]] && ok last "$last"
else
  ok backups "dir not created ($ARENA_BACKUP_DIR)"
fi

echo
echo "git:"
if command -v git >/dev/null 2>&1 && [[ -d "$ARENA_ROOT/.git" ]]; then
  url="$(git -C "$ARENA_ROOT" remote get-url origin 2>/dev/null || echo none)"
  ok origin "$url"
  case "$url" in
    https://*) ok transport "HTTPS (room checklist ok)" ;;
    git@*|ssh://*) ok transport "SSH — switch to HTTPS for library Wi-Fi (ops/NETWORK.md)" ;;
    *) ok transport "unknown" ;;
  esac
fi

echo
echo "logs: journalctl --user -u arena-web -u arena-sync -u arena-tunnel -u 'arena-game@*' -u 'arena-runner@*' -u arena-backup -n 50"
echo "room network: ops/NETWORK.md"
exit 0
