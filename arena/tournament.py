"""Tournament lifecycle: draft -> running -> ended, with numbered rounds.

Transitions are pure functions over frozen dataclasses; `load`/`save` are the only
I/O. A tournament never goes back from `ended`, and every transition returns a new
state or raises `TransitionError` with a message the admin page can show.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timezone

STATUSES = ("draft", "running", "ended")
_TOURNAMENT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class TransitionError(ValueError):
    """The requested change is not allowed from the current state."""


@dataclass(frozen=True)
class Round:
    """One numbered round; ``status`` is ``"open"`` or ``"closed"``."""

    n: int
    status: str
    opened_at: str
    closed_at: str | None = None

    @property
    def number(self) -> int:
        """Alias of ``n``: the round number, from 1."""
        return self.n


@dataclass(frozen=True)
class TournamentSettings:
    """Policy for a tournament: round cap, simulated seconds per game, seeds per pair."""

    max_rounds: int = 3
    max_sim_seconds: int = 800
    seeds_per_pair: int = 2


@dataclass(frozen=True)
class Tournament:
    id: str
    name: str
    status: str
    created_at: str
    started_at: str | None
    ended_at: str | None
    settings: TournamentSettings
    rounds: tuple[Round, ...] = ()

    @property
    def open_round(self) -> Round | None:
        """The round currently open, if any."""
        return next((round_ for round_ in self.rounds if round_.status == "open"), None)


def utc_now() -> str:
    """Current UTC time as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_tournament(
    tournament_id: str, name: str, now: str, settings: TournamentSettings = TournamentSettings()
) -> Tournament:
    """A ``draft`` tournament, or ``TransitionError`` for a bad id or non-positive settings."""
    if not _TOURNAMENT_ID.match(tournament_id):
        raise TransitionError("id must be 1-32 lowercase letters, digits, - or _")
    if settings.max_rounds < 1 or settings.max_sim_seconds < 30 or settings.seeds_per_pair < 1:
        raise TransitionError("rounds, sim seconds and seeds must be positive")
    return Tournament(
        tournament_id, name.strip() or tournament_id, "draft", now, None, None, settings
    )


def start(tournament: Tournament, now: str) -> Tournament:
    """``draft`` -> ``running``, opening round 1."""
    if tournament.status != "draft":
        raise TransitionError(f"cannot start a {tournament.status} tournament")
    return replace(
        tournament, status="running", started_at=now, rounds=(Round(1, "open", now),)
    )


def _close_open_rounds(rounds: tuple[Round, ...], now: str) -> tuple[Round, ...]:
    return tuple(
        replace(round_, status="closed", closed_at=now) if round_.status == "open" else round_
        for round_ in rounds
    )


def next_round(tournament: Tournament, now: str) -> Tournament:
    """Close the open round and open the next one, up to ``settings.max_rounds``."""
    if tournament.status != "running":
        raise TransitionError(f"cannot open a round in a {tournament.status} tournament")
    if len(tournament.rounds) >= tournament.settings.max_rounds:
        raise TransitionError(
            f"already at the last round ({tournament.settings.max_rounds}); end the tournament"
        )
    closed = _close_open_rounds(tournament.rounds, now)
    return replace(tournament, rounds=closed + (Round(len(tournament.rounds) + 1, "open", now),))


def end(tournament: Tournament, now: str) -> Tournament:
    """``running`` -> ``ended``, closing the open round. There is no way back."""
    if tournament.status != "running":
        raise TransitionError(f"cannot end a {tournament.status} tournament")
    closed = _close_open_rounds(tournament.rounds, now)
    return replace(tournament, status="ended", ended_at=now, rounds=closed)


def settings_json(settings: TournamentSettings) -> str:
    """``settings`` as the JSON stored in ``tournaments.settings_json``."""
    return json.dumps(
        {
            "max_rounds": settings.max_rounds,
            "max_sim_seconds": settings.max_sim_seconds,
            "seeds_per_pair": settings.seeds_per_pair,
        }
    )


def settings_from_json(text: str | None) -> TournamentSettings:
    """Parse ``settings_json``; missing fields take the defaults."""
    data = json.loads(text) if text else {}
    base = TournamentSettings()
    return TournamentSettings(
        int(data.get("max_rounds", base.max_rounds)),
        int(data.get("max_sim_seconds", base.max_sim_seconds)),
        int(data.get("seeds_per_pair", base.seeds_per_pair)),
    )


def load(connection: sqlite3.Connection, tournament_id: str) -> Tournament | None:
    """The stored tournament with its rounds, or ``None``."""
    row = connection.execute("SELECT * FROM tournaments WHERE id = ?", (tournament_id,)).fetchone()
    if row is None:
        return None
    rounds = tuple(
        Round(round_row["n"], round_row["status"], round_row["opened_at"], round_row["closed_at"])
        for round_row in connection.execute(
            "SELECT * FROM tournament_rounds WHERE tournament_id = ? ORDER BY n", (tournament_id,)
        )
    )
    return Tournament(
        row["id"], row["name"], row["status"], row["created_at"], row["started_at"],
        row["ended_at"], settings_from_json(row["settings_json"]), rounds,
    )


def current(connection: sqlite3.Connection) -> Tournament | None:
    """The running tournament, else the most recently created one."""
    row = connection.execute(
        "SELECT id FROM tournaments ORDER BY (status = 'running') DESC, created_at DESC, id DESC LIMIT 1"
    ).fetchone()
    return load(connection, row["id"]) if row else None


def save(connection: sqlite3.Connection, tournament: Tournament) -> None:
    """Upsert the tournament row and every round row, then commit."""
    connection.execute(
        "INSERT INTO tournaments (id, name, status, created_at, started_at, ended_at, settings_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET name = excluded.name, "
        "status = excluded.status, started_at = excluded.started_at, ended_at = excluded.ended_at, "
        "settings_json = excluded.settings_json",
        (
            tournament.id, tournament.name, tournament.status, tournament.created_at,
            tournament.started_at, tournament.ended_at, settings_json(tournament.settings),
        ),
    )
    for round_ in tournament.rounds:
        connection.execute(
            "INSERT INTO tournament_rounds (tournament_id, n, status, opened_at, closed_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(tournament_id, n) DO UPDATE SET "
            "status = excluded.status, closed_at = excluded.closed_at",
            (tournament.id, round_.n, round_.status, round_.opened_at, round_.closed_at),
        )
    connection.commit()


def apply(
    connection: sqlite3.Connection,
    action: str,
    tournament_id: str,
    *,
    name: str = "",
    settings: TournamentSettings | None = None,
) -> Tournament:
    """Run one admin action (create, start, next, end) against the DB and return the new state."""
    now = utc_now()
    existing = load(connection, tournament_id)
    if action == "create":
        if existing is not None:
            raise TransitionError(f"tournament {tournament_id!r} already exists")
        new = new_tournament(tournament_id, name, now, settings or TournamentSettings())
    else:
        if existing is None:
            raise TransitionError(f"no tournament {tournament_id!r}")
        step = {"start": start, "next": next_round, "end": end}.get(action)
        if step is None:
            raise TransitionError(f"unknown action {action!r}")
        if action == "start":
            running = connection.execute("SELECT id FROM tournaments WHERE status = 'running'").fetchone()
            if running is not None:
                raise TransitionError(f"tournament {running['id']!r} is already running; end it first")
        new = step(existing, now)
    save(connection, new)
    return new
