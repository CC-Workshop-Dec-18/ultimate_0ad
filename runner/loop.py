"""Match loop: reset, paced /step, bots, validation, snapshots, admin."""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from runner.config import MatchConfig, TeamConfig
from runner.game import GameEngine, open_engine
from runner.bench import (
    BenchPolicy,
    BotHealth,
    health_after_admin_bench,
    health_after_failure,
    health_after_reset,
    health_after_success,
)
from runner.diplomacy import GameRules, check_commands, player_rows, stance_changes, stance_matrix, tribute_text
from runner.orders import MAX_ORDERS_PER_TICK, validate_orders
from runner.pacing import Clock, Pacer
from runner.placement import check_constructs
from runner.publish import SnapshotHub
from runner.resources import (
    NodeSeen,
    NodeStatic,
    diff_nodes,
    full_delta,
    node_rows,
    observe_spectator,
    observe_team,
)
from runner.reload import current_sha, try_reload
from runner.bot_io import Sandbox, maybe_ws3_open
from runner.starters import idle
from runner.store import MemoryStore, open_store
from runner.views import (
    load_fog_module,
    owned_entity_ids,
    spectator_state,
    team_state,
    visible_target_ids,
)


log = logging.getLogger("arena.runner")
SCENERY_EVERY_S = 120.0  # web/match_replay.py reads these rows


@dataclass
class BotSlot:
    team: TeamConfig
    sandbox: Sandbox
    health: BotHealth = BotHealth()
    last_orders: list[dict[str, Any]] = field(default_factory=list)
    source_sha: str = ""
    rejected_sha: str | None = None
    last_ms: float = 0.0


