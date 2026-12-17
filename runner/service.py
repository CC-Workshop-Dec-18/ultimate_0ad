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
from history_sink import HistorySink  # noqa: E402

from runner.config import MatchConfig, TeamConfig, load_match  # noqa: E402
from runner.game import GameEngine, HttpGame, probe  # noqa: E402
from runner.loop import MatchRunner  # noqa: E402
from runner.publish import SnapshotHub, start_publisher  # noqa: E402
from runner.store import MemoryStore  # noqa: E402

log = logging.getLogger("arena.service")

STARTER_DIR = Path(os.environ.get("ARENA_STARTER_DIR", str(ROOT / "factions" / "_template")))
ENGINE_VERSION = "0.28.0"


# --- pure helpers -----------------------------------------------------------

def teams_for_pins(config: MatchConfig, pins: tuple[match_control.Pin, ...], starter: Path = STARTER_DIR) -> tuple[TeamConfig, ...]:
    """Each team's faction_dir: its pinned upload dir, else the starter bot."""
    by_team = {p.team: p for p in pins}
    out = []
    for team in config.teams:
        pin = by_team.get(team.slug)
        path = Path(pin.path) if pin and pin.path and pin.source != "starter" else None
        if path is not None and not (path / "general.py").is_file():
            log.warning("pin for %s has no general.py at %s; using starter", team.slug, path)
            path = None
        out.append(replace(team, faction_dir=str(path or starter)))
    return tuple(out)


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


# --- history adapter --------------------------------------------------------

class HistoryStore(MemoryStore):
    """MatchRunner store that also feeds `live/history_sink.HistorySink` (arena.db)."""

    def __init__(self, sink: HistorySink, config: MatchConfig, stats_fn=None):
        super().__init__(maxlen=50)
        self.sink = sink
        self.names = {t.slug: t.name for t in config.teams}
        self.stats_fn = stats_fn
        self._pending: dict[str, dict[str, Any]] = {}
        self.final_t = 0.0

    def write_snapshot(self, match_id: str, t_game: float, team_id: str | None, payload: dict[str, Any]) -> None:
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
        snapshot_every: int = 5,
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

    # admin extras (orders, replays, bots in status)
    def extra(self, method: str, parts: list[str], body: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        if parts == ["orders"] and method == "POST":
            return self.post_orders(body)
        if parts == ["replays"] and method == "GET":
            return 200, {"replays": self.read_index()}
        return None

    def status_extra(self) -> dict[str, Any]:
        runner = self.runner
        return {"runner": "sandbox", "bots": runner.status()["bots"] if runner else {}, "step": runner.step if runner else 0}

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
        ids = {t.player_id: t.slug for t in runner.config.teams}
        js = (
            "(function(){let o={};for (let p of " + json.dumps(list(ids)) + "){"
            "let st=QueryPlayerIDInterface(p, IID_StatisticsTracker); if(!st) continue;"
            "o[p]={enemyUnitsKilled:st.enemyUnitsKilled&&st.enemyUnitsKilled.total,"
            "unitsLost:st.unitsLost&&st.unitsLost.total,resourcesGathered:st.resourcesGathered};}return o;})()"
        )
        try:
            raw = self.game.evaluate(js) or {}
            return {ids[int(p)]: v for p, v in raw.items() if int(p) in ids and isinstance(v, dict)}
        except Exception as exc:  # noqa: BLE001
            log.warning("engine statistics unavailable: %s", exc)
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
        teams = teams_for_pins(self.base, controller.pins)
        config = replace(self.base, id=controller.match_id, teams=teams, speed=controller.speed)
        store = HistoryStore(self.sink, config, self.engine_stats)
        runner = MatchRunner(config, game=self.game, hub=self.hub, store=store)
        before = {p.name for p in self.replay_root.iterdir()} if self.replay_root.is_dir() else set()
        self.sink.start_match(
            config.id, controller.round_no, map_name=config.map, map_size=config.size, seed=config.seed,
            speed=config.speed, teams=[{"slug": t.slug, "name": t.name, "color": t.color, "civ": t.civ, "player": t.player_id} for t in teams],
            pins={p.team: p.sha for p in controller.pins},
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
        shown = (controller.paused, controller.speed)
        pace = match_control.PaceTally()
        while th.is_alive():
            self.control.beat()
            self.control.tick()
            if not started and runner.step > 0:
                self.control.started(controller.generation)
                self.write_index(config.id, new_replay_dir(before, self.replay_root), False)
                started = True
            if started:
                self.control.progress(runner._t())
                pace = match_control.tally_after(pace, time.monotonic(), shown[0])
            cursor = self.control.snapshot()
            if self.control.has_pending_reset() or cursor.phase == "ended":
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
        replay = new_replay_dir(before, self.replay_root)
        self.write_index(config.id, replay, True)
        if self.sink.active:
            self.sink.end_match(winner, match_control.measured_speed(pace, runner._t()))
        self.rebuild_public()

    def rebuild_public(self) -> None:
        if not self.public_db or not self.sink.enabled:
            return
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
    parser.add_argument("--snapshot-every", type=int, default=5, help="engine steps between published snapshots")
    parser.add_argument("--autostart", action="store_true", help="start round 1 with starter bots at boot")
    parser.add_argument("--fake", action="store_true", help="FakeGame instead of 0 A.D. (tests/demo only)")
    return parser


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
        public_db=args.public_db or None, snapshot_every=args.snapshot_every,
    )
    live_admin.start_admin(svc.control, "127.0.0.1", args.admin_port, extra=svc.extra, status_extra=svc.status_extra)
    log.info("runner service: engine %s:%s, publish 127.0.0.1:%s, admin 127.0.0.1:%s",
             base.game_host, base.game_port, args.publish_port, args.admin_port)
    if args.autostart:
        svc.control.submit(match_control.Command("start", {"round": 1}), wait_s=0)
    svc.game_thread()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
