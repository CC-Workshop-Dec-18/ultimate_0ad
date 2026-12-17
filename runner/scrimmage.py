"""The fast lane: headless practice matches back to back with each team's NEWEST upload.

Mason: "fast headless games with 1 long real time game. Code pushes / changes go in next rounds."
The main game (projector) pins bots per round at real time; this lane runs on a second engine
(its own port), as fast as that engine can step, so a team sees the effect of an upload within
minutes. Matches are recorded with `matches.kind = 'scrimmage'` in the same database, replays go
in the same index, and nothing is deleted.

It must never slow the main game: its thread (and every bot process it starts, which inherits the
thread's nice value on Linux) runs at a lower CPU priority, the engine is started under `nice` by
ops/bin/run-game.sh, and the admin can pause it (POST /scrimmage/pause, /scrimmage/resume).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

import match_ctl as match_control
import team_results
from history_sink import HistorySink

from runner.config import MatchConfig
from runner.game import GameEngine
from runner.loop import MatchRunner
from runner.publish import SnapshotHub
from runner.service import (
    HistoryStore,
    engine_statistics,
    is_past_limit,
    named_teams,
    replay_dir_for,
    standings_at,
    team_rows,
    teams_for_pins,
)

log = logging.getLogger("arena.scrimmage")

DEFAULT_LIMIT_MIN = 6.0
DEFAULT_NICE = 10


@dataclass(frozen=True)
class LaneState:
    """What the admin page and the teams see of the practice lane."""

    is_paused: bool = False
    pins: tuple[match_control.Pin, ...] = ()
    match_id: str | None = None
    played: int = 0
    last: dict[str, Any] | None = None


def scrimmage_id(now_s: float, played: int) -> str:
    """Unique across runner restarts (the history sink replaces rows of a re-used id)."""
    return time.strftime("S%Y%m%d-%H%M%S", time.gmtime(now_s)) + f"-{played + 1}"


def is_ready(state: LaneState) -> bool:
    return not state.is_paused and bool(state.pins)


def lane_to_json(state: LaneState, enabled: bool = True) -> dict[str, Any]:
    return {"enabled": enabled, "paused": state.is_paused, "match": state.match_id, "played": state.played, "last": state.last,
            "pinned": {p.team: (p.sha[:12] if p.sha else p.source) for p in state.pins}}


class ScrimmageLane:
    def __init__(
        self,
        base: MatchConfig,
        game: GameEngine,
        sink: HistorySink,
        *,
        replay_root: Path,
        write_index: Callable[[str, Path | None, bool], None],
        rebuild_public: Callable[[], None],
        joined_teams: Callable[[], dict[str, tuple[int, str]]],
        round_no: Callable[[], int],
        limit_min: float = DEFAULT_LIMIT_MIN,
        nice: int = DEFAULT_NICE,
        start_paused: bool = False,
    ) -> None:
        self.base = replace(base, save_replay=True, speed=match_control.SPEED_MAX)
        self.game = game
        self.sink = sink
        self.replay_root = replay_root
        self.write_index = write_index
        self.rebuild_public = rebuild_public
        self.joined_teams = joined_teams
        self.round_no = round_no
        self.limit_s = max(0.0, limit_min) * 60.0
        self.nice = nice
        self.state = LaneState(is_paused=start_paused)
        self._lock = threading.Lock()

    # admin
    def admin(self, method: str, parts: list[str], body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if method == "GET" and parts in ([], ["status"]):
            return 200, self.status()
        if method != "POST" or len(parts) != 1:
            return 404, {"ok": False, "error": "use POST /scrimmage/pause | resume | pins, GET /scrimmage"}
        action = parts[0]
        with self._lock:
            if action == "pause":
                self.state = replace(self.state, is_paused=True)
            elif action == "resume":
                self.state = replace(self.state, is_paused=False)
            elif action == "pins":
                self.state = replace(self.state, pins=match_control.pins_from_json(body.get("pins")))
            else:
                return 404, {"ok": False, "error": f"unknown scrimmage action {action}"}
        log.info("scrimmage %s", action)
        return 200, {"ok": True, **self.status()}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return lane_to_json(self.state)

    # lane thread
    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="scrimmage", daemon=True)
        thread.start()
        return thread

    def run_forever(self) -> None:
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), self.nice)  # bots started here inherit it
        except (OSError, AttributeError) as exc:
            log.warning("could not lower scrimmage priority: %s", exc)
        while True:
            with self._lock:
                state = self.state
            if not is_ready(state):
                time.sleep(1.0)
                continue
            try:
                self.play_one(state.pins)
            except Exception:  # noqa: BLE001 — a crashed scrimmage must not end the lane
                log.exception("scrimmage crashed")
                if self.sink.active:
                    self.sink.end_match(None)
                time.sleep(5.0)

    def play_one(self, pins: tuple[match_control.Pin, ...]) -> None:
        joined = self.joined_teams()
        teams = named_teams(teams_for_pins(self.base, pins), joined)
        with self._lock:
            match_id = scrimmage_id(time.time(), self.state.played)
            self.state = replace(self.state, match_id=match_id)
        config = replace(self.base, id=match_id, teams=teams)
        store = HistoryStore(self.sink, config, lambda: engine_statistics(self.game, teams))
        runner = MatchRunner(config, game=self.game, hub=SnapshotHub(), store=store)
        before = {p.name for p in self.replay_root.iterdir()} if self.replay_root.is_dir() else set()
        self.sink.start_match(
            match_id, self.round_no(), map_name=config.map, map_size=config.size, seed=config.seed, speed=config.speed,
            teams=team_rows(teams, joined), pins={p.team: p.sha for p in pins}, kind="scrimmage",
        )
        thread = threading.Thread(target=runner.run, name=f"scrimmage-{match_id}", daemon=True)
        thread.start()
        pace = match_control.PaceTally()
        timed_out = False
        is_paused = False
        while thread.is_alive():
            with self._lock:
                want_pause = self.state.is_paused
            if want_pause != is_paused:
                runner.pause() if want_pause else runner.resume()
                is_paused = want_pause
            if runner.step > 0:
                pace = match_control.tally_after(pace, time.monotonic(), is_paused)
            if not timed_out and is_past_limit(pace, self.limit_s):
                timed_out = True
                runner.winner = team_results.timeout_winner(standings_at(runner.last_raw, teams, engine_statistics(self.game, teams)))
                store.write_event(match_id, runner._t(), "runner", f"scrimmage time limit ({self.limit_s / 60:g} wall-min): {runner.winner or 'nobody'} wins on score")
                runner.end_match()
            time.sleep(0.2)
        thread.join()
        speed = match_control.measured_speed(pace, runner._t())
        self.write_index(match_id, replay_dir_for(match_id, before, self.replay_root), True)
        if self.sink.active:
            self.sink.end_match(runner.winner, speed, "cap" if timed_out else None)
        self.rebuild_public()
        last = {"match": match_id, "winner": runner.winner, "ended_by": "cap" if timed_out else "win",
                "game_min": round(runner._t() / 60.0, 1), "measured_speed": round(speed, 2) if speed else None}
        with self._lock:
            self.state = replace(self.state, match_id=None, played=self.state.played + 1, last=last)
        log.info("scrimmage %s ended: %s", match_id, last)
