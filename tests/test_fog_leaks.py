"""A team can never receive an enemy entity marked hidden."""

from __future__ import annotations

import dataclasses
import json
import unittest
from pathlib import Path

from types import SimpleNamespace

from runner.fog import (
    FOGGED,
    HIDDEN,
    VISIBLE,
    FogState,
    FogQueryError,
    SeenRecord,
    apply_shared_los,
    assert_no_hidden_leaks,
    los_of,
    normalize_visibility,
    query_visibility,
    reset_fog,
    spectator_state,
    team_state,
    visibility_iife,
    with_seen,
)
from runner.teamstate import is_building

from tests.fakes import (
    FakeEvaluator,
    civic,
    ids_in_view,
    player,
    snapshot_two_players,
    spearman,
    spectator_view,
    team_tick,
    team_view,
)

ROOT = Path(__file__).resolve().parents[1]


class TestEvaluateIsolation(unittest.TestCase):
    def test_fog_modules_have_no_http_surface(self) -> None:
        for rel in ("runner/fog.py", "runner/teamstate.py"):
            src = (ROOT / rel).read_text()
            self.assertNotIn("FastAPI", src)
            self.assertNotIn("flask", src.lower())
            self.assertNotIn("@app.", src)
            self.assertNotIn("uvicorn", src)

    def test_iife_is_batched_and_uses_var(self) -> None:
        script = visibility_iife([1, 2, 3])
        self.assertTrue(script.startswith("(function(){"))
        self.assertTrue(script.endswith("})()"))
        self.assertNotIn("let ", script)
        self.assertIn("GetLosVisibility", script)
        self.assertIn("var players=[1,2,3]", script)
        # Hidden is omitted, not returned: only visible|fogged are stored.
        self.assertIn("v==='visible'||v==='fogged'", script)
        self.assertNotIn("'hidden'", script)

    def test_query_visibility_is_one_evaluate_call(self) -> None:
        fake = FakeEvaluator({"1": {"200": "visible", "201": "hidden"}, "2": {}})
        vis = query_visibility(fake, [1, 2])
        self.assertEqual(len(fake.calls), 1)
        self.assertTrue(fake.calls[0].startswith("(function(){"))
        self.assertEqual(vis[1][200], VISIBLE)
        self.assertNotIn(201, vis[1])
        self.assertEqual(vis[2], {})

    def test_query_rejects_none(self) -> None:
        with self.assertRaises(FogQueryError):
            query_visibility(lambda _s: None, [1])

    def test_normalize_drops_hidden_and_string_keys(self) -> None:
        vis = normalize_visibility(
            {"1": {"10": "visible", "11": "fogged", "12": "hidden", "13": "ghost"}},
            [1, 2],
        )
        self.assertEqual(vis[1], {10: VISIBLE, 11: FOGGED})
        self.assertEqual(vis[2], {})
        self.assertIsNone(los_of(vis, 1, 12))


