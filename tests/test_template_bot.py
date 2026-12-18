"""The template bot (factions/_template/strategy.py): pure functions driven by small fake views."""

from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import arena  # noqa: E402
from arena import View, validate_orders  # noqa: E402

TEMPLATE_PATH = ROOT / "factions" / "_template" / "strategy.py"
spec = importlib.util.spec_from_file_location("template_strategy", TEMPLATE_PATH)
template = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = template
spec.loader.exec_module(template)  # type: ignore[union-attr]

POLICY = template.StarterPolicy()
HOME = (100.0, 100.0)


# ---- fake views --------------------------------------------------------------------------


def worker(unit_id: int, *, idle: bool = True, x: float = 100.0, z: float = 100.0) -> dict[str, Any]:
    return {"id": unit_id, "kind": "worker", "cls": ["worker"], "x": x, "z": z, "idle": idle}


def spearman(unit_id: int, x: float = 110.0, z: float = 110.0) -> dict[str, Any]:
    return {"id": unit_id, "kind": "spearman", "cls": ["infantry", "melee"], "x": x, "z": z}


def enemy(unit_id: int, x: float, z: float, *, kind: str = "spearman", fogged: bool = False) -> dict[str, Any]:
    classes = {"civic_centre": ["civic"], "spearman": ["infantry", "melee"]}.get(kind, [])  # other buildings: no classes
    return {"id": unit_id, "owner": 2, "kind": kind, "cls": classes, "x": x, "z": z, "fogged": fogged}


def fake_view(
    *,
    game_s: float = 30.0,
    workers: list[dict[str, Any]] | None = None,
    military: list[dict[str, Any]] | None = None,
    enemies: list[dict[str, Any]] | None = None,
    has_capital: bool = True,
    memory: dict[str, Any] | None = None,
    pop: int = 10,
    pop_limit: int = 50,
    resources: dict[str, float] | None = None,
    buildings: list[dict[str, Any]] | None = None,
    civ: str = "athen",
    nodes: list[dict[str, Any]] | None = None,
) -> View:
    return View.from_state(
        {
            "t": game_s,
            "me": {"player": 1, "civ": civ, "res": resources if resources is not None else {"food": 500, "wood": 500}, "pop": pop, "popLimit": pop_limit},
            "diplomacy": {"2": "enemy", "3": "neutral"},
            "units": (workers if workers is not None else [worker(11), worker(12)]) + (military or []),
            "buildings": ([{"id": 301, "kind": "civic_centre", "cls": ["civic"], "x": HOME[0], "z": HOME[1]}] if has_capital else [])
            + (buildings or []),
            "visible_enemies": enemies or [],
            "nodes": nodes
            if nodes is not None
            else [
                {"id": 900, "kind": "berry", "x": 120, "z": 110, "amount": 200, "visible": True},
                {"id": 901, "kind": "tree", "x": 80, "z": 90, "amount": 200, "visible": True},
            ],
            "memory": memory if memory is not None else {},
        }
    )


def army(count: int) -> list[dict[str, Any]]:
    return [spearman(1000 + index) for index in range(count)]


def types_of(orders) -> list[str]:
    return [order.type for order in orders]


# ---- state and memory --------------------------------------------------------------------


def test_state_round_trips_through_json_memory():
    state = template.StarterState(
        is_fighting=True,
        enemy_buildings=(template.Sighting(400.0, 380.0, True), template.Sighting(10.0, 20.0, False)),
        assigned_worker_ids=(11, 12),
        attack_target=(400.0, 380.0),
        building_slot=3,
        last_house_game_s=120.0,
        last_train_game_s=130.5,
    )
    memory = json.loads(json.dumps(state.to_memory()))
    assert template.StarterState.from_memory(memory) == state


@pytest.mark.parametrize("memory", [None, {}, "junk", {"enemy_buildings": "x"}, {"attack_target": [1]}, {"assigned_worker_ids": ["a"]}])
def test_bad_memory_gives_fresh_state(memory):
    assert template.StarterState.from_memory(memory) == template.StarterState()


