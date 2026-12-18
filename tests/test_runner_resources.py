import unittest
from dataclasses import replace
from pathlib import Path

from runner.bot_io import InProcessSandbox
from runner.config import load_match
from runner.fake_engine import FakeGame
from runner.loop import MatchRunner
from runner.orders import validate_orders
from runner.resources import (
    NodeSeen,
    NodeStatic,
    diff_nodes,
    full_delta,
    gather_target_problem,
    kind_of_template,
    observation_iife,
    observe_spectator,
    observe_team,
    parse_observation,
    parse_statics,
)
from runner.store import MemoryStore

ROOT = Path(__file__).resolve().parent.parent

STATICS = (
    NodeStatic(1, "tree", 10, 10),
    NodeStatic(2, "stone", 200, 200),
    NodeStatic(3, "berry", 50, 50),
)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(0.0, seconds)


class KindTests(unittest.TestCase):
    def test_kinds(self) -> None:
        self.assertEqual(kind_of_template("gaia/tree/oak"), "tree")
        self.assertEqual(kind_of_template("gaia/fruit/berry_01"), "berry")
        self.assertEqual(kind_of_template("gaia/mineral/stone_small"), "stone")
        self.assertEqual(kind_of_template("gaia/mineral/metal_large"), "metal")
        self.assertEqual(kind_of_template("gaia/fauna_fish_tilapia"), "fish")
        self.assertIsNone(kind_of_template("structures/rome/house"))
        self.assertIsNone(kind_of_template("gaia/rock_decor"))

    def test_parse_statics_skips_non_supplies(self) -> None:
        raw = [[1, "gaia/tree/oak", 1, 2], [2, "gaia/rock_decor", 1, 2], ["x"]]
        self.assertEqual(parse_statics(raw), (NodeStatic(1, "tree", 1.0, 2.0),))

    def test_iife_embeds_json_ids_only(self) -> None:
        code = observation_iife([1, 2], STATICS)
        self.assertTrue(code.startswith("(function(){"))
        self.assertIn("var players=[1,2]", code)
        self.assertNotIn("let ", code)


class FogTests(unittest.TestCase):
    def test_unexplored_nodes_are_absent(self) -> None:
        mem = observe_team({}, STATICS, {1: 100, 2: 300, 3: 80}, {1: "visible"}, 5.0)
        self.assertEqual(set(mem), {1})
        self.assertEqual(mem[1].amount, 100)

    def test_fogged_never_seen_has_no_amount(self) -> None:
        mem = observe_team({}, STATICS, {2: 300}, {2: "fogged"}, 5.0)
        self.assertIsNone(mem[2].amount)
        self.assertIsNone(mem[2].seen_t)
        self.assertFalse(mem[2].visible)

    def test_amount_frozen_while_fogged(self) -> None:
        seen = observe_team({}, STATICS, {1: 100}, {1: "visible"}, 5.0)
        later = observe_team(seen, STATICS, {1: 40}, {1: "fogged"}, 9.0)
        self.assertEqual(later[1].amount, 100)
        self.assertEqual(later[1].seen_t, 5.0)
        self.assertFalse(later[1].visible)
        hidden = observe_team(later, STATICS, {1: 10}, {}, 12.0)
        self.assertEqual(hidden[1].amount, 100)

    def test_visible_updates_and_depletes(self) -> None:
        seen = observe_team({}, STATICS, {1: 100}, {1: "visible"}, 5.0)
        now = observe_team(seen, STATICS, {1: 30}, {1: "visible"}, 6.0)
        self.assertEqual((now[1].amount, now[1].seen_t), (30, 6.0))
        gone = observe_team(now, STATICS, {}, {1: "visible"}, 7.0)
        self.assertNotIn(1, gone)

    def test_depletion_unseen_stays_until_revisited(self) -> None:
        seen = observe_team({}, STATICS, {1: 100}, {1: "visible"}, 5.0)
        fogged = observe_team(seen, STATICS, {}, {1: "fogged"}, 8.0)
        self.assertIn(1, fogged)
        self.assertEqual(fogged[1].amount, 100)
        back = observe_team(fogged, STATICS, {}, {1: "visible"}, 9.0)
        self.assertNotIn(1, back)

    def test_spectator_sees_all_living(self) -> None:
        spec = observe_spectator(STATICS, {1: 5, 2: 6}, 3.0)
        self.assertEqual(set(spec), {1, 2})

    def test_parse_observation(self) -> None:
        obs = parse_observation({"a": {"1": 9}, "v": {"1": {"1": 2, "2": 1, "3": 0}}}, [1, 2])
        self.assertEqual(obs.amounts, {1: 9.0})
        self.assertEqual(obs.los[1], {1: "visible", 2: "fogged"})
        self.assertEqual(obs.los[2], {})


