"""SQLite I/O for match history. The only module here that touches the database."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, is_dataclass
from typing import Any

from arena.history import (
    KeyEvent,
    MatchRecord,
    MatchSummary,
    RawEvent,
    RawMatch,
    RawSample,
    RawTeam,
    SeriesPoint,
    TeamResult,
    build_match_record,
    summarize,
)

SERIES_COLUMNS = (
    "food", "wood", "stone", "metal", "pop", "army", "buildings",
    "kills", "losses", "cc_destroyed", "cc_lost",
)
RESULT_COLUMNS = (
    "slug", "name", "color", "civ", "placement", "result", "bot_sha", "kills",
    "losses", "food", "wood", "stone", "metal", "pop_peak", "army_peak",
    "buildings_peak", "cc_destroyed", "cc_lost",
)


def _json(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    value = json.loads(text)
    return value if isinstance(value, dict) else {}


def load_raw_match(connection: sqlite3.Connection, match_id: str) -> RawMatch | None:
    """Read one match's teams, stats, snapshots and events into a ``RawMatch``."""
    match = connection.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    if match is None:
        return None
    teams = connection.execute(
        """
        SELECT t.id, t.slug, t.name, t.color, t.civ, t.player_id,
               (SELECT git_sha FROM bot_versions b WHERE b.team_id = t.id
                ORDER BY (b.status = 'live') DESC, b.loaded_at DESC, b.id DESC LIMIT 1) AS sha
        FROM teams t WHERE t.match_id = ? ORDER BY t.player_id
        """,
        (match_id,),
    ).fetchall()
    slug_of = {team["id"]: team["slug"] for team in teams}
    stats = connection.execute(
        "SELECT t_game, team_id, json FROM stats WHERE match_id = ? ORDER BY t_game",
        (match_id,),
    ).fetchall()
    snapshot_rows = connection.execute(
        "SELECT t_game, team_id, json FROM snapshots WHERE match_id = ? AND team_id IS NOT NULL ORDER BY t_game",
        (match_id,),
    ).fetchall()
    events = connection.execute(
        "SELECT t_game, team, kind, text, data_json FROM events WHERE match = ? ORDER BY t_game, id",
        (match_id,),
    ).fetchall()
    return RawMatch(
        id=match["id"],
        map=match["map"],
        round=match["round"],
        status=match["status"],
        seed=match["seed"],
        started_at=match["started_at"],
        ended_at=match["ended_at"],
        winner=match["winner_team"],
        teams=tuple(
            RawTeam(
                team["slug"],
                team["name"],
                team["color"] or "#888888",
                team["civ"] or "",
                team["player_id"],
                team["sha"],
            )
            for team in teams
        ),
        stats=tuple(
            RawSample(row["t_game"], slug_of[row["team_id"]], _json(row["json"])) for row in stats
        ),
        snapshots=tuple(
            RawSample(row["t_game"], slug_of[row["team_id"]], _json(row["json"]))
            for row in snapshot_rows
        ),
        events=tuple(
            RawEvent(row["t_game"], row["team"], row["kind"], row["text"], _json(row["data_json"]))
            for row in events
        ),
    )


def save_record(connection: sqlite3.Connection, record: MatchRecord) -> None:
    """Replace the stored history rows for ``record.id`` with ``record``."""
    for table in ("history_results", "history_series", "history_events"):
        connection.execute(f"DELETE FROM {table} WHERE match_id = ?", (record.id,))
    connection.execute(
        "UPDATE matches SET duration_s = ? WHERE id = ?", (record.duration_s, record.id)
    )
    for result in record.results:
        columns = ", ".join(("match_id",) + RESULT_COLUMNS)
        placeholders = ", ".join("?" * (len(RESULT_COLUMNS) + 1))
        connection.execute(
            f"INSERT INTO history_results ({columns}) VALUES ({placeholders})",
            (record.id, *(getattr(result, column) for column in RESULT_COLUMNS)),
        )
    for slug, points in record.series.items():
        for point in points:
            columns = ", ".join(("match_id", "slug", "t_game") + SERIES_COLUMNS)
            placeholders = ", ".join("?" * (len(SERIES_COLUMNS) + 3))
            connection.execute(
                f"INSERT OR REPLACE INTO history_series ({columns}) VALUES ({placeholders})",
                (record.id, slug, point.t, *(getattr(point, column) for column in SERIES_COLUMNS)),
            )
    for event in record.events:
        connection.execute(
            "INSERT INTO history_events (match_id, t_game, team, kind, text) VALUES (?, ?, ?, ?, ?)",
            (record.id, event.t, event.team, event.kind, event.text),
        )
    connection.commit()