def test_policy_and_state_are_frozen():
    with pytest.raises(Exception):
        POLICY.fight_at_military = 1  # type: ignore[misc]
    with pytest.raises(Exception):
        template.StarterState().is_fighting = True  # type: ignore[misc]


# ---- rules -------------------------------------------------------------------------------


def test_is_ready_to_fight_by_size_or_time():
    assert not template.is_ready_to_fight(POLICY.fight_at_military - 1, POLICY.fight_after_game_s - 1, POLICY)
    assert template.is_ready_to_fight(POLICY.fight_at_military, 10.0, POLICY)
    assert template.is_ready_to_fight(1, POLICY.fight_after_game_s, POLICY)
    assert not template.is_ready_to_fight(0, 10_000.0, POLICY)
    small = replace(POLICY, fight_at_military=3)
    assert template.is_ready_to_fight(3, 0.0, small)


TOURNAMENT_MATCH_GAME_S = 30 * 60.0  # a 5-wall-minute match at about 6x


def test_attacks_early_enough_for_a_tournament_match():
    """Fights must start in the first fifth of a match, so there is time to break capitals."""
    assert POLICY.fight_after_game_s <= TOURNAMENT_MATCH_GAME_S / 5
    state, orders = template.decide(fake_view(game_s=TOURNAMENT_MATCH_GAME_S / 5, military=army(3)), template.StarterState(), POLICY)
    assert state.is_fighting and any(order.type == "attack-walk" for order in orders)


def test_a_small_army_attacks_before_the_time_limit():
    state, _ = template.decide(fake_view(game_s=200.0, military=army(16)), template.StarterState(), POLICY)
    assert state.is_fighting


def test_a_blocked_scouting_point_is_dropped_within_two_game_minutes():
    assert POLICY.scout_give_up_game_s <= 120.0


def test_is_rebuilding_only_without_army():
    assert template.is_rebuilding([])
    assert not template.is_rebuilding(fake_view(military=army(1)).units("infantry"))


# ---- phases ------------------------------------------------------------------------------


def test_boom_phase_gathers_and_trains_without_attacking():
    view = fake_view(game_s=30.0, military=army(5))
    state, orders = template.decide(view, template.StarterState(), POLICY)
    assert not state.is_fighting
    assert "attack-walk" not in types_of(orders)
    gathers = [order for order in orders if order.type == "gather"]
    assert {order.target for order in gathers} == {900, 901}
    assert sorted(i for order in gathers for i in order.entities) == [11, 12]
    trains = [order for order in orders if order.type == "train"]
    assert {order.unit_kind for order in trains} == {arena.WORKER_KIND, "spearman"}
    assert state.assigned_worker_ids == (11, 12)


def test_busy_workers_are_not_reordered():
    view = fake_view(workers=[worker(11, idle=False), worker(12, idle=False), worker(13, idle=False)])
    state = template.StarterState(assigned_worker_ids=(11, 12))
    next_state, orders = template.economy_orders(view, state, set(), POLICY)
    gathered = [i for order in orders if order.type == "gather" for i in order.entities]
    assert gathered == [13]
    assert next_state.assigned_worker_ids == (11, 12, 13)


def test_dead_workers_drop_out_of_state():
    view = fake_view(workers=[worker(12, idle=False)])
    next_state, _ = template.economy_orders(view, template.StarterState(assigned_worker_ids=(11, 12)), set(), POLICY)
    assert next_state.assigned_worker_ids == (12,)


def test_no_training_when_population_is_full():
    view = fake_view(pop=50, pop_limit=50)
    _, orders = template.train_orders(view, template.StarterState(), dict(view.me.resources), POLICY)
    assert "train" not in types_of(orders)


def test_fight_trigger_attacks_with_whole_army_in_groups():
    view = fake_view(military=army(POLICY.fight_at_military), enemies=[enemy(5000, 300, 300)])
    state, orders = template.decide(view, template.StarterState(), POLICY)
    assert state.is_fighting
    attacks = [order for order in orders if order.type == "attack-walk"]
    assert sum(len(order.entities) for order in attacks) == POLICY.fight_at_military
    assert all(len(order.entities) <= POLICY.attack_group_size for order in attacks)
    assert (attacks[0].x, attacks[0].z) == (300.0, 300.0)
    assert "train" in types_of(orders)  # keep training during combat


