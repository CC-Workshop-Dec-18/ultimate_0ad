"""CSV and Parquet exports of the public tables. Parquet needs the optional `duckdb` extra."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from arena.public_db import ALL_PUBLIC_TABLES
from arena.public_sql import QueryLimits, open_readonly, run_query, to_csv

_DUCK_TYPES = {"INTEGER": "BIGINT", "REAL": "DOUBLE", "TEXT": "VARCHAR"}


def is_public_table(name: str) -> bool:
    """True only for the allow-listed public table names."""
    return name in ALL_PUBLIC_TABLES


def table_csv(public_db: str | Path, table: str) -> str:
    """One public table as CSV (up to a million rows). ``KeyError`` for other tables."""
    if not is_public_table(table):
        raise KeyError(table)
    return to_csv(run_query(public_db, f"SELECT * FROM {table}", QueryLimits(max_rows=1_000_000, timeout_s=10.0)))


def duckdb_available() -> bool:
    """Whether the optional ``duckdb`` package is importable."""
    try:
        import duckdb  # noqa: F401
    except ImportError:
        return False
    return True


def table_parquet(public_db: str | Path, table: str, output_path: str | Path) -> Path:
    """Write `table` to `output_path` as Parquet. Raises RuntimeError without DuckDB."""
    if not is_public_table(table):
        raise KeyError(table)
    try:
        import duckdb
    except ImportError as exc:
        raise RuntimeError("Parquet export needs DuckDB: pip install 'arena[duckdb]'") from exc
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_name(output_path.name + ".tmp")
    source = open_readonly(public_db)
    try:
        # PRAGMA is denied by the authorizer, so read the schema from a plain connection.
        plain = sqlite3.connect(f"file:{Path(public_db).resolve()}?mode=ro", uri=True)
        try:
            columns = [
                (info[1], (info[2] or "TEXT").upper())
                for info in plain.execute(f"PRAGMA table_info({table})")
            ]
        finally:
            plain.close()
        rows = source.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        source.close()
    duckdb_connection = duckdb.connect()
    try:
        ddl = ", ".join(
            f'"{name}" {_DUCK_TYPES.get(sql_type, "VARCHAR")}' for name, sql_type in columns
        )
        duckdb_connection.execute(f"CREATE TABLE t ({ddl})")
        if rows:
            marks = ", ".join("?" * len(columns))
            duckdb_connection.executemany(f"INSERT INTO t VALUES ({marks})", rows)
        duckdb_connection.execute(f"COPY t TO '{temporary_path}' (FORMAT PARQUET)")
    finally:
        duckdb_connection.close()
    temporary_path.replace(output_path)
    return output_path