def record_match(
    connection: sqlite3.Connection, match_id: str, *, round_n: int | None = None
) -> MatchRecord:
    """Derive and store history for an ended match. Idempotent.

    ``round_n`` (keyword kept for callers) sets the match's round number first.
    """
    if round_n is not None:
        connection.execute("UPDATE matches SET round = ? WHERE id = ?", (round_n, match_id))
        connection.commit()
    raw = load_raw_match(connection, match_id)
    if raw is None:
        raise KeyError(f"unknown match {match_id}")
    if raw.status != "ended":
        raise ValueError(f"match {match_id} is {raw.status}; history is recorded after it ends")
    record = build_match_record(raw)
    save_record(connection, record)
    return record


def load_record(connection: sqlite3.Connection, match_id: str) -> MatchRecord | None:
    """The stored ``MatchRecord`` for ``match_id``, or ``None`` if the match is unknown."""
    match = connection.execute("SELECT * FROM matches WHERE id = ?", (match_id,)).fetchone()
    if match is None:
        return None
    results = tuple(
        TeamResult(**{column: row[column] for column in RESULT_COLUMNS})
        for row in connection.execute(
            "SELECT * FROM history_results WHERE match_id = ? ORDER BY placement", (match_id,)
        )
    )
    series: dict[str, list[SeriesPoint]] = {result.slug: [] for result in results}
    for row in connection.execute(
        "SELECT * FROM history_series WHERE match_id = ? ORDER BY t_game", (match_id,)
    ):
        series.setdefault(row["slug"], []).append(
            SeriesPoint(t=row["t_game"], **{column: row[column] for column in SERIES_COLUMNS})
        )
    events = tuple(
        KeyEvent(row["t_game"], row["team"], row["kind"], row["text"])
        for row in connection.execute(
            "SELECT * FROM history_events WHERE match_id = ? ORDER BY t_game, id", (match_id,)
        )
    )
    return MatchRecord(
        id=match["id"],
        map=match["map"],
        round=match["round"],
        status=match["status"],
        seed=match["seed"],
        started_at=match["started_at"],
        ended_at=match["ended_at"],
        duration_s=match["duration_s"] or 0.0,
        winner=match["winner_team"],
        results=results,
        series={slug: tuple(points) for slug, points in series.items()},
        events=events,
    )


def list_summaries(connection: sqlite3.Connection) -> tuple[MatchSummary, ...]:
    """Every match, newest first; matches without results list their teams by slug."""
    summaries: list[MatchSummary] = []
    for match in connection.execute(
        "SELECT id FROM matches ORDER BY COALESCE(ended_at, started_at, created_at) DESC, id DESC"
    ).fetchall():
        record = load_record(connection, match["id"])
        if record is not None:
            teams = record.results or ()
            summary = summarize(record)
            if not teams:
                slugs = tuple(
                    row["slug"]
                    for row in connection.execute(
                        "SELECT slug FROM teams WHERE match_id = ? ORDER BY player_id", (record.id,)
                    )
                )
                summary = MatchSummary(
                    record.id, record.map, record.round, record.status, record.ended_at,
                    record.duration_s, record.winner, slugs,
                )
            summaries.append(summary)
    return tuple(summaries)


def load_ended_records(connection: sqlite3.Connection) -> tuple[MatchRecord, ...]:
    """Ended matches that have results, by round then id."""
    match_ids = [
        row["id"]
        for row in connection.execute(
            "SELECT id FROM matches WHERE status = 'ended' ORDER BY round, id"
        )
    ]
    records = (load_record(connection, match_id) for match_id in match_ids)
    return tuple(record for record in records if record is not None and record.results)


def is_revealed(connection: sqlite3.Connection) -> bool:
    """True once the final retro has revealed every team's bot hash."""
    row = connection.execute("SELECT value FROM league_state WHERE key = 'revealed'").fetchone()
    return bool(row and row["value"] == "1")


def set_revealed(connection: sqlite3.Connection, revealed: bool = True) -> None:
    """Store the league-wide reveal flag."""
    connection.execute(
        "INSERT INTO league_state (key, value) VALUES ('revealed', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        ("1" if revealed else "0",),
    )
    connection.commit()


def to_json(obj: Any) -> Any:
    """Frozen dataclasses to plain JSON data, adding the derived `gathered` total."""
    if is_dataclass(obj) and not isinstance(obj, type):
        return to_json(asdict(obj))
    if isinstance(obj, dict):
        data = {key: to_json(value) for key, value in obj.items()}
        if all(resource in data for resource in ("food", "wood", "stone", "metal")):
            data["gathered"] = sum(data[resource] for resource in ("food", "wood", "stone", "metal"))
        return data
    if isinstance(obj, (list, tuple)):
        return [to_json(value) for value in obj]
    return obj


def rounds_of(records: Sequence[MatchRecord]) -> tuple[int, ...]:
    """Distinct round numbers present in ``records``, ascending."""
    return tuple(sorted({record.round for record in records if record.round is not None}))