def test_fighting_stays_on_after_losses_until_wiped():
    fighting = template.StarterState(is_fighting=True)
    state, orders = template.decide(fake_view(military=army(3)), fighting, POLICY)
    assert state.is_fighting and "attack-walk" in types_of(orders)


def test_rebuild_after_wipe():
    fighting = template.StarterState(is_fighting=True, enemy_buildings=(template.Sighting(400.0, 400.0, True),))
    state, orders = template.decide(fake_view(game_s=900.0, military=[]), fighting, POLICY)
    assert not state.is_fighting
    assert "attack-walk" not in types_of(orders)
    assert {"gather", "train"} <= set(types_of(orders))
    assert state.enemy_buildings == (template.Sighting(400.0, 400.0, True),)  # still remembered for the next push


def test_late_game_fights_with_a_small_army():
    state, orders = template.decide(fake_view(game_s=POLICY.fight_after_game_s, military=army(2)), template.StarterState(), POLICY)
    assert state.is_fighting and "attack-walk" in types_of(orders)


# ---- target fallback order ---------------------------------------------------------------


def target_for(enemies, state=template.StarterState(), game_s=30.0, units=None):
    view = fake_view(game_s=game_s, military=units or army(4), enemies=enemies)
    return template.choose_attack_target(view.enemies(), template.military_of(view), view.capital(), state, POLICY)


def test_target_is_nearest_visible_enemy():
    near, far = enemy(1, 150, 150), enemy(2, 600, 600)
    assert target_for([far, near]) == (150.0, 150.0)


def test_target_ignores_fogged_enemies_and_uses_remembered_civic():
    remembered = template.StarterState(enemy_buildings=(template.Sighting(500.0, 520.0, True),))
    assert target_for([enemy(1, 150, 150, fogged=True)], remembered) == (500.0, 520.0)


def test_target_falls_back_to_scouting_point():
    point = target_for([])
    assert point == pytest.approx((HOME[0] + POLICY.scout_radius_m, HOME[1]))
    quarter = target_for([], replace(template.StarterState(), scout_turn=2))
    assert quarter == pytest.approx((HOME[0], HOME[1] + POLICY.scout_radius_m))


def test_no_target_without_army():
    view = fake_view(enemies=[enemy(1, 150, 150)])
    assert template.choose_attack_target(view.enemies(), [], view.capital(), template.StarterState(), POLICY) is None


def test_enemy_civic_is_remembered_then_forgotten_when_reached_and_gone():
    civic = enemy(7, 500, 520, kind="civic_centre", fogged=True)
    remembered = template.remember_enemy_buildings((), fake_view(enemies=[civic]).enemies(), [], POLICY)
    assert remembered == (template.Sighting(500.0, 520.0, True),)
    far_army = fake_view(military=[spearman(1, 100, 100)]).units("infantry")
    assert template.remember_enemy_buildings(remembered, [], far_army, POLICY) == remembered  # out of sight, kept
    there = fake_view(military=[spearman(1, 505, 515)]).units("infantry")
    assert template.remember_enemy_buildings(remembered, [], there, POLICY) == ()  # we stand there, it is gone


# ---- houses, barracks, training pace --------------------------------------------------------


def test_needs_house_when_room_runs_low_but_not_past_the_engine_cap():
    assert template.needs_house(45, 50, None, 100.0, POLICY)
    assert not template.needs_house(30, 50, None, 100.0, POLICY)  # plenty of room
    assert not template.needs_house(295, 300, None, 100.0, POLICY)  # the engine's hard cap
    assert not template.needs_house(45, 50, 90.0, 100.0, POLICY)  # one was just ordered
    assert template.needs_house(45, 50, 100.0 - POLICY.house_every_game_s, 100.0, POLICY)


