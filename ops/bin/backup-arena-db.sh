#!/usr/bin/env bash
# WAL-safe snapshot of arena.db. Intended every 5 minutes while a match is up.
# Also runs ops/archive.sh: the permanent per-match archive (keep every game forever).
# Skip if no match is running and the DB has no matches.status='running' row.
set -euo pipefail
_src="${BASH_SOURCE[0]}"
if command -v readlink >/dev/null 2>&1; then
  _src="$(readlink -f "$_src")"
fi
# shellcheck source=../lib.sh
source "$(cd "$(dirname "$_src")/.." && pwd)/lib.sh"
arena_refuse_root
arena_load_env

FORCE="${ARENA_BACKUP_FORCE:-0}"
if [[ "${1:-}" == "--force" ]]; then
  FORCE=1
fi

match_units_active() {
  local out
  out="$(arena_systemctl list-units 'arena-game@*.service' --state=active --no-legend 2>/dev/null || true)"
  [[ -n "${out// }" ]]
}

db_reports_running() {
  [[ -f "$ARENA_DB" ]] || return 1
  command -v sqlite3 >/dev/null 2>&1 || return 1
  local n
  n="$(sqlite3 -batch -noheader "$ARENA_DB" \
    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='matches';" 2>/dev/null || echo 0)"
  [[ "${n// /}" == "1" ]] || return 1
  n="$(sqlite3 -batch -noheader "$ARENA_DB" \
    "SELECT COUNT(*) FROM matches WHERE status='running';" 2>/dev/null || echo 0)"
  [[ "${n// /}" != "0" && "${n// /}" != "" ]]
}

# Permanent archive first, on every tick: every ended match not archived yet (never deletes).
# Runs even when no match is running, because that is exactly when a match has just ended.
if ! "$(cd "$(dirname "$_src")/.." && pwd)/archive.sh" --quiet; then
  echo "arena-backup: archive step failed (snapshot continues); run ./ops/archive.sh by hand" >&2
fi

if [[ "$FORCE" != "1" ]]; then
  if ! match_units_active && ! db_reports_running; then
    echo "arena-backup: no match running; skip (set ARENA_BACKUP_FORCE=1 or pass --force)."
    exit 0
  fi
fi

if [[ ! -f "$ARENA_DB" ]]; then
  echo "arena-backup: $ARENA_DB does not exist yet; skip."
  exit 0
fi

if ! command -v sqlite3 >/dev/null 2>&1; then
  echo "arena-backup: sqlite3 is required for a WAL-safe .backup" >&2
  exit 127
fi

mkdir -p "$ARENA_BACKUP_DIR"
chmod 700 "$ARENA_BACKUP_DIR" 2>/dev/null || true
umask 077

stamp="$(date -u +%Y%m%d-%H%M%S)"
dest="${ARENA_BACKUP_DIR}/arena-${stamp}.db"
tmp="${dest}.tmp"

# .backup copies through the SQLite backup API (safe with WAL).
if ! sqlite3 -batch "$ARENA_DB" ".timeout 10000" ".backup '${tmp}'"; then
  echo "arena-backup: sqlite3 .backup failed" >&2
  rm -f "$tmp"
  exit 1
fi
mv -f "$tmp" "$dest"
echo "arena-backup: wrote $dest"

# Keep the newest ARENA_BACKUP_KEEP rolling snapshots. Only arena-*.db in ARENA_BACKUP_DIR;
# the permanent archive (ARENA_ARCHIVE_DIR) is never pruned.
keep="${ARENA_BACKUP_KEEP:-36}"
# shellcheck disable=SC2012
mapfile -t old < <(ls -1t "$ARENA_BACKUP_DIR"/arena-*.db 2>/dev/null | tail -n +"$((keep + 1))" || true)
if [[ "${#old[@]}" -gt 0 ]]; then
  rm -f "${old[@]}"
fi