class TestNoHiddenLeaks(unittest.TestCase):
    def test_hidden_enemy_unit_is_absent(self) -> None:
        snap = snapshot_two_players(vis={1: {}, 2: {}})
        view = team_view(snap, 1)
        self.assertNotIn(200, ids_in_view(view))
        self.assertNotIn(201, ids_in_view(view))
        self.assertEqual(view["visible_enemies"], [])
        assert_no_hidden_leaks(view, observer=1, vis={1: {}})

    def test_visible_enemy_is_present_unfogged(self) -> None:
        snap = snapshot_two_players(vis={1: {200: VISIBLE}, 2: {}})
        view = team_view(snap, 1)
        ids = {e["id"]: e for e in view["visible_enemies"]}
        self.assertIn(200, ids)
        self.assertFalse(ids[200]["fogged"])
        self.assertEqual(ids[200]["owner"], 2)
        self.assertNotIn(201, ids)

    def test_fogged_enemy_building_is_present(self) -> None:
        snap = snapshot_two_players(vis={1: {201: FOGGED}, 2: {}})
        view = team_view(snap, 1)
        ids = {e["id"]: e for e in view["visible_enemies"]}
        self.assertIn(201, ids)
        self.assertTrue(ids[201]["fogged"])

    def test_engine_hidden_label_cannot_appear(self) -> None:
        """Even if a buggy vis map includes hidden, the team view must drop it."""
        snap = snapshot_two_players(vis={1: {200: HIDDEN, 201: FOGGED}, 2: {}})
        view = team_view(snap, 1)
        ids = ids_in_view(view)
        self.assertNotIn(200, ids)
        self.assertIn(201, ids)
        for e in view["visible_enemies"]:
            self.assertNotEqual(e.get("los"), HIDDEN)
            self.assertFalse(e.get("hidden"))

    def test_own_units_always_present_without_being_in_vis(self) -> None:
        snap = snapshot_two_players(vis={1: {}, 2: {}})
        view = team_view(snap, 1)
        self.assertEqual({u["id"] for u in view["units"]}, {100})
        self.assertEqual({b["id"] for b in view["buildings"]}, {101})

    def test_team_never_sees_other_teams_resources_or_stats(self) -> None:
        snap = snapshot_two_players(
            vis={1: {200: VISIBLE}, 2: {}},
            stats={
                1: {"enemyUnitsKilled": 3, "unitsLost": 1, "percentMapControlled": 10},
                2: {"enemyUnitsKilled": 99, "unitsLost": 0, "secret": "nope"},
            },
        )
        # team_view passes stats[observer] when stats is a dict of per-player blobs.
        view = team_view(snap, 1)
        self.assertEqual(view["stats"].get("enemyUnitsKilled"), 3)
        self.assertNotIn("secret", view["stats"])
        dumped = json.dumps(view)
        self.assertNotIn("nope", dumped)

    def test_feed_is_filtered_to_own_and_global(self) -> None:
        snap = snapshot_two_players(
            vis={1: {}, 2: {}},
            feed=[
                {"t": 1, "team": 1, "kind": "bot", "text": "march"},
                {"t": 2, "team": 2, "kind": "bot", "text": "secret plan"},
                {"t": 3, "team": 0, "kind": "runner", "text": "match started"},
            ],
        )
        view = team_view(snap, 1)
        texts = [e["text"] for e in view["feed"]]
        self.assertEqual(texts, ["march", "match started"])
        self.assertNotIn("secret plan", texts)

    def test_assert_no_hidden_leaks_raises_on_bug(self) -> None:
        payload = {
            "units": [],
            "buildings": [],
            "visible_enemies": [{"id": 9, "owner": 2, "kind": "spy", "x": 1, "z": 1, "fogged": False}],
        }
        with self.assertRaises(AssertionError):
            assert_no_hidden_leaks(payload, observer=1, vis={1: {}})


class TestLastSeenBuildings(unittest.TestCase):
    def test_fogged_building_keeps_last_seen_position(self) -> None:
        fog = with_seen(
            FogState(),
            1,
            SeenRecord(
                entity_id=201,
                owner=2,
                template="structures/spart_civil_centre",
                x=82,
                z=82,
                hp=1.0,
                is_building=True,
            ),
        )
        # Live engine position has moved (should not leak).
        snap = snapshot_two_players(
            entities={
                100: spearman(1, 10, 10),
                101: civic(1, 12, 12),
                200: spearman(2, 80, 80),
                201: civic(2, 999, 999),
            },
            vis={1: {201: FOGGED}, 2: {}},
        )
        view = team_view(snap, 1, fog=fog)
        enemy = {e["id"]: e for e in view["visible_enemies"]}
        self.assertEqual((enemy[201]["x"], enemy[201]["z"]), (82, 82))
        self.assertTrue(enemy[201]["fogged"])

    def test_fogged_unit_without_last_seen_is_omitted(self) -> None:
        snap = snapshot_two_players(vis={1: {200: FOGGED}, 2: {}})
        view = team_view(snap, 1)
        self.assertNotIn(200, ids_in_view(view))

    def test_visible_then_fogged_unit_uses_last_seen(self) -> None:
        snap_vis = snapshot_two_players(
            entities={
                100: spearman(1, 10, 10),
                200: spearman(2, 50, 50),
            },
            vis={1: {200: VISIBLE}, 2: {}},
        )
        tick = team_tick(snap_vis, 1, FogState())
        snap_fog = snapshot_two_players(
            entities={
                100: spearman(1, 10, 10),
                200: spearman(2, 400, 400),
            },
            vis={1: {200: FOGGED}, 2: {}},
        )
        view = team_tick(snap_fog, 1, tick.fog).payload
        enemy = {e["id"]: e for e in view["visible_enemies"]}
        self.assertEqual((enemy[200]["x"], enemy[200]["z"]), (50, 50))
        self.assertTrue(enemy[200]["fogged"])

    def test_with_seen_does_not_mutate_previous(self) -> None:
        previous = FogState()
        nxt = with_seen(
            previous,
            1,
            SeenRecord(1, 2, "structures/x", 1.0, 2.0, 1.0, True),
        )
        self.assertEqual(previous.seen, {})
        self.assertIsNotNone(nxt.record_of(1, 1))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            previous.match_id = "nope"  # type: ignore[misc]