def test_house_is_built_by_the_nearest_workers_who_then_skip_gathering():
    workers = [worker(11, x=300, z=300), worker(12), worker(13), worker(14), worker(15, x=90, z=90)]
    view = fake_view(game_s=50.0, workers=workers, pop=18, pop_limit=20)
    state, orders = template.decide(view, template.StarterState(), POLICY)
    builds = [order for order in orders if order.type == "construct"]
    assert [order.structure_kind for order in builds] == ["house"]
    spot = template.building_spot(fake_view().capital(), 0, POLICY)
    assert (builds[0].x, builds[0].z) == pytest.approx(spot)
    assert 11 not in builds[0].entities and len(builds[0].entities) == POLICY.builders
    gathered = {i for order in orders if order.type == "gather" for i in order.entities}
    assert not gathered & set(builds[0].entities)
    assert state.building_slot == 1 and state.last_house_game_s == 50.0
    assert set(builds[0].entities) <= set(state.assigned_worker_ids)  # next tick they keep building


def test_builders_are_left_alone_until_idle_then_gather_again():
    state = template.StarterState(assigned_worker_ids=(11, 12))
    busy = fake_view(workers=[worker(11, idle=False), worker(12, idle=False)])
    assert template.economy_orders(busy, state, set(), POLICY)[1] == []
    done = fake_view(workers=[worker(11, idle=True), worker(12, idle=False)])
    gathered = [i for order in template.economy_orders(done, state, set(), POLICY)[1] for i in order.entities]
    assert gathered == [11]


def test_training_pauses_to_save_wood_for_a_needed_house():
    view = fake_view(game_s=50.0, pop=18, pop_limit=20, resources={"food": 500, "wood": 100})
    state, orders = template.decide(view, template.StarterState(), POLICY)
    assert "construct" not in types_of(orders) and "train" not in types_of(orders)
    rich = fake_view(game_s=50.0, pop=18, pop_limit=20, resources={"food": 500, "wood": 400})
    _, orders = template.decide(rich, template.StarterState(), POLICY)
    assert {"construct", "train"} <= set(types_of(orders))


def test_house_pays_first_and_training_gets_the_rest():
    view = fake_view(game_s=50.0, pop=18, pop_limit=20, resources={"food": 500, "wood": 200})
    _, orders = template.decide(view, template.StarterState(), POLICY)
    assert "construct" in types_of(orders)
    assert not [order for order in orders if order.type == "train" and order.unit_kind == "spearman"]  # 50 wood left


def test_building_spots_are_distinct_rings_around_the_civic_centre():
    capital = fake_view().capital()
    spots = [template.building_spot(capital, slot, POLICY) for slot in range(24)]
    assert len({(round(x), round(z)) for x, z in spots}) == 24
    first_ring = [template.distance(HOME, spot) for spot in spots[:8]]
    assert first_ring == pytest.approx([POLICY.building_ring_m] * 8)
    assert template.distance(HOME, spots[8]) == pytest.approx(POLICY.building_ring_m + POLICY.building_ring_step_m)


def test_one_barracks_once_affordable_and_none_while_one_stands():
    rich = {"food": 500, "wood": 500, "stone": 200}
    early = fake_view(game_s=POLICY.barracks_after_game_s - 1, resources=rich)
    assert "construct" not in types_of(template.decide(early, template.StarterState(), POLICY)[1])
    view = fake_view(game_s=POLICY.barracks_after_game_s, resources=rich)
    state, orders = template.decide(view, template.StarterState(), POLICY)
    assert [order.structure_kind for order in orders if order.type == "construct"] == ["barracks"]
    assert state.last_barracks_game_s == POLICY.barracks_after_game_s
    no_stone = fake_view(game_s=POLICY.barracks_after_game_s, resources={"food": 500, "wood": 500})
    assert "construct" not in types_of(template.decide(no_stone, template.StarterState(), POLICY)[1])
    standing = fake_view(game_s=500.0, resources=rich, buildings=[{"id": 302, "kind": "barracks", "x": 140, "z": 100, "hp": 0.2}])
    assert "construct" not in types_of(template.decide(standing, template.StarterState(), POLICY)[1])


