"""Long-lived workshop runner: sandboxed bots, round control, history, replays.

    python -m runner.service --config match/two.json

One process owns one engine connection (pyrogenesis -rl-interface, never spawned or faked
unless --fake) and one snapshot publisher (web ingests it). Round control reuses the live
control layer (`live/live_admin.py` + `live/match_ctl.py`), so the web round director talks to
it exactly as it talked to `live/server_three.py`:

    GET  /status                      control state + bots + replay index
    POST /start {round, pins}         pins = {slug: {sha, path, source}}; path is an accepted upload dir
    POST /next | /restart | /end | /pause | /resume
    POST /speed {speed} | {step: up|down}
    POST /config {auto_next_s}
    POST /orders {team|player, orders, note}   sidecar orders (web /api/orders proxy), loopback only
    GET  /replays                     {match_id: {dir, ended}}

Every match is a fresh `MatchRunner` built from the match JSON with each team's
`faction_dir` set from its pin, so an accepted upload plays from the next match on.
Everything binds 127.0.0.1. There are no team keys here: the web app is the only key holder.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
LIVE = ROOT / "live"
if str(LIVE) not in sys.path:
    sys.path.insert(0, str(LIVE))

import history_rows  # noqa: E402
import live_admin  # noqa: E402
import match_ctl as match_control  # noqa: E402
import team_results  # noqa: E402
from history_sink import HistorySink  # noqa: E402

from arena.bot_file import find_bot_file  # noqa: E402
from runner.config import MatchConfig, TeamConfig, load_match  # noqa: E402
from runner.game import GameEngine, HttpGame, probe  # noqa: E402
from runner.loop import MatchRunner  # noqa: E402
from runner.publish import SnapshotHub, start_publisher  # noqa: E402
from runner.store import MemoryStore  # noqa: E402

log = logging.getLogger("arena.service")

STARTER_DIR = Path(os.environ.get("ARENA_STARTER_DIR", str(ROOT / "factions" / "_template")))
IDLE_DIR = ROOT / "runner" / "idle_bot"
ENGINE_VERSION = "0.28.0"
DEFAULT_ROUND_LIMIT_MIN = 10.0  # ARENA_MATCH_MIN: tournament matches are ~10 wall-minutes


# --- pure helpers -----------------------------------------------------------

def teams_for_pins(config: MatchConfig, pins: tuple[match_control.Pin, ...], starter: Path = STARTER_DIR) -> tuple[TeamConfig, ...]:
    """Each team's faction_dir: its pinned upload dir, the idle bot for a slot that sits out, else the starter bot."""
    by_team = {p.team: p for p in pins}
    playing = [team for team in config.teams if team.slug in by_team] if pins else list(config.teams)
    # Fewer teams than the config (ARENA_TEAM_COUNT): only the pinned teams play, as players 1..N.
    renumbered = {team.slug: number for number, team in enumerate(sorted(playing, key=lambda t: t.player_id), start=1)}
    out = []
    for team in (replace(team, player_id=renumbered[team.slug]) for team in playing):
        pin = by_team.get(team.slug)
        if pin is not None and pin.source == "idle":
            out.append(replace(team, faction_dir=str(IDLE_DIR)))
            continue
        path = Path(pin.path) if pin and pin.path and pin.source != "starter" else None
        if path is not None and find_bot_file(path) is None:
            log.warning("pin for %s has no strategy.py (or an old general.py) at %s; using starter", team.slug, path)
            path = None
        out.append(replace(team, faction_dir=str(path or starter)))
    return tuple(out)


def named_teams(teams: tuple[TeamConfig, ...], joined: dict[str, tuple[int, str]]) -> tuple[TeamConfig, ...]:
    """Show the team of people's name (Mason: track people, not nations); the slug stays the nation slot."""
    return tuple(replace(team, name=joined[team.slug][1]) if team.slug in joined else team for team in teams)


