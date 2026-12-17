# Arena DB retention: keep everything

**Policy (Mason, Dec 2026): keep every historical game forever, for analysis.** Nothing deletes match data automatically.

SQLite WAL file: `arena.db` (plus `arena.db-wal` / `arena.db-shm` while connections are open). A finished 8-team match is a few
thousand rows, so keeping everything costs little disk.

## Rules

- **Never run `--apply-retention` on the workshop DB.** It deletes ended matches older than 90 days and `orders_log` older
  than 7 days (`arena/db.py` `apply_retention`). `db/vacuum.sh` refuses the flag unless `ARENA_ALLOW_RETENTION=yes`
  is set. Use that only on a scratch or CI copy. Calling `python3 -m arena db vacuum --apply-retention` directly
  bypasses that guard, so don't.
- Nothing schedules retention. There is no cron or timer for it.
- `arena_public.db` (what teams query) is rebuilt from scratch from **every** ended match in `arena.db`
  (`arena/public_db.py` → `history_db.load_ended_records`), so it keeps the full history as long as `arena.db` does.

## Permanent per-match archive

`./ops/archive.sh` copies each ended match, once, to
`~/.local/share/arena/archive/<YYYY-MM-DD>/<match_id>/` (`ARENA_ARCHIVE_DIR` moves it):

| File | What |
|---|---|
| `arena.db` | consistent SQLite backup (backup API, WAL-safe) of the whole DB taken right after the match ended |
| `replay/` | the engine replay folder (`commands.txt`, `metadata.json`), from `ARENA_REPLAY_INDEX` or `matches.engine_replay_path` |
| `manifest.json` | match id, round, teams, bot version hashes, winner, start and end times, sha256 of every file |

- It runs on every `arena-backup` timer tick (every 5 min) and archives every ended match not yet archived. It never deletes
  or overwrites anything.
- A later match that reuses an id (for example `R1-M1` after a restart) has a different start time. It gets its own folder
  (`<match_id>-<HHMMSS>`), so the earlier copy survives even though `arena.db` itself replaced those rows.
- `./ops/archive.sh --list` shows what is archived. `./ops/archive.sh --verify` re-hashes every file against its
  manifest and exits 1 on any mismatch.

The rolling `arena-backup` snapshots (`~/.local/share/arena/backups/`, newest `ARENA_BACKUP_KEEP` = 36) are for crash
recovery only. The archive is the permanent record.

## Vacuum (safe; deletes nothing)

```
make vacuum            # = sh db/vacuum.sh: WAL checkpoint + VACUUM + ANALYZE
```

Don't vacuum while a match is running. WAL is the point during a match.