class TestSharedLos(unittest.TestCase):
    def _players(self, *, shared: bool, allied: bool) -> dict[int, dict]:
        size = 4
        if allied:
            p1 = player(civ="spart", ally=(2,), enemy=(3,), shared_los=shared, size=size)
            p2 = player(civ="gaul", ally=(1,), enemy=(3,), shared_los=shared, size=size)
        else:
            p1 = player(civ="spart", enemy=(2, 3), shared_los=shared, size=size)
            p2 = player(civ="gaul", enemy=(1, 3), shared_los=shared, size=size)
        p3 = player(civ="rome", enemy=(1, 2), size=size)
        return {0: {}, 1: p1, 2: p2, 3: p3}

    def test_no_shared_los_does_not_merge_ally_vision(self) -> None:
        entities = {
            10: spearman(1, 1, 1),
            20: spearman(2, 2, 2),
            30: spearman(3, 3, 3),
        }
        vis = {1: {}, 2: {30: VISIBLE}, 3: {}}
        merged = apply_shared_los(
            vis,
            player_ids=[1, 2, 3],
            players=self._players(shared=False, allied=True),
            entities=entities,
        )
        self.assertNotIn(30, merged[1])
        self.assertNotIn(20, merged[1])

    def test_shared_los_unions_ally_vision_and_ally_units(self) -> None:
        entities = {
            10: spearman(1, 1, 1),
            20: spearman(2, 2, 2),
            30: spearman(3, 3, 3),
        }
        vis = {1: {}, 2: {30: VISIBLE}, 3: {}}
        merged = apply_shared_los(
            vis,
            player_ids=[1, 2, 3],
            players=self._players(shared=True, allied=True),
            entities=entities,
        )
        self.assertEqual(merged[1][30], VISIBLE)
        self.assertEqual(merged[1][20], VISIBLE)
        self.assertNotIn(10, merged[3])

    def test_allied_without_shared_los_flag_does_not_share(self) -> None:
        players = self._players(shared=True, allied=True)
        players[2]["sharedLos"] = False
        merged = apply_shared_los(
            {1: {}, 2: {30: VISIBLE}, 3: {}},
            player_ids=[1, 2, 3],
            players=players,
            entities={30: spearman(3, 0, 0), 20: spearman(2, 0, 0)},
        )
        self.assertNotIn(30, merged[1])


class TestSpectator(unittest.TestCase):
    def test_spectator_sees_every_entity(self) -> None:
        snap = snapshot_two_players(vis={1: {}, 2: {}})
        spec = spectator_view(snap)
        self.assertTrue(spec["spectator"])
        ids = ids_in_view(spec)
        self.assertEqual(ids, {100, 101, 200, 201})
        for view in spec["players"].values():
            for e in view["visible_enemies"]:
                self.assertFalse(e["fogged"])

    def test_spectator_feed_is_unfiltered(self) -> None:
        snap = snapshot_two_players(
            vis={1: {}, 2: {}},
            feed=[
                {"t": 1, "team": 1, "kind": "bot", "text": "a"},
                {"t": 2, "team": 2, "kind": "bot", "text": "b"},
            ],
        )
        spec = spectator_view(snap)
        self.assertEqual([e["text"] for e in spec["feed"]], ["a", "b"])


