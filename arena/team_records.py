"""Team-of-people statistics: wins, losses, average score and per-bot-version records.

Stats follow the stable `workshop_teams.id`, not the nation slot a team happened to play, and
main games (`kind = 'live'`) are kept apart from the fast practice lane (`kind = 'scrimmage'`).
Rows come from `team_match_results` (written by the runner after each ended match, migration 005).

Pure functions over frozen dataclasses; `load_result_rows` / `load_teams` are the only I/O.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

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


# ---- I/O ----------------------------------------------------------------------------


def has_table(connection: sqlite3.Connection, table: str) -> bool:
    return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def load_result_rows(connection: sqlite3.Connection, kind: str | None = None) -> tuple[ResultRow, ...]:
    if not has_table(connection, "team_match_results"):
        return ()
    sql = (
        "SELECT match_id, slot, civ, workshop_team_id, kind, bot_sha256, placement, result, score, "
        "eliminated_t, ended_at FROM team_match_results"
    )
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
