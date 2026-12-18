"""Team-of-people statistics: wins, losses, average score and per-bot-version records.

Stats follow the stable `workshop_teams.id`, not the nation slot a team happened to play, and
main games (`kind = 'live'`) are kept apart from the fast practice lane (`kind = 'scrimmage'`).
Rows come from `team_match_results` (written by the runner after each ended match, migration 005;
migration 006 adds the tournament, round, points and the engine's end-of-match statistics).
`tournament_standings` is the cumulative table of a tournament of rounds, per team of people.

Pure functions over frozen dataclasses; `load_result_rows` / `load_teams` are the only I/O.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

STARTER_VERSION = 0  # the house starter bot (bot_sha256 '' or NULL)


@dataclass(frozen=True)
class ResultRow:
    """One slot in one ended match (a `team_match_results` row)."""

    match_id: str
    slot: str
    civ: str | None
    workshop_team_id: int | None
    kind: str
    bot_sha256: str | None
    placement: int
    result: str
    score: float
    eliminated_t: float | None
    ended_at: str | None
    # Migration 006 (NULL = not measured: older history, or the engine gave no statistics).
    tournament_id: str | None = None
    round: int | None = None
    points: int | None = None
    ended_by: str | None = None
    units_killed: int | None = None
    units_lost: int | None = None
    buildings_destroyed: int | None = None
    buildings_lost: int | None = None
    units_trained: int | None = None
    buildings_built: int | None = None
    food_gathered: int | None = None
    wood_gathered: int | None = None
    stone_gathered: int | None = None
    metal_gathered: int | None = None
    food_spent: int | None = None
    wood_spent: int | None = None
    stone_spent: int | None = None
    metal_spent: int | None = None
    peak_population: int | None = None
    # Migration 008: the main standings metrics (NULL = not measured).
    infantry_killed: int | None = None
    civilians_killed: int | None = None
    civic_centres_destroyed: int | None = None


BASE_COLUMNS = (
    "match_id", "slot", "civ", "workshop_team_id", "kind", "bot_sha256", "placement", "result", "score",
    "eliminated_t", "ended_at",
)
TOURNAMENT_COLUMNS = ("tournament_id", "round", "points", "ended_by")
RESOURCES = ("food", "wood", "stone", "metal")
# Summed over a tournament (peak_population is a maximum instead).
SUMMED_STATS = (
    "units_killed", "units_lost", "buildings_destroyed", "buildings_lost", "units_trained", "buildings_built",
    *(f"{resource}_gathered" for resource in RESOURCES),
    *(f"{resource}_spent" for resource in RESOURCES),
)
STAT_COLUMNS = (*SUMMED_STATS, "peak_population")
# The main standings metrics, in display order (Mason, Dec 17); rounds won is the count of wins.
MAIN_METRICS = ("infantry_killed", "civilians_killed", "civic_centres_destroyed")
# The one ranking rule, shown word for word on every standings view (the payloads carry it).
RANKING_RULE = (
    "How ranking works: rounds won, then points (each match: 8 for 1st of 8 down to 1 for last), then infantry "
    "kills, civilian kills, civic centres destroyed. A kill counts whoever made it, units, towers or a civic centre's arrows."
)
RESULT_COLUMNS = (*BASE_COLUMNS, *TOURNAMENT_COLUMNS, *STAT_COLUMNS, *MAIN_METRICS)


@dataclass(frozen=True)
class TeamIdentity:
    id: int
    name: str
    members: tuple[str, ...]
    slot: str | None
    is_removed: bool = False


@dataclass(frozen=True)
class TeamRecord:
    """A team's record in one kind of match."""

    workshop_team_id: int
    name: str
    members: tuple[str, ...]
    kind: str
    games: int
    wins: int
    losses: int
    average_score: float
    average_placement: float
    best_placement: int
    nations: tuple[str, ...]
    last_played_at: str | None


@dataclass(frozen=True)
class VersionRecord:
    """A team's record with one bot version in one kind of match."""

    workshop_team_id: int
    name: str
    kind: str
    version_no: int
    games: int
    wins: int
    losses: int
    average_score: float
    first_played_at: str | None
    last_played_at: str | None


def chronological(rows: Iterable[ResultRow]) -> list[ResultRow]:
    return sorted(rows, key=lambda row: (row.ended_at or "", row.match_id, row.slot))


STARTER_SHA_MARKERS = frozenset({"", "starter"})  # the runner records a starter pin's sha as "starter"


