-- DuckDB CLI fallback when the Python duckdb extra is not installed.
-- Usage (repo root, after mkdir -p export):
--   duckdb -c "INSTALL sqlite; LOAD sqlite; ATTACH 'arena.db' AS arena (TYPE SQLITE); .read db/export.sql"

COPY (SELECT * FROM arena.matches) TO 'export/matches.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.teams) TO 'export/teams.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.members) TO 'export/members.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.bot_versions) TO 'export/bot_versions.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.events) TO 'export/events.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.snapshots) TO 'export/snapshots.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.stats) TO 'export/stats.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.orders_log) TO 'export/orders_log.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.prs) TO 'export/prs.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.issues) TO 'export/issues.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.history_results) TO 'export/history_results.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.history_series) TO 'export/history_series.parquet' (FORMAT PARQUET);
COPY (SELECT * FROM arena.history_events) TO 'export/history_events.parquet' (FORMAT PARQUET);
