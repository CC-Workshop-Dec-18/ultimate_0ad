#!/usr/bin/env bash
# Start one pyrogenesis process for match instance %i (A, B, …).
# Command from SPEC section 3: pyrogenesis -rl-interface=127.0.0.1:PORT -mod=public
# Single dash. Never as root. Windowed (real display on the desktop).
set -euo pipefail
OPS_LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib.sh"
# Resolve via readlink so ~/.config/arena/bin symlinks work.
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "${BASH_SOURCE[0]}")"
  OPS_LIB="$(cd "$(dirname "$_src")/.." && pwd)/lib.sh"
fi
# shellcheck source=../lib.sh
source "$OPS_LIB"
arena_refuse_root
arena_load_env

MATCH="${1:-A}"
PORT="$(arena_rl_port "$MATCH")"
export ARENA_MATCH="$MATCH" ARENA_RL_PORT="$PORT"

if ! command -v "$PYROGENESIS" >/dev/null 2>&1 && [[ ! -x "$PYROGENESIS" ]]; then
  echo "arena-game@${MATCH}: pyrogenesis not found (PYROGENESIS=$PYROGENESIS)." >&2
  echo "Install it with ./ops/install-0ad.sh --write-env (extracts R28 to ~/.local/opt/0ad-r28)." >&2
  exit 127
fi

# Two engines (main + practice) share these folders; pyrogenesis aborts if another process creates
# one between its "exists?" check and its mkdir (EEXIST). Create them first.
_data="${XDG_DATA_HOME:-${HOME}/.local/share}/0ad"
mkdir -p "${_data}/replays/0.28.0" "${_data}/saves" "${_data}/logs" \
  "${XDG_STATE_HOME:-${HOME}/.local/state}/0ad/log" "${XDG_CACHE_HOME:-${HOME}/.cache}/0ad" "${XDG_CONFIG_HOME:-${HOME}/.config}/0ad/config"

# The practice (scrimmage) engine: headless, lower CPU priority, so it never slows the main game.
if [[ "${ARENA_SCRIMMAGE:-0}" == "1" && "$MATCH" == "${ARENA_SCRIMMAGE_MATCH:-B}" ]]; then
  arena_drop_display
  cd "$ARENA_ROOT"
  # shellcheck disable=SC2086
  exec nice -n "${ARENA_SCRIMMAGE_NICE:-10}" "$PYROGENESIS" -rl-interface=127.0.0.1:"$PORT" -mod=public ${ARENA_SCRIMMAGE_GAME_ARGS:--mod=user -autostart-nonvisual -autostart=scenarios/arcadia}
fi

# A headless engine (ARENA_HEADLESS=1, or -autostart-nonvisual in ARENA_GAME_ARGS: tests, soaks, rehearsals)
# must never reach the desktop: with DISPLAY/WAYLAND_DISPLAY set, pyrogenesis still opens a window there.
if arena_is_headless_engine; then
  arena_drop_display
  cd "$ARENA_ROOT"
  # shellcheck disable=SC2086
  exec "$PYROGENESIS" -rl-interface=127.0.0.1:"$PORT" -mod=public ${ARENA_GAME_ARGS}
fi

if ! arena_have_display; then
  echo "arena-game@${MATCH}: no display at DISPLAY=${DISPLAY:-unset}." >&2
  echo "0 A.D. must run windowed on the GPU desktop (SPEC section 1). Log in graphically." >&2
  exit 1
fi

cd "$ARENA_ROOT"
# shellcheck disable=SC2086
exec "$PYROGENESIS" -rl-interface=127.0.0.1:"$PORT" -mod=public ${ARENA_GAME_ARGS}