def is_starter_bot(bot_sha256: str | None) -> bool:
    """True for the house starter bot: no hash, or the runner's ``"starter"`` marker."""
    return (bot_sha256 or "") in STARTER_SHA_MARKERS


def version_numbers(rows: Iterable[ResultRow]) -> dict[tuple[int, str], int]:
    """(team id, bot hash) -> 1, 2, ... by first appearance, across both kinds. Starter is 0."""
    numbers: dict[tuple[int, str], int] = {}
    next_number: dict[int, int] = {}
    for row in chronological(rows):
        if row.workshop_team_id is None or is_starter_bot(row.bot_sha256):
            continue
        version_key = (row.workshop_team_id, row.bot_sha256 or "")
        if version_key not in numbers:
            next_number[row.workshop_team_id] = next_number.get(row.workshop_team_id, 0) + 1
            numbers[version_key] = next_number[row.workshop_team_id]
    return numbers


def version_of(row: ResultRow, numbers: Mapping[tuple[int, str], int]) -> int:
    if row.workshop_team_id is None or is_starter_bot(row.bot_sha256):
        return STARTER_VERSION
    return numbers.get((row.workshop_team_id, row.bot_sha256 or ""), STARTER_VERSION)


def is_win(row: ResultRow) -> bool:
    return row.result == "win"


def _mean(values: Sequence[float]) -> float:
    return round(sum(values) / len(values), 4) if values else 0.0


def team_records(rows: Iterable[ResultRow], teams: Mapping[int, TeamIdentity]) -> tuple[TeamRecord, ...]:
    """One record per (team, kind). Rows without a team (house bot, old history) are skipped."""
    grouped: dict[tuple[int, str], list[ResultRow]] = {}
    for row in chronological(rows):
        if row.workshop_team_id is None or row.workshop_team_id not in teams:
            continue
        grouped.setdefault((row.workshop_team_id, row.kind), []).append(row)
    records = []
    for (team_id, kind), team_rows in grouped.items():
        identity = teams[team_id]
        wins = sum(1 for row in team_rows if is_win(row))
        records.append(
            TeamRecord(
                workshop_team_id=team_id,
                name=identity.name,
                members=identity.members,
                kind=kind,
                games=len(team_rows),
                wins=wins,
                losses=len(team_rows) - wins,
                average_score=_mean([row.score for row in team_rows]),
                average_placement=_mean([float(row.placement) for row in team_rows]),
                best_placement=min(row.placement for row in team_rows),
                nations=tuple(dict.fromkeys(row.slot for row in team_rows)),
                last_played_at=team_rows[-1].ended_at,
            )
        )
    return tuple(sorted(records, key=lambda record: (record.kind, -record.wins, -record.average_score, record.name.casefold())))


def version_records(rows: Iterable[ResultRow], teams: Mapping[int, TeamIdentity]) -> tuple[VersionRecord, ...]:
    """One record per (team, kind, bot version)."""
    ordered = chronological(rows)
    numbers = version_numbers(ordered)
    grouped: dict[tuple[int, str, int], list[ResultRow]] = {}
    for row in ordered:
        if row.workshop_team_id is None or row.workshop_team_id not in teams:
            continue
        grouped.setdefault((row.workshop_team_id, row.kind, version_of(row, numbers)), []).append(row)
    records = []
    for (team_id, kind, version_no), version_rows in grouped.items():
        wins = sum(1 for row in version_rows if is_win(row))
        records.append(
            VersionRecord(
                workshop_team_id=team_id,
                name=teams[team_id].name,
                kind=kind,
                version_no=version_no,
                games=len(version_rows),
                wins=wins,
                losses=len(version_rows) - wins,
                average_score=_mean([row.score for row in version_rows]),
                first_played_at=version_rows[0].ended_at,
                last_played_at=version_rows[-1].ended_at,
            )
        )
    return tuple(sorted(records, key=lambda record: (record.workshop_team_id, record.kind, record.version_no)))


def record_to_json(record: TeamRecord | VersionRecord) -> dict:
    from dataclasses import asdict

    out = asdict(record)
    for name in ("members", "nations"):
        if name in out:
            out[name] = list(out[name])
    return out


# ---- tournament standings (Mason's tournament of rounds) -------------------------------


@dataclass(frozen=True)
class RoundResult:
    """How one team of people did in one match of the tournament."""

    round: int | None
    match_id: str
    slot: str
    placement: int
    teams_in_match: int
    points: int
    result: str
    ended_by: str | None
    version_no: int
    score: float
    eliminated_t: float | None


