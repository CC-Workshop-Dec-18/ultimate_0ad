"""Per-team results for team-of-people statistics (Mason: track the people, not the nation).

Pure rules first, then the one SQLite writer. `team_match_results` (migration 005) gets one row
per slot per ended match, tied to the stable `workshop_teams.id` of the team that played it, so
wins, losses and average score roll up by team whichever nation (slot) or civ it played.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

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


def _total(counter: Any, every: str = "") -> int | None:
    """A StatisticsTracker counter: {"total": n, "Unit": n, "Infantry": ...} or a plain number.

    0 A.D. R28 never raises `total` for kills and losses (KilledEntity and LostEntity only count per
    class), so it read 0 all match. `every` names the class every counted entity has (`Unit` or
    `Structure`): its count is the real total."""
    if isinstance(counter, Mapping):
        whole = counter.get(every) if every else None
        counter = whole if whole else counter.get("total")
    try:
        return int(counter) if counter is not None else None
    except (TypeError, ValueError):
        return None


# Classes in the engine's StatisticsTracker <UnitClasses> that are not civilians (no R28 template
# has the `Civilian` class, so the engine's own civilian counter is always 0).
MILITARY_COUNTER_CLASSES = ("Infantry", "Cavalry", "Siege", "Ship")


def engine_kill_counts(statistics: Mapping[str, Any] | None) -> dict[str, int | None]:
    """Kills and losses from one player's StatisticsTracker counters, by what was killed. Pure.

    Whose kill it is: the engine's own rule (Health.KilledBy, R28 simulation/components/Health.js):
    the KILLER's player gets `enemyUnitsKilled` / `enemyBuildingsDestroyed`, by the victim's classes,
    and the victim's player gets `unitsLost` / `buildingsLost`. The killer is whatever made the last
    hit: a unit, a tower, a fortress or a civic centre's arrows. So a team that holds its civic centre
    against an attack is credited with every attacker its arrows kill (live T20261218-014111 round 1:
    206 of Rome's 215 losses fell within 40 m of Athens's civic centre; Athens, with 12 soldiers at
    most, has 202 infantry kills, and that is right).

    `infantryKilled` is the engine's `Infantry` class: citizen and champion infantry and infantry
    heroes; cavalry (citizen, champion, hero), siege and ships are not infantry. `civiliansKilled` is
    every unit kill that was not infantry, cavalry, siege or a ship: women and traders (and the rare
    war elephant or dog, which the counters cannot tell apart). `civicCentresDestroyed` is civic
    centres destroyed plus civic centres captured (a capture is `buildingsCaptured`, not a kill, in the
    engine)."""
    stats = statistics or {}
    killed = stats.get("enemyUnitsKilled")
    units = _total(killed, "Unit")
    military = [_counter_class(killed, name) for name in MILITARY_COUNTER_CLASSES]
    civilians = None if units is None or not isinstance(killed, Mapping) else max(0, units - sum(value or 0 for value in military))
    return {
        "enemyUnitsKilled": units,
        "unitsLost": _total(stats.get("unitsLost"), "Unit"),
        "enemyBuildingsDestroyed": _total(stats.get("enemyBuildingsDestroyed"), "Structure"),
        "buildingsLost": _total(stats.get("buildingsLost"), "Structure"),
        "infantryKilled": _counter_class(killed, "Infantry"),
        "civiliansKilled": civilians,
        "civicCentresDestroyed": _sum_measured(
            _counter_class(stats.get("enemyBuildingsDestroyed"), "CivCentre"),
            _counter_class(stats.get("buildingsCaptured"), "CivCentre"),
        ),
    }


def _sum_measured(*values: int | None) -> int | None:
    measured = [value for value in values if value is not None]
    return sum(measured) if measured else None


def _counter_class(counter: Any, name: str) -> int | None:
    if not isinstance(counter, Mapping) or counter.get(name) is None:
        return None
    try:
        return int(counter[name])
    except (TypeError, ValueError):
        return None


def engine_stat_columns(statistics: Mapping[str, Any] | None) -> dict[str, int | None]:
    """team_match_results columns (migration 006) from one player's StatisticsTracker.GetStatistics()."""
    stats = statistics or {}
    gathered = stats.get("resourcesGathered") or {}
    used = stats.get("resourcesUsed") or {}
    counts = engine_kill_counts(stats)
    columns: dict[str, int | None] = {
        "units_killed": counts["enemyUnitsKilled"],
        "units_lost": counts["unitsLost"],
        "buildings_destroyed": counts["enemyBuildingsDestroyed"],
        "buildings_lost": counts["buildingsLost"],
        "infantry_killed": counts["infantryKilled"],
        "civilians_killed": counts["civiliansKilled"],
        "civic_centres_destroyed": counts["civicCentresDestroyed"],
        "units_trained": _total(stats.get("unitsTrained")),
        "buildings_built": _total(stats.get("buildingsConstructed")),
    }
    for resource in RESOURCES:
        columns[f"{resource}_gathered"] = _total(gathered.get(resource)) if gathered else None
        columns[f"{resource}_spent"] = _total(used.get(resource)) if used else None
    return columns


