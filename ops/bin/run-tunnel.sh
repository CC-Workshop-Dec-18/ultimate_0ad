#!/usr/bin/env bash
# Dev: tailscale serve --bg 8000  (tailnet only; SPEC WS10).
# Prod: cloudflared named tunnel "arena-workshop" (arena.gameplan-science.com -> web :8000),
# workshop-only, gated on Mason's approval file. Never the default.
# cloudflared is ALWAYS started with an explicit --config: the default
# ~/.cloudflared/config.yml belongs to a different tunnel (app.gameplan-science.com).
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
# shellcheck source=../lib.sh
source "$(cd "$(dirname "$_src")/.." && pwd)/lib.sh"
arena_refuse_root
arena_load_env

MODE="${ARENA_TUNNEL_MODE:-tailscale}"
PORT="${ARENA_WEB_PORT:-8000}"
APPROVAL="${HOME}/.config/arena/cloudflare-approved"
# arena-tunnel.service is a oneshot, so cloudflared runs in its own transient
# user unit (Restart=always) instead of blocking `systemctl start`.
CF_UNIT="${ARENA_CF_UNIT:-arena-cloudflared}"
CF_CONFIG="${ARENA_CLOUDFLARED_CONFIG:-${HOME}/.config/arena/cloudflared.yml}"

stop_tunnel() {
  case "$MODE" in
    tailscale)
      if command -v tailscale >/dev/null 2>&1; then
        # Turn off the HTTPS handler this unit created; do not `serve reset`
        # (that would wipe any other Serve config on the machine).
        tailscale serve --https=443 off 2>/dev/null || tailscale serve "${PORT}" off 2>/dev/null || true
      fi
      ;;
    cloudflare)
      arena_systemctl stop "${CF_UNIT}.service" 2>/dev/null || true
      arena_systemctl reset-failed "${CF_UNIT}.service" 2>/dev/null || true
      ;;
  esac
}

if [[ "${1:-}" == "stop" ]]; then
  stop_tunnel
  exit 0
fi

case "$MODE" in
  tailscale)
    if ! command -v tailscale >/dev/null 2>&1; then
      echo "arena-tunnel: tailscale not on PATH. Install Tailscale on the desktop and join Mason's tailnet." >&2
      exit 127
    fi
    # Background persist: survives reboot until explicitly turned off (down.sh).
    exec tailscale serve --bg "${PORT}"
    ;;
  cloudflare)
    if [[ ! -f "$APPROVAL" ]]; then
      echo "arena-tunnel: Cloudflare is workshop-only and gated on Mason's approval." >&2
      echo "Do not create a public tunnel. To enable after approval, Mason writes:" >&2
      echo "  $APPROVAL" >&2
      echo "See ops/cloudflare/README.md. Dev path is Tailscale: ARENA_TUNNEL_MODE=tailscale" >&2
      exit 1
    fi
    if ! grep -q '^ARENA_CLOUDFLARE_APPROVED=yes$' "$APPROVAL"; then
      echo "arena-tunnel: $APPROVAL exists but does not contain ARENA_CLOUDFLARE_APPROVED=yes" >&2
      exit 1
    fi
    if ! command -v cloudflared >/dev/null 2>&1; then
      echo "arena-tunnel: cloudflared not on PATH (install only after Mason approves)." >&2
      exit 127
    fi
    cfg="$CF_CONFIG"
    if [[ ! -f "$cfg" ]]; then
      echo "arena-tunnel: missing $cfg" >&2
      echo "  install -D -m 600 ops/cloudflare/arena-workshop.yml.example $cfg" >&2
      exit 1
    fi
    if [[ "$(readlink -f "$cfg")" == "$(readlink -f "${HOME}/.cloudflared/config.yml" 2>/dev/null || echo /nonexistent)" ]]; then
      echo "arena-tunnel: refusing ~/.cloudflared/config.yml (that is a different tunnel). Use ~/.config/arena/cloudflared.yml." >&2
      exit 1
    fi
    if [[ -n "$(find "$cfg" -perm /077 2>/dev/null)" ]]; then
      echo "arena-tunnel: $cfg must be mode 600 (chmod 600 \"$cfg\")." >&2
      exit 1
    fi
    if ! grep -Eq '^[[:space:]]*-?[[:space:]]*service:[[:space:]]*http_status:404' "$cfg"; then
      echo "arena-tunnel: $cfg has no http_status:404 catch-all; refusing to expose other services." >&2
      exit 1
    fi
    cloudflared tunnel --config "$cfg" ingress validate >/dev/null
    arena_ensure_user_runtime
    if arena_systemctl is-active --quiet "${CF_UNIT}.service"; then
      echo "arena-tunnel: ${CF_UNIT}.service already running"
      exit 0
    fi
    arena_systemctl reset-failed "${CF_UNIT}.service" 2>/dev/null || true
    # Explicit --config: ~/.cloudflared/config.yml belongs to another tunnel.
    systemd-run --user --unit="$CF_UNIT" --description="Arena Cloudflare tunnel" \
      --property=Restart=always --property=RestartSec=5 \
      "$(command -v cloudflared)" tunnel --no-autoupdate --config "$cfg" run
    echo "arena-tunnel: started ${CF_UNIT}.service (logs: journalctl --user -u ${CF_UNIT} -f)"
    ;;
  *)
    echo "arena-tunnel: unknown ARENA_TUNNEL_MODE=$MODE (use tailscale or cloudflare)." >&2
    exit 1
    ;;
esac
