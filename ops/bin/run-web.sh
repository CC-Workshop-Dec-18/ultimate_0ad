#!/usr/bin/env bash
# FastAPI web: team pages, spectator, API. Bind loopback only; Tailscale Serve is ingress.
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
# shellcheck source=../lib.sh
source "$(cd "$(dirname "$_src")/.." && pwd)/lib.sh"
arena_refuse_root
arena_load_env

if [[ -z "${ARENA_WEB_CMD:-}" ]]; then
  echo "arena-web: ARENA_WEB_CMD is empty." >&2
  echo "WS0/WS5 define the web entrypoint. Set it in ~/.config/arena/env (see ops/env.example)." >&2
  echo "Expected listen: ${ARENA_WEB_HOST}:${ARENA_WEB_PORT} (loopback)." >&2
  exit 1
fi

cd "$ARENA_ROOT"
# shellcheck disable=SC2086
exec $ARENA_WEB_CMD