def test_spearmen_train_at_finished_barracks_not_at_foundations():
    buildings = [
        {"id": 302, "kind": "barracks", "x": 140, "z": 100, "hp": 1.0},
        {"id": 303, "kind": "barracks", "x": 60, "z": 100, "hp": 1.0, "foundation": True},
    ]
    view = fake_view(resources={"food": 2000, "wood": 2000, "stone": 0}, buildings=buildings)
    _, orders = template.train_orders(view, template.StarterState(), dict(view.me.resources), POLICY)
    spear_sites = [order.entities[0] for order in orders if order.unit_kind == "spearman"]
    assert spear_sites == [301, 302]


def test_training_is_paced_not_spammed_every_tick():
    view = fake_view(game_s=100.0)
    state, orders = template.train_orders(view, template.StarterState(), dict(view.me.resources), POLICY)
    assert orders and state.last_train_game_s == 100.0
    soon = fake_view(game_s=100.0 + POLICY.train_every_game_s - 1)
    assert template.train_orders(soon, state, dict(soon.me.resources), POLICY)[1] == []
    later = fake_view(game_s=100.0 + POLICY.train_every_game_s)
    assert template.train_orders(later, state, dict(later.me.resources), POLICY)[1]


def test_keeps_training_workers_during_the_war():
    view = fake_view(game_s=700.0, military=army(30), enemies=[enemy(5000, 300, 300)])
    state, orders = template.decide(view, template.StarterState(is_fighting=True), POLICY)
    assert state.is_fighting
    assert {order.unit_kind for order in orders if order.type == "train"} == {arena.WORKER_KIND, "spearman"}


def test_workers_are_trained_as_a_kind_every_civ_can_train():
    """R28 civic centres train support_civilian; the catalog's "worker" names a unit they can't."""
    from arena.catalog import load_catalog, resolve_unit

    for civ in load_catalog()["civs"]:
        assert resolve_unit(civ, arena.WORKER_KIND) == f"units/{civ}/support_civilian"


def test_each_civ_trains_a_soldier_it_can_train_from_the_start():
    assert arena.soldier_kind("athen") == "spearman"
    assert arena.soldier_kind("rome") == "javelineer"  # rome's spearman needs town phase
    view = fake_view(civ="rome", resources={"food": 2000, "wood": 2000})
    _, orders = template.train_orders(view, template.StarterState(), dict(view.me.resources), POLICY)
    assert [order.unit_kind for order in orders if order.unit_kind != arena.WORKER_KIND] == ["javelineer"]


# ---- farming ------------------------------------------------------------------------------

ONLY_TREES = [{"id": 901, "kind": "tree", "x": 80, "z": 90, "amount": 200, "visible": True}]
FAR_BERRIES = ONLY_TREES + [{"id": 905, "kind": "berry", "x": 600, "z": 100, "amount": 200, "visible": True}]


def test_fields_wanted_only_once_the_berries_near_home_are_gone():
    assert template.fields_wanted(20, True, POLICY) == 0
    assert template.fields_wanted(3, False, POLICY) == 1
    assert template.fields_wanted(25, False, POLICY) == 5  # one per 6 workers
    assert not template.needs_field(2, 2, None, 100.0, POLICY)
    assert template.needs_field(1, 2, None, 100.0, POLICY)
    assert not template.needs_field(1, 2, 90.0, 100.0, POLICY)  # one was just ordered


def test_a_field_is_built_when_berries_run_out():
    view = fake_view(game_s=200.0, nodes=FAR_BERRIES)
    state, orders = template.decide(view, template.StarterState(), POLICY)
    fields = [order for order in orders if order.type == "construct" and order.structure_kind == "field"]
    assert len(fields) == 1
    assert (fields[0].x, fields[0].z) == pytest.approx(template.field_spot(view.capital(), 0, POLICY))
    assert state.field_slot == 1 and state.last_field_game_s == 200.0
    with_berries = fake_view(game_s=200.0)
    assert "construct" not in types_of(template.decide(with_berries, template.StarterState(), POLICY)[1])


def test_field_spots_stay_clear_of_the_house_rings():
    capital = fake_view().capital()
    fields = [template.field_spot(capital, slot, POLICY) for slot in range(8)]
    houses = [template.building_spot(capital, slot, POLICY) for slot in range(16)]
    assert all(template.distance(field, house) > 20 for field in fields for house in houses)