class DeltaTests(unittest.TestCase):
    def test_only_changed_rows(self) -> None:
        a = observe_team({}, STATICS, {1: 100, 3: 80}, {1: "visible", 3: "visible"}, 1.0)
        b = observe_team(a, STATICS, {1: 100, 3: 70}, {1: "visible", 3: "visible"}, 2.0)
        delta = diff_nodes(a, b)
        self.assertEqual([r.id for r in delta.rows], [3])
        self.assertEqual(delta.removed, ())
        self.assertTrue(diff_nodes(b, replace_t(b)).is_empty())

    def test_removed(self) -> None:
        a = observe_team({}, STATICS, {1: 100}, {1: "visible"}, 1.0)
        b = observe_team(a, STATICS, {}, {1: "visible"}, 2.0)
        self.assertEqual(diff_nodes(a, b).removed, (1,))
        self.assertEqual(len(full_delta(a).rows), 1)


def replace_t(nodes):
    return {i: replace(n, seen_t=(n.seen_t or 0) + 1) for i, n in nodes.items()}


class GatherValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.nodes = observe_team(
            {}, STATICS, {1: 100, 3: 0}, {1: "visible", 2: "fogged"}, 1.0
        )

    def test_explored_ok(self) -> None:
        accepted, drops = validate_orders(
            [{"type": "gather", "entities": [7], "target": 1}], owned_ids={7}, nodes=self.nodes
        )
        self.assertEqual(drops, [])
        self.assertEqual(accepted[0]["target"], 1)

    def test_unexplored_rejected_softly(self) -> None:
        accepted, drops = validate_orders(
            [
                {"type": "gather", "entities": [7], "target": 3},
                {"type": "walk", "entities": [7], "x": 1, "z": 1},
            ],
            owned_ids={7},
            nodes=self.nodes,
        )
        self.assertEqual([a["type"] for a in accepted], ["walk"])
        self.assertTrue(drops[0].soft)
        self.assertIn("not an explored", drops[0].reason)

    def test_depleted_known_rejected(self) -> None:
        nodes = {1: NodeSeen(1, "tree", 0, 0, 0.0, 1.0, False)}
        self.assertIn("depleted", gather_target_problem(1, nodes, set()) or "")

    def test_own_field_ok_and_bad_id(self) -> None:
        self.assertIsNone(gather_target_problem(9, {}, {9}))
        _, drops = validate_orders(
            [{"type": "gather", "entities": [7], "target": "x"}], owned_ids={7}, nodes={}
        )
        self.assertFalse(drops[0].soft)

    def test_no_node_data_keeps_old_behaviour(self) -> None:
        accepted, drops = validate_orders(
            [{"type": "gather", "entities": [7], "target": 99}], owned_ids={7}
        )
        self.assertEqual(drops, [])


