"""Per-team results for team-of-people statistics (Mason: track the people, not the nation).

Pure rules first, then the one SQLite writer. `team_match_results` (migration 005) gets one row
per slot per ended match, tied to the stable `workshop_teams.id` of the team that played it, so
wins, losses and average score roll up by team whichever nation (slot) or civ it played.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import snapshot_deaths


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


def match_points(placement: int, team_count: int) -> int:
    """Placement points: 8 for first of 8, down to 1 for last. Summed over the tournament."""
    return max(1, team_count - placement + 1)


RESOURCES = ("food", "wood", "stone", "metal")


def _total(counter: Any) -> int | None:
    """A StatisticsTracker counter: {"total": n, "Infantry": ...} or a plain number."""
    if isinstance(counter, Mapping):
        counter = counter.get("total")
    try:
        return int(counter) if counter is not None else None
    except (TypeError, ValueError):
        return None


def engine_stat_columns(statistics: Mapping[str, Any] | None) -> dict[str, int | None]:
    """team_match_results columns (migration 006) from one player's StatisticsTracker.GetStatistics()."""
    stats = statistics or {}
    gathered = stats.get("resourcesGathered") or {}
    used = stats.get("resourcesUsed") or {}
    columns: dict[str, int | None] = {
        "units_killed": _total(stats.get("enemyUnitsKilled")),
        "units_lost": _total(stats.get("unitsLost")),
        "buildings_destroyed": _total(stats.get("enemyBuildingsDestroyed")),
        "buildings_lost": _total(stats.get("buildingsLost")),
        "units_trained": _total(stats.get("unitsTrained")),
        "buildings_built": _total(stats.get("buildingsConstructed")),
    }
    for resource in RESOURCES:
        columns[f"{resource}_gathered"] = _total(gathered.get(resource)) if gathered else None
        columns[f"{resource}_spent"] = _total(used.get(resource)) if used else None
    return columns


STAT_COLUMNS = tuple(engine_stat_columns({}).keys())


def with_snapshot_deaths(stats: Mapping[str, int | None], from_snapshots: Mapping[str, int]) -> dict[str, int | None]:
    """Kill and loss columns from the snapshots wherever the engine's counter says 0 or nothing
    (it read 0 all match in the Dec 17 rehearsals). A real engine count wins. Pure."""
    return {**stats, **{name: value for name, value in from_snapshots.items() if not stats.get(name)}}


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


def record_team_results(connection: sqlite3.Connection, match_id: str, engine_stats: Mapping[str, Mapping[str, Any]] | None = None) -> int:
    """Write `team_match_results` for one ended match from history_results (+ the engine's final
    statistics per slot, when given). Idempotent."""
    connection.row_factory = sqlite3.Row
    match = connection.execute("SELECT kind, ended_at, tournament_id, round, ended_by FROM matches WHERE id = ?", (match_id,)).fetchone()
    results = connection.execute(
        "SELECT slug, civ, placement, result, bot_sha, pop_peak FROM history_results WHERE match_id = ? ORDER BY placement", (match_id,)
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
    deaths = snapshot_deaths.match_deaths(snapshot_deaths.load_frames(connection, match_id))
    connection.execute("DELETE FROM team_match_results WHERE match_id = ?", (match_id,))
    tournament_id = match["tournament_id"] if match["tournament_id"] not in (None, "default") else None
    for row in results:
        stats = engine_stat_columns((engine_stats or {}).get(row["slug"])) if engine_stats else dict.fromkeys(STAT_COLUMNS)
        stats = with_snapshot_deaths(stats, deaths.columns(row["slug"]))
        values = {
            "match_id": match_id, "slot": row["slug"], "civ": row["civ"], "workshop_team_id": team_ids.get(row["slug"]),
            "kind": match["kind"], "bot_sha256": row["bot_sha"], "placement": int(row["placement"]), "result": row["result"],
            "score": match_score(int(row["placement"]), len(results)),
            "eliminated_t": elimination_time(samples.get(row["slug"], ())) if row["result"] == "eliminated" else None,
            "ended_at": match["ended_at"], "tournament_id": tournament_id, "round": match["round"],
            "points": match_points(int(row["placement"]), len(results)), "ended_by": match["ended_by"],
            "peak_population": row["pop_peak"], **stats,
        }
        connection.execute(
            f"INSERT INTO team_match_results ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})", tuple(values.values())
        )
    connection.commit()
    return len(results)


DEATH_COLUMNS = ("units_killed", "units_lost", "buildings_destroyed", "buildings_lost")


def backfill_deaths(connection: sqlite3.Connection, match_id: str) -> int:
    """Fill a stored match's kill and loss columns from its snapshots where they are 0 or NULL (the
    engine's counters read 0). Every other column is left alone. Returns the rows changed."""
    deaths = snapshot_deaths.match_deaths(snapshot_deaths.load_frames(connection, match_id))
    changed = 0
    for slot, *current in connection.execute(
        f"SELECT slot, {', '.join(DEATH_COLUMNS)} FROM team_match_results WHERE match_id = ?", (match_id,)
    ).fetchall():
        filled = with_snapshot_deaths(dict(zip(DEATH_COLUMNS, current)), deaths.columns(slot))
        if list(filled.values()) != list(current):
            connection.execute(
                f"UPDATE team_match_results SET {', '.join(f'{name} = ?' for name in DEATH_COLUMNS)} WHERE match_id = ? AND slot = ?",
                (*filled.values(), match_id, slot),
            )
            changed += 1
    connection.commit()
    return changed


def slot_teams(connection: sqlite3.Connection) -> dict[str, tuple[int, str]]:
    """Slot -> (workshop team id, team name) for the teams holding a slot now."""
    try:
        rows = connection.execute("SELECT id, name, slot FROM workshop_teams WHERE slot IS NOT NULL AND removed_at IS NULL").fetchall()
    except sqlite3.Error:
        return {}
    return {str(row[2]): (int(row[0]), str(row[1])) for row in rows}