def test_food_goes_to_berries_then_our_finished_field_then_far_berries():
    field = {"id": 320, "kind": "field", "x": 160, "z": 100}
    unfinished = {"id": 321, "kind": "field", "x": 110, "z": 100, "foundation": True}
    home = fake_view().capital()
    assert template.choose_food_target(fake_view(buildings=[field]), home, POLICY).id == 900  # berries near
    farmed = fake_view(nodes=FAR_BERRIES, buildings=[field, unfinished])
    assert template.choose_food_target(farmed, home, POLICY).id == 320
    assert template.choose_food_target(fake_view(nodes=FAR_BERRIES), home, POLICY).id == 905


# ---- remembering enemy buildings -----------------------------------------------------------


def test_only_buildings_are_remembered_and_civic_centres_come_first():
    seen = [
        enemy(1, 150, 150),  # a spearman: not remembered
        enemy(2, 300, 310, kind="house", fogged=True),
        {"id": 3, "owner": 2, "kind": "support_female_citizen", "cls": ["worker"], "x": 200, "z": 200},
        enemy(4, 500, 520, kind="civic_centre", fogged=True),
    ]
    remembered = template.remember_enemy_buildings((), fake_view(enemies=seen).enemies(), [], POLICY)
    assert remembered == (template.Sighting(500.0, 520.0, True), template.Sighting(300.0, 310.0, False))


def test_the_same_building_seen_again_is_not_duplicated():
    civic = enemy(4, 500, 520, kind="civic_centre", fogged=True)
    once = template.remember_enemy_buildings((), fake_view(enemies=[civic]).enemies(), [], POLICY)
    twice = template.remember_enemy_buildings(once, fake_view(enemies=[civic]).enemies(), [], POLICY)
    assert twice == once


def test_memory_is_capped():
    houses = [enemy(index, 200 + 30 * index, 200, kind="house", fogged=True) for index in range(60)]
    remembered = template.remember_enemy_buildings((), fake_view(enemies=houses).enemies(), [], POLICY)
    assert len(remembered) == POLICY.max_remembered


def test_target_prefers_a_remembered_civic_centre_over_a_nearer_house():
    state = template.StarterState(
        enemy_buildings=(template.Sighting(900.0, 900.0, True), template.Sighting(200.0, 200.0, False), template.Sighting(600.0, 600.0, True))
    )
    assert target_for([], state) == (600.0, 600.0)
    houses_only = template.StarterState(enemy_buildings=(template.Sighting(200.0, 200.0, False),))
    assert target_for([], houses_only) == (200.0, 200.0)


def test_decide_marches_on_a_remembered_civic_centre_when_nothing_is_in_sight():
    civic = enemy(4, 500, 520, kind="civic_centre", fogged=True)
    view = fake_view(game_s=700.0, military=army(10), enemies=[civic])
    state, orders = template.decide(view, template.StarterState(), POLICY)
    attacks = [order for order in orders if order.type == "attack-walk"]
    assert attacks and all((order.x, order.z) == (500.0, 520.0) for order in attacks)
    assert state.attack_target == (500.0, 520.0)


def test_scouting_widens_after_each_full_circle():
    first = template.scouting_point(HOME, 0, POLICY)
    second = template.scouting_point(HOME, 8, POLICY)
    assert template.distance(HOME, second) == pytest.approx(POLICY.scout_radius_m + POLICY.scout_step_m)
    assert template.distance(HOME, first) == pytest.approx(POLICY.scout_radius_m)
    far = template.scouting_point(HOME, 1000, POLICY)
    assert template.distance(HOME, far) == pytest.approx(POLICY.scout_max_m)