class MatchFogTests(unittest.TestCase):
    def _run(self, bots, steps=60):
        cfg = replace(
            load_match(ROOT / "match" / "two.json"),
            speed=50,
            decision_interval_steps=1,
            snapshot_interval_steps=5,
        )
        game = FakeGame(cfg)
        self.game = game
        store = MemoryStore()

        def opener(team, config, sha=None, **kwargs):
            return InProcessSandbox(bots[team.slug], sha=sha or "t")

        runner = MatchRunner(
            cfg, game=game, store=store, clock=FakeClock(), open_sandbox=opener, force_fake=True
        )
        published = []
        original = runner.hub.publish
        runner.hub.publish = lambda snap: (published.append(snap), original(snap))[1]
        runner.run(max_steps=steps)
        return runner, game, store, published

    def test_team_never_sees_rival_unexplored_nodes(self) -> None:
        seen_views: dict[str, list] = {"sparta": [], "gaul": []}

        def make(slug):
            def bot(view):
                seen_views[slug].append(view["nodes"])
                return []

            return bot

        runner, game, _, published = self._run({"sparta": make("sparta"), "gaul": make("gaul")})
        total = len(game.nodes)
        for slug in seen_views:
            ids = {n["id"] for n in seen_views[slug][-1]}
            self.assertTrue(ids)
            self.assertLess(len(ids), total)
        a = {n["id"] for n in seen_views["sparta"][-1]}
        b = {n["id"] for n in seen_views["gaul"][-1]}
        self.assertTrue(a - b and b - a)
        pids = {t.slug: t.player_id for t in runner.config.teams}
        team_a = {n.id for n in runner._node_memory[pids["sparta"]].values()}
        self.assertEqual(team_a, a)
        self.assertEqual(set(runner._node_spectator), set(game.nodes))
        first = published[0]
        self.assertTrue(first["map"]["nodes"]["full"])
        self.assertEqual(len(first["map"]["nodes"]["rows"]), total)
        self.assertLess(len(first["team_nodes"][str(pids["sparta"])]["rows"]), total)

    def test_gather_by_id_deplete_and_reject_unexplored(self) -> None:
        state = {"far": None, "near": None, "tick": 0}

        def sparta(view):
            state["tick"] += 1
            workers = [u["id"] for u in view["units"]][:1]
            if state["tick"] == 2 and view["nodes"]:
                me = [u for u in view["units"]][0]
                near = min(view["nodes"], key=lambda n: (n["x"] - me["x"]) ** 2 + (n["z"] - me["z"]) ** 2)
                state["near"] = near["id"]
                known = {n["id"] for n in view["nodes"]}
                state["far"] = next(i for i in sorted(self.game.nodes) if i not in known)
                return [
                    {"type": "gather", "entities": workers, "target": near["id"]},
                    {"type": "gather", "entities": workers, "target": state["far"]},
                ]
            return []

        runner, game, store, published = self._run(
            {"sparta": sparta, "gaul": lambda v: []}, steps=200
        )
        self.assertNotIn(state["near"], game.nodes)
        rejects = [r for p in published for r in p.get("rejects", [])]
        self.assertTrue(rejects)
        self.assertEqual(rejects[0]["source"], "order")
        self.assertEqual(rejects[0]["team"], "sparta")
        self.assertIn("not an explored", rejects[0]["error"])
        removed = {i for p in published for i in p.get("map", {}).get("nodes", {}).get("removed", [])}
        self.assertIn(state["near"], removed)
        self.assertEqual(runner.slots["sparta"].health.crash_streak, 0)

    def test_connect_snapshot_is_full(self) -> None:
        runner, game, _, published = self._run({"sparta": lambda v: [], "gaul": lambda v: []})
        later = published[-1]
        self.assertNotIn("nodes", later.get("map", {}))
        full = runner.hub.connect_snapshot()
        self.assertTrue(full["map"]["nodes"]["full"])
        self.assertEqual(len(full["map"]["nodes"]["rows"]), len(game.nodes))

    def test_the_replay_gets_the_maps_nodes_once_at_the_start(self) -> None:
        rows = []

        class SceneryStore(MemoryStore):
            def write_scenery(self, match_id, t_game, nodes):
                rows.append((t_game, nodes))

        cfg = replace(load_match(ROOT / "match" / "two.json"), speed=50, decision_interval_steps=1, snapshot_interval_steps=5)
        game = FakeGame(cfg)
        runner = MatchRunner(cfg, game=game, store=SceneryStore(), clock=FakeClock(),
                             open_sandbox=lambda team, config, sha=None, **kwargs: InProcessSandbox(lambda view: [], sha="t"), force_fake=True)
        runner.run(max_steps=60)
        self.assertEqual(len(rows), 1)  # 60 steps is far less than two game minutes
        self.assertEqual({row[0] for row in rows[0][1]}, set(game.nodes))
        self.assertTrue(all(len(row) == 4 and isinstance(row[1], str) for row in rows[0][1]))

    def test_a_store_without_scenery_is_left_alone(self) -> None:
        runner, game, store, _ = self._run({"sparta": lambda v: [], "gaul": lambda v: []})
        self.assertFalse(hasattr(store, "write_scenery"))


if __name__ == "__main__":
    unittest.main()