class TestTeamStateShape(unittest.TestCase):
    def test_spec_4_4_keys(self) -> None:
        view = team_view(snapshot_two_players(vis={1: {200: VISIBLE}}), 1)
        self.assertEqual(
            set(view),
            {"match", "t", "step", "me", "diplomacy", "players", "units", "buildings", "visible_enemies", "stats", "feed"},
        )
        self.assertEqual(
            set(view["me"]),
            {"player", "team", "civ", "res", "pop", "popLimit", "phase"},
        )
        self.assertEqual(view["me"]["player"], 1)
        self.assertEqual(view["diplomacy"]["2"], "enemy")
        self.assertTrue(view["units"][0]["cls"])
        enemy = view["visible_enemies"][0]
        self.assertIn("fogged", enemy)
        self.assertIn("owner", enemy)

    def test_is_building_heuristic(self) -> None:
        self.assertTrue(is_building({}, "structures/spart_civil_centre"))
        self.assertFalse(is_building({}, "units/spart_infantry_spearman"))


class TestWs2Hooks(unittest.TestCase):
    def setUp(self) -> None:
        reset_fog()

    def tearDown(self) -> None:
        reset_fog()

    def test_query_visibility_accepts_game_object(self) -> None:
        class Game:
            def evaluate(self, script: str) -> dict:
                self.script = script
                return {"1": {"200": "visible"}, "2": {}}

        game = Game()
        vis = query_visibility(game, [1, 2])
        self.assertTrue(game.script.startswith("(function(){"))
        self.assertEqual(vis[1][200], VISIBLE)

    def test_team_state_and_spectator_state_match_ws2_call_shape(self) -> None:
        teams = [
            SimpleNamespace(player_id=1, slug="sparta", civ="spart", name="Sparta"),
            SimpleNamespace(player_id=2, slug="gaul", civ="gaul", name="Gaul"),
        ]
        config = SimpleNamespace(id="A", teams=teams)
        raw = {
            "timeElapsed": 12400,
            "mapSize": 256,
            "entities": {
                "100": spearman(1, 10, 10),
                "101": civic(1, 12, 12),
                "200": spearman(2, 80, 80),
                "201": civic(2, 82, 82),
            },
            "players": [
                {},
                player(civ="spart", enemy=(2,), size=3),
                player(civ="gaul", enemy=(1,), size=3),
            ],
        }
        vis = query_visibility(
            FakeEvaluator({"1": {"200": "visible", "201": "hidden"}, "2": {}}),
            [1, 2],
        )
        view = team_state(raw, 1, config, vis[1])
        self.assertEqual(view["me"]["team"], "sparta")
        self.assertEqual({e["id"] for e in view["visible_enemies"]}, {200})
        self.assertNotIn(201, ids_in_view(view))
        assert_no_hidden_leaks(view, observer=1, vis=vis)

        spec = spectator_state(raw, config)
        self.assertTrue(spec["spectator"])
        self.assertEqual(spec["mapSize"], 256)
        self.assertEqual(ids_in_view(spec), {100, 101, 200, 201})


if __name__ == "__main__":
    unittest.main()


class TestPlayersRoster(unittest.TestCase):
    """`players` names every other player and both one-way stances: public facts only, no positions."""

    def test_roster_is_public_facts_only(self) -> None:
        from runner.teamstate import TeamMeta, build_team_state
        from runner.fog import FogState

        players = [
            {},
            {"isAlly": [0, 1, 1], "isEnemy": [0, 0, 0], "resourceCounts": {"food": 500}},  # 1 allies 2
            {"isAlly": [0, 0, 1], "isEnemy": [0, 1, 0], "resourceCounts": {"food": 999}, "state": "active"},  # 2 still at war with 1
        ]
        roster = {1: TeamMeta(1, "rome", "rome", "Rome"), 2: TeamMeta(2, "persia", "pers", "Persia")}
        view = build_team_state(match="m", t=1.0, step=1, observer=1, entities={}, players=players,
                                vis={1: {}}, fog=FogState(), roster=roster).payload
        self.assertEqual(view["players"], {"2": {"team": "persia", "name": "Persia", "civ": "pers",
                                                 "stance": "ally", "toward_me": "enemy", "state": "active"}})
        self.assertNotIn("999", str(view["players"]))  # no one else's stock
