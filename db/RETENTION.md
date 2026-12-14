# Arena DB retention

SQLite WAL file: `arena.db` (plus `arena.db-wal` / `arena.db-shm` while connections are open).

The workshop match is ~52 minutes. Snapshots and stats are written every 10 s, so a finished 8-faction match is small (a few thousand rows). Retention exists so rehearsal and CI matches do not grow forever on the desktop.

## What to keep

| Data | After match end | Why |
|---|---|---|
| `matches`, `teams`, `members` | 90 days | Share-out roster |
| `events`, `snapshots`, `stats` | 90 days | Reconstruct the timeline (SPEC §8.7) |
| `bot_versions`, `prs`, `issues` | 90 days | How the bots changed during the war |
| `orders_log` | **7 days** | Sampled debug data; largest table |
| Engine replay dir (`matches.engine_replay_path`) | 90 days | Rewatch in 0 A.D. |
| Running / lobby matches | **never delete** | |

Never delete rows for `status IN ('lobby', 'running')`.

## Nightly vacuum

`db/vacuum.sh` checkpoints WAL, optionally applies the deletes above, then `VACUUM` + `ANALYZE`.

```
# systemd user timer or cron on the desktop (03:15 local)
15 3 * * * /home/mason/arena/db/vacuum.sh --apply-retention
```

Without `--apply-retention` the script only checkpoints and vacuums (safe on a match night). During the workshop run **do not** vacuum; WAL is the point. Backup `arena.db` every 5 minutes while a match is running (WS10).

## Manual

```
make vacuum
# or
python3 -m arena db vacuum --db arena.db --apply-retention
```
