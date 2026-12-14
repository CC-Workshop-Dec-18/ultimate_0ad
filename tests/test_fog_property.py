"""Randomized leak tests for team state.

Default N is modest so `python -m unittest` stays fast. For the WS4
acceptance target of 10,000 snapshots:

    ARENA_FOG_PROP_N=10000 python -m unittest tests.test_fog_property

or:

    ARENA_FOG_PROP_FULL=1 python -m unittest tests.test_fog_property
"""

from __future__ import annotations

import os
import random
import unittest

from runner.fog import (
    FOGGED,
    HIDDEN,
    VISIBLE,
    FogState,
    apply_shared_los,
    assert_no_hidden_leaks,
    normalize_visibility,
)
from runner.teamstate import TeamMeta, build_spectator_state, build_team_state

from tests.fakes import civic, flags, ids_in_view, player, spearman

DEFAULT_N = 400
FULL_N = 10_000

TEMPLATES_UNIT = (
    "units/spart_infantry_spearman",
    "units/gaul_cavalry_javelinist",
    "units/rome_infantry_swordsman",
    "units/athen_support_female_citizen",
)
TEMPLATES_BUILDING = (
    "structures/spart_civil_centre",
    "structures/gaul_house",
    "structures/rome_fortress",
)


def _n() -> int:
    if os.environ.get("ARENA_FOG_PROP_FULL") in {"1", "true", "yes"}:
        return FULL_N
    raw = os.environ.get("ARENA_FOG_PROP_N")
    if raw:
        return max(1, int(raw))
    return DEFAULT_N


def _random_players(rng: random.Random, n: int) -> dict[int, dict]:
    size = n + 1
    players: dict[int, dict] = {0: {"resourceCounts": {}}}
    # Optional one allied pair with sharedLos.
    ally_a = ally_b = None
    if n >= 2 and rng.random() < 0.5:
        ally_a, ally_b = 1, 2
        shared = rng.choice([True, False])
    else:
        shared = False
    for p in range(1, n + 1):
        enemies = tuple(q for q in range(1, n + 1) if q != p and {p, q} != {ally_a, ally_b})
        allies = (ally_b,) if p == ally_a else ((ally_a,) if p == ally_b else ())
        players[p] = player(
            civ=rng.choice(["spart", "gaul", "rome", "athen"]),
            food=rng.randint(0, 800),
            wood=rng.randint(0, 800),
            pop=rng.randint(1, 40),
            phase=rng.choice(["village", "town", "city"]),
            shared_los=bool(shared and p in (ally_a, ally_b)),
            ally=allies,
            enemy=enemies,
            size=size,
        )
    return players


def _random_entities(rng: random.Random, n_players: int) -> dict[int, dict]:
    entities: dict[int, dict] = {}
    eid = 1000
    for p in range(1, n_players + 1):
        for _ in range(rng.randint(2, 8)):
            if rng.random() < 0.3:
                tmpl = rng.choice(TEMPLATES_BUILDING)
                ent = civic(p, rng.uniform(0, 400), rng.uniform(0, 400), hp=rng.random())
                ent["template"] = tmpl
            else:
                tmpl = rng.choice(TEMPLATES_UNIT)
                ent = spearman(p, rng.uniform(0, 400), rng.uniform(0, 400), hp=rng.random())
                ent["template"] = tmpl
            if rng.random() < 0.2:
                ent.pop("hp", None)
            entities[eid] = ent
            eid += 1
    return entities


def _random_vis(
    rng: random.Random,
    n_players: int,
    entities: dict[int, dict],
) -> dict[int, dict[int, str]]:
    vis: dict[int, dict[int, str]] = {p: {} for p in range(1, n_players + 1)}
    statuses = (VISIBLE, FOGGED, HIDDEN)
    for observer in range(1, n_players + 1):
        for eid, ent in entities.items():
            if int(ent["owner"]) == observer:
                continue
            status = rng.choice(statuses)
            if status != HIDDEN:
                vis[observer][eid] = status
            elif rng.random() < 0.05:
                # Occasionally inject a hidden label the way a buggy evaluate might.
                vis[observer][eid] = HIDDEN
    return vis


def _metas(players: dict[int, dict]) -> dict[int, TeamMeta]:
    return {
        p: TeamMeta(player=p, slug=str(d.get("civ") or p), civ=str(d.get("civ") or ""))
        for p, d in players.items()
        if p != 0
    }


class TestFogProperties(unittest.TestCase):
    def test_randomized_snapshots_never_leak_hidden(self) -> None:
        n = _n()
        rng = random.Random(20261218)
        leaks = 0
        for i in range(n):
            n_players = rng.randint(2, 8)
            players = _random_players(rng, n_players)
            entities = _random_entities(rng, n_players)
            raw_vis = _random_vis(rng, n_players, entities)
            vis = normalize_visibility(raw_vis, list(range(1, n_players + 1)))
            vis = apply_shared_los(
                vis,
                player_ids=list(range(1, n_players + 1)),
                players=players,
                entities=entities,
            )
            fog = FogState()
            # Two ticks: first to populate last-seen, second after positions shift.
            for tick in (0, 1):
                if tick == 1:
                    # Shift live coords for everyone, including buildings, so a
                    # fogged last-seen must not follow the engine's current x,z.
                    for ent in entities.values():
                        ent["position"] = [
                            ent["position"][0] + rng.uniform(20, 80),
                            ent["position"][1] + rng.uniform(20, 80),
                        ]
                metas = _metas(players)
                for observer in range(1, n_players + 1):
                    result = build_team_state(
                        match="A",
                        t=i * 0.2,
                        step=i,
                        observer=observer,
                        entities=entities,
                        players=players,
                        vis=vis,
                        fog=fog,
                        meta=metas[observer],
                        stats={
                            "enemyUnitsKilled": rng.randint(0, 20),
                            "unitsLost": rng.randint(0, 20),
                            "percentMapControlled": rng.randint(0, 100),
                        },
                        feed=[
                            {"t": i, "team": observer, "kind": "bot", "text": "ok"},
                            {"t": i, "team": (observer % n_players) + 1, "kind": "bot", "text": "secret"},
                        ],
                    )
                    payload = result.payload
                    fog = result.fog
                    try:
                        assert_no_hidden_leaks(payload, observer=observer, vis=vis)
                    except AssertionError:
                        leaks += 1
                        raise
                    allowed = vis.get(observer, {})
                    for e in payload["visible_enemies"]:
                        eid = int(e["id"])
                        self.assertIn(eid, allowed)
                        self.assertIn(allowed[eid], (VISIBLE, FOGGED))
                        self.assertEqual(bool(e["fogged"]), allowed[eid] == FOGGED)
                        if e["fogged"] and tick == 1:
                            # Fogged coordinates must not follow the live shift.
                            live = entities[eid]["position"]
                            self.assertNotAlmostEqual(e["x"], live[0], delta=5)
                    own = {
                        int(k)
                        for k, ent in entities.items()
                        if int(ent["owner"]) == observer
                    }
                    self.assertTrue(own <= ids_in_view(payload))
                    dumped = str(payload)
                    self.assertNotIn(HIDDEN, dumped)
                    self.assertNotIn("secret", dumped)

                spec = build_spectator_state(
                    match="A",
                    t=i * 0.2,
                    step=i,
                    entities=entities,
                    players=players,
                    metas=metas,
                )
                self.assertTrue(spec["spectator"])
                self.assertEqual(ids_in_view(spec), set(entities))

        self.assertEqual(leaks, 0)
        self.assertGreaterEqual(n, 1)


if __name__ == "__main__":
    unittest.main()
