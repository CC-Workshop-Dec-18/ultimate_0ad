"""Export arena.db tables to JSONL and (optionally) Parquet via DuckDB."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from arena.db import SCHEMA_TABLES

_MATCH_WHERE = {
    "matches": "id = ?",
    "teams": "match_id = ?",
    "events": "match = ?",
    "snapshots": "match_id = ?",
    "stats": "match_id = ?",
    "orders_log": "match_id = ?",
    "members": "team_id IN (SELECT id FROM {q}teams WHERE match_id = ?)",
    "bot_versions": "team_id IN (SELECT id FROM {q}teams WHERE match_id = ?)",
    "prs": "team_id IN (SELECT id FROM {q}teams WHERE match_id = ?)",
    "history_results": "match_id = ?",
    "history_series": "match_id = ?",
    "history_events": "match_id = ?",
    "strategy_versions": "team_slug IN (SELECT slug FROM {q}teams WHERE match_id = ?)",
    "tournaments": "id IN (SELECT tournament_id FROM {q}matches WHERE id = ?)",
    "tournament_rounds": "tournament_id IN (SELECT tournament_id FROM {q}matches WHERE id = ?)",
    "issues": "team_id IN (SELECT id FROM {q}teams WHERE match_id = ?)",
}


def _row_json(row: sqlite3.Row) -> str:
    out = {}
    for key in row.keys():
        val = row[key]
        out[key] = val
    return json.dumps(out, ensure_ascii=False, default=str)


def export_jsonl(
    conn: sqlite3.Connection,
    out_dir: Path,
    *,
    match_id: str | None = None,
) -> dict[str, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for table in SCHEMA_TABLES:
        sql = f"SELECT * FROM {table}"
        params: tuple = ()
        if match_id:
            sql += f" WHERE {_MATCH_WHERE[table].format(q='')}"
            params = (match_id,)
        rows = conn.execute(sql, params).fetchall()
        path = out_dir / f"{table}.jsonl"
        with path.open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(_row_json(row))
                fh.write("\n")
        counts[table] = len(rows)
    return counts


def _duckdb_connect():
    try:
        import duckdb
    except ImportError as exc:
        raise RuntimeError(
            "duckdb is not installed; pip install 'arena[duckdb]' "
            "or use db/export.sql with the DuckDB CLI"
        ) from exc
    con = duckdb.connect()
    try:
        con.execute("LOAD sqlite")
    except Exception:
        con.execute("INSTALL sqlite")
        con.execute("LOAD sqlite")
    return con


def export_parquet(
    db_path: Path,
    out_dir: Path,
    *,
    match_id: str | None = None,
) -> dict[str, Path]:
    """Write one Parquet file per table using DuckDB COPY."""
    out_dir.mkdir(parents=True, exist_ok=True)
    con = _duckdb_connect()
    # DuckDB >= 1.5 no longer accepts a `?` parameter for the ATTACH path, so
    # inline an escaped literal (older DuckDB accepts this form too).
    con.execute(f"ATTACH '{_sql_literal(str(db_path))}' AS arena (TYPE SQLITE)")
    written: dict[str, Path] = {}
    for table in SCHEMA_TABLES:
        dest = out_dir / f"{table}.parquet"
        sql = f"SELECT * FROM arena.{table}"
        if match_id:
            sql += f" WHERE {_MATCH_WHERE[table].format(q='arena.')}"
            # DuckDB COPY does not take bound params in the inner SELECT reliably
            # across versions; the match id is a constrained token.
            if not _safe_ident(match_id):
                raise ValueError(f"unsafe match id for parquet export: {match_id!r}")
            sql = sql.replace("?", f"'{match_id}'")
        con.execute(f"COPY ({sql}) TO ? (FORMAT PARQUET)", [str(dest)])
        written[table] = dest
    return written


def _safe_ident(value: str) -> bool:
    return bool(value) and all(ch.isalnum() or ch in "-_." for ch in value)


def _sql_literal(value: str) -> str:
    return value.replace("'", "''")
