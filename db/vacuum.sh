#!/bin/sh
# Checkpoint WAL, VACUUM and ANALYZE arena.db. Policy: keep every game forever (db/RETENTION.md).
# --apply-retention DELETES ended matches; it is refused unless ARENA_ALLOW_RETENTION=yes.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
for arg in "$@"; do
  if [ "$arg" = "--apply-retention" ] && [ "${ARENA_ALLOW_RETENTION:-}" != "yes" ]; then
    echo "vacuum.sh: refusing --apply-retention: it deletes historical games, and the policy is to keep everything." >&2
    echo "vacuum.sh: see db/RETENTION.md. Only on a scratch DB: ARENA_ALLOW_RETENTION=yes $0 $*" >&2
    exit 2
  fi
done
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
DB="${ARENA_DB:-$ROOT/data/arena.db}"
exec python3 -m arena db vacuum --db "$DB" "$@"
