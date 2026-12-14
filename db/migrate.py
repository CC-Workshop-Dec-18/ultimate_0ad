"""Apply db/migrations/*.sql onto a SQLite database in WAL mode."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parent / "migrations"


def migrate(db_path: Path | str) -> list[str]:
    path = Path(db_path)
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (id TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        applied = {row[0] for row in conn.execute("SELECT id FROM schema_migrations")}
        ran: list[str] = []
        for sql_path in sorted(MIGRATIONS.glob("*.sql")):
            if sql_path.name in applied:
                continue
            conn.executescript(sql_path.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations(id, applied_at) VALUES (?, ?)",
                (sql_path.name, datetime.now(timezone.utc).isoformat()),
            )
            ran.append(sql_path.name)
        conn.commit()
        return ran
    finally:
        conn.close()
