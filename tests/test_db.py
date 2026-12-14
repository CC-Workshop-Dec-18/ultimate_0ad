from __future__ import annotations

import sqlite3
from pathlib import Path

from db.migrate import migrate


def test_migrate_creates_spec_tables(tmp_path: Path) -> None:
    db = tmp_path / "arena.db"
    ran = migrate(db)
    assert "001_initial.sql" in ran
    assert migrate(db) == []  # idempotent
    conn = sqlite3.connect(db)
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    conn.close()
    for name in (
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
    ):
        assert name in tables
    wal = db.with_name(db.name + "-wal")
    # WAL file appears after a write; journal_mode was set.
    conn = sqlite3.connect(db)
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    conn.close()
    assert mode.lower() == "wal"
    _ = wal
