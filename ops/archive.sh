#!/usr/bin/env bash
# Permanent per-match archive (keep every game forever). See db/RETENTION.md.
# Usage: ./ops/archive.sh            archive every ended match not archived yet (idempotent, never deletes)
#        ./ops/archive.sh --list     show archived matches
#        ./ops/archive.sh --verify   re-hash every archived file against its manifest (exit 1 on a mismatch)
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
: "${ARENA_ARCHIVE_DIR:=${HOME}/.local/share/arena/archive}"
: "${ARENA_REPLAY_INDEX:=${ARENA_ROOT}/data/replays/index.json}"
export ARENA_ARCHIVE_DIR ARENA_REPLAY_INDEX
umask 077
exec python3 "${OPS_DIR}/archive.py" "$@"
