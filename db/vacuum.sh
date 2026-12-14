#!/bin/sh
# Nightly vacuum hook. Cron example is in RETENTION.md.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
DB="${ARENA_DB:-$ROOT/data/arena.db}"
exec python3 -m arena db vacuum --db "$DB" "$@"