def test_scouting_moves_on_only_when_the_army_arrives_or_gives_up():
    point = template.scouting_point(HOME, 0, POLICY)
    far_army = fake_view(military=[spearman(1, HOME[0], HOME[1])]).units("infantry")
    there = fake_view(military=[spearman(1, point[0], point[1])]).units("infantry")
    assert template.advance_scouting(0, None, far_army, HOME, 100.0, POLICY) == (0, 100.0)  # starts the clock
    assert template.advance_scouting(0, 100.0, far_army, HOME, 160.0, POLICY) == (0, 100.0)  # still walking
    assert template.advance_scouting(0, 100.0, there, HOME, 160.0, POLICY) == (1, 160.0)  # arrived
    give_up = 100.0 + POLICY.scout_give_up_game_s
    assert template.advance_scouting(0, 100.0, far_army, HOME, give_up, POLICY) == (1, give_up)


def test_scouting_turn_is_saved_while_fighting():
    view = fake_view(game_s=700.0, military=army(10))
    state, _ = template.decide(view, template.StarterState(is_fighting=True), POLICY)
    assert state.scout_turn == 0 and state.scout_started_game_s == 700.0
    assert template.StarterState.from_memory(json.loads(json.dumps(state.to_memory()))) == state


def test_same_target_only_reorders_idle_units():
    units = fake_view(military=[spearman(1), spearman(2), {**spearman(3), "idle": True}]).units("infantry")
    new = template.attack_orders(units, (300.0, 300.0), None, POLICY)
    assert sorted(i for order in new for i in order.entities) == [1, 2, 3]
    same = template.attack_orders(units, (305.0, 300.0), (300.0, 300.0), POLICY)
    assert [i for order in same for i in order.entities] == [3]
    moved = template.attack_orders(units, (500.0, 300.0), (300.0, 300.0), POLICY)
    assert sorted(i for order in moved for i in order.entities) == [1, 2, 3]


# ---- act(): the thin edge ----------------------------------------------------------------


def test_act_saves_state_in_memory_and_returns_valid_orders():
    view = fake_view(military=army(POLICY.fight_at_military), enemies=[enemy(5000, 300, 300)])
    orders = template.act(view)
    assert view.memory[template.MEMORY_KEY]["is_fighting"] is True
    payload = [order.to_engine(civ=view.me.civ, view=view) for order in orders]
    validate_orders(payload, owned_ids=view.owned_ids(), visible_enemy_ids=view.visible_enemy_ids())
    assert view._logs == ["starter: attack!"]


@pytest.mark.parametrize("game_s", [0.0, 299.0, 300.0, 600.0, 900.0, 1200.0])
def test_never_sends_diplomacy_or_tribute(game_s):
    memory: dict[str, Any] = {}
    for military in (army(0), army(5), army(40)):
        view = fake_view(game_s=game_s, military=military, enemies=[enemy(1, 200, 200)], memory=memory)
        assert not {"diplomacy", "tribute"} & set(types_of(template.act(view)))
        memory = view.memory
    source = TEMPLATE_PATH.read_text()
    assert "orders.diplomacy" not in source and "orders.tribute" not in source


def test_act_without_capital_or_workers_does_not_crash():
    view = fake_view(has_capital=False, workers=[], military=army(2), game_s=700.0)
    orders = template.act(view)
    assert types_of(orders) == ["attack-walk"]


def test_template_passes_the_upload_validator():
    from web.submissions import validate_bot_py

    verdict = validate_bot_py(TEMPLATE_PATH.read_bytes())
    assert verdict.ok, verdict.errors


def test_loads_without_sys_modules_registration():
    """Some loaders (runner/bot_io.py, runner/worker.py) exec the file without registering it
    in sys.modules. String annotations would then break @dataclass, so the bot avoids them."""
    loose = importlib.util.spec_from_file_location("template_loose", TEMPLATE_PATH)
    module = importlib.util.module_from_spec(loose)
    loose.loader.exec_module(module)  # type: ignore[union-attr]
    assert callable(module.act)


def test_food_means_berries_not_game():
    view = View.from_state(
        {
            "me": {"player": 1},
            "units": [worker(11)],
            "nodes": [
                {"id": 950, "kind": "game", "x": 101, "z": 100, "amount": 100, "visible": True},
                {"id": 951, "kind": "berry", "x": 150, "z": 100, "amount": 100, "visible": True},
            ],
        }
    )
    assert template.choose_gather_target(view, "food", HOME).id == 951