def team_rows(teams: tuple[TeamConfig, ...], joined: dict[str, tuple[int, str]]) -> list[dict[str, Any]]:
    return [
        {"slug": t.slug, "name": t.name, "color": t.color, "civ": t.civ, "player": t.player_id,
         "workshop_team_id": joined[t.slug][0] if t.slug in joined else None}
        for t in teams
    ]


def standings_at(raw: dict[str, Any] | None, teams: tuple[TeamConfig, ...], kills: dict[str, Any]) -> list[team_results.Standing]:
    """Each slot's standing from the engine state, for the time-limit winner."""
    players = (raw or {}).get("players") or []
    out = []
    for team in teams:
        player = players[team.player_id] if team.player_id < len(players) else {}
        out.append(team_results.Standing(
            slug=team.slug,
            is_defeated=str(player.get("state") or "active") == "defeated",
            population=int(player.get("popCount") or 0),
            kills=int(((kills.get(team.slug) or {}).get("enemyUnitsKilled")) or 0),
        ))
    return out


def replay_dir_for(match_id: str, before: set[str], root: Path) -> Path | None:
    """This match's new replay dir. Two engines (main + scrimmage) share the replay root, so match
    on the `"Name":"<match id>"` in commands.txt; fall back to the newest new dir."""
    if not root.is_dir():
        return None
    fresh = [p for p in root.iterdir() if p.is_dir() and p.name not in before]
    needle = f'"Name":{json.dumps(match_id)}'
    for path in sorted(fresh, key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            with (path / "commands.txt").open("r", encoding="utf-8", errors="replace") as stream:
                if needle in stream.readline(1 << 20):
                    return path
        except OSError:
            continue
    return max(fresh, key=lambda p: p.stat().st_mtime) if fresh else None


def unique_match_id(match_id: str, taken: set[str]) -> str:
    """Round ids restart (R1-M1) after a restart or in a new tournament; history must never be
    replaced, so a taken id gets a suffix: R1-M1, R1-M1-2, R1-M1-3, ..."""
    if match_id not in taken:
        return match_id
    n = 2
    while f"{match_id}-{n}" in taken:
        n += 1
    return f"{match_id}-{n}"


ORGANISER_END_TEXT = "ended by the organiser"  # the runner event that marks End match (web/tournament_pages.py reads it)


def match_ended_by(is_timed_out: bool, is_ended_by_admin: bool, winner: str | None) -> str | None:
    """What decided the match, as matches.ended_by stores it (its CHECK allows only 'win' and 'cap'): 'cap' for the
    time limit and for the organiser's End match (both: score tiebreak; End match is told apart by its runner event),
    'win' for a conquest, None when nothing did. Pure."""
    if is_timed_out or (is_ended_by_admin and winner):
        return "cap"
    return "win" if winner else None


def is_past_limit(tally: match_control.PaceTally, limit_s: float) -> bool:
    """The safety time limit counts unpaused wall seconds; 0 means no limit."""
    return limit_s > 0 and tally.unpaused_wall_s >= limit_s


def history_kind(kind: str) -> str:
    # runner.views says civil_centre (R28 template name); history rows count civic_centre.
    return "civic_centre" if kind == "civil_centre" else kind


def team_view(slug: str, name: str, payload: dict[str, Any], engine_stats: dict[str, Any] | None) -> history_rows.TeamView:
    me = payload.get("me") or {}
    return history_rows.TeamView(
        slug=slug,
        name=name,
        pop=int(me.get("pop") or 0),
        units=tuple(payload.get("units") or ()),
        buildings=tuple({**b, "kind": history_kind(str(b.get("kind") or ""))} for b in payload.get("buildings") or ()),
        res=dict(me.get("res") or {}),
        engine_stats=engine_stats,
    )


def new_replay_dir(before: set[str], root: Path) -> Path | None:
    if not root.is_dir():
        return None
    fresh = [p for p in root.iterdir() if p.is_dir() and p.name not in before]
    return max(fresh, key=lambda p: p.stat().st_mtime) if fresh else None


def engine_statistics(game: GameEngine, teams: tuple[TeamConfig, ...], full: bool = False) -> dict[str, dict]:
    """Per-slot engine StatisticsTracker totals (kills, losses, gathered); `full`: GetStatistics()."""
    ids = {t.player_id: t.slug for t in teams}
    if full:
        js = (
            "(function(){let o={};for (let p of " + json.dumps(list(ids)) + "){"
            "let st=QueryPlayerIDInterface(p, IID_StatisticsTracker); if(st) o[p]=st.GetStatistics();}return o;})()"
        )
        try:
            raw = game.evaluate(js) or {}
            return {ids[int(p)]: v for p, v in raw.items() if int(p) in ids and isinstance(v, dict)}
        except Exception as exc:  # noqa: BLE001
            log.warning("final engine statistics unavailable: %s", exc)
            return {}
    js = (
        "(function(){let o={};for (let p of " + json.dumps(list(ids)) + "){"
        "let st=QueryPlayerIDInterface(p, IID_StatisticsTracker); if(!st) continue;"
        "o[p]={enemyUnitsKilled:st.enemyUnitsKilled,unitsLost:st.unitsLost,enemyBuildingsDestroyed:st.enemyBuildingsDestroyed,"
        "buildingsLost:st.buildingsLost,buildingsCaptured:st.buildingsCaptured,resourcesGathered:st.resourcesGathered};}return o;})()"
    )
    try:
        raw = game.evaluate(js) or {}
        return {ids[int(p)]: tick_statistics(v) for p, v in raw.items() if int(p) in ids and isinstance(v, dict)}
    except Exception as exc:  # noqa: BLE001
        log.warning("engine statistics unavailable: %s", exc)
        return {}


def tick_statistics(raw: dict[str, Any]) -> dict[str, Any]:
    """One player's per-tick engine numbers: kill and loss counts by class (R28 leaves the counters'
    `total` at 0, see team_results.engine_kill_counts) and the gathered resources. Pure."""
    counts = {name: value for name, value in team_results.engine_kill_counts(raw).items() if value is not None}
    return {**counts, "resourcesGathered": raw.get("resourcesGathered") or {}}


LIVE_STATS_EVERY_S = 2.0  # game seconds between engine statistics reads for the live snapshot


# --- history adapter --------------------------------------------------------

class HistoryStore(MemoryStore):
    """MatchRunner store that also feeds `live/history_sink.HistorySink` (arena.db)."""

    def __init__(self, sink: HistorySink, config: MatchConfig, stats_fn=None):
        super().__init__(maxlen=50)
        self.sink = sink
        self.names = {t.slug: t.name for t in config.teams}
        self.stats_fn = stats_fn
        self.players = {t.slug: t.player_id for t in config.teams}
        self._pending: dict[str, dict[str, Any]] = {}
        self.final_t = 0.0
        self._live_stats: dict[str, dict[str, Any]] = {}
        self._live_stats_t: float | None = None

    def write_snapshot(self, match_id: str, t_game: float, team_id: str | None, payload: dict[str, Any]) -> None:
        if team_id is None:
            self._add_live_stats(t_game, payload)
        super().write_snapshot(match_id, t_game, team_id, payload)
        if team_id is None or team_id not in self.names:
            return
        self._pending[team_id] = payload
        self.final_t = t_game
        if len(self._pending) < len(self.names):
            return
        stats = self.stats_fn() if self.stats_fn and history_rows.needs_engine_stats(self.sink.last_t, t_game, self.sink.every_s, False) else {}
        views = [team_view(slug, self.names[slug], self._pending[slug], (stats or {}).get(slug)) for slug in self.names]
        self._pending = {}
        self.sink.sample(t_game, views)

    def _add_live_stats(self, t_game: float, spectator: dict[str, Any]) -> None:
        """Put each team's engine kill and loss counts on the published spectator snapshot (every
        LIVE_STATS_EVERY_S game seconds), so the web's death ledger credits real killers."""
        if self.stats_fn is None:
            return
        if self._live_stats_t is None or t_game - self._live_stats_t >= LIVE_STATS_EVERY_S or t_game < self._live_stats_t:
            self._live_stats = self.stats_fn() or {}
            self._live_stats_t = t_game
        players = spectator.get("players") or {}
        for slug, player_id in self.players.items():
            view, stats = players.get(str(player_id)), self._live_stats.get(slug)
            if isinstance(view, dict) and stats:
                view["stats"] = {**(view.get("stats") or {}), **{k: v for k, v in stats.items() if k != "resourcesGathered"}}

    def write_scenery(self, match_id: str, t_game: float, rows: list[list[Any]]) -> None:
        """The map's resource nodes `[id, kind, x, z]`, for the round page's replay."""
        self.sink.scenery(t_game, rows)

    def write_event(self, match_id: str, t_game: float, kind: str, text: str, team: str | None = None, data: dict[str, Any] | None = None) -> None:
        super().write_event(match_id, t_game, kind, text, team=team, data=data)
        self.sink.event(team, kind, text, t_game, data)


# --- service ----------------------------------------------------------------

class Service:
    def __init__(
        self,
        base: MatchConfig,
        game: GameEngine,
        hub: SnapshotHub,
        sink: HistorySink,
        *,
        replay_root: Path,
        replay_index: Path,
        public_db: str | None,
        snapshot_every: int = 10,
        round_limit_min: float = DEFAULT_ROUND_LIMIT_MIN,
    ) -> None:
        self.base = replace(base, save_replay=True, snapshot_interval_steps=snapshot_every)
        self.game = game
        self.hub = hub
        self.sink = sink
        self.replay_root = replay_root
        self.replay_index = replay_index
        self.public_db = public_db
        self.control = live_admin.LiveController(on_event=self._on_event)
        self.runner: MatchRunner | None = None
        self._runner_lock = threading.Lock()
        self._public_lock = threading.Lock()
        self.round_limit_s = max(0.0, float(round_limit_min)) * 60.0  # 0 = no limit
        self.scrimmage: Any = None  # runner.scrimmage.ScrimmageLane when the practice lane is on
        self.tournament_id: str | None = None  # set by the web (POST /tournament) for every match it starts
        self.current_match_id: str | None = None  # the id in the database (unique, see unique_match_id)

    # admin extras (orders, replays, bots in status)
    def extra(self, method: str, parts: list[str], body: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        if parts == ["orders"] and method == "POST":
            return self.post_orders(body)
        if parts == ["replays"] and method == "GET":
            return 200, {"replays": self.read_index()}
        if parts == ["tournament"] and method == "POST":
            # The web sends this before every tournament match: the id, and the tournament's own match time
            # cap (the tournament maker's match minutes; ARENA_MATCH_MIN is only the default).
            self.tournament_id = str(body.get("id") or "") or None
            if body.get("match_limit_min") is not None:
                try:
                    self.round_limit_s = max(0.0, float(body["match_limit_min"])) * 60.0
                except (TypeError, ValueError):
                    return 400, {"ok": False, "error": "match_limit_min must be a number of minutes"}
            return 200, {"ok": True, "tournament": self.tournament_id, "match_limit_min": self.round_limit_s / 60.0}
        if parts and parts[0] == "scrimmage":
            if self.scrimmage is None:
                return 409, {"ok": False, "error": "scrimmage lane is off (ARENA_SCRIMMAGE=0 or no --scrimmage-port)"}
            return self.scrimmage.admin(method, parts[1:], body)
        return None

    def status_extra(self) -> dict[str, Any]:
        runner = self.runner
        return {
            "runner": "sandbox", "bots": runner.status()["bots"] if runner else {}, "step": runner.step if runner else 0,
            "round_limit_min": self.round_limit_s / 60.0,
            "match_limit_min": self.round_limit_s / 60.0,
            "tournament": self.tournament_id,
            "match_id": self.current_match_id,
            "scrimmage": self.scrimmage.status() if self.scrimmage is not None else {"enabled": False, "paused": False, "match": None, "played": 0, "last": None},
        }

    def post_orders(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        runner = self.runner
        if runner is None or runner.status_name not in {"running", "paused"}:
            return 409, {"ok": False, "error": "no match running"}
        slug = body.get("team") or body.get("slug")
        if not slug and body.get("player") is not None:
            slug = next((t.slug for t in runner.config.teams if t.player_id == int(body["player"])), None)
        orders = body.get("orders")
        if not slug or not isinstance(orders, list):
            return 400, {"ok": False, "error": "need team (or player) and an orders list"}
        try:
            queued = runner.submit_external(str(slug), orders)
        except KeyError:
            return 404, {"ok": False, "error": f"team {slug} is not in this match"}
        player = next(t.player_id for t in runner.config.teams if t.slug == slug)
        return 200, {"ok": True, "queued": queued, "dropped": len(orders) - queued, "player": player,
                     "note": "validated at the next decision tick; rejects show in /api/errors"}

    def _on_event(self, kind: str, text: str) -> None:
        log.info("%s: %s", kind, text)

    # replays
    def read_index(self) -> dict[str, Any]:
        try:
            return json.loads(self.replay_index.read_text())
        except (OSError, json.JSONDecodeError):
            return {}

    def write_index(self, match_id: str, path: Path | None, ended: bool) -> None:
        if path is None:
            return
        with self._public_lock:
            self._write_index(match_id, path, ended)

    def _write_index(self, match_id: str, path: Path, ended: bool) -> None:
        index = self.read_index()
        index[match_id] = {"dir": str(path), "ended": ended, "engine": ENGINE_VERSION}
        self.replay_index.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.replay_index.with_suffix(".tmp")
        tmp.write_text(json.dumps(index, indent=1))
        tmp.replace(self.replay_index)

    def engine_stats(self) -> dict[str, dict]:
        runner = self.runner
        if runner is None:
            return {}
        return engine_statistics(self.game, runner.config.teams)

    def taken_match_ids(self, match_id: str) -> set[str]:
        if not self.sink.enabled:
            return set()
        try:
            with self.sink._lock:
                rows = self.sink._connect().execute("SELECT id FROM matches WHERE id = ? OR id LIKE ?", (match_id, f"{match_id}-%")).fetchall()
            return {str(row[0]) for row in rows}
        except Exception as exc:  # noqa: BLE001
            log.warning("could not check match ids: %s", exc)
            return set()

    def joined_teams(self) -> dict[str, tuple[int, str]]:
        """Slot -> (team id, team name) of the teams of people holding a slot (web /join writes them)."""
        if not self.sink.enabled:
            return {}
        try:
            with self.sink._lock:
                return team_results.slot_teams(self.sink._connect())
        except Exception as exc:  # noqa: BLE001
            log.warning("team names unavailable: %s", exc)
            return {}


    # game thread
    def game_thread(self) -> None:
        while True:
            self.control.beat()
            self.control.tick()
            controller = self.control.take_reset()
            if controller is None:
                time.sleep(0.1)
                continue
            try:
                self.play(controller)
            except Exception as exc:  # noqa: BLE001 — the service must survive any match
                log.exception("match crashed")
                self.control.failed(controller.generation, f"match crashed: {exc}")
                if self.sink.active:
                    self.sink.end_match(None)

    def play(self, controller: match_control.Control) -> None:
        joined = self.joined_teams()
        teams = named_teams(teams_for_pins(self.base, controller.pins), joined)
        match_id = unique_match_id(controller.match_id, self.taken_match_ids(controller.match_id))
        config = replace(self.base, id=match_id, teams=teams, speed=controller.speed)
        self.current_match_id = match_id
        store = HistoryStore(self.sink, config, self.engine_stats)
        runner = MatchRunner(config, game=self.game, hub=self.hub, store=store)
        before = {p.name for p in self.replay_root.iterdir()} if self.replay_root.is_dir() else set()
        self.sink.start_match(
            config.id, controller.round_no, map_name=config.map, map_size=config.size, seed=config.seed,
            speed=config.speed, teams=team_rows(teams, joined), pins={p.team: p.sha for p in controller.pins}, kind="live",
            tournament_id=self.tournament_id,
        )
        with self._runner_lock:
            self.runner = runner
        done: dict[str, Any] = {}
        def run_match() -> None:
            try:
                done.update(runner.run())
            except Exception as exc:  # noqa: BLE001
                log.exception("match %s crashed", config.id)
                done["error"] = f"{type(exc).__name__}: {exc}"

        th = threading.Thread(target=run_match, name=f"match-{config.id}", daemon=True)
        th.start()
        started = False
        timed_out = False
        ended_by_admin = False
        shown = (controller.paused, controller.speed)
        pace = match_control.PaceTally()
        while th.is_alive():
            self.control.beat()
            self.control.tick()
            if not started and runner.step > 0:
                self.control.started(controller.generation)
                self.write_index(config.id, replay_dir_for(config.id, before, self.replay_root), False)
                started = True
            if started:
                self.control.progress(runner._t())
                pace = match_control.tally_after(pace, time.monotonic(), shown[0])
            cursor = self.control.snapshot()
            if started and not timed_out and is_past_limit(pace, self.round_limit_s):
                timed_out = True
                runner.winner = team_results.timeout_winner(standings_at(runner.last_raw, teams, self.engine_stats()))
                name = next((t.name for t in teams if t.slug == runner.winner), "nobody")
                store.write_event(config.id, runner._t(), "runner", f"time limit ({self.round_limit_s / 60:g} wall-min): {name} wins on score")
                runner.end_match()
            elif self.control.has_pending_reset():
                runner.end_match()
            elif cursor.phase == "ended":
                # The organiser's End match: like the time cap, the score tiebreak decides (placement 1 wins the round).
                if started and not runner.winner:
                    runner.winner = team_results.timeout_winner(standings_at(runner.last_raw, teams, self.engine_stats()))
                    name = next((t.name for t in teams if t.slug == runner.winner), "nobody")
                    store.write_event(config.id, runner._t(), "runner", f"{ORGANISER_END_TEXT}: {name} wins on score")
                ended_by_admin = True
                runner.end_match()
            elif (cursor.paused, cursor.speed) != shown:
                runner.pause() if cursor.paused else runner.resume()
                if cursor.speed != shown[1]:
                    runner.set_speed(cursor.speed)
                    if self.sink.active:
                        self.sink.record_speed(cursor.speed)
                shown = (cursor.paused, cursor.speed)
            time.sleep(0.1)
        th.join()
        winner = runner.winner
        if not started:
            self.control.failed(controller.generation, done.get("error") or "match ended before the first step")
        elif winner:
            name = next((t.name for t in teams if t.slug == winner), winner)
            self.control.won(name)
        replay = replay_dir_for(config.id, before, self.replay_root)
        self.write_index(config.id, replay, True)
        if self.sink.active:
            final_stats = engine_statistics(self.game, teams, full=True)
            self.sink.end_match(winner, match_control.measured_speed(pace, runner._t()), match_ended_by(timed_out, ended_by_admin, winner), final_stats)
        self.rebuild_public()

    def rebuild_public(self) -> None:
        if not self.public_db or not self.sink.enabled:
            return
        with self._public_lock:
            self._rebuild_public()

    def _rebuild_public(self) -> None:
        try:
            from arena import db as arena_db
            from arena import public_db

            conn = arena_db.connect(str(self.sink.path))
            try:
                public_db.build_public_db(conn, self.public_db)
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 — a stale public db must not stop the next match
            log.warning("public db rebuild failed: %s", exc)


def close_stale_matches(db: str | None) -> int:
    """A runner killed mid-match leaves it 'running' forever; mark them ended with no winner at boot (schema allows lobby/running/ended only)."""
    if not db or not Path(db).exists():
        return 0
    import sqlite3

    conn = sqlite3.connect(db)
    try:
        cursor = conn.execute("UPDATE matches SET status = 'ended', winner_team = NULL, ended_at = COALESCE(ended_at, ?) WHERE status = 'running'", (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),))
        conn.commit()
        return cursor.rowcount
    except sqlite3.Error:
        return 0
    finally:
        conn.close()


def roster_mismatch(config: MatchConfig) -> str | None:
    """The web serves team state by roster player id; a different numbering here would leak views."""
    from web.config import load_roster

    roster = {d.slug: d.player for d in load_roster()}
    for team in config.teams:
        if roster.get(team.slug) != team.player_id:
            return f"{config.id}: {team.slug} is player {team.player_id} here but {roster.get(team.slug)} in the web roster (ARENA_ROSTER)"
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", default=str(ROOT / "match" / "two.json"))
    parser.add_argument("--game-host", default="127.0.0.1")
    parser.add_argument("--game-port", type=int, default=None, help="default: from the match JSON")
    parser.add_argument("--publish-port", type=int, default=int(os.environ.get("ARENA_PUBLISH_PORT", "8100")))
    parser.add_argument("--admin-port", type=int, default=int(os.environ.get("ARENA_ADMIN_PORT", "8200")))
    parser.add_argument("--db", default=os.environ.get("ARENA_DB", str(ROOT / "data" / "arena.db")))
    parser.add_argument("--public-db", default=os.environ.get("ARENA_PUBLIC_DB", str(ROOT / "data" / "arena_public.db")))
    parser.add_argument("--replay-root", default=os.environ.get(
        "ARENA_REPLAY_ROOT",
        str(Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "0ad" / "replays" / ENGINE_VERSION),
    ), help="where pyrogenesis writes replays (its XDG_DATA_HOME/0ad/replays/<version>)")
    parser.add_argument("--replay-index", default=os.environ.get("ARENA_REPLAY_INDEX", str(ROOT / "data" / "replays" / "index.json")))
    parser.add_argument("--snapshot-every", type=int, default=int(os.environ.get("ARENA_SNAPSHOT_EVERY", "10")),
                        help="engine steps between published snapshots (ARENA_SNAPSHOT_EVERY; 10 = every 2 game-seconds)")
    parser.add_argument("--autostart", action="store_true", help="start round 1 with starter bots at boot")
    parser.add_argument("--round-limit-min", "--match-min", type=float,
                        default=float(os.environ.get("ARENA_MATCH_MIN") or os.environ.get("ARENA_ROUND_LIMIT_MIN") or DEFAULT_ROUND_LIMIT_MIN),
                        help="match time cap in unpaused wall minutes (ARENA_MATCH_MIN); at the cap the score tiebreak wins (recorded ended_by='cap'). 0 = off")
    parser.add_argument("--scrimmage", default=os.environ.get("ARENA_PRACTICE") or os.environ.get("ARENA_SCRIMMAGE") or "0", choices=("0", "1"),
                        help="1: run the fast practice lane on a second engine (ARENA_PRACTICE; off in the tournament flow)")
    parser.add_argument("--scrimmage-port", type=int, default=int(os.environ.get("ARENA_SCRIMMAGE_PORT", "0") or 0),
                        help="RL port of the second (practice) engine, e.g. 6001; 0 = no practice lane")
    parser.add_argument("--scrimmage-limit-min", type=float, default=float(os.environ.get("ARENA_SCRIMMAGE_LIMIT_MIN", "6")),
                        help="wall-minute limit of one practice match (highest score wins)")
    parser.add_argument("--scrimmage-nice", type=int, default=int(os.environ.get("ARENA_SCRIMMAGE_NICE", "10")),
                        help="nice value of the practice lane thread and its bots")
    parser.add_argument("--fake", action="store_true", help="FakeGame instead of 0 A.D. (tests/demo only)")
    return parser


def start_scrimmage_lane(svc: Service, base: MatchConfig, args: argparse.Namespace) -> Any:
    """Second engine + its own history sink (same database) + the lane thread."""
    from runner.scrimmage import ScrimmageLane

    lane_base = replace(base, game_port=args.scrimmage_port, game_host=args.game_host)
    if args.fake:
        from runner.fake_engine import FakeGame

        game: GameEngine = FakeGame(lane_base)
    else:
        if not probe(lane_base.game_host, lane_base.game_port, timeout=2.0):
            log.error("practice lane off: no 0 A.D. RL interface at %s:%s", lane_base.game_host, lane_base.game_port)
            return None
        game = HttpGame(lane_base.game_host, lane_base.game_port, timeout=60.0)
    lane = ScrimmageLane(
        lane_base, game, HistorySink(args.db or None),
        replay_root=svc.replay_root, write_index=svc.write_index, rebuild_public=svc.rebuild_public,
        joined_teams=svc.joined_teams, round_no=lambda: svc.control.snapshot().round_no,
        limit_min=args.scrimmage_limit_min, nice=args.scrimmage_nice,
    )
    lane.start()
    log.info("practice lane: engine %s:%s, nice %s, limit %s wall-min", lane_base.game_host, lane_base.game_port, args.scrimmage_nice, args.scrimmage_limit_min)
    return lane


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    args = build_parser().parse_args(argv)
    base = load_match(args.config)
    problem = roster_mismatch(base)
    if problem:
        print(f"refusing to start: {problem}", file=sys.stderr)
        return 3
    if args.game_port:
        base = replace(base, game_port=args.game_port, game_host=args.game_host)
    if args.fake:
        from runner.fake_engine import FakeGame

        game: GameEngine = FakeGame(base)
    else:
        if not probe(base.game_host, base.game_port, timeout=2.0):
            print(f"no 0 A.D. RL interface at {base.game_host}:{base.game_port}; start pyrogenesis -rl-interface first", file=sys.stderr)
            return 2
        game = HttpGame(base.game_host, base.game_port, timeout=60.0)
    hub, _, _ = start_publisher("127.0.0.1", args.publish_port)
    sink = HistorySink(args.db or None)
    closed = close_stale_matches(args.db)
    if closed:
        print(f"closed {closed} match(es) left 'running' by a previous runner", file=sys.stderr)
    svc = Service(
        base, game, hub, sink,
        replay_root=Path(args.replay_root), replay_index=Path(args.replay_index),
        public_db=args.public_db or None, snapshot_every=args.snapshot_every, round_limit_min=args.round_limit_min,
    )
    if args.scrimmage == "1" and args.scrimmage_port:
        svc.scrimmage = start_scrimmage_lane(svc, base, args)
    elif args.scrimmage == "1":
        log.info("practice lane off: set ARENA_SCRIMMAGE_PORT (second engine) to run it")
    live_admin.start_admin(svc.control, "127.0.0.1", args.admin_port, extra=svc.extra, status_extra=svc.status_extra)
    log.info("runner service: engine %s:%s, publish 127.0.0.1:%s, admin 127.0.0.1:%s",
             base.game_host, base.game_port, args.publish_port, args.admin_port)
    if args.autostart:
        svc.control.submit(match_control.Command("start", {"round": 1}), wait_s=0)
    svc.game_thread()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
