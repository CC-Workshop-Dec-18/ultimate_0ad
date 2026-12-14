#!/usr/bin/env bash
# Step one match, run bots, write the DB. WS2 owns the real entrypoint.
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
# shellcheck source=../lib.sh
source "$(cd "$(dirname "$_src")/.." && pwd)/lib.sh"
arena_refuse_root
arena_load_env

MATCH="${1:-A}"
PORT="$(arena_rl_port "$MATCH")"
export ARENA_MATCH="$MATCH" ARENA_RL_PORT="$PORT"

wait_for_rl() {
  local i
  for i in $(seq 1 60); do
    if bash -c "echo >/dev/tcp/127.0.0.1/${PORT}" 2>/dev/null; then
      return 0
    fi
    sleep 1
  done
  echo "arena-runner@${MATCH}: timed out waiting for 127.0.0.1:${PORT}" >&2
  return 1
}

if [[ -z "${ARENA_RUNNER_CMD:-}" ]]; then
  echo "arena-runner@${MATCH}: ARENA_RUNNER_CMD is empty." >&2
  echo "WS0/WS2 define the runner entrypoint. Set it in ~/.config/arena/env (see ops/env.example)." >&2
  exit 1
fi

wait_for_rl
cd "$ARENA_ROOT"
cmd="${ARENA_RUNNER_CMD//\{match\}/${MATCH}}"
cmd="${cmd//\{port\}/${PORT}}"
# shellcheck disable=SC2086
exec $cmd