STAT_COLUMNS = tuple(engine_stat_columns({}).keys())


DEATH_COLUMNS = (
    "units_killed", "units_lost", "buildings_destroyed", "buildings_lost",
    "infantry_killed", "civilians_killed", "civic_centres_destroyed",
)


def engine_counted(stats_by_slot: Iterable[Mapping[str, int | None]]) -> bool:
    """Whether the engine's kill and loss counters worked in this match: some team has a kill or a
    loss in them. In the Dec 17 rehearsals they read 0 for every team all match. Pure."""
    return any(stats.get(name) for stats in stats_by_slot for name in DEATH_COLUMNS)


def with_snapshot_deaths(
    stats: Mapping[str, int | None], from_snapshots: Mapping[str, int], counted: bool = False,
) -> dict[str, int | None]:
    """Kill and loss columns from the snapshots where the engine did not count them. Pure.

    `counted` (see `engine_counted`): the engine's counters worked in this match, so its 0 is a real
    0 (a team that killed nothing) and only a column it did not report at all is filled. The snapshot
    ledger credits whoever's unit stood nearest a death, which can be a bystander and is never a tower
    or a civic centre, so it must not replace a real engine count. Otherwise (counters dead) every 0
    or missing column is filled from the snapshots."""
    def missing(name: str) -> bool:
        return stats.get(name) is None if counted else not stats.get(name)

    return {**stats, **{name: value for name, value in from_snapshots.items() if missing(name)}}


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
    present = {str(info[1]) for info in connection.execute("PRAGMA table_info(team_match_results)")}
    connection.execute("DELETE FROM team_match_results WHERE match_id = ?", (match_id,))
    tournament_id = match["tournament_id"] if match["tournament_id"] not in (None, "default") else None
    engine_columns = {
        row["slug"]: engine_stat_columns((engine_stats or {}).get(row["slug"])) if engine_stats else dict.fromkeys(STAT_COLUMNS)
        for row in results
    }
    counted = engine_counted(engine_columns.values())
    for row in results:
        stats = with_snapshot_deaths(engine_columns[row["slug"]], deaths.columns(row["slug"]), counted)
        values = {
            "match_id": match_id, "slot": row["slug"], "civ": row["civ"], "workshop_team_id": team_ids.get(row["slug"]),
            "kind": match["kind"], "bot_sha256": row["bot_sha"], "placement": int(row["placement"]), "result": row["result"],
            "score": match_score(int(row["placement"]), len(results)),
            "eliminated_t": elimination_time(samples.get(row["slug"], ())) if row["result"] == "eliminated" else None,
            "ended_at": match["ended_at"], "tournament_id": tournament_id, "round": match["round"],
            "points": match_points(int(row["placement"]), len(results)), "ended_by": match["ended_by"],
            "peak_population": row["pop_peak"], **stats,
        }
        values = {name: value for name, value in values.items() if name in present}  # a database before 008
        connection.execute(
            f"INSERT INTO team_match_results ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})", tuple(values.values())
        )
    connection.commit()
    backfill_series_kills(connection, match_id)
    align_centre_counts(connection, match_id)
    return len(results)


def backfill_deaths(connection: sqlite3.Connection, match_id: str) -> int:
    """Fill a stored match's kill and loss columns from its snapshots where they are 0 or NULL (the
    engine's counters read 0). Every other column is left alone. Returns the rows changed."""
    deaths = snapshot_deaths.match_deaths(snapshot_deaths.load_frames(connection, match_id))
    present = {str(info[1]) for info in connection.execute("PRAGMA table_info(team_match_results)")}
    columns = [name for name in DEATH_COLUMNS if name in present]
    changed = 0
    stored = [
        (slot, dict(zip(columns, current)))
        for slot, *current in connection.execute(
            f"SELECT slot, {', '.join(columns)} FROM team_match_results WHERE match_id = ?", (match_id,)
        ).fetchall()
    ]
    counted = engine_counted(values for _slot, values in stored)
    for slot, values in stored:
        current = list(values.values())
        measured = {name: value for name, value in deaths.columns(slot).items() if name in present}
        filled = with_snapshot_deaths(values, measured, counted)
        if list(filled.values()) != list(current):
            connection.execute(
                f"UPDATE team_match_results SET {', '.join(f'{name} = ?' for name in columns)} WHERE match_id = ? AND slot = ?",
                (*filled.values(), match_id, slot),
            )
            changed += 1
    connection.commit()
    return changed


