#!/usr/bin/env bash
# Poll GitHub (~10s) and Linear (~15s). Outbound only; no inbound webhooks (SPEC WS7/WS10).
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
# shellcheck source=../lib.sh
source "$(cd "$(dirname "$_src")/.." && pwd)/lib.sh"
arena_refuse_root
arena_load_env

if [[ -z "${ARENA_SYNC_CMD:-}" ]]; then
  echo "arena-sync: ARENA_SYNC_CMD is empty." >&2
  echo "WS7 defines the poller. Set ARENA_SYNC_CMD in ~/.config/arena/env (see ops/env.example)." >&2
  exit 1
fi

cd "$ARENA_ROOT"
# shellcheck disable=SC2086
exec $ARENA_SYNC_CMD
