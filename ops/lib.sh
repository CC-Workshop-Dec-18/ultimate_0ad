# Shared helpers for Arena ops scripts. Source this file; do not execute it.

# Never run 0 A.D. or the stack as root (engine exits as root; SPEC section 1).
arena_refuse_root() {
  if [[ "$(id -u)" -eq 0 ]]; then
    echo "arena: refuse to run as root (0 A.D. exits; systemd units are --user)." >&2
    exit 1
  fi
}

arena_script_dir() {
  local src="${BASH_SOURCE[1]:-${BASH_SOURCE[0]}}"
  local dir
  dir="$(cd "$(dirname "$src")" && pwd)"
  if command -v readlink >/dev/null 2>&1; then
    local resolved
    resolved="$(readlink -f "$src" 2>/dev/null || true)"
    if [[ -n "$resolved" ]]; then
      dir="$(cd "$(dirname "$resolved")" && pwd)"
    fi
  fi
  printf '%s\n' "$dir"
}

# Repo root is the parent of ops/, even when wrappers are reached via ~/.config/arena/bin.
arena_repo_root() {
  if [[ -n "${ARENA_ROOT:-}" && -d "${ARENA_ROOT}" ]]; then
    printf '%s\n' "$ARENA_ROOT"
    return
  fi
  local here
  here="$(arena_script_dir)"
  case "$here" in
    */ops/bin) printf '%s\n' "$(cd "$here/../.." && pwd)" ;;
    */ops)     printf '%s\n' "$(cd "$here/.." && pwd)" ;;
    *)         printf '%s\n' "$(cd "$here/../.." && pwd)" ;;
  esac
}

arena_load_env() {
  local root
  root="$(arena_repo_root)"
  ARENA_ROOT="$root"
  export ARENA_ROOT

  # Desktop-local env (secrets). Repo ops/env is gitignored if someone copies it there.
  set -a
  if [[ -f "${HOME}/.config/arena/arena-root.env" ]]; then
    # shellcheck disable=SC1091
    source "${HOME}/.config/arena/arena-root.env"
  fi
  if [[ -f "${HOME}/.config/arena/env" ]]; then
    # shellcheck disable=SC1091
    source "${HOME}/.config/arena/env"
  fi
  if [[ -f "${root}/ops/env" ]]; then
    # shellcheck disable=SC1091
    source "${root}/ops/env"
  fi
  set +a

  ARENA_ROOT="$root"
  export ARENA_ROOT
  : "${ARENA_MATCHES:=A}"
  : "${ARENA_WEB_HOST:=127.0.0.1}"
  : "${ARENA_WEB_PORT:=8000}"
  : "${ARENA_TUNNEL_MODE:=tailscale}"
  : "${PYROGENESIS:=pyrogenesis}"
  : "${ARENA_GAME_ARGS:=}"
  : "${ARENA_BACKUP_KEEP:=36}"
  : "${ARENA_DB:=${ARENA_ROOT}/data/arena.db}"
  : "${ARENA_BACKUP_DIR:=${HOME}/.local/share/arena/backups}"
  export ARENA_MATCHES ARENA_WEB_HOST ARENA_WEB_PORT ARENA_TUNNEL_MODE
  export PYROGENESIS ARENA_GAME_ARGS ARENA_BACKUP_KEEP ARENA_DB ARENA_BACKUP_DIR
  : "${ARENA_ENGINE_HEADLESS:=1}"
  export ARENA_ENGINE_HEADLESS
  if [[ "$ARENA_ENGINE_HEADLESS" == "0" ]]; then
    export DISPLAY="${DISPLAY:-:0}"
  fi
  export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"
  arena_use_python
}

# The stack's interpreter (ops/bin/arena-python: the uv .venv, else the fallback) as ARENA_PYTHON, and
# first on PATH, so `python -m web` in ARENA_WEB_CMD / ARENA_RUNNER_CMD runs on it too.
arena_use_python() {
  : "${ARENA_PYTHON:=$("${ARENA_ROOT}/ops/bin/arena-python")}"
  export ARENA_PYTHON
  if [[ "$ARENA_PYTHON" == */* ]]; then
    PATH="$(dirname "$ARENA_PYTHON"):$PATH"
    export PATH
  fi
}

# Match instance "A" -> RL port 6000, "B" -> 6001, … (SPEC: ports 6000, 6001, …).
# Not a player cap: extra letters are extra matches, not extra factions.
# ARENA_RL_PORT_BASE moves the whole block (a soak or rehearsal on spare ports: base 6320 -> A=6320, B=6321).
arena_rl_port() {
  local id="${1:-A}"
  local letter="${id:0:1}"
  letter="${letter^^}"
  local ord
  ord="$(printf '%d' "'$letter")"
  echo $(( ${ARENA_RL_PORT_BASE:-6000} + ord - 65))
}

arena_units_dir() {
  printf '%s\n' "${HOME}/.config/systemd/user"
}

arena_config_dir() {
  printf '%s\n' "${HOME}/.config/arena"
}

# Engines run without a display unless ARENA_ENGINE_HEADLESS=0 (Mason, Dec 17: test engines that
# inherited DISPLAY/WAYLAND_DISPLAY flipped his screen in and out of fullscreen). An engine asked to
# run -autostart-nonvisual is headless even then: with a display set, pyrogenesis still opens a window.
arena_engine_is_headless() {
  [[ "${ARENA_ENGINE_HEADLESS:-1}" != "0" || " ${ARENA_GAME_ARGS:-} " == *" -autostart-nonvisual "* ]]
}

# Cut the engine off from the desktop: no X11/Wayland display, SDL's dummy video driver (verified on
# R28: the RL interface answers and no window appears; ARENA_SDL_VIDEODRIVER=offscreen if dummy fails).
arena_headless_env() {
  unset DISPLAY WAYLAND_DISPLAY XAUTHORITY
  export SDL_VIDEODRIVER="${ARENA_SDL_VIDEODRIVER:-dummy}" ARENA_ENGINE_HEADLESS=1
}

arena_have_display() {
  local d="${DISPLAY:-:0}"
  local n="${d#:}"
  n="${n%%.*}"
  [[ -S "/tmp/.X11-unix/X${n}" ]] || [[ -n "${WAYLAND_DISPLAY:-}" ]]
}

# Git must be HTTPS on library Wi-Fi (port 22 is often blocked). Warn, do not fail.
arena_warn_git_ssh() {
  local root url=""
  root="$(arena_repo_root)"
  if command -v git >/dev/null 2>&1 && [[ -d "$root/.git" ]]; then
    url="$(git -C "$root" remote get-url origin 2>/dev/null || true)"
  fi
  if [[ "$url" == git@* || "$url" == ssh://* ]]; then
    echo "arena: origin is SSH ($url)." >&2
    echo "arena: room network is git-over-HTTPS only. Switch with:" >&2
    echo "  git -C $root remote set-url origin https://github.com/CC-Workshop-Dec-18/ultimate_0ad.git" >&2
  fi
}

arena_systemctl() {
  # User bus needs XDG_RUNTIME_DIR; set a sane default for a logged-in desktop user.
  if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
    export XDG_RUNTIME_DIR="/run/user/$(id -u)"
  fi
  systemctl --user "$@"
}

arena_ensure_user_runtime() {
  if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
    export XDG_RUNTIME_DIR="/run/user/$(id -u)"
  fi
  if [[ ! -d "${XDG_RUNTIME_DIR}" ]]; then
    echo "arena: ${XDG_RUNTIME_DIR} missing. Log in graphically, or run: loginctl enable-linger $(id -un)" >&2
    return 1
  fi
}
