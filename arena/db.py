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
    "strategy_versions",
    "tournaments",
    "tournament_rounds",
)

ORDERS_LOG_DAYS = 7
KEEP_ENDED_DAYS = 90


def repo_root() -> Path:
    """The checkout that holds ``db/migrations`` (searched upward from this file)."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "db" / "migrations").is_dir():
            return parent
    raise FileNotFoundError("db/migrations not found (run from the arena repo)")


def default_db_path() -> Path:
    """``$ARENA_DB`` if set, else ``data/arena.db`` in the repo (or the working directory)."""
    import os

    configured_path = os.environ.get("ARENA_DB")
    if configured_path:
        return Path(configured_path)
    try:
        return repo_root() / "data" / "arena.db"
    except FileNotFoundError:
        return Path("data") / "arena.db"


def migrations_dir() -> Path:
    """``db/migrations`` in the repo."""
    return repo_root() / "db" / "migrations"


def connect(path: str | Path) -> sqlite3.Connection:
    """Open arena.db with WAL, foreign keys, and a busy timeout."""
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=5000")
    connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA temp_store=MEMORY")
    return connection


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def migrate(connection: sqlite3.Connection, directory: Path | None = None) -> list[str]:
    """Apply pending `db/migrations/*.sql` files. Idempotent."""
    directory = directory or migrations_dir()
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
          id TEXT PRIMARY KEY,
          sha256 TEXT NOT NULL,
          applied_at TEXT NOT NULL
        ) STRICT
        """
    )
    connection.commit()
    applied = {
        row["id"]: row["sha256"]
        for row in connection.execute("SELECT id, sha256 FROM schema_migrations")
    }
    newly_applied: list[str] = []
    files = sorted(candidate for candidate in directory.glob("*.sql") if candidate.is_file())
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
        connection.executescript(path.read_text(encoding="utf-8"))
        connection.execute(
            "INSERT INTO schema_migrations (id, sha256, applied_at) VALUES (?, ?, ?)",
            (path.name, digest, _utc_now()),
        )
        connection.commit()
        newly_applied.append(path.name)
    return newly_applied


def journal_mode(connection: sqlite3.Connection) -> str:
    """The connection's journal mode, lower-case (``"wal"`` once connected)."""
    row = connection.execute("PRAGMA journal_mode").fetchone()
    return str(row[0]).lower()


def apply_retention(connection: sqlite3.Connection) -> dict[str, int]:
    """Delete aged debug / ended-match rows. Never touches lobby/running."""
    counts = {}
    cursor = connection.execute(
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
    counts["orders_log"] = cursor.rowcount

    aged_matches = connection.execute(
        """
        SELECT id FROM matches
        WHERE status = 'ended'
          AND ended_at IS NOT NULL
          AND ended_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', ?)
        """,
        (f"-{KEEP_ENDED_DAYS} days",),
    ).fetchall()
    deleted_matches = 0
    for match_id in [row["id"] for row in aged_matches]:
        connection.execute("DELETE FROM matches WHERE id = ?", (match_id,))
        deleted_matches += 1
    counts["matches"] = deleted_matches
    connection.commit()
    return counts


def vacuum(connection: sqlite3.Connection, *, apply_deletes: bool = False) -> dict[str, int]:
    """Checkpoint the WAL, VACUUM and ANALYZE; with ``apply_deletes`` run retention first."""
    counts: dict[str, int] = {}
    if apply_deletes:
        counts = apply_retention(connection)
    connection.commit()
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    connection.execute("VACUUM")
    connection.execute("ANALYZE")
    return counts
