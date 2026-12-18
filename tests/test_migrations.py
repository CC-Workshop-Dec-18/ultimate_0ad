from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from arena.db import SCHEMA_TABLES, connect, journal_mode, migrate, vacuum
from tests.support import migrated_db, seed_match_a

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "arena.db"


def test_migrate_creates_wal_and_tables(db_path: Path) -> None:
    conn = migrated_db(db_path)
    assert journal_mode(conn) == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    names = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    assert set(SCHEMA_TABLES) <= names
    applied = [
        row["id"]
        for row in conn.execute("SELECT id FROM schema_migrations ORDER BY id")
    ]
    assert applied == ["001_initial.sql", "002_history.sql", "003_tournament.sql", "004_measured_speed.sql", "005_teams_and_scrimmage.sql", "006_tournament_stats.sql", "007_people_on_named_teams.sql", "008_main_metrics.sql", "009_bug_reports.sql", "010_tournament_plans.sql", "011_people_per_tournament.sql", "012_tournament_name.sql", "013_tournament_hidden.sql", "014_tournament_next_round.sql", "015_tournament_game_speed.sql"]
    conn.close()


def test_migrate_is_idempotent(db_path: Path) -> None:
    conn = connect(db_path)
    first = migrate(conn)
    second = migrate(conn)
    assert first == ["001_initial.sql", "002_history.sql", "003_tournament.sql", "004_measured_speed.sql", "005_teams_and_scrimmage.sql", "006_tournament_stats.sql", "007_people_on_named_teams.sql", "008_main_metrics.sql", "009_bug_reports.sql", "010_tournament_plans.sql", "011_people_per_tournament.sql", "012_tournament_name.sql", "013_tournament_hidden.sql", "014_tournament_next_round.sql", "015_tournament_game_speed.sql"]
    assert second == []
    conn.close()


def test_cli_migrate(db_path: Path) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    subprocess.check_call(
        [sys.executable, "-m", "arena", "db", "migrate", "--db", str(db_path)],
        cwd=ROOT,
        env=env,
    )
    conn = connect(db_path)
    assert journal_mode(conn) == "wal"
    n = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert n == 15
    conn.close()


def test_event_kind_constraint(db_path: Path) -> None:
    conn = migrated_db(db_path)
    conn.execute(
        "INSERT INTO matches (id, status) VALUES ('A', 'running')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO events (match, t_game, t_wall, kind, text)
            VALUES ('A', 0, '2026-12-18T02:00:00Z', 'cheat', 'nope')
            """
        )
    conn.close()


def test_foreign_keys_reject_orphan_team(db_path: Path) -> None:
    conn = migrated_db(db_path)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """
            INSERT INTO teams (slug, name, match_id, player_id)
            VALUES ('rome', 'Rome', 'missing', 1)
            """
        )
    conn.close()


def test_snapshot_spectator_and_team_unique(db_path: Path) -> None:
    conn = migrated_db(db_path)
    conn.execute("INSERT INTO matches (id, status) VALUES ('A', 'running')")
    conn.execute(
        """
        INSERT INTO teams (id, slug, name, match_id, player_id)
        VALUES (1, 'rome', 'Rome', 'A', 1)
        """
    )
    conn.execute(
        "INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES ('A', 0, NULL, '{}')"
    )
    conn.execute(
        "INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES ('A', 0, 1, '{}')"
    )
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES ('A', 0, NULL, '{}')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO snapshots (match_id, t_game, team_id, json) VALUES ('A', 0, 1, '{}')"
        )
    conn.close()


def test_one_live_bot_per_team(db_path: Path) -> None:
    conn = migrated_db(db_path)
    conn.execute("INSERT INTO matches (id, status) VALUES ('A', 'running')")
    conn.execute(
        "INSERT INTO teams (id, slug, name, match_id, player_id) VALUES (1, 'rome', 'Rome', 'A', 1)"
    )
    conn.execute(
        "INSERT INTO bot_versions (team_id, git_sha, status) VALUES (1, 'aaa', 'live')"
    )
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO bot_versions (team_id, git_sha, status) VALUES (1, 'bbb', 'live')"
        )
    conn.close()


def test_changed_migration_is_rejected(db_path: Path, tmp_path: Path) -> None:
    conn = migrated_db(db_path)
    conn.close()
    mig = tmp_path / "migrations"
    mig.mkdir()
    src = ROOT / "db" / "migrations" / "001_initial.sql"
    (mig / "001_initial.sql").write_text(src.read_text() + "\n-- touched\n")
    conn = connect(db_path)
    with pytest.raises(RuntimeError, match="changed after apply"):
        migrate(conn, mig)
    conn.close()


def test_retention_skips_running_match(db_path: Path) -> None:
    conn = migrated_db(db_path)
    seed_match_a(conn)
    conn.execute(
        "INSERT INTO matches (id, status, started_at) VALUES ('B', 'running', '2020-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO teams (id, slug, name, match_id, player_id) VALUES (99, 'gaul', 'Gaul', 'B', 1)"
    )
    conn.execute(
        "INSERT INTO orders_log (match_id, step, team_id, json) VALUES ('B', 1, 99, '[]')"
    )
    conn.commit()
    vacuum(conn, apply_deletes=True)
    assert conn.execute("SELECT COUNT(*) FROM matches WHERE id='B'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM orders_log WHERE match_id='B'").fetchone()[0] == 1
    # Fixture match ended in 2026; "now" is also 2026 so 7/90-day windows keep it.
    assert conn.execute("SELECT COUNT(*) FROM matches WHERE id='A'").fetchone()[0] == 1
    conn.close()
