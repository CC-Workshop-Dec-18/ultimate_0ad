"""Read-only SQL over `arena_public.db` for teams. Stdlib only.

Defence in depth, because a team's agent will send arbitrary SQL:

1. the file itself holds only ended-match stats (see `arena.public_db`);
2. it is opened `mode=ro` with `query_only`;
3. an authorizer allows SELECT only (no ATTACH, PRAGMA, writes, sqlite_* tables,
   load_extension or other risky functions); the file has nothing else to read;
4. hard limits on SQL length, value size, row count and wall-clock time.
"""

from __future__ import annotations

import csv
import io
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arena.public_db import PUBLIC_TABLES, public_columns

DENIED_FUNCTIONS = frozenset(
    {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer", "randomblob", "zeroblob"}
)


@dataclass(frozen=True)
class QueryLimits:
    max_rows: int = 50_000
    timeout_s: float = 3.0
    max_sql_chars: int = 4_000
    max_value_bytes: int = 100_000


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool
    elapsed_s: float


class QueryRejected(ValueError):
    """The SQL is not allowed or failed; the message is safe to show to the team."""


def _authorize(action: int, arg1: str | None, arg2: str | None, dbname: str | None, source: str | None) -> int:
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        internal = (arg1 or "").lower().startswith("sqlite_")
        return sqlite3.SQLITE_DENY if internal else sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        denied = (arg2 or "").lower() in DENIED_FUNCTIONS
        return sqlite3.SQLITE_DENY if denied else sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def open_readonly(path: str | Path, limits: QueryLimits = QueryLimits()) -> sqlite3.Connection:
    uri = f"file:{Path(path).resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.execute("PRAGMA query_only = ON")
    conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, limits.max_value_bytes)
    conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, limits.max_sql_chars)
    conn.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 10)
    conn.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 50)
    conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    conn.set_authorizer(_authorize)
    return conn


def run_query(path: str | Path, sql: str, limits: QueryLimits = QueryLimits()) -> QueryResult:
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise QueryRejected("empty query")
    if len(sql) > limits.max_sql_chars:
        raise QueryRejected(f"query longer than {limits.max_sql_chars} characters")
    if not sql.lower().startswith(("select", "with")):
        raise QueryRejected("only SELECT queries are allowed")
    conn = open_readonly(path, limits)
    started = time.monotonic()

    def too_slow() -> int:
        return 1 if time.monotonic() - started > limits.timeout_s else 0

    conn.set_progress_handler(too_slow, 1000)
    try:
        cur = conn.execute(sql)
        columns = tuple(d[0] for d in (cur.description or ()))
        fetched = cur.fetchmany(limits.max_rows + 1)
    except sqlite3.OperationalError as exc:
        text = str(exc)
        if "interrupted" in text:
            raise QueryRejected(f"query took longer than {limits.timeout_s:g} s") from None
        raise QueryRejected(text) from None
    except sqlite3.DatabaseError as exc:
        raise QueryRejected(str(exc)) from None
    except sqlite3.Warning as exc:
        raise QueryRejected(str(exc)) from None
    finally:
        conn.close()
    truncated = len(fetched) > limits.max_rows
    return QueryResult(columns, tuple(tuple(r) for r in fetched[: limits.max_rows]), truncated, time.monotonic() - started)


def to_csv(result: QueryResult) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(result.columns)
    writer.writerows(result.rows)
    return buf.getvalue()


def to_json(result: QueryResult) -> dict[str, Any]:
    return {
        "columns": list(result.columns),
        "rows": [list(r) for r in result.rows],
        "row_count": len(result.rows),
        "truncated": result.truncated,
        "elapsed_s": round(result.elapsed_s, 4),
    }


def schema(path: str | Path) -> dict[str, Any]:
    """Table and column names, row counts and the public revision."""
    conn = open_readonly(path)
    try:
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in PUBLIC_TABLES}
        meta = dict(conn.execute("SELECT name, value FROM meta").fetchall())
    finally:
        conn.close()
    cols = public_columns()
    return {
        "revision": int(meta.get("public_revision", 0)),
        "built_at": meta.get("built_at"),
        "tables": [{"name": t, "columns": list(cols[t]), "rows": counts[t]} for t in PUBLIC_TABLES],
    }


def revision(path: str | Path) -> int:
    conn = open_readonly(path)
    try:
        row = conn.execute("SELECT value FROM meta WHERE name = 'public_revision'").fetchone()
    finally:
        conn.close()
    return int(row[0]) if row else 0


def allow_query(
    history: Sequence[float], now: float, *, limit: int = 30, window_s: float = 60.0
) -> tuple[bool, tuple[float, ...]]:
    """Sliding-window rate limit. Returns (allowed, new history). Pure."""
    recent = tuple(t for t in history if now - t < window_s)
    if len(recent) >= limit:
        return False, recent
    return True, recent + (now,)
