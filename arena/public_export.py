"""CSV and Parquet exports of the public tables. Parquet needs the optional `duckdb` extra."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from arena.public_db import PUBLIC_TABLES
from arena.public_sql import QueryLimits, open_readonly, run_query, to_csv

_DUCK_TYPES = {"INTEGER": "BIGINT", "REAL": "DOUBLE", "TEXT": "VARCHAR"}


def is_public_table(name: str) -> bool:
    return name in PUBLIC_TABLES


def table_csv(public_db: str | Path, table: str) -> str:
    if not is_public_table(table):
        raise KeyError(table)
    return to_csv(run_query(public_db, f"SELECT * FROM {table}", QueryLimits(max_rows=1_000_000, timeout_s=10.0)))


def duckdb_available() -> bool:
    try:
        import duckdb  # noqa: F401
    except ImportError:
        return False
    return True


def table_parquet(public_db: str | Path, table: str, out: str | Path) -> Path:
    """Write `table` to `out` as Parquet. Raises RuntimeError without DuckDB."""
    if not is_public_table(table):
        raise KeyError(table)
    try:
        import duckdb
    except ImportError as exc:
        raise RuntimeError("Parquet export needs DuckDB: pip install 'arena[duckdb]'") from exc
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    src = open_readonly(public_db)
    try:
        # PRAGMA is denied by the authorizer, so read the schema from a plain connection.
        plain = sqlite3.connect(f"file:{Path(public_db).resolve()}?mode=ro", uri=True)
        try:
            cols = [(r[1], (r[2] or "TEXT").upper()) for r in plain.execute(f"PRAGMA table_info({table})")]
        finally:
            plain.close()
        rows = src.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        src.close()
    con = duckdb.connect()
    try:
        ddl = ", ".join(f'"{n}" {_DUCK_TYPES.get(t, "VARCHAR")}' for n, t in cols)
        con.execute(f"CREATE TABLE t ({ddl})")
        if rows:
            marks = ", ".join("?" * len(cols))
            con.executemany(f"INSERT INTO t VALUES ({marks})", rows)
        con.execute(f"COPY t TO '{tmp}' (FORMAT PARQUET)")
    finally:
        con.close()
    tmp.replace(out)
    return out
