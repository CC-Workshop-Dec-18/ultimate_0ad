# Arena database (WS6)

SQLite WAL (`arena.db`). Schema is SPEC §4.5–4.6. Migrations live in `db/migrations/*.sql`.

## Migrate

From the repo root (after `pip install -e .`, or with `PYTHONPATH=.`):

```
python3 -m arena db migrate
# or
make migrate
```

Default file is `<repo>/data/arena.db` (created on first use, git-ignored, never under /tmp). Override with `--db PATH` or `ARENA_DB`.

```
python3 -m arena db status
```

WAL, foreign keys, and a 5 s busy timeout are set on every connection.

## Export (Parquet)

```
python3 -m arena export --duckdb
# or
make export
```

Writes `export/<table>.parquet` (DuckDB `COPY`) and a JSONL fallback `export/<table>.jsonl`. DuckDB is optional:

```
pip install 'arena[duckdb]'
```

Without DuckDB, `--duckdb` still writes JSONL and exits nonzero unless you pass `--allow-missing-duckdb`. You can also run `db/export.sql` with the DuckDB CLI if the Python extra is not installed.

```
python3 -m arena export --duckdb --match A --out export/A
```

## Replays

Two artifacts per finished match:

1. **Engine replay** — runner POSTs `/reset?saveReplay` (query param; see `source/rlinterface/RLInterface.cpp`). 0 A.D. constructs `CGame(true)` and writes a replay directory (`commands.txt` + `metadata.json`, usually under `~/.local/share/0ad/replays/<version>/`). Copy that directory and record it:

   ```
   python3 -m arena replay ingest --match A --path ~/.local/share/0ad/replays/0.28.0/<stamp>
   ```

2. **Our snapshots** — runner inserts `snapshots` / `stats` every 10 s (per team plus spectator `team_id IS NULL`) and `events` as they happen.

Share-out reconstruction (no 0 A.D. required):

```
python3 -m arena replay reconstruct --match A --out timeline.json
```

The reconstruction test loads fixture snapshots into a temp DB and checks the timeline:

```
python3 -m pytest tests/test_reconstruct.py -q
```

## Vacuum

See [RETENTION.md](RETENTION.md). Hook: `db/vacuum.sh`.

## Match history (002_history.sql)

`arena history record --match A --round 1` derives, from an ended match's `stats`,
per-team `snapshots` and `events`, a per-team result row (`history_results`), a time
series (`history_series`: resources gathered per type, pop, army, buildings, kills,
losses, civic centres destroyed/lost) and key events (`history_events`: only in-game
`game`/`diplomacy`/`admin` rows, never bot/github/linear text). It is idempotent.

- `arena history seed-demo` writes a deterministic 8-team, 3-round fixture league.
- `arena history briefing --team sparta [--round N]` prints the stats-only round briefing JSON.
- `arena history reveal` sets the final-retro flag that unhides bot version hashes.
- Visibility lives in `arena/visibility.py`; briefings in `arena/briefing.py`.