@dataclass(frozen=True)
class StandingRow:
    """One team's (nation slot's) cumulative line in a tournament. Stats are None until measured.

    The team is the slot (rome, athens, ...) whether or not anyone has joined it; `members` are the
    people on it now, as extra information."""

    rank: int
    workshop_team_id: int | None
    name: str
    members: tuple[str, ...]
    tournament_id: str | None
    kind: str
    matches: int
    wins: int
    points: int
    average_placement: float | None
    best_placement: int | None
    average_score: float | None
    units_killed: int | None
    units_lost: int | None
    buildings_destroyed: int | None
    buildings_lost: int | None
    units_trained: int | None
    buildings_built: int | None
    food_gathered: int | None
    wood_gathered: int | None
    stone_gathered: int | None
    metal_gathered: int | None
    food_spent: int | None
    wood_spent: int | None
    stone_spent: int | None
    metal_spent: int | None
    resources_spent: int | None
    peak_population: int | None
    eliminations: int
    average_eliminated_t: float | None
    versions: tuple[int, ...]
    nations: tuple[str, ...]
    rounds: tuple[RoundResult, ...]
    slot: str = ""
    infantry_killed: int | None = None
    civilians_killed: int | None = None
    civic_centres_destroyed: int | None = None
    rounds_won: int = 0


def placement_points(placement: int, teams_in_match: int) -> int:
    """8 for first of 8 down to 1 for last; the same rule the runner writes (migration 006)."""
    return max(1, teams_in_match - placement + 1)


def points_of(row: ResultRow, teams_in_match: int) -> int:
    return row.points if row.points is not None else placement_points(row.placement, teams_in_match)


def sum_measured(values: Iterable[int | None]) -> int | None:
    """Sum of the measured values; None when none was measured (not 0: unknown is not zero)."""
    measured = [value for value in values if value is not None]
    return sum(measured) if measured else None


def max_measured(values: Iterable[int | None]) -> int | None:
    measured = [value for value in values if value is not None]
    return max(measured) if measured else None


def latest_tournament_id(rows: Iterable[ResultRow], kind: str = "live") -> str | None:
    """The tournament of the newest result of this kind, or None if no result has one."""
    tagged = [row for row in chronological(rows) if row.kind == kind and row.tournament_id]
    return tagged[-1].tournament_id if tagged else None


def standing_sort_key(row: StandingRow) -> tuple:
    """Rounds won, then points, then the main kill metrics (infantry killed, civilians killed, civic
    centres destroyed), then the name. The table shows the four main metrics first, in Mason's order;
    the rank follows rounds won and points, so a round's winner never ranks last (run 4 finding #5)."""
    return (
        -row.rounds_won, -row.points,
        -(row.infantry_killed or 0), -(row.civilians_killed or 0), -(row.civic_centres_destroyed or 0),
        row.name.casefold(),
    )


def slot_members(teams: Mapping[int, TeamIdentity]) -> dict[str, tuple[int, tuple[str, ...]]]:
    """slot -> (workshop team id, people) for the team holding each slot now. Pure."""
    return {identity.slot: (team_id, identity.members) for team_id, identity in teams.items() if identity.slot and not identity.is_removed}


