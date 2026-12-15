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
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class TransitionError(ValueError):
    """The requested change is not allowed from the current state."""


@dataclass(frozen=True)
class Round:
    n: int
    status: str
    opened_at: str
    closed_at: str | None = None


@dataclass(frozen=True)
class TournamentSettings:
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
        return next((r for r in self.rounds if r.status == "open"), None)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_tournament(
    tid: str, name: str, now: str, settings: TournamentSettings = TournamentSettings()
) -> Tournament:
    if not _ID.match(tid):
        raise TransitionError("id must be 1-32 lowercase letters, digits, - or _")
    if settings.max_rounds < 1 or settings.max_sim_seconds < 30 or settings.seeds_per_pair < 1:
        raise TransitionError("rounds, sim seconds and seeds must be positive")
    return Tournament(tid, name.strip() or tid, "draft", now, None, None, settings)


def start(t: Tournament, now: str) -> Tournament:
    if t.status != "draft":
        raise TransitionError(f"cannot start a {t.status} tournament")
    return replace(
        t, status="running", started_at=now, rounds=(Round(1, "open", now),)
    )


def next_round(t: Tournament, now: str) -> Tournament:
    if t.status != "running":
        raise TransitionError(f"cannot open a round in a {t.status} tournament")
    if len(t.rounds) >= t.settings.max_rounds:
        raise TransitionError(f"already at the last round ({t.settings.max_rounds}); end the tournament")
    closed = tuple(replace(r, status="closed", closed_at=now) if r.status == "open" else r for r in t.rounds)
    return replace(t, rounds=closed + (Round(len(t.rounds) + 1, "open", now),))


def end(t: Tournament, now: str) -> Tournament:
    if t.status != "running":
        raise TransitionError(f"cannot end a {t.status} tournament")
    closed = tuple(replace(r, status="closed", closed_at=now) if r.status == "open" else r for r in t.rounds)
    return replace(t, status="ended", ended_at=now, rounds=closed)


def settings_json(s: TournamentSettings) -> str:
    return json.dumps({"max_rounds": s.max_rounds, "max_sim_seconds": s.max_sim_seconds, "seeds_per_pair": s.seeds_per_pair})


def settings_from_json(text: str | None) -> TournamentSettings:
    data = json.loads(text) if text else {}
    base = TournamentSettings()
    return TournamentSettings(
        int(data.get("max_rounds", base.max_rounds)),
        int(data.get("max_sim_seconds", base.max_sim_seconds)),
        int(data.get("seeds_per_pair", base.seeds_per_pair)),
    )


def load(conn: sqlite3.Connection, tid: str) -> Tournament | None:
    row = conn.execute("SELECT * FROM tournaments WHERE id = ?", (tid,)).fetchone()
    if row is None:
        return None
    rounds = tuple(
        Round(r["n"], r["status"], r["opened_at"], r["closed_at"])
        for r in conn.execute("SELECT * FROM tournament_rounds WHERE tournament_id = ? ORDER BY n", (tid,))
    )
    return Tournament(
        row["id"], row["name"], row["status"], row["created_at"], row["started_at"],
        row["ended_at"], settings_from_json(row["settings_json"]), rounds,
    )


def current(conn: sqlite3.Connection) -> Tournament | None:
    """The running tournament, else the most recently created one."""
    row = conn.execute(
        "SELECT id FROM tournaments ORDER BY (status = 'running') DESC, created_at DESC, id DESC LIMIT 1"
    ).fetchone()
    return load(conn, row["id"]) if row else None


def save(conn: sqlite3.Connection, t: Tournament) -> None:
    conn.execute(
        "INSERT INTO tournaments (id, name, status, created_at, started_at, ended_at, settings_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET name = excluded.name, "
        "status = excluded.status, started_at = excluded.started_at, ended_at = excluded.ended_at, "
        "settings_json = excluded.settings_json",
        (t.id, t.name, t.status, t.created_at, t.started_at, t.ended_at, settings_json(t.settings)),
    )
    for r in t.rounds:
        conn.execute(
            "INSERT INTO tournament_rounds (tournament_id, n, status, opened_at, closed_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(tournament_id, n) DO UPDATE SET "
            "status = excluded.status, closed_at = excluded.closed_at",
            (t.id, r.n, r.status, r.opened_at, r.closed_at),
        )
    conn.commit()


def apply(conn: sqlite3.Connection, action: str, tid: str, *, name: str = "", settings: TournamentSettings | None = None) -> Tournament:
    """Run one admin action against the DB and return the new state."""
    now = utc_now()
    existing = load(conn, tid)
    if action == "create":
        if existing is not None:
            raise TransitionError(f"tournament {tid!r} already exists")
        new = new_tournament(tid, name, now, settings or TournamentSettings())
    else:
        if existing is None:
            raise TransitionError(f"no tournament {tid!r}")
        step = {"start": start, "next": next_round, "end": end}.get(action)
        if step is None:
            raise TransitionError(f"unknown action {action!r}")
        if action == "start":
            running = conn.execute("SELECT id FROM tournaments WHERE status = 'running'").fetchone()
            if running is not None:
                raise TransitionError(f"tournament {running['id']!r} is already running; end it first")
        new = step(existing, now)
    save(conn, new)
    return new
