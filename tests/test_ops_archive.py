"""ops/archive.py: permanent per-match archive (keep every game; idempotent; verify by sha256)."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

from tests.support import migrated_db

ARCHIVE_PATH = Path(__file__).resolve().parent.parent / "ops" / "archive.py"
_spec = importlib.util.spec_from_file_location("ops_archive", ARCHIVE_PATH)
archive = importlib.util.module_from_spec(_spec)
sys.modules["ops_archive"] = archive  # dataclasses look the module up
_spec.loader.exec_module(archive)


def add_match(connection: sqlite3.Connection, match_id: str, *, status: str = "ended",
              started_at: str = "2026-12-18T15:00:00Z", ended_at: str | None = "2026-12-18T15:20:00Z",
              winner: str | None = "gaul") -> None:
    connection.execute(
        "INSERT INTO matches (id, status, map, started_at, ended_at, winner_team, round) VALUES (?, ?, 'm', ?, ?, ?, 1)",
        (match_id, status, started_at, ended_at, winner),
    )
    for player_id, slug in ((1, "rome"), (2, "gaul")):
        team_id = connection.execute(
            "INSERT INTO teams (slug, name, civ, match_id, player_id) VALUES (?, ?, 'rome', ?, ?)",
            (slug, slug.title(), match_id, player_id),
        ).lastrowid
        connection.execute(
            "INSERT INTO bot_versions (team_id, git_sha, status) VALUES (?, ?, 'live')", (team_id, f"sha-{slug}")
        )
    connection.commit()


def make_replay(folder: Path, text: str) -> Path:
    folder.mkdir(parents=True)
    (folder / "commands.txt").write_text(text)
    (folder / "metadata.json").write_text("{}")
    return folder


def run(tmp_path: Path, *extra: str) -> int:
    return archive.main([
        "--db", str(tmp_path / "arena.db"),
        "--replay-index", str(tmp_path / "index.json"),
        "--archive-dir", str(tmp_path / "archive"),
        *extra,
    ])


def test_archives_ended_matches_once_with_manifest_and_replay(tmp_path, capsys):
    connection = migrated_db(tmp_path / "arena.db")
    add_match(connection, "R1-M1")
    add_match(connection, "R1-M2", status="running", ended_at=None, winner=None)
    replay = make_replay(tmp_path / "replays" / "stamp1", "turn 1\n")
    (tmp_path / "index.json").write_text(json.dumps({"R1-M1": {"dir": str(replay), "ended": True}}))

    assert run(tmp_path) == 0
    folder = tmp_path / "archive" / "2026-12-18" / "R1-M1"
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["match_id"] == "R1-M1" and manifest["winner"] == "gaul"
    assert manifest["started_at"] == "2026-12-18T15:00:00Z" and manifest["ended_at"] == "2026-12-18T15:20:00Z"
    assert [team["bot_versions"] for team in manifest["teams"]] == [["sha-rome"], ["sha-gaul"]]
    assert set(manifest["files"]) == {"arena.db", "replay/commands.txt", "replay/metadata.json"}
    archived_db = sqlite3.connect(folder / "arena.db")
    assert archived_db.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 2
    assert not (tmp_path / "archive" / "2026-12-18" / "R1-M2").exists()  # still running

    before = sorted(path.as_posix() for path in (tmp_path / "archive").rglob("*"))
    assert run(tmp_path) == 0  # idempotent: nothing new, nothing removed
    assert sorted(path.as_posix() for path in (tmp_path / "archive").rglob("*")) == before

    capsys.readouterr()
    assert run(tmp_path, "--list") == 0
    assert "2026-12-18/R1-M1" in capsys.readouterr().out


def test_verify_detects_changed_missing_and_unlisted_files(tmp_path, capsys):
    connection = migrated_db(tmp_path / "arena.db")
    add_match(connection, "R1-M1")
    make_replay(tmp_path / "replay", "turn 1\n")
    (tmp_path / "index.json").write_text(json.dumps({"R1-M1": {"dir": str(tmp_path / "replay")}}))
    run(tmp_path)
    assert run(tmp_path, "--verify") == 0

    folder = tmp_path / "archive" / "2026-12-18" / "R1-M1"
    assert (folder / "replay" / "commands.txt").stat().st_mode & 0o222 == 0  # archived files are read-only
    (folder / "replay" / "commands.txt").chmod(0o644)
    (folder / "replay" / "commands.txt").write_text("tampered\n")
    (folder / "replay" / "metadata.json").unlink()
    (folder / "stray.txt").write_text("x")
    capsys.readouterr()
    assert run(tmp_path, "--verify") == 1
    output = capsys.readouterr().out
    assert "changed replay/commands.txt" in output
    assert "missing replay/metadata.json" in output
    assert "unlisted stray.txt" in output


def test_reused_match_id_keeps_both_games(tmp_path):
    connection = migrated_db(tmp_path / "arena.db")
    add_match(connection, "R1-M1", winner="rome")
    run(tmp_path)
    # The runner replaces the rows when the id is reused (a restart); the archive must keep the first game.
    connection.execute("DELETE FROM matches WHERE id = 'R1-M1'")
    connection.commit()
    add_match(connection, "R1-M1", started_at="2026-12-18T16:05:09Z", ended_at="2026-12-18T16:30:00Z")
    run(tmp_path)
    day = tmp_path / "archive" / "2026-12-18"
    assert sorted(path.name for path in day.iterdir()) == ["R1-M1", "R1-M1-160509"]
    assert not list((tmp_path / "archive").glob(".run-*"))  # the per-run temp snapshot is gone
    assert json.loads((day / "R1-M1" / "manifest.json").read_text())["winner"] == "rome"
    assert json.loads((day / "R1-M1-160509" / "manifest.json").read_text())["winner"] == "gaul"


def test_one_database_snapshot_per_run_is_shared(tmp_path):
    connection = migrated_db(tmp_path / "arena.db")
    add_match(connection, "R1-M1")
    add_match(connection, "R1-M2")
    run(tmp_path)
    day = tmp_path / "archive" / "2026-12-18"
    first, second = (day / "R1-M1" / "arena.db").stat(), (day / "R1-M2" / "arena.db").stat()
    assert (first.st_ino, first.st_dev) == (second.st_ino, second.st_dev)  # hard link, no extra disk


def test_missing_replay_still_archives_database(tmp_path):
    connection = migrated_db(tmp_path / "arena.db")
    add_match(connection, "A")
    assert run(tmp_path) == 0
    manifest = json.loads((tmp_path / "archive" / "2026-12-18" / "A" / "manifest.json").read_text())
    assert manifest["replay_source"] is None and list(manifest["files"]) == ["arena.db"]


def test_no_database_is_not_an_error(tmp_path):
    assert run(tmp_path) == 0
    assert not (tmp_path / "archive").exists()


def test_pure_folder_choice():
    match = archive.EndedMatch("R2-M1", 2, "2026-12-18T17:00:00Z", "2026-12-19T00:10:00Z", None, ())
    assert archive.archive_day(match) == "2026-12-19"
    assert archive.choose_archive_dir(match, ()) == "2026-12-19/R2-M1"
    same_game = archive.ArchivedMatch("2026-12-19/R2-M1", {"match_id": "R2-M1", "started_at": match.started_at})
    assert archive.choose_archive_dir(match, (same_game,)) is None
    undated = archive.EndedMatch("X", None, None, None, None, ())
    assert archive.archive_day(undated) == "undated"


def test_vacuum_refuses_retention_without_explicit_permission(tmp_path):
    import os
    import subprocess

    vacuum = Path(__file__).resolve().parent.parent / "db" / "vacuum.sh"
    environment = {**os.environ, "ARENA_DB": str(tmp_path / "arena.db")}
    environment.pop("ARENA_ALLOW_RETENTION", None)
    refused = subprocess.run(["sh", str(vacuum), "--apply-retention"], env=environment,
                             capture_output=True, text=True, check=False)
    assert refused.returncode == 2 and "refusing --apply-retention" in refused.stderr
    assert not (tmp_path / "arena.db").exists()  # nothing ran
