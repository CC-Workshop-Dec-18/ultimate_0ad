"""Engine-replay ingest and share-out reconstruction from snapshots."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

def hash_replay_dir(path: Path) -> tuple[str, int]:
    """SHA-256 over every file's relative path and bytes (sorted), and the total byte count."""
    digest = hashlib.sha256()
    total_bytes = 0
    files = sorted(candidate for candidate in path.rglob("*") if candidate.is_file())
    for file in files:
        relative_path = file.relative_to(path).as_posix().encode()
        data = file.read_bytes()
        digest.update(relative_path)
        digest.update(b"\0")
        digest.update(data)
        total_bytes += len(data)
    return digest.hexdigest(), total_bytes


def inspect_engine_replay(path: str | None) -> dict:
    """Whether a recorded engine replay exists at ``path``, its files, and if it has commands."""
    if not path:
        return {"present": False, "path": None, "files": [], "has_commands": False}
    replay_path = Path(path)
    if not replay_path.exists():
        return {
            "present": False,
            "path": str(replay_path),
            "files": [],
            "has_commands": False,
        }
    if replay_path.is_dir():
        files = sorted(file.name for file in replay_path.iterdir() if file.is_file())
        has_commands = (replay_path / "commands.txt").is_file()
    else:
        files = [replay_path.name]
        has_commands = replay_path.name == "commands.txt"
    return {
        "present": True,
        "path": str(replay_path),
        "files": files,
        "has_commands": has_commands,
    }


def attach_engine_replay(
    connection: sqlite3.Connection, match_id: str, path: str | Path
) -> dict:
    """Record a 0 A.D. saveReplay directory on the match row (DB side only)."""
    replay = Path(path).resolve()
    if replay.is_file() and replay.name == "commands.txt":
        replay = replay.parent
    if not (replay / "commands.txt").is_file():
        raise FileNotFoundError(
            f"0 A.D. replay needs commands.txt under {replay} "
            "(runner: POST /reset?saveReplay, then copy the replay dir)"
        )
    sha256, total_bytes = hash_replay_dir(replay)
    cursor = connection.execute(
        """
        UPDATE matches
        SET engine_replay_path = ?, engine_replay_sha256 = ?, engine_replay_bytes = ?
        WHERE id = ?
        """,
        (str(replay), sha256, total_bytes, match_id),
    )
    if cursor.rowcount != 1:
        raise KeyError(f"no match {match_id}")
    connection.commit()
    return {"path": str(replay), "sha256": sha256, "bytes": total_bytes}


def _row(row: sqlite3.Row) -> dict:
    return {key: row[key] for key in row.keys()}


def _parse_event(row: dict) -> dict:
    event = dict(row)
    raw_data = event.get("data_json")
    if raw_data:
        event["data"] = json.loads(raw_data)
    return event


def events_in_window(events: list[dict], after_seconds: float | None, until_seconds: float) -> list[dict]:
    """Events with ``after_seconds < t_game <= until_seconds`` (no lower bound when ``None``)."""
    return [
        event
        for event in events
        if event["t_game"] <= until_seconds
        and (after_seconds is None or after_seconds < event["t_game"])
    ]


def timeline_ticks(
    snapshot_rows: list, stats_rows: list, events: list[dict], slug_by_team_id: dict
) -> tuple[list[dict], list[dict]]:
    """Group snapshots, stats and events into one entry per snapshot time.

    Returns ``(ticks, trailing_events)``; trailing events come after the last snapshot.
    """
    tick_times = sorted({row["t_game"] for row in snapshot_rows})
    ticks: list[dict] = []
    previous_seconds: float | None = None
    for tick_seconds in tick_times:
        snapshots: dict[str, object] = {}
        for row in snapshot_rows:
            if row["t_game"] != tick_seconds:
                continue
            viewer = "spectator" if row["team_id"] is None else slug_by_team_id[row["team_id"]]
            snapshots[viewer] = json.loads(row["json"])
        stats_by_slug: dict[str, object] = {}
        for row in stats_rows:
            if row["t_game"] != tick_seconds:
                continue
            stats_by_slug[slug_by_team_id[row["team_id"]]] = json.loads(row["json"])
        ticks.append(
            {
                "t_game": tick_seconds,
                "snapshots": snapshots,
                "stats": stats_by_slug,
                "events": events_in_window(events, previous_seconds, tick_seconds),
            }
        )
        previous_seconds = tick_seconds
    trailing = [event for event in events if tick_times and event["t_game"] > tick_times[-1]]
    return ticks, trailing


def reconstruct(connection: sqlite3.Connection, match_id: str) -> dict:
    """Rebuild the share-out timeline from snapshots, stats, events, and the engine replay."""
    match = connection.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    if match is None:
        raise KeyError(f"no match {match_id}")
    match_row = _row(match)
    teams = [
        _row(r)
        for r in connection.execute(
            "SELECT * FROM teams WHERE match_id = ? ORDER BY player_id", (match_id,)
        )
    ]
    slug_by_team_id = {team["id"]: team["slug"] for team in teams}

    members = [
        _row(r)
        for r in connection.execute(
            """
            SELECT members.* FROM members
            JOIN teams ON teams.id = members.team_id
            WHERE teams.match_id = ?
            ORDER BY members.id
            """,
            (match_id,),
        )
    ]
    bot_versions = [
        _row(r)
        for r in connection.execute(
            """
            SELECT bot_versions.* FROM bot_versions
            JOIN teams ON teams.id = bot_versions.team_id
            WHERE teams.match_id = ?
            ORDER BY bot_versions.loaded_at, bot_versions.id
            """,
            (match_id,),
        )
    ]
    events = [
        _parse_event(_row(r))
        for r in connection.execute(
            "SELECT * FROM events WHERE match = ? ORDER BY t_game, id",
            (match_id,),
        )
    ]
    snapshot_rows = list(
        connection.execute(
            "SELECT * FROM snapshots WHERE match_id = ? ORDER BY t_game, id",
            (match_id,),
        )
    )
    stats_rows = list(
        connection.execute(
            "SELECT * FROM stats WHERE match_id = ? ORDER BY t_game, id",
            (match_id,),
        )
    )
    orders_log = [
        _row(r)
        for r in connection.execute(
            "SELECT * FROM orders_log WHERE match_id = ? ORDER BY step, id",
            (match_id,),
        )
    ]
    pull_requests = [
        _row(r)
        for r in connection.execute(
            """
            SELECT prs.* FROM prs
            JOIN teams ON teams.id = prs.team_id
            WHERE teams.match_id = ?
            ORDER BY prs.number
            """,
            (match_id,),
        )
    ]
    issues = [
        _row(r)
        for r in connection.execute(
            """
            SELECT issues.* FROM issues
            JOIN teams ON teams.id = issues.team_id
            WHERE teams.match_id = ?
            ORDER BY issues.identifier
            """,
            (match_id,),
        )
    ]

    ticks, trailing = timeline_ticks(snapshot_rows, stats_rows, events, slug_by_team_id)

    engine = inspect_engine_replay(match_row.get("engine_replay_path"))
    engine["sha256"] = match_row.get("engine_replay_sha256")
    engine["bytes"] = match_row.get("engine_replay_bytes")

    return {
        "match": match_row,
        "teams": teams,
        "members": members,
        "bot_versions": bot_versions,
        "prs": pull_requests,
        "issues": issues,
        "orders_log": orders_log,
        "engine_replay": engine,
        "ticks": ticks,
        "trailing_events": trailing,
        "events": events,
        "winner_team": match_row.get("winner_team"),
    }
