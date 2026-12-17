#!/usr/bin/env bash
# One pass of the team watcher (tools/team_watcher.py --once): prompts -> team engineers -> checked
# uploads. Started every minute by arena-team-watcher.timer; a pass that is still running makes the
# next one exit at once (lock file). Plain cron does the same:
#   * * * * * cd <repo> && python tools/team_watcher.py --once
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
# shellcheck source=../lib.sh
source "$(cd "$(dirname "$_src")/.." && pwd)/lib.sh"
arena_refuse_root
arena_load_env
# Never a window, whatever the team sessions start.
unset DISPLAY WAYLAND_DISPLAY
export SDL_VIDEODRIVER=dummy

cd "$ARENA_ROOT"
exec "${ARENA_PYTHON:-python3}" tools/team_watcher.py --once
