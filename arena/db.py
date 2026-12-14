"""SQLite WAL connection and migration runner."""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_TABLES = (
    "matches",
    "teams",
    "members",
    "bot_versions",
    "events",
    "snapshots",
    "stats",
    "orders_log",
    "prs",
    "issues",
    "history_results",
    "history_series",
    "history_events",
)

ORDERS_LOG_DAYS = 7
KEEP_ENDED_DAYS = 90


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for p in here.parents:
        if (p / "db" / "migrations").is_dir():
            return p
    raise FileNotFoundError("db/migrations not found (run from the arena repo)")


def default_db_path() -> Path:
    import os

    env = os.environ.get("ARENA_DB")
    if env:
        return Path(env)
    try:
        return repo_root() / "arena.db"
    except FileNotFoundError:
        return Path("arena.db")


def migrations_dir() -> Path:
    return repo_root() / "db" / "migrations"


def connect(path: str | Path, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """Open arena.db with WAL, foreign keys, and a busy timeout.

    Pass check_same_thread=False only when the caller serializes every use with its own lock."""
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    return conn


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def migrate(conn: sqlite3.Connection, directory: Path | None = None) -> list[str]:
    """Apply pending `db/migrations/*.sql` files. Idempotent."""
    directory = directory or migrations_dir()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
          id TEXT PRIMARY KEY,
          sha256 TEXT NOT NULL,
          applied_at TEXT NOT NULL
        ) STRICT
        """
    )
    conn.commit()
    applied = {
        row["id"]: row["sha256"]
        for row in conn.execute("SELECT id, sha256 FROM schema_migrations")
    }
    newly: list[str] = []
    files = sorted(p for p in directory.glob("*.sql") if p.is_file())
    if not files:
        raise FileNotFoundError(f"no migrations in {directory}")
    for path in files:
        digest = _file_sha256(path)
        if path.name in applied:
            if applied[path.name] != digest:
                raise RuntimeError(
                    f"migration {path.name} changed after apply "
                    f"(db={applied[path.name][:12]} file={digest[:12]})"
                )
            continue
        # executescript COMMITs internally; record the row only after it succeeds.
        conn.executescript(path.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO schema_migrations (id, sha256, applied_at) VALUES (?, ?, ?)",
            (path.name, digest, _utc_now()),
        )
        conn.commit()
        newly.append(path.name)
    return newly


def journal_mode(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA journal_mode").fetchone()
    return str(row[0]).lower()


def apply_retention(conn: sqlite3.Connection) -> dict[str, int]:
    """Delete aged debug / ended-match rows. Never touches lobby/running."""
    counts = {}
    cur = conn.execute(
        """
        DELETE FROM orders_log WHERE match_id IN (
          SELECT id FROM matches
          WHERE status = 'ended'
            AND ended_at IS NOT NULL
            AND ended_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)
        )
        """,
        (f"-{ORDERS_LOG_DAYS} days",),
    )
    counts["orders_log"] = cur.rowcount

    old = conn.execute(
        """
        SELECT id FROM matches
        WHERE status = 'ended'
          AND ended_at IS NOT NULL
          AND ended_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)
        """,
        (f"-{KEEP_ENDED_DAYS} days",),
    ).fetchall()
    ids = [row["id"] for row in old]
    deleted_matches = 0
    for match_id in ids:
        conn.execute("DELETE FROM matches WHERE id = ?", (match_id,))
        deleted_matches += 1
    counts["matches"] = deleted_matches
    conn.commit()
    return counts


def vacuum(conn: sqlite3.Connection, *, apply_deletes: bool = False) -> dict[str, int]:
    counts: dict[str, int] = {}
    if apply_deletes:
        counts = apply_retention(conn)
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("VACUUM")
    conn.execute("ANALYZE")
    return counts
