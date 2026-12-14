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

## Tournament data loop (migration 003)

Each game (headless league game or live demo) writes only to its own scratch `arena.db`. After it ends, one writer copies it into the main database and rebuilds the team-readable file:

```
python3 -m arena ingest --scratch path/to/game.db --job JOB --tournament ws --public data/arena_public.db
python3 -m arena public build --out data/arena_public.db      # rebuild only
```

- `matches.kind` is `headless` (the league) or `live` (the visual demo, never in standings); `tournament_id`, `job_id`, `pairing_id`, `ended_by` and `ingested_at` tag every game. Ingest is idempotent per match id and `job_id`, and refuses games that have not ended.
- `strategy_versions` maps an accepted bot's upload hash to a public `version_no` ("rome v4"; 0 is the starter).
- `arena_public.db` (tables `matches_public`, `team_results`, `team_series`, `version_summary`, `head_to_head`, `leaderboard`, `tournaments_public`, `meta`) holds ended-match stats only: no hashes, code, prompts, strategy text, events, orders, rejects or live matches. It is rebuilt and swapped in atomically.
- Standings (`arena/standings.py`, pure): headless games only; each team ranked on its current version; only games between both teams' current versions count, the first `standings_quota` (default 4) per pair; pair win rate shrunk toward 0.5 by `standings_shrink` (default 2) pseudo-games; score is the mean over rivals; teams below quota vs any rival are provisional and rank below complete teams. Queue volume and extra versions cannot raise a score. Tune with `league_state` keys.

## Team data endpoint (read-only SQL, CSV, Parquet)

`web/data.py` serves `arena_public.db` (`ARENA_PUBLIC_DB`, default `data/arena_public.db`). Any team, spectator or admin key works: `Authorization: Bearer <key>` or `?key=`.

- `POST /api/data/sql` `{"sql": "SELECT ..."}` and `GET /api/data/query?q=...&format=csv|json` (for spreadsheets: `=IMPORTDATA(url)`).
- `GET /api/data/schema`, `GET /api/data/revision` (changes after every ingested game), `GET /api/data/export/<table>.csv|.parquet` (Parquet needs `pip install 'arena[duckdb]'`, else 501).
- Browser SQL box: `/data/<key>`. Starter notebook: `notebooks/arena_starter.ipynb`.
- Guards (`arena/public_sql.py`): file opened `mode=ro` + `query_only`; authorizer allows SELECT only (no ATTACH, PRAGMA, writes, `sqlite_*` tables, `load_extension`, `readfile`, `zeroblob`); 4,000-character SQL, 100 kB values, 50,000 rows, 3 s timeout; 30 queries per minute per key and one query at a time per key.
