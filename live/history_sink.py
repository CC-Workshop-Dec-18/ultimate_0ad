"""Writes live matches into arena.db (schema 001 + 002). The only live module that touches sqlite.

Every write is best-effort for the game: a failure is logged, reported through `on_error`, and the
match keeps running. `arena.db.migrate` and `arena.history_db.record_match` come from the arena
package (PR #18); they are imported lazily so the control layer runs without it when ARENA_DB is unset.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import history_rows
from team_results import record_team_results

log = logging.getLogger("arena.live.history")


def default_db_path() -> Path | None:
    """Repo-local data/arena.db. ARENA_DB overrides it; ARENA_DB set to an empty string turns history off."""
    import os

    env = os.environ.get("ARENA_DB")
    if env is not None:
        return Path(env) if env else None
    return Path(__file__).resolve().parent.parent / "data" / "arena.db"


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def unused_match_id(match_id: str, stored: set[str]) -> str:
    """`match_id`, or the first `match_id-2`, `-3`, ... not stored yet. Pure."""
    if match_id not in stored:
        return match_id
    n = 2
    while f"{match_id}-{n}" in stored:
        n += 1
    return f"{match_id}-{n}"


def like_prefix(text: str) -> str:
    """`text` with LIKE wildcards escaped (escape character: backslash). Pure."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class HistorySink:
    """One connection shared by the game, API and admin threads; every use holds `_lock`."""

    def __init__(self, path: str | Path | None, on_error: Callable[[str], None] | None = None, every_s: float = 5.0) -> None:
        self.path = Path(path) if path else None
        self.every_s = every_s
        self.on_error = on_error or (lambda msg: None)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._ids: dict[str, int] = {}
        self.match_id: str | None = None
        self.round_no: int | None = None
        self.track = history_rows.Track()
        self.last_t: float | None = None
        self._reporting = False

    @property
    def enabled(self) -> bool:
        return self.path is not None

    @property
    def active(self) -> bool:
        return self.match_id is not None

    def _fail(self, what: str, exc: BaseException) -> None:
        message = f"history {what} failed: {exc}"
        log.error(message, exc_info=exc)
        if self._reporting:
            return
        self._reporting = True
        try:
            self.on_error(message)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._reporting = False

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            from arena import db as arena_db

            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            for pragma in ("journal_mode=WAL", "foreign_keys=ON", "busy_timeout=5000", "synchronous=NORMAL"):
                conn.execute(f"PRAGMA {pragma}")
            arena_db.migrate(conn)
            self._conn = conn
        return self._conn

    def start_match(
        self,
        match_id: str,
        round_no: int,
        *,
        map_name: str,
        map_size: int | None,
        seed: int | None,
        speed: float,
        teams: Sequence[Mapping[str, Any]],
        pins: Mapping[str, str],
        kind: str = "live",
        tournament_id: str | None = None,
    ) -> bool:
        """Insert matches/teams/bot_versions as `running`. History is kept forever: when `match_id` is
        already stored (a runner restart reusing R1-M1), this match gets a fresh id (R1-M1-2, R1-M1-3, ...)
        and the old rows stay. `self.match_id` is the id actually used."""
        if not self.enabled:
            return False
        with self._lock:
            try:
                conn = self._connect()
                match_id = unused_match_id(match_id, {row[0] for row in conn.execute(
                    "SELECT id FROM matches WHERE id = ? OR id LIKE ? ESCAPE '\\'", (match_id, like_prefix(match_id) + "-%"))})
                conn.execute(
                    "INSERT INTO matches (id, status, map, size, seed, speed, started_at, round, kind, tournament_id) VALUES (?, 'running', ?, ?, ?, ?, ?, ?, ?, ?)",
                    (match_id, map_name, map_size, seed, speed, _utc(), round_no, kind, tournament_id or "default"),
                )
                if tournament_id:
                    conn.execute(
                        "INSERT INTO tournaments (id, name, status, started_at) VALUES (?, ?, 'running', ?) "
                        "ON CONFLICT(id) DO UPDATE SET status = 'running', started_at = COALESCE(tournaments.started_at, excluded.started_at)",
                        (tournament_id, f"Workshop tournament {tournament_id}", _utc()),  # a placeholder: the admin's name (set at creation) stays
                    )
                    conn.execute("INSERT INTO tournament_rounds (tournament_id, n) VALUES (?, ?) ON CONFLICT DO NOTHING", (tournament_id, round_no))
                self._ids = {}
                for team in teams:
                    cursor = conn.execute(
                        "INSERT INTO teams (slug, name, color, civ, match_id, player_id, workshop_team_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (team["slug"], team["name"], team.get("color"), team.get("civ"), match_id, int(team["player"]), team.get("workshop_team_id")),
                    )
                    self._ids[team["slug"]] = int(cursor.lastrowid)
                    conn.execute(
                        "INSERT INTO bot_versions (team_id, git_sha, status) VALUES (?, ?, 'live')",
                        (cursor.lastrowid, pins.get(team["slug"]) or "starter"),
                    )
                conn.commit()
            except Exception as exc:  # noqa: BLE001
                self._rollback()
                self._fail("start_match", exc)
                return False
            self.match_id, self.round_no = match_id, round_no
            self.track, self.last_t = history_rows.Track(), None
            return True

    def _rollback(self) -> None:
        try:
            if self._conn is not None:
                self._conn.rollback()
        except sqlite3.Error:
            pass

    def event(self, slug: str | None, kind: str, text: str, t_game: float, data: Mapping[str, Any] | None = None) -> None:
        if not self.active:
            return
        with self._lock:
            try:
                self._connect().execute(
                    "INSERT INTO events (match, t_game, t_wall, team, kind, text, data_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (self.match_id, float(t_game), f"{time.time():.3f}", slug if slug in self._ids else None, history_rows.map_event_kind(kind), text, json.dumps(data) if data else None),
                )
                self._conn.commit()  # type: ignore[union-attr]
            except Exception as exc:  # noqa: BLE001
                self._rollback()
                self._fail("event", exc)

    def sample(self, t_game: float, views: Sequence[history_rows.TeamView], *, force: bool = False) -> bool:
        """Advance loss counts every call; write stats and snapshots once per `every_s` game-seconds."""
        if not self.active:
            return False
        with self._lock:
            self.track, losses = history_rows.advance_track(self.track, views)
            for event in losses:
                self.event(event.team, event.kind, event.text, t_game, event.data)
            if not (force or history_rows.should_sample(self.last_t, t_game, self.every_s)):
                return False
            try:
                conn = self._connect()
                for row in history_rows.stat_rows(self.track, views):
                    conn.execute(
                        "INSERT OR REPLACE INTO stats (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
                        (self.match_id, float(t_game), self._ids[row.slug], json.dumps(row.json)),
                    )
                for row in history_rows.snap_rows(views):
                    conn.execute(
                        "INSERT OR REPLACE INTO snapshots (match_id, t_game, team_id, json) VALUES (?, ?, ?, ?)",
                        (self.match_id, float(t_game), self._ids[row.slug], json.dumps(row.json)),
                    )
                conn.commit()
            except Exception as exc:  # noqa: BLE001
                self._rollback()
                self._fail("sample", exc)
                return False
            self.last_t = t_game
            return True

    def scenery(self, t_game: float, rows: Sequence[Sequence[Any]]) -> bool:
        """One spectator row (`team_id` NULL) with the map's resource nodes `[id, kind, x, z]`, read by
        web/match_replay.py to draw trees and mines in the replay. A failure is logged, never raised."""
        if not self.active:
            return False
        with self._lock:
            try:
                conn = self._connect()
                conn.execute(
                    "INSERT OR REPLACE INTO snapshots (match_id, t_game, team_id, json) VALUES (?, ?, NULL, ?)",
                    (self.match_id, float(t_game), json.dumps({"scenery": [list(row) for row in rows]}, separators=(",", ":"))),
                )
                conn.commit()
                return True
            except Exception as exc:  # noqa: BLE001
                self._rollback()
                self._fail("scenery", exc)
                return False

    def record_speed(self, requested_speed: float) -> bool:
        """The admin changed the sim speed: matches.speed holds the speed requested for this match."""
        if not self.active:
            return False
        with self._lock:
            try:
                conn = self._connect()
                conn.execute("UPDATE matches SET speed = ? WHERE id = ?", (float(requested_speed), self.match_id))
                conn.commit()
                return True
            except Exception as exc:  # noqa: BLE001
                self._rollback()
                self._fail("record_speed", exc)
                return False

    def end_match(
        self, winner_slug: str | None, measured_speed: float | None = None, ended_by: str | None = None,
        engine_stats: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> bool:
        """`ended_by`: 'win', or 'cap' when the time limit stopped it (a timeout; winner = highest score)."""
        """status running->ended with the final rows already committed, then derive history."""
        if not self.active:
            return False
        with self._lock:
            match_id, round_no = self.match_id, self.round_no
            self.match_id = None
            try:
                conn = self._connect()
                conn.execute(
                    "UPDATE matches SET status = 'ended', ended_at = ?, winner_team = ?, measured_speed = ?, ended_by = ? WHERE id = ?",
                    (_utc(), winner_slug, None if measured_speed is None else round(float(measured_speed), 2), ended_by or ("win" if winner_slug else None), match_id),
                )
                conn.commit()
            except Exception as exc:  # noqa: BLE001
                self._rollback()
                self._fail("end_match", exc)
                return False
            try:
                from arena import history_db

                history_db.record_match(conn, match_id, round_n=round_no)
                record_team_results(conn, match_id, engine_stats)
            except Exception as exc:  # noqa: BLE001
                self._rollback()
                self._fail("record_match", exc)
                return False
            return True
