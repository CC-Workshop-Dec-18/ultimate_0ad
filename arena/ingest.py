"""Copy one ended game's scratch database into the main database.

Each headless (or live) game writes only to its own scratch `arena.db`. This module
is the single writer that moves a finished game into the main database, so a match
in progress is never in a file teams can read. Idempotent per `job_id`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from arena import history_db

# Every table below is copied with the columns listed; ids are re-assigned and team
# ids are remapped through (match_id, slug) because the main DB hands out new ids.
_MATCH_COLUMNS = (
    "id", "status", "map", "size", "seed", "speed", "started_at", "ended_at",
    "winner_team", "engine_replay_path", "engine_replay_sha256",
    "engine_replay_bytes", "reset_payload_json", "created_at", "round",
)
_TEAM_COLUMNS = (
    "slug", "name", "color", "civ", "match_id", "player_id", "key_hash",
    "repo_url", "linear_team_key",
)


class IngestError(ValueError):
    """The scratch database cannot be ingested (not ended, empty, or ambiguous)."""


@dataclass(frozen=True)
class IngestResult:
    """Which match; whether this call copied it (``False``: already ingested); the new revision."""

    match_id: str
    ingested: bool
    public_revision: int


def bump_public_revision(connection: sqlite3.Connection) -> int:
    """Add one to ``league_state.public_revision`` and return the new value."""
    connection.execute(
        "INSERT INTO league_state (key, value) VALUES ('public_revision', '1') "
        "ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"
    )
    return public_revision(connection)


def public_revision(connection: sqlite3.Connection) -> int:
    """The current public revision (0 before the first ingest)."""
    row = connection.execute("SELECT value FROM league_state WHERE key = 'public_revision'").fetchone()
    return int(row["value"]) if row else 0


def _column_list(names: tuple[str, ...]) -> str:
    return ", ".join(names)


def ingest_game(
    connection: sqlite3.Connection,
    scratch_path: str | Path,
    *,
    kind: str = "headless",
    tournament_id: str = "default",
    job_id: str | None = None,
    pairing_id: str | None = None,
    ended_by: str | None = None,
    round_n: int | None = None,
) -> IngestResult:
    """Copy the single ended match in `scratch_path` into `connection` and derive its history."""
    if kind not in ("live", "headless"):
        raise IngestError(f"unknown kind {kind!r}")
    scratch = Path(scratch_path)
    if not scratch.is_file():
        raise IngestError(f"scratch database {scratch} does not exist")
    connection.execute("ATTACH DATABASE ? AS scratch", (str(scratch),))
    try:
        return _ingest(connection, kind, tournament_id, job_id, pairing_id, ended_by, round_n)
    finally:
        if connection.in_transaction:
            connection.rollback()
        connection.execute("DETACH DATABASE scratch")


def _ingest(
    connection: sqlite3.Connection,
    kind: str,
    tournament_id: str,
    job_id: str | None,
    pairing_id: str | None,
    ended_by: str | None,
    round_n: int | None,
) -> IngestResult:
    rows = connection.execute("SELECT id, status, winner_team FROM scratch.matches").fetchall()
    if len(rows) != 1:
        raise IngestError(f"scratch database must hold exactly one match, found {len(rows)}")
    match_row = rows[0]
    match_id, status, winner = match_row["id"], match_row["status"], match_row["winner_team"]
    if status != "ended":
        raise IngestError(f"match {match_id} is {status}; only ended games are ingested")

    existing = connection.execute(
        "SELECT ingested_at, job_id FROM matches WHERE id = ?", (match_id,)
    ).fetchone()
    if existing is not None:
        if existing["ingested_at"] is not None:
            return IngestResult(match_id, False, public_revision(connection))
        raise IngestError(f"match {match_id} already exists and was not ingested")
    if job_id is not None and connection.execute(
        "SELECT 1 FROM matches WHERE job_id = ?", (job_id,)
    ).fetchone():
        return IngestResult(match_id, False, public_revision(connection))

    connection.execute("BEGIN IMMEDIATE")
    connection.execute(
        f"INSERT INTO matches ({_column_list(_MATCH_COLUMNS)}) "
        f"SELECT {_column_list(_MATCH_COLUMNS)} FROM scratch.matches"
    )
    connection.execute(
        f"INSERT INTO teams ({_column_list(_TEAM_COLUMNS)}) "
        f"SELECT {_column_list(_TEAM_COLUMNS)} FROM scratch.teams ORDER BY player_id"
    )
    team_map = (
        "JOIN scratch.teams st ON st.id = {src}.team_id "
        "JOIN main.teams mt ON mt.match_id = st.match_id AND mt.slug = st.slug"
    )
    connection.execute(
        "INSERT INTO bot_versions (team_id, git_sha, loaded_at, status, error) "
        "SELECT mt.id, b.git_sha, b.loaded_at, b.status, b.error FROM scratch.bot_versions b "
        + team_map.format(src="b")
    )
    connection.execute(
        "INSERT INTO members (team_id, name, github_login) "
        "SELECT mt.id, m.name, m.github_login FROM scratch.members m " + team_map.format(src="m")
    )
    connection.execute(
        "INSERT INTO events (match, t_game, t_wall, team, kind, text, data_json) "
        "SELECT match, t_game, t_wall, team, kind, text, data_json FROM scratch.events ORDER BY id"
    )
    connection.execute(
        "INSERT INTO stats (match_id, t_game, team_id, json) "
        "SELECT x.match_id, x.t_game, mt.id, x.json FROM scratch.stats x "
        + team_map.format(src="x")
    )
    connection.execute(
        "INSERT INTO snapshots (match_id, t_game, team_id, json) "
        "SELECT x.match_id, x.t_game, mt.id, x.json FROM scratch.snapshots x "
        "JOIN scratch.teams st ON st.id = x.team_id "
        "JOIN main.teams mt ON mt.match_id = st.match_id AND mt.slug = st.slug"
    )
    connection.execute(
        "INSERT INTO snapshots (match_id, t_game, team_id, json) "
        "SELECT match_id, t_game, NULL, json FROM scratch.snapshots WHERE team_id IS NULL"
    )
    connection.execute(
        "INSERT INTO orders_log (match_id, step, team_id, json) "
        "SELECT x.match_id, x.step, mt.id, x.json FROM scratch.orders_log x "
        + team_map.format(src="x")
    )
    connection.execute(
        "UPDATE matches SET kind = ?, tournament_id = ?, job_id = ?, pairing_id = ?, "
        "ended_by = ?, ingested_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
        (kind, tournament_id, job_id, pairing_id, ended_by or ("win" if winner else "cap"), match_id),
    )
    connection.commit()

    history_db.record_match(connection, match_id, round_n=round_n)
    connection.execute("BEGIN IMMEDIATE")
    revision = bump_public_revision(connection)
    connection.commit()
    return IngestResult(match_id, True, revision)
