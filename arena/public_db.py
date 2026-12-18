"""Build `arena_public.db`: ended-match stats only, safe for every team to query.

The file is rebuilt from the main database after each ingest and swapped in with an
atomic rename. It contains no code, prompts, strategy text, bot hashes, orders,
rejects, events, snapshots, replays or queue state, so a query layer bug cannot leak
them: they are simply not in the file. Live (in-progress) matches are not in it.
The web serves a copy of it with two more tables, `prompts` and `bots`, for revealed
rounds only (`REVEAL_TABLES`, filled by web/public_reveals.py).

Teams of people (`workshop_teams`, migration 005) are published by name and members with their
records split by kind (`live` main game vs `scrimmage` practice lane). Bot versions appear as
per-team numbers (1, 2, ... by first appearance), never as hashes. `tournament_standings` is the
cumulative table of each tournament of rounds (migration 006), per team of people and kind.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import astuple, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from arena import history_db
from arena import team_records as tr
from arena.history import MatchRecord
from arena.ingest import public_revision
from arena.standings import (
    MatchMeta,
    Standings,
    StandingsSettings,
    compute_standings,
    games_from_records,
    standings_history,
)

PUBLIC_TABLES = (
    "meta",
    "tournaments_public",
    "matches_public",
    "team_results",
    "team_series",
    "version_summary",
    "head_to_head",
    "leaderboard",
    "leaderboard_history",
    "tournament_rounds_public",
    "workshop_teams_public",
    "team_match_results_public",
    "team_records",
    "team_version_records",
    "tournament_standings",
)

# Revealed rounds' prompts and bots. The runner's build leaves them out (it has no prompts or bot files);
# the web adds them to the copy it serves (web/public_reveals.py), for rounds whose match is in
# matches_public (ended, so revealed) only.
REVEAL_TABLES = ("prompts", "bots")
REVEAL_DDL = {
    "prompts": (
        "prompt_id TEXT PRIMARY KEY, tournament_id TEXT NOT NULL, round INTEGER NOT NULL, team TEXT NOT NULL, "
        "author TEXT, sent_at TEXT, text TEXT, played INTEGER NOT NULL"
    ),
    "bots": (
        "tournament_id TEXT NOT NULL, round INTEGER NOT NULL, team TEXT NOT NULL, sha TEXT, origin TEXT, "
        "file TEXT, source TEXT, bytes INTEGER, PRIMARY KEY (tournament_id, round, team)"
    ),
}
ALL_PUBLIC_TABLES = PUBLIC_TABLES + REVEAL_TABLES

# Migration 006 statistics, in team_match_results_public and (summed) tournament_standings.
_STAT_DDL = (
    "units_killed INTEGER, units_lost INTEGER, buildings_destroyed INTEGER, buildings_lost INTEGER, "
    "units_trained INTEGER, buildings_built INTEGER, food_gathered INTEGER, wood_gathered INTEGER, "
    "stone_gathered INTEGER, metal_gathered INTEGER, food_spent INTEGER, wood_spent INTEGER, "
    "stone_spent INTEGER, metal_spent INTEGER"
)

_DDL = {
    "meta": "name TEXT PRIMARY KEY, value TEXT NOT NULL",
    "tournaments_public": "id TEXT PRIMARY KEY, name TEXT, status TEXT, started_at TEXT, ended_at TEXT",
    "matches_public": (
        "match_id TEXT PRIMARY KEY, kind TEXT, tournament_id TEXT, round INTEGER, "
        "pairing_id TEXT, map TEXT, seed INTEGER, ended_by TEXT, duration_s REAL, "
        "ended_at TEXT, winner TEXT"
    ),
    "team_results": (
        "match_id TEXT, kind TEXT, tournament_id TEXT, slug TEXT, name TEXT, civ TEXT, "
        "version_no INTEGER, placement INTEGER, result TEXT, kills INTEGER, losses INTEGER, "
        "gathered INTEGER, food INTEGER, wood INTEGER, stone INTEGER, metal INTEGER, "
        "pop_peak INTEGER, army_peak INTEGER, buildings_peak INTEGER, "
        "cc_destroyed INTEGER, cc_lost INTEGER, PRIMARY KEY (match_id, slug)"
    ),
    "team_series": (
        "match_id TEXT, slug TEXT, t_game REAL, food INTEGER, wood INTEGER, stone INTEGER, "
        "metal INTEGER, gathered INTEGER, pop INTEGER, army INTEGER, buildings INTEGER, "
        "kills INTEGER, losses INTEGER, cc_destroyed INTEGER, cc_lost INTEGER, "
        "PRIMARY KEY (match_id, slug, t_game)"
    ),
    "version_summary": (
        "tournament_id TEXT, slug TEXT, version INTEGER, accepted_at TEXT, games INTEGER, "
        "wins INTEGER, losses INTEGER, draws INTEGER, win_rate REAL, mean_kills REAL, "
        "mean_losses REAL, mean_gathered REAL, PRIMARY KEY (tournament_id, slug, version)"
    ),
    "head_to_head": (
        "tournament_id TEXT, slug TEXT, rival TEXT, my_version INTEGER, rival_version INTEGER, "
        "games INTEGER, wins INTEGER, losses INTEGER, draws INTEGER, pair_rate REAL, "
        "kills_for INTEGER, kills_against INTEGER, provisional INTEGER, "
        "PRIMARY KEY (tournament_id, slug, rival)"
    ),
    "leaderboard": (
        "tournament_id TEXT, rank INTEGER, slug TEXT, name TEXT, version INTEGER, score REAL, "
        "wins INTEGER, losses INTEGER, draws INTEGER, games INTEGER, games_vs_each_min INTEGER, "
        "kill_diff_per_game REAL, provisional INTEGER, PRIMARY KEY (tournament_id, slug)"
    ),
    "leaderboard_history": (
        "tournament_id TEXT, seq INTEGER, match_id TEXT, round INTEGER, ended_at TEXT, "
        "slug TEXT, rank INTEGER, score REAL, provisional INTEGER, "
        "PRIMARY KEY (tournament_id, seq, slug)"
    ),
    "tournament_rounds_public": (
        "tournament_id TEXT, n INTEGER, status TEXT, opened_at TEXT, closed_at TEXT, "
        "PRIMARY KEY (tournament_id, n)"
    ),
    "workshop_teams_public": (
        "team_id INTEGER PRIMARY KEY, name TEXT, members TEXT, nation TEXT, removed INTEGER, created_at TEXT"
    ),
    "team_match_results_public": (
        "match_id TEXT, kind TEXT, team_id INTEGER, team_name TEXT, members TEXT, slot TEXT, civ TEXT, "
        "version_no INTEGER, placement INTEGER, result TEXT, score REAL, eliminated_t REAL, ended_at TEXT, "
        "tournament_id TEXT, round INTEGER, points INTEGER, ended_by TEXT, " + _STAT_DDL + ", peak_population INTEGER, "
        "infantry_killed INTEGER, civilians_killed INTEGER, civic_centres_destroyed INTEGER, "
        "PRIMARY KEY (match_id, slot)"
    ),
    "team_records": (
        "team_id INTEGER, name TEXT, members TEXT, kind TEXT, games INTEGER, wins INTEGER, losses INTEGER, "
        "average_score REAL, average_placement REAL, best_placement INTEGER, nations TEXT, last_played_at TEXT, "
        "PRIMARY KEY (team_id, kind)"
    ),
    "team_version_records": (
        "team_id INTEGER, name TEXT, kind TEXT, version_no INTEGER, games INTEGER, wins INTEGER, losses INTEGER, "
        "average_score REAL, first_played_at TEXT, last_played_at TEXT, PRIMARY KEY (team_id, kind, version_no)"
    ),
    "tournament_standings": (
        "tournament_id TEXT, kind TEXT, rank INTEGER, slot TEXT, team_id INTEGER, name TEXT, members TEXT, "
        "infantry_killed INTEGER, civilians_killed INTEGER, civic_centres_destroyed INTEGER, rounds_won INTEGER, "
        "matches INTEGER, wins INTEGER, points INTEGER, average_placement REAL, best_placement INTEGER, average_score REAL, "
        + _STAT_DDL + ", resources_spent INTEGER, peak_population INTEGER, eliminations INTEGER, "
        "average_eliminated_t REAL, versions TEXT, nations TEXT, PRIMARY KEY (tournament_id, kind, slot)"
    ),
}


@dataclass(frozen=True)
class PublicBuild:
    """Where the public file was written, its revision, and rows per table."""

    path: Path
    revision: int
    counts: dict[str, int]


@dataclass(frozen=True)
class MatchRow:
    """One ``matches_public`` row."""

    match_id: str
    kind: str
    tournament_id: str
    round: int | None
    pairing_id: str | None
    map: str | None
    seed: int | None
    ended_by: str | None
    duration_s: float
    ended_at: str | None
    winner: str | None


def standings_settings(connection: sqlite3.Connection) -> StandingsSettings:
    """Standings quota and shrink from ``league_state`` (defaults 4 and 2)."""
    state = {row["key"]: row["value"] for row in connection.execute("SELECT key, value FROM league_state")}
    return StandingsSettings(
        quota=int(state.get("standings_quota", 4)),
        shrink=float(state.get("standings_shrink", 2)),
    )


def match_metas(connection: sqlite3.Connection) -> dict[str, MatchMeta]:
    """Kind, tournament, end reason, pairing and end time for every ended match, by id."""
    return {
        row["id"]: MatchMeta(
            row["kind"], row["tournament_id"], row["ended_by"], row["pairing_id"], row["ended_at"]
        )
        for row in connection.execute(
            "SELECT id, kind, tournament_id, ended_by, pairing_id, ended_at FROM matches "
            "WHERE status = 'ended'"
        )
    }


def version_map(connection: sqlite3.Connection) -> dict[str, int]:
    """Strategy version number by upload hash."""
    return {
        row["upload_hash"]: row["version_no"]
        for row in connection.execute("SELECT upload_hash, version_no FROM strategy_versions")
    }


def standings_from_db(connection: sqlite3.Connection) -> Standings:
    """Current standings computed from every ended match in the main database."""
    records = history_db.load_ended_records(connection)
    games = games_from_records(records, match_metas(connection), version_map(connection))
    return compute_standings(games, standings_settings(connection))


def _bool_row(row: Iterable[Any]) -> tuple[Any, ...]:
    return tuple(int(value) if isinstance(value, bool) else value for value in row)


def _insert(output: sqlite3.Connection, table: str, rows: Iterable[Sequence[Any]]) -> int:
    rows = [_bool_row(row) for row in rows]
    if rows:
        marks = ", ".join("?" * len(rows[0]))
        output.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)
    return len(rows)


def _match_rows(records: Sequence[MatchRecord], metas: dict[str, MatchMeta]) -> list[MatchRow]:
    return [
        MatchRow(
            record.id, metas[record.id].kind, metas[record.id].tournament_id, record.round,
            metas[record.id].pairing_id, record.map, record.seed, metas[record.id].ended_by,
            record.duration_s, record.ended_at, record.winner,
        )
        for record in records
        if record.id in metas
    ]


def build_public_db(connection: sqlite3.Connection, output_path: str | Path) -> PublicBuild:
    """Write ended-match stats to `output_path` atomically and return what was written."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_name(output_path.name + ".tmp")
    temporary_path.unlink(missing_ok=True)

    metas = match_metas(connection)
    versions = version_map(connection)
    settings = standings_settings(connection)
    records = tuple(
        record for record in history_db.load_ended_records(connection) if record.id in metas
    )
    games = games_from_records(records, metas, versions)
    standings = compute_standings(games, settings)
    accepted = {
        (row["team_slug"], row["version_no"]): row["accepted_at"]
        for row in connection.execute("SELECT team_slug, version_no, accepted_at FROM strategy_versions")
    }
    revision = public_revision(connection)

    output = sqlite3.connect(str(temporary_path))
    counts: dict[str, int] = {}
    try:
        output.execute("PRAGMA journal_mode = DELETE")
        for table in PUBLIC_TABLES:
            output.execute(f"CREATE TABLE {table} ({_DDL[table]})")
        counts["meta"] = _insert(
            output,
            "meta",
            [
                ("public_revision", str(revision)),
                ("built_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
                ("standings_quota", str(settings.quota)),
                ("standings_shrink", str(settings.shrink)),
            ],
        )
        counts["tournaments_public"] = _insert(
            output,
            "tournaments_public",
            [
                (row["id"], row["name"], row["status"], row["started_at"], row["ended_at"])
                for row in connection.execute(
                    "SELECT id, name, status, started_at, ended_at FROM tournaments ORDER BY id"
                )
            ],
        )
        counts["matches_public"] = _insert(
            output, "matches_public", [astuple(match_row) for match_row in _match_rows(records, metas)]
        )
        counts["team_results"] = _insert(
            output,
            "team_results",
            [
                (
                    record.id, metas[record.id].kind, metas[record.id].tournament_id,
                    result.slug, result.name, result.civ, versions.get(result.bot_sha or "", 0),
                    result.placement, result.result, result.kills, result.losses,
                    result.gathered, result.food, result.wood, result.stone, result.metal,
                    result.pop_peak, result.army_peak, result.buildings_peak,
                    result.cc_destroyed, result.cc_lost,
                )
                for record in records
                for result in record.results
            ],
        )
        counts["team_series"] = _insert(
            output,
            "team_series",
            [
                (
                    record.id, slug, point.t, point.food, point.wood, point.stone, point.metal,
                    point.gathered, point.pop, point.army, point.buildings, point.kills,
                    point.losses, point.cc_destroyed, point.cc_lost,
                )
                for record in records
                for slug, points in record.series.items()
                for point in points
            ],
        )
        counts["version_summary"] = _insert(
            output,
            "version_summary",
            [
                (version.tournament_id, version.slug, version.version,
                 accepted.get((version.slug, version.version)), *astuple(version)[3:])
                for version in standings.versions
            ],
        )
        counts["head_to_head"] = _insert(output, "head_to_head", [astuple(pair) for pair in standings.head_to_head])
        counts["leaderboard"] = _insert(output, "leaderboard", [astuple(row) for row in standings.rows])
        counts["leaderboard_history"] = _insert(
            output, "leaderboard_history", [astuple(entry) for entry in standings_history(games, settings)]
        )
        counts["tournament_rounds_public"] = _insert(
            output,
            "tournament_rounds_public",
            [
                (row["tournament_id"], row["n"], row["status"], row["opened_at"], row["closed_at"])
                for row in connection.execute(
                    "SELECT tournament_id, n, status, opened_at, closed_at FROM tournament_rounds "
                    "ORDER BY tournament_id, n"
                )
            ],
        )
        counts.update(_insert_team_tables(output, connection, set(metas)))
        output.commit()
    finally:
        output.close()
    os.replace(temporary_path, output_path)
    return PublicBuild(output_path, revision, counts)


def members_text(members: Sequence[str]) -> str:
    """Members as one readable, queryable string: `Ana, Bo, Chen`."""
    return ", ".join(members)


def team_table_rows(
    rows: Sequence[tr.ResultRow], teams: dict[int, tr.TeamIdentity], ended_match_ids: set[str]
) -> dict[str, list[tuple[Any, ...]]]:
    """Rows for the team-of-people tables. Pure; only ended matches; no hashes."""
    ended_rows = [row for row in rows if row.match_id in ended_match_ids]
    numbers = tr.version_numbers(ended_rows)
    return {
        "workshop_teams_public": [
            (team.id, team.name, members_text(team.members), team.slot, int(team.is_removed), None)
            for team in sorted(teams.values(), key=lambda team: team.id)
        ],
        "team_match_results_public": [
            (
                row.match_id, row.kind, row.workshop_team_id,
                teams[row.workshop_team_id].name if row.workshop_team_id in teams else None,
                members_text(teams[row.workshop_team_id].members) if row.workshop_team_id in teams else None,
                row.slot, row.civ, tr.version_of(row, numbers), row.placement, row.result, row.score,
                row.eliminated_t, row.ended_at, row.tournament_id, row.round, row.points, row.ended_by,
                *(getattr(row, name) for name in tr.STAT_COLUMNS),
                *(getattr(row, name) for name in tr.MAIN_METRICS),
            )
            for row in ended_rows
        ],
        "team_records": [
            (
                record.workshop_team_id, record.name, members_text(record.members), record.kind, record.games,
                record.wins, record.losses, record.average_score, record.average_placement,
                record.best_placement, ", ".join(record.nations), record.last_played_at,
            )
            for record in tr.team_records(ended_rows, teams)
        ],
        "team_version_records": [astuple(record) for record in tr.version_records(ended_rows, teams)],
        "tournament_standings": standings_table_rows(ended_rows, teams),
    }


def standings_table_rows(ended_rows: Sequence[tr.ResultRow], teams: dict[int, tr.TeamIdentity]) -> list[tuple[Any, ...]]:
    """`tournament_standings`: one row per (tournament, kind, team = nation slot). Pure."""
    scopes = sorted({(row.tournament_id, row.kind) for row in ended_rows if row.tournament_id})
    return [
        (
            standing.tournament_id, standing.kind, standing.rank, standing.slot, standing.workshop_team_id, standing.name,
            members_text(standing.members), standing.infantry_killed, standing.civilians_killed,
            standing.civic_centres_destroyed, standing.rounds_won, standing.matches, standing.wins, standing.points,
            standing.average_placement, standing.best_placement, standing.average_score,
            *(getattr(standing, name) for name in tr.SUMMED_STATS),
            standing.resources_spent, standing.peak_population, standing.eliminations, standing.average_eliminated_t,
            ", ".join(str(version) for version in standing.versions), ", ".join(standing.nations),
        )
        for tournament_id, kind in scopes
        for standing in tr.tournament_standings(ended_rows, teams, tournament_id, kind)
    ]


def _insert_team_tables(output: sqlite3.Connection, connection: sqlite3.Connection, ended_match_ids: set[str]) -> dict[str, int]:
    teams = tr.load_teams(connection)
    created = {}
    if tr.has_table(connection, "workshop_teams"):
        created = {row[0]: row[1] for row in connection.execute("SELECT id, created_at FROM workshop_teams")}
    table_rows = team_table_rows(tr.load_result_rows(connection), teams, ended_match_ids)
    table_rows["workshop_teams_public"] = [(*row[:5], created.get(row[0])) for row in table_rows["workshop_teams_public"]]
    return {table: _insert(output, table, rows) for table, rows in table_rows.items()}


def public_columns() -> dict[str, tuple[str, ...]]:
    """Column names per table of the runner's file (no prompts or code), for allow-lists and docs."""
    return _columns(PUBLIC_TABLES)


def served_columns() -> dict[str, tuple[str, ...]]:
    """Column names per table of the copy the web serves: the runner's tables plus the revealed prompts and bots."""
    return _columns(ALL_PUBLIC_TABLES)


def _columns(tables: Sequence[str]) -> dict[str, tuple[str, ...]]:
    scratch = sqlite3.connect(":memory:")
    try:
        definitions = {**_DDL, **REVEAL_DDL}
        for table in tables:
            scratch.execute(f"CREATE TABLE {table} ({definitions[table]})")
        return {
            table: tuple(info[1] for info in scratch.execute(f"PRAGMA table_info({table})"))
            for table in tables
        }
    finally:
        scratch.close()