class MatchRunner:
    def __init__(
        self,
        config: MatchConfig,
        *,
        game: GameEngine | None = None,
        store: MemoryStore | None = None,
        clock: Clock | None = None,
        hub: SnapshotHub | None = None,
        force_fake: bool = False,
        open_sandbox: Callable[..., Sandbox] | None = None,
        sha_fn: Callable[[TeamConfig], str] | None = None,
    ):
        self.config = config
        self.bench_policy = BenchPolicy(crash_limit=config.crash_limit, bench_s=config.bench_seconds)
        self.game = game
        self.store = store or open_store()
        self.clock = clock or Clock()
        self.hub = hub or SnapshotHub()
        self.force_fake = force_fake
        self.open_sandbox = open_sandbox or maybe_ws3_open
        self.sha_fn = sha_fn or current_sha
        self.slots: dict[str, BotSlot] = {}
        self.step = 0
        self.status_name = "lobby"
        self._pause = False
        self._end = False
        self._restart = False
        self._lock = threading.Lock()
        self._commands: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._owns_game = game is None
        self.winner: str | None = None
        self.last_raw: dict[str, Any] | None = None
        self._node_statics: tuple[NodeStatic, ...] = ()
        self._node_memory: dict[int, dict[int, NodeSeen]] = {}
        self._node_spectator: dict[int, NodeSeen] = {}
        self._node_published: dict[int | None, dict[int, NodeSeen]] = {}
        self._rejects: dict[str, list[dict[str, Any]]] = {}
        self._stances: dict[tuple[int, int], str] = {}  # (a, b) -> a's stance toward b, last tick
        self._publication: tuple[dict[str, Any], dict[int | None, dict[int, NodeSeen]]] | None = None
        self._scenery_t: float | None = None  # game time of the last scenery row for the replay
        # Orders from HTTP sidecars (web POST /api/orders -> runner admin /orders), per team slug.
        self._external: dict[str, list[Any]] = {}
        # Per-team engine fog from the last decision tick, published so the web can filter team views.
        self._published_visibility: dict[str, dict[str, str]] = {}
        self.hub.full_provider = self._full_publication

    # --- admin (thread-safe) -------------------------------------------------
    def pause(self) -> None:
        self._commands.put(("pause", True))

    def resume(self) -> None:
        self._commands.put(("pause", False))

    def set_speed(self, speed: float) -> None:
        self._commands.put(("speed", float(speed)))

    def restart(self) -> None:
        self._commands.put(("restart", None))

    def end_match(self) -> None:
        self._commands.put(("end", None))

    def bench(self, slug: str, seconds: float | None = None) -> None:
        self._commands.put(("bench", (slug, seconds)))

    def unbench(self, slug: str) -> None:
        self._commands.put(("unbench", slug))

    def swap_starter(self, slug: str) -> None:
        self._commands.put(("starter", slug))

    def request_reload(self, slug: str, sha: str | None = None) -> None:
        self._commands.put(("reload", (slug, sha)))

    def submit_external(self, slug: str, orders: list[Any]) -> int:
        """Queue sidecar orders for `slug`; validated with the bot's at the next decision tick."""
        if slug not in {t.slug for t in self.config.teams}:
            raise KeyError(slug)
        with self._lock:
            queue_ = self._external.setdefault(slug, [])
            room = max(0, MAX_ORDERS_PER_TICK - len(queue_))
            queue_.extend(list(orders)[:room])
            return min(room, len(orders))

    def _take_external(self, slug: str) -> list[Any]:
        with self._lock:
            return self._external.pop(slug, [])

    def status(self) -> dict[str, Any]:
        with self._lock:
            bots = {
                slug: {
                    "sha": slot.sandbox.sha,
                    "kind": slot.sandbox.kind,
                    "benched": slot.health.is_benched(self.clock.monotonic()),
                    "crash_streak": slot.health.crash_streak,
                    "last_error": slot.health.last_error,
                }
                for slug, slot in self.slots.items()
            }
            return {
                "id": self.config.id,
                "status": self.status_name,
                "step": self.step,
                "speed": self.config.speed,
                "paused": self._pause,
                "winner": self.winner,
                "port": self.config.game_port,
                "publish_port": self.config.publish_port,
                "bots": bots,
            }

    # --- loop ----------------------------------------------------------------
    def run(self, max_steps: int | None = None) -> dict[str, Any]:
        self.game = self.game or open_engine(self.config, force_fake=self.force_fake)
        if type(self.game).__name__ == "FakeGame":
            self.store.write_event(
                self.config.id, 0, "runner", "using FakeGame (0 A.D. not attached)"
            )
        self._boot_bots()
        raw = self._reset_game()
        pacer = Pacer(
            speed=self.config.speed,
            max_catchup_steps=self.config.max_catchup_steps,
            clock=self.clock,
        )
        self.status_name = "running"
        self.store.upsert_match(
            self.config.id, status="running", map=self.config.map, speed=self.config.speed
        )
        self.store.write_event(self.config.id, 0, "runner", "match started")

        try:
            while not self._end:
                self._drain(pacer)
                if self._end:
                    break
                if self._restart:
                    raw = self._reset_game()
                    pacer.reset()
                    self._restart = False
                    continue
                if self._pause:
                    self.status_name = "paused"
                    self.clock.sleep(0.05)
                    pacer.reset()
                    continue
                self.status_name = "running"

                commands: list[tuple[int, dict[str, Any]]] = []
                if self.step % self.config.decision_interval_steps == 0:
                    commands = self._checked_builds(self._decision(raw))
                    self._maybe_reload()

                raw = self.game.step(commands)
                self.last_raw = raw
                self.step += 1
                t_game = float(raw.get("timeElapsed") or 0) / 1000.0
                self._note_stances(raw, t_game)
                self._maybe_record(raw, t_game)
                if self._check_victory(raw, t_game):
                    break
                if max_steps is not None and self.step >= max_steps:
                    self.store.write_event(
                        self.config.id, t_game, "runner", f"stopped after {self.step} steps"
                    )
                    break
                pacer.wait()
        finally:
            self.status_name = "ended" if self.status_name != "ended" else self.status_name
            self.store.upsert_match(
                self.config.id, status="ended", ended_at=time.time(), winner_team=self.winner
            )
            if self._owns_game and self.game is not None:
                self.game.close()
            for slot in self.slots.values():
                slot.sandbox.shutdown()
        return self.status()

    def _boot_bots(self) -> None:
        for team in self.config.teams:
            sandbox = self.open_sandbox(team, self.config, sha=self.sha_fn(team))
            self.slots[team.slug] = BotSlot(
                team=team, sandbox=sandbox, source_sha=sandbox.sha
            )
            self.store.record_bot_version(team.slug, sandbox.sha, "live")
            self.store.write_event(
                self.config.id, 0, "runner", f"{team.name}: bot loaded ({sandbox.sha})", team=team.slug
            )

    def _reset_game(self) -> dict[str, Any]:
        assert self.game is not None
        self.step = 0
        self.winner = None
        raw = self.game.reset(
            self.config.to_scenario_json(), save_replay=self.config.save_replay
        )
        self.last_raw = raw
        self._load_nodes()
        self._published_visibility = {}
        for slot in self.slots.values():
            slot.health = health_after_reset()
            slot.last_orders = []
            slot.sandbox.reset_memory()
        self.store.write_event(self.config.id, 0, "runner", "game reset")
        return raw

    def _load_nodes(self) -> None:
        self._node_statics = ()
        self._node_memory = {t.player_id: {} for t in self.config.teams}
        self._node_spectator = {}
        self._node_published = {}
        self._rejects = {}
        self._stances = {}
        self._publication = None
        self._scenery_t = None
        fetch = getattr(self.game, "resource_nodes", None)
        if fetch is None:
            return
        try:
            self._node_statics = tuple(fetch())
        except Exception as exc:  # noqa: BLE001 — nodes must not stop the match
            self.store.write_event(
                self.config.id, 0, "runner", f"resource node query failed: {exc}"
            )

    def _refresh_nodes(self, game_s: float) -> None:
        observe = getattr(self.game, "resource_observation", None)
        if observe is None or not self._node_statics:
            return
        pids = [team.player_id for team in self.config.teams]
        try:
            obs = observe(pids, self._node_statics)
        except Exception as exc:  # noqa: BLE001
            self.store.write_event(
                self.config.id, game_s, "runner", f"resource observation failed: {exc}"
            )
            return
        self._node_memory = {
            player_id: observe_team(
                self._node_memory.get(player_id, {}),
                self._node_statics,
                obs.amounts,
                obs.los.get(player_id, {}),
                game_s,
            )
            for player_id in pids
        }
        self._node_spectator = observe_spectator(self._node_statics, obs.amounts, game_s)

    def _checked_builds(self, commands: list[tuple[int, dict[str, Any]]]) -> list[tuple[int, dict[str, Any]]]:
        """Construct orders the engine would drop silently: moved to a valid spot, or rejected with the reason."""
        outcome = check_constructs(getattr(self.game, "evaluate", None), commands)
        teams = {team.player_id: team for team in self.config.teams}
        for player, reason in outcome.rejects:
            if player in teams:
                self._note_reject(teams[player], reason, self._t())
        for player, note in outcome.moved:
            if player in teams:
                self.store.write_event(self.config.id, self._t(), "runner", note, team=teams[player].slug)
        return list(outcome.commands)

    def _player_names(self) -> dict[int, str]:
        return {t.player_id: t.name for t in self.config.teams}

    def _note_stances(self, raw: dict[str, Any], t_game: float) -> None:
        """Log every alliance made or broken (stances are one-way) on the timeline and the feed."""
        ids = [t.player_id for t in self.config.teams]
        now = stance_matrix(player_rows(raw), ids)
        if self._stances:
            slugs = {t.player_id: t.slug for t in self.config.teams}
            for change in stance_changes(self._stances, now, self._player_names()):
                self.store.write_event(
                    self.config.id, t_game, "diplomacy", change.text, team=slugs.get(change.actor),
                    data={"other": change.other, "stance": change.after, "was": change.before},
                )
        self._stances = now

    def _note_reject(self, team: TeamConfig, reason: str, game_s: float) -> None:
        rows = self._rejects.setdefault(team.slug, [])
        rows.insert(
            0,
            {
                "t": game_s,
                "source": "order",
                "error": reason,
                "team": team.slug,
                "player": team.player_id,
                "step": self.step,
            },
        )
        del rows[20:]
        self.store.write_event(
            self.config.id, game_s, "bot", f"order rejected: {reason}", team=team.slug
        )

    def _drain(self, pacer: Pacer) -> None:
        while True:
            try:
                kind, arg = self._commands.get_nowait()
            except queue.Empty:
                return
            if kind == "pause":
                self._pause = bool(arg)
                pacer.reset()
                self.store.write_event(
                    self.config.id, self._t(), "admin", "paused" if self._pause else "resumed"
                )
            elif kind == "speed":
                self.config = replace(self.config, speed=float(arg))
                pacer.set_speed(float(arg))
                self.store.write_event(self.config.id, self._t(), "admin", f"speed {arg}")
            elif kind == "restart":
                self._restart = True
                self.store.write_event(self.config.id, self._t(), "admin", "restart")
            elif kind == "end":
                self._end = True
                self.store.write_event(self.config.id, self._t(), "admin", "end match")
            elif kind == "bench":
                slug, seconds = arg
                slot = self.slots[slug]
                bench_s = float(seconds if seconds is not None else self.config.bench_seconds)
                slot.health = health_after_admin_bench(slot.health, self.clock.monotonic(), bench_s)
                self.store.write_event(
                    self.config.id, self._t(), "admin", f"benched {slug} for {bench_s}s", team=slug
                )
            elif kind == "unbench":
                self.slots[arg].health = health_after_reset()
                self.store.write_event(self.config.id, self._t(), "admin", f"unbenched {arg}", team=arg)
            elif kind == "starter":
                self._swap_starter(arg)
            elif kind == "reload":
                slug, sha = arg
                self._reload_one(slug, sha)

    def _swap_starter(self, slug: str) -> None:
        slot = self.slots[slug]
        from runner.bot_io import InProcessSandbox

        old = slot.sandbox
        slot.sandbox = InProcessSandbox(idle, sha="starter:idle")
        old.shutdown()
        self.store.record_bot_version(slug, "starter:idle", "live")
        self.store.write_event(
            self.config.id, self._t(), "admin", f"{slug} swapped to starter", team=slug
        )

    def _maybe_reload(self) -> None:
        for slug, slot in list(self.slots.items()):
            sha = self.sha_fn(slot.team)
            if sha == slot.source_sha or sha == slot.rejected_sha:
                continue
            self._reload_one(slug, sha)

    def _reload_one(self, slug: str, sha: str | None) -> None:
        slot = self.slots[slug]
        new_box, outcome = try_reload(
            slot.team,
            self.config,
            slot.sandbox,
            self.store,
            sha=sha,
            open_fn=self.open_sandbox,
        )
        slot.sandbox = new_box
        if outcome.swapped:
            slot.health = health_after_reset()
            slot.source_sha = outcome.sha
            slot.rejected_sha = None
            slot.sandbox.reset_memory()
            self.store.write_event(
                self.config.id,
                self._t(),
                "runner",
                f"{slug} reloaded {outcome.sha}",
                team=slug,
            )
        elif outcome.kept_old:
            slot.rejected_sha = outcome.sha
            self.store.write_event(
                self.config.id,
                self._t(),
                "runner",
                f"{slug} reload rejected ({outcome.error}); kept {slot.sandbox.sha}",
                team=slug,
                data={"error": outcome.error},
            )

    def _decision(self, raw: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
        commands: list[tuple[int, dict[str, Any]]] = []
        fog = load_fog_module()
        vis_by_player: dict[int, dict[str, str]] = {}
        if fog is not None and hasattr(fog, "query_visibility") and self.game is not None:
            try:
                vis_by_player = fog.query_visibility(
                    self.game, [t.player_id for t in self.config.teams]
                ) or {}
            except Exception as exc:  # noqa: BLE001 — fog must not stop the match
                self.store.write_event(
                    self.config.id, self._t(), "runner", f"fog query failed: {exc}"
                )
            if hasattr(fog, "published_visibility"):
                self._published_visibility = fog.published_visibility(
                    vis_by_player, raw, [t.player_id for t in self.config.teams]
                )

        self._refresh_nodes(self._t())
        for slot in self.slots.values():
            team = slot.team
            now = self.clock.monotonic()
            if slot.health.is_benched(now):
                continue
            visibility = vis_by_player.get(team.player_id)
            if fog is not None and hasattr(fog, "team_state"):
                view = fog.team_state(raw, team.player_id, self.config, visibility)
            else:
                view = team_state(raw, team, self.config, self.step, vis=visibility)
            nodes = self._node_memory.get(team.player_id, {})
            view = {**view, "nodes": node_rows(nodes)}
            external = self._take_external(team.slug)
            result = slot.sandbox.act(view, budget_ms=self.config.bot_budget_ms)
            slot.last_ms = float(getattr(result, "elapsed_ms", 0.0) or 0.0)
            if result.failed and external:
                commands.extend(self._accept(team, external, raw, view, nodes))
            if result.failed:
                failure = health_after_failure(slot.health, result.error, now, self.bench_policy)
                slot.health = failure.health
                reason = "timeout" if result.timed_out else "crash"
                self.store.write_event(
                    self.config.id,
                    self._t(),
                    "bot",
                    f"{team.slug} {reason}: {result.error}",
                    team=team.slug,
                )
                if failure.is_newly_benched:
                    self.store.write_event(
                        self.config.id,
                        self._t(),
                        "runner",
                        f"{team.slug} benched {self.config.bench_seconds}s after {failure.failures_in_a_row} failures",
                        team=team.slug,
                    )
                continue

            # A bad order rejects only itself (rejects feed); the rest of the batch still runs.
            # Only crashes/timeouts count toward benching.
            accepted = self._accept(team, list(result.orders or []) + external, raw, view, nodes)
            slot.health = health_after_success(slot.health)
            slot.last_orders = [command for _, command in accepted]
            commands.extend(accepted)
            for line in result.log:
                self.store.write_event(
                    self.config.id, self._t(), "bot", str(line)[:240], team=team.slug
                )
        return commands

    def _accept(
        self,
        team: TeamConfig,
        orders: list[Any],
        raw: dict[str, Any],
        view: dict[str, Any],
        nodes: dict[int, NodeSeen],
    ) -> list[tuple[int, dict[str, Any]]]:
        owned = owned_entity_ids(raw, team.player_id)
        accepted, drops = validate_orders(
            orders,
            owned_ids=owned,
            visible_ids=visible_target_ids(view) | owned,
            player_id=team.player_id,
            nodes=nodes,
            players={t.player_id for t in self.config.teams},
            train_choice=train_checker(raw, team.player_id),
        )
        for drop in drops:
            self._note_reject(team, drop.reason, self._t())
        accepted, refused = check_commands(
            accepted, player_id=team.player_id, rows=player_rows(raw), t_game=self._t(),
            rules=GameRules(ceasefire_s=60.0 * float(self.config.ceasefire), teams_locked=self.config.teams_locked),
            names=self._player_names(),
        )
        for refusal in refused:
            self._note_reject(team, refusal.reason, self._t())
        for command in accepted:
            if command.get("type") == "tribute":
                other = int(command["player"])
                self.store.write_event(
                    self.config.id, self._t(), "diplomacy",
                    tribute_text(team.name, self._player_names().get(other, f"player {other}"), command.get("amounts") or {}),
                    team=team.slug, data={"other": other, "tribute": dict(command.get("amounts") or {})},
                )
        if accepted:
            self.store.write_orders(self.config.id, self.step, team.slug, accepted)
        return [(team.player_id, command) for command in accepted]

    def _maybe_record(self, raw: dict[str, Any], t_game: float) -> None:
        interval = max(1, self.config.snapshot_interval_steps)
        if self.step % interval != 0 and self.step != 1:
            return
        fog = load_fog_module()
        if fog is not None and hasattr(fog, "spectator_state"):
            spec = fog.spectator_state(raw, self.config)
        else:
            spec = spectator_state(raw, self.config, self.step)
        spec["step"] = self.step
        self.store.write_snapshot(self.config.id, t_game, None, spec)
        self.hub.publish(self._with_nodes(spec))
        self._maybe_record_scenery(t_game)
        for team in self.config.teams:
            view = team_state(raw, team, self.config, self.step)
            self.store.write_snapshot(self.config.id, t_game, team.slug, view)
            players = raw.get("players") or []
            if team.player_id < len(players):
                self.store.write_stats(
                    self.config.id, t_game, team.slug, players[team.player_id]
                )

    def _maybe_record_scenery(self, t_game: float) -> None:
        """For the round page's replay: the map's resource nodes at the start and every SCENERY_EVERY_S
        game seconds (a store without `write_scenery` records none). Never stops the match."""
        record = getattr(self.store, "write_scenery", None)
        if record is None or not self._node_spectator:
            return
        if self._scenery_t is not None and 0 <= t_game - self._scenery_t < SCENERY_EVERY_S:
            return
        self._scenery_t = t_game
        try:
            record(self.config.id, t_game, [[node.id, node.kind, round(node.x, 1), round(node.z, 1)] for node in self._node_spectator.values()])
        except Exception:  # noqa: BLE001
            log.exception("scenery row for the replay failed")

    def _node_sources(self) -> dict[int | None, dict[int, NodeSeen]]:
        sources: dict[int | None, dict[int, NodeSeen]] = {None: self._node_spectator}
        sources.update(self._node_memory)
        return sources

    def _with_nodes(self, spec: dict[str, Any]) -> dict[str, Any]:
        """Published copy: node deltas (full on first publish) and team rejects."""
        current = self._node_sources()
        payloads: dict[int | None, dict[str, Any]] = {}
        for key, nodes in current.items():
            before = self._node_published.get(key)
            delta = full_delta(nodes) if before is None else diff_nodes(before, nodes)
            if before is None or not delta.is_empty():
                payloads[key] = delta.to_json(full=before is None)
        self._node_published = dict(current)
        self._publication = (spec, current)
        out = {**spec}
        if None in payloads:
            out["map"] = {**self._map_base(spec), "nodes": payloads[None]}
        team_nodes = {str(k): v for k, v in payloads.items() if k is not None}
        if team_nodes:
            out["team_nodes"] = team_nodes
        rejects = [r for rows in self._rejects.values() for r in rows]
        if rejects:
            out["rejects"] = rejects
        # The per-player views above are omniscient (spectator); the web filters team views with this.
        out["visibility"] = self._published_visibility
        return self._with_feed_and_bots(out)

    def _with_feed_and_bots(self, out: dict[str, Any]) -> dict[str, Any]:
        """Team pages need the feed (bot loaded / logs / rejects / crashes) and bot status."""
        players = {t.slug: t.player_id for t in self.config.teams}
        events = [e for e in getattr(self.store, "events", []) if e.get("match") == self.config.id][-60:]
        rows = [
            {"t": round(float(e.get("t_game") or 0), 1), "kind": e.get("kind"), "text": e.get("text"),
             "team": e.get("team"), "player": players.get(e.get("team") or "", 0),
             **({"data": e["data_json"]} if e.get("kind") == "diplomacy" and e.get("data_json") else {})}
            for e in reversed(events)
        ]
        # Raw events (incl. view.log lines) for /api/logs; mapped rare kinds for the feed.
        out["events"] = [{**r, "id": f"{self.config.id}-{i}"} for i, r in enumerate(rows)]
        out["feed"] = [f for f in (feed_row(r) for r in rows) if f is not None]
        now = self.clock.monotonic()
        views = out.get("players")
        if isinstance(views, dict):
            views = {k: dict(v) for k, v in views.items()}
            for slot in self.slots.values():
                key = str(slot.team.player_id)
                if key in views:
                    views[key]["bot"] = {
                        "sha": slot.sandbox.sha,
                        "status": "benched" if slot.health.is_benched(now) else "live",
                        "error": slot.health.last_error,
                        "budget_ms": round(slot.last_ms, 1),
                        "budget_limit_ms": self.config.bot_budget_ms,
                        "crashes": slot.health.crash_streak,
                    }
            out["players"] = views
        return out

    def _map_base(self, spec: dict[str, Any]) -> dict[str, Any]:
        base = dict(spec.get("map") or {})
        base.setdefault("size", spec.get("mapSize") or self.config.size)
        base.setdefault("name", self.config.map)
        return base

    def _full_publication(self) -> dict[str, Any] | None:
        pub = self._publication
        if pub is None:
            return None
        spec, current = pub
        out = {**spec}
        out["map"] = {
            **self._map_base(spec),
            "nodes": full_delta(current[None]).to_json(full=True),
        }
        out["team_nodes"] = {
            str(k): full_delta(v).to_json(full=True)
            for k, v in current.items()
            if k is not None
        }
        rejects = [r for rows in self._rejects.values() for r in rows]
        if rejects:
            out["rejects"] = rejects
        out["visibility"] = self._published_visibility
        return out

    def _check_victory(self, raw: dict[str, Any], t_game: float) -> bool:
        players = raw.get("players") or []
        alive: list[TeamConfig] = []
        for team in self.config.teams:
            if team.player_id >= len(players):
                alive.append(team)
                continue
            state = str(players[team.player_id].get("state") or "active")
            if state not in {"defeated", "won"}:
                alive.append(team)
            if state == "won":
                self.winner = team.slug
                self.status_name = "ended"
                self.store.write_event(
                    self.config.id, t_game, "game", f"{team.name} won", team=team.slug
                )
                self._end = True
                return True
        if len(alive) == 1:
            self.winner = alive[0].slug
            self.status_name = "ended"
            self.store.write_event(
                self.config.id, t_game, "game", f"{alive[0].name} last capital standing", team=alive[0].slug
            )
            self._end = True
            return True
        if len(alive) == 0:
            self.status_name = "ended"
            self._end = True
            return True
        return False

    def _t(self) -> float:
        if not self.last_raw:
            return 0.0
        return float(self.last_raw.get("timeElapsed") or 0) / 1000.0


def feed_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """Map a runner event onto the web feed's rare kinds; None for tick chatter."""
    text = str(row.get("text") or "")
    kind = str(row.get("kind") or "")
    if kind == "game" and (" won" in text or "standing" in text):
        return {**row, "kind": "victory"}
    if kind == "diplomacy":
        return {**row, "kind": "diplomacy"}  # alliances made or broken, tribute sent
    if kind == "bot" and text.startswith("order rejected"):
        return None  # already on the rejects feed
    if (kind == "bot" and (" crash" in text or " timeout" in text)) or (kind == "runner" and " benched " in text):
        return {**row, "kind": "reject", "source": "bot", "error": text}
    if kind == "runner" and ("bot loaded" in text or " reloaded " in text or "reload rejected" in text):
        return {**row, "kind": "github"}
    return None


def train_checker(raw: dict[str, Any], player_id: int):
    """`train_choice(building_id, kind, template)` for this player from the engine state, or None
    when the catalog has no trainer data (then train orders pass through as before)."""
    from arena.catalog import load_catalog
    from runner.training import choose_training

    catalog = load_catalog()
    if not catalog.get("trainers"):
        return None
    entities = raw.get("entities") or {}
    templates = {int(e["id"]): str(e.get("template") or "") for e in entities.values() if int(e.get("owner") or 0) == player_id}
    players = raw.get("players") or []
    phase = str((players[player_id] if player_id < len(players) else {}).get("phase") or "village").replace("phase_", "").split("_")[0]

    def train_choice(building_id: int, kind: str | None, template: str | None):
        return choose_training(catalog, templates.get(building_id), phase, kind, template)

    return train_choice