def backfill_series_kills(connection: sqlite3.Connection, match_id: str) -> int:
    """The Past matches page's kills chart and top killer read `history_series` / `history_results`
    kills and losses, which came from the engine's per-tick counters (0 all match before the R28
    class-counter fix). Where a team's series reads 0 all match, fill it from the snapshot ledger, by
    time. A real engine series is left alone. Returns the teams changed."""
    deaths = snapshot_deaths.match_deaths(snapshot_deaths.load_frames(connection, match_id))
    if not deaths.seen_slots:
        return 0
    changed = 0
    slugs = [row[0] for row in connection.execute("SELECT DISTINCT slug FROM history_series WHERE match_id = ?", (match_id,))]
    for slug in slugs:
        if slug not in deaths.seen_slots:
            continue
        measured = connection.execute(
            "SELECT MAX(kills), MAX(losses) FROM history_series WHERE match_id = ? AND slug = ?", (match_id, slug)
        ).fetchone()
        kill_times, loss_times = deaths.units.kill_times.get(slug, ()), deaths.units.loss_times.get(slug, ())
        fill_kills, fill_losses = not measured[0] and bool(kill_times), not measured[1] and bool(loss_times)
        if not (fill_kills or fill_losses):
            continue
        for (t_game,) in connection.execute("SELECT t_game FROM history_series WHERE match_id = ? AND slug = ?", (match_id, slug)).fetchall():
            if fill_kills:
                connection.execute("UPDATE history_series SET kills = ? WHERE match_id = ? AND slug = ? AND t_game = ?",
                                   (snapshot_deaths.count_by(kill_times, t_game), match_id, slug, t_game))
            if fill_losses:
                connection.execute("UPDATE history_series SET losses = ? WHERE match_id = ? AND slug = ? AND t_game = ?",
                                   (snapshot_deaths.count_by(loss_times, t_game), match_id, slug, t_game))
        if fill_kills:
            connection.execute("UPDATE history_results SET kills = ? WHERE match_id = ? AND slug = ? AND kills = 0", (len(kill_times), match_id, slug))
        if fill_losses:
            connection.execute("UPDATE history_results SET losses = ? WHERE match_id = ? AND slug = ? AND losses = 0", (len(loss_times), match_id, slug))
        changed += 1
    connection.commit()
    return changed


def align_centre_counts(connection: sqlite3.Connection, match_id: str) -> int:
    """history_results.cc_destroyed takes the per-match civic_centres_destroyed where they disagree.

    The history row counts "lost a civic centre" events with a known killer; the per-match row counts the
    engine's CivCentre kills. Live, the events said nobody while the engine said 1, so the API carried two
    different numbers for one thing (run 4 finding #17). The engine's count wins. Returns the rows changed.
    """
    try:
        cursor = connection.execute(
            "UPDATE history_results SET cc_destroyed = ("
            " SELECT r.civic_centres_destroyed FROM team_match_results r WHERE r.match_id = history_results.match_id AND r.slot = history_results.slug)"
            " WHERE match_id = ? AND EXISTS (SELECT 1 FROM team_match_results r WHERE r.match_id = history_results.match_id"
            " AND r.slot = history_results.slug AND r.civic_centres_destroyed IS NOT NULL AND r.civic_centres_destroyed != history_results.cc_destroyed)",
            (match_id,),
        )
    except sqlite3.Error:
        return 0
    connection.commit()
    return cursor.rowcount


def slot_teams(connection: sqlite3.Connection) -> dict[str, tuple[int, str]]:
    """Slot -> (workshop team id, team name) for the teams holding a slot now."""
    try:
        rows = connection.execute("SELECT id, name, slot FROM workshop_teams WHERE slot IS NOT NULL AND removed_at IS NULL").fetchall()
    except sqlite3.Error:
        return {}
    return {str(row[2]): (int(row[0]), str(row[1])) for row in rows}
