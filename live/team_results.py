"""Per-team results for team-of-people statistics (Mason: track the people, not the nation).

Pure rules first, then the one SQLite writer. `team_match_results` (migration 005) gets one row
per slot per ended match, tied to the stable `workshop_teams.id` of the team that played it, so
wins, losses and average score roll up by team whichever nation (slot) or civ it played.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Mapping, Sequence


@dataclass(frozen=True)
class Standing:
    """One slot at the moment a match is stopped by its time limit."""

    slug: str
    is_defeated: bool
    population: int
    kills: int


@dataclass(frozen=True)
class SeriesSample:
    t_game: float
    population: int
    civic_centres_lost: int


def match_score(placement: int, team_count: int) -> float:
    """Share of rivals outlasted: 1.0 for the winner, 0.0 for last place, comparable across match sizes."""
    if team_count <= 1:
        return 1.0
    return round((team_count - placement) / (team_count - 1), 4)


def timeout_winner(standings: Sequence[Standing]) -> str | None:
    """Highest score when the time limit hits: still standing, then population, then kills."""
    standing = [s for s in standings if not s.is_defeated]
    if not standing:
        return None
    return sorted(standing, key=lambda s: (-s.population, -s.kills, s.slug))[0].slug


def elimination_time(samples: Sequence[SeriesSample]) -> float | None:
    """Game seconds of the first sample from which the slot stays out (no population, a civic centre lost)."""
    eliminated_since: float | None = None
    for sample in samples:
        if sample.population == 0 and sample.civic_centres_lost > 0:
            eliminated_since = sample.t_game if eliminated_since is None else eliminated_since
        else:
            eliminated_since = None
    return eliminated_since


def record_team_results(connection: sqlite3.Connection, match_id: str) -> int:
    """Write `team_match_results` for one ended match from history_results. Idempotent."""
    connection.row_factory = sqlite3.Row
    match = connection.execute("SELECT kind, ended_at FROM matches WHERE id = ?", (match_id,)).fetchone()
    results = connection.execute(
        "SELECT slug, civ, placement, result, bot_sha FROM history_results WHERE match_id = ? ORDER BY placement", (match_id,)
    ).fetchall()
    if match is None or not results:
        return 0
    team_ids: Mapping[str, int | None] = {
        row["slug"]: row["workshop_team_id"]
        for row in connection.execute("SELECT slug, workshop_team_id FROM teams WHERE match_id = ?", (match_id,))
    }
    samples: dict[str, list[SeriesSample]] = {}
    for row in connection.execute("SELECT slug, t_game, pop, cc_lost FROM history_series WHERE match_id = ? ORDER BY t_game", (match_id,)):
        samples.setdefault(row["slug"], []).append(SeriesSample(float(row["t_game"]), int(row["pop"]), int(row["cc_lost"])))
    connection.execute("DELETE FROM team_match_results WHERE match_id = ?", (match_id,))
    for row in results:
        connection.execute(
            "INSERT INTO team_match_results (match_id, slot, civ, workshop_team_id, kind, bot_sha256, placement, result, score, eliminated_t, ended_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                match_id, row["slug"], row["civ"], team_ids.get(row["slug"]), match["kind"], row["bot_sha"],
                int(row["placement"]), row["result"], match_score(int(row["placement"]), len(results)),
                elimination_time(samples.get(row["slug"], ())) if row["result"] == "eliminated" else None, match["ended_at"],
            ),
        )
    connection.commit()
    return len(results)


def slot_teams(connection: sqlite3.Connection) -> dict[str, tuple[int, str]]:
    """Slot -> (workshop team id, team name) for the teams holding a slot now."""
    try:
        rows = connection.execute("SELECT id, name, slot FROM workshop_teams WHERE slot IS NOT NULL AND removed_at IS NULL").fetchall()
    except sqlite3.Error:
        return {}
    return {str(row[2]): (int(row[0]), str(row[1])) for row in rows}