def tournament_standings(
    rows: Iterable[ResultRow],
    teams: Mapping[int, TeamIdentity],
    tournament_id: str | None,
    kind: str = "live",
    include_team_ids: Iterable[int] = (),
    include_slots: Iterable[str] = (),
    slot_names: Mapping[str, str] | None = None,
) -> tuple[StandingRow, ...]:
    """Cumulative standings of one tournament and kind, per team (nation slot), ranked. Pure.

    Every slot that played counts, with people on it or not (the house starter plays an empty one).
    `include_slots` (and the slots of `include_team_ids`) are shown with an empty line before their
    first match. `slot_names` gives each slot's nation name (default: the team's name, else the slot).
    """
    all_rows = chronological(rows)
    numbers = version_numbers(all_rows)
    in_scope = [row for row in all_rows if row.kind == kind and row.tournament_id == tournament_id]
    teams_in_match: dict[str, int] = {}
    for row in in_scope:
        teams_in_match[row.match_id] = teams_in_match.get(row.match_id, 0) + 1
    holders = slot_members(teams)
    extra_slots = [*include_slots, *(teams[team_id].slot for team_id in include_team_ids if team_id in teams and teams[team_id].slot)]
    grouped: dict[str, list[ResultRow]] = {slot: [] for slot in extra_slots if slot}
    for row in in_scope:
        grouped.setdefault(row.slot, []).append(row)
    names = dict(slot_names or {})
    unranked = []
    for slot, team_rows in grouped.items():
        team_id, members = holders.get(slot, (None, ()))
        name = names.get(slot) or (teams[team_id].name if team_id in teams else slot.title())
        eliminated = [row.eliminated_t for row in team_rows if row.eliminated_t is not None]
        stats = {column: sum_measured(getattr(row, column) for row in team_rows) for column in SUMMED_STATS}
        main = {column: sum_measured(getattr(row, column) for row in team_rows) for column in MAIN_METRICS}
        spent = sum_measured(stats[f"{resource}_spent"] for resource in RESOURCES)
        wins = sum(1 for row in team_rows if is_win(row))
        unranked.append(
            StandingRow(
                rank=0,
                workshop_team_id=team_id,
                name=name,
                members=members,
                tournament_id=tournament_id,
                kind=kind,
                matches=len(team_rows),
                wins=wins,
                points=sum(points_of(row, teams_in_match[row.match_id]) for row in team_rows),
                average_placement=_mean([float(row.placement) for row in team_rows]) if team_rows else None,
                best_placement=min((row.placement for row in team_rows), default=None),
                average_score=_mean([row.score for row in team_rows]) if team_rows else None,
                **stats,
                resources_spent=spent,
                peak_population=max_measured(row.peak_population for row in team_rows),
                eliminations=sum(1 for row in team_rows if row.result == "eliminated"),
                average_eliminated_t=round(sum(eliminated) / len(eliminated), 1) if eliminated else None,
                versions=tuple(dict.fromkeys(version_of(row, numbers) for row in team_rows)),
                nations=(slot,),
                rounds=tuple(
                    RoundResult(
                        round=row.round, match_id=row.match_id, slot=row.slot, placement=row.placement,
                        teams_in_match=teams_in_match[row.match_id], points=points_of(row, teams_in_match[row.match_id]),
                        result=row.result, ended_by=row.ended_by, version_no=version_of(row, numbers),
                        score=row.score, eliminated_t=row.eliminated_t,
                    )
                    for row in team_rows
                ),
                slot=slot,
                **main,
                rounds_won=wins,
            )
        )
    ordered = sorted(unranked, key=standing_sort_key)
    return tuple(replace(row, rank=position) for position, row in enumerate(ordered, start=1))


def load_slot_names(connection: sqlite3.Connection) -> dict[str, str]:
    """slot -> nation name, from the match rosters (the newest name wins)."""
    if not has_table(connection, "teams"):
        return {}
    return {str(slug): str(name) for slug, name in connection.execute("SELECT slug, name FROM teams ORDER BY rowid") if slug and name}


def standing_to_json(row: StandingRow) -> dict:
    """Public JSON: names, members and version numbers; never a key or a hash."""
    from dataclasses import asdict

    out = asdict(row)
    out["team_id"] = out.pop("workshop_team_id")
    for name in ("members", "versions", "nations"):
        out[name] = list(out[name])
    out["rounds"] = [asdict(result) for result in row.rounds]
    return out


# ---- I/O ----------------------------------------------------------------------------


def has_table(connection: sqlite3.Connection, table: str) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def present_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(info[1]) for info in connection.execute(f"PRAGMA table_info({table})")}


def load_result_rows(connection: sqlite3.Connection, kind: str | None = None) -> tuple[ResultRow, ...]:
    """Every row; columns a database does not have yet (before migration 006) read as None."""
    if not has_table(connection, "team_match_results"):
        return ()
    present = present_columns(connection, "team_match_results")
    selected = ", ".join(column if column in present else f"NULL AS {column}" for column in RESULT_COLUMNS)
    sql = f"SELECT {selected} FROM team_match_results"
    parameters: tuple = ()
    if kind is not None:
        sql += " WHERE kind = ?"
        parameters = (kind,)
    return tuple(ResultRow(*tuple(row)) for row in connection.execute(sql + " ORDER BY ended_at, match_id, slot", parameters))


def load_teams(connection: sqlite3.Connection) -> dict[int, TeamIdentity]:
    if not has_table(connection, "workshop_teams"):
        return {}
    teams = {}
    for row in connection.execute("SELECT id, name, members_json, slot, removed_at FROM workshop_teams"):
        try:
            members = tuple(str(member) for member in json.loads(row[2] or "[]"))
        except (TypeError, json.JSONDecodeError):
            members = ()
        teams[int(row[0])] = TeamIdentity(int(row[0]), str(row[1]), members, row[3], row[4] is not None)
    return teams
