"""starter_economy / starter_rush / starter_turtle: same shape as the template (policy + pure rules)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arena import View, validate_orders  # noqa: E402

STARTERS = ("starter_economy", "starter_rush", "starter_turtle")


def load_loose(slug: str):
    """Exec without registering in sys.modules, as runner/bot_io.py does."""
    spec = importlib.util.spec_from_file_location(f"loose_{slug}", ROOT / "factions" / slug / "strategy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def live_like_view() -> View:
    """What the live runner sends: resource `nodes`, no `map_resources`."""
    return View.from_state(
        {
            "t": 20.0,
            "me": {"player": 1, "civ": "rome", "res": {"food": 300, "wood": 300, "stone": 0}, "pop": 6, "popLimit": 20},
            "units": [{"id": i, "kind": "worker", "cls": ["worker"], "x": 100, "z": 100, "idle": True} for i in (11, 12, 13, 14)],
            "buildings": [{"id": 301, "kind": "civic_centre", "cls": ["civic"], "x": 100, "z": 100}],
            "nodes": [
                {"id": 905, "kind": "berry", "x": 170, "z": 100, "amount": 100, "visible": True},
                {"id": 906, "kind": "game", "x": 101, "z": 100, "amount": 100, "visible": True},
                {"id": 900, "kind": "berry", "x": 120, "z": 100, "amount": 100, "visible": True},
                {"id": 901, "kind": "tree", "x": 80, "z": 100, "amount": 100, "visible": True},
            ],
        }
    )


@pytest.mark.parametrize("slug", STARTERS)
def test_starter_gathers_from_explored_nodes_nearest_first(slug):
    module = load_loose(slug)
    targets = {order.target for order in module.act(live_like_view()) if order.type == "gather"}
    assert 900 in targets and 905 not in targets
    assert 906 not in targets  # workers can't hunt


@pytest.mark.parametrize("slug", STARTERS)
def test_starter_policy_is_frozen_and_used_by_decide(slug):
    module = load_loose(slug)
    with pytest.raises(Exception):
        module.DEFAULT_POLICY.gather_radius_m = 1.0
    fresh = module.decide(live_like_view(), state_class(module)(), module.DEFAULT_POLICY)[1]
    assert fresh == module.act(live_like_view())


# ---- houses, barracks, remembered enemy buildings, the march --------------------------------

HOME = (100.0, 100.0)
COUNTERATTACKERS = ("starter_economy", "starter_turtle")


def state_class(module):
    return next(value for name, value in vars(module).items() if name.endswith("State") and isinstance(value, type))


def fake_view(
    *,
    game_s: float = 300.0,
    military: int = 0,
    enemies: list[dict] | None = None,
    pop: int = 10,
    pop_limit: int = 50,
    resources: dict | None = None,
    buildings: list[dict] | None = None,
    memory: dict | None = None,
    civ: str = "athen",
    nodes: list[dict] | None = None,
) -> View:
    workers = [{"id": i, "kind": "worker", "cls": ["worker"], "x": 100 + i, "z": 100, "idle": True} for i in (11, 12, 13, 14)]
    soldiers = [
        {"id": 1000 + i, "kind": "spearman", "cls": ["infantry", "melee"], "x": 110, "z": 110, "idle": True} for i in range(military)
    ]
    return View.from_state(
        {
            "t": game_s,
            "me": {"player": 1, "civ": civ, "res": resources or {"food": 1000, "wood": 1000, "stone": 0}, "pop": pop, "popLimit": pop_limit},
            "units": workers + soldiers,
            "buildings": [{"id": 301, "kind": "civic_centre", "cls": ["civic"], "x": HOME[0], "z": HOME[1]}] + (buildings or []),
            "visible_enemies": enemies or [],
            "nodes": nodes
            if nodes is not None
            else [
                {"id": 900, "kind": "berry", "x": 120, "z": 100, "amount": 100, "visible": True},
                {"id": 901, "kind": "tree", "x": 80, "z": 100, "amount": 100, "visible": True},
                {"id": 902, "kind": "stone", "x": 90, "z": 130, "amount": 100, "visible": True},
            ],
            "memory": memory if memory is not None else {},
        }
    )


def enemy_civic(x=600, z=620, fogged=True):
    return {"id": 7, "owner": 2, "kind": "civic_centre", "cls": ["civic"], "x": x, "z": z, "fogged": fogged}


def run(module, view, state=None):
    return module.decide(view, state or state_class(module)(), module.DEFAULT_POLICY)


def types_of(result):
    return [order.type for order in result]


@pytest.mark.parametrize("slug", STARTERS)
def test_state_round_trips_and_bad_memory_is_fresh(slug):
    module = load_loose(slug)
    state_type = state_class(module)
    state = state_type(
        enemy_buildings=(module.Sighting(600.0, 620.0, True), module.Sighting(50.0, 60.0, False)),
        attack_target=(600.0, 620.0),
        building_slot=4,
        last_house_game_s=200.0,
    )
    assert state_type.from_memory(json.loads(json.dumps(state.to_memory()))) == state
    for junk in (None, "x", {"enemy_buildings": "x"}, {"building_slot": "two"}):
        assert state_type.from_memory(junk) == state_type()


@pytest.mark.parametrize("slug", STARTERS)
def test_builds_a_house_before_the_population_cap(slug):
    module = load_loose(slug)
    state, result = run(module, fake_view(pop=44, pop_limit=50))
    builds = [order for order in result if order.type == "construct"]
    assert [order.structure_kind for order in builds] == ["house"]
    assert state.last_house_game_s == 300.0 and state.building_slot == 1
    gathered = {i for order in result if order.type == "gather" for i in order.entities}
    assert not gathered & set(builds[0].entities)  # builders are not also sent to gather
    _, later = run(module, fake_view(pop=44, pop_limit=50, game_s=310.0), state)
    assert "construct" not in types_of(later)  # one house at a time
    assert "construct" not in types_of(run(module, fake_view(pop=20, pop_limit=50))[1])
    assert "construct" not in types_of(run(module, fake_view(pop=295, pop_limit=300))[1])


@pytest.mark.parametrize("slug", STARTERS)
def test_saves_wood_for_a_needed_house(slug):
    module = load_loose(slug)
    poor = fake_view(pop=48, pop_limit=50, resources={"food": 1000, "wood": 100, "stone": 0})
    result = run(module, poor)[1]
    assert "construct" not in types_of(result) and "train" not in types_of(result)


@pytest.mark.parametrize("slug", STARTERS)
def test_one_barracks_then_spearmen_there_once_finished(slug):
    module = load_loose(slug)
    rich = {"food": 1000, "wood": 1000, "stone": 300}
    late = module.DEFAULT_POLICY.barracks_after_game_s
    result = run(module, fake_view(game_s=late, resources=rich))[1]
    assert [order.structure_kind for order in result if order.type == "construct" and order.structure_kind != "tower"] == ["barracks"]
    early = run(module, fake_view(game_s=late - 1, resources=rich))[1]
    assert not [order for order in early if order.type == "construct" and order.structure_kind == "barracks"]
    finished = [{"id": 302, "kind": "barracks", "x": 140, "z": 100, "hp": 1.0}]
    workers_done = replace_workers_target(module)
    result = workers_done.decide(fake_view(game_s=late, resources=rich, buildings=finished), state_class(module)(), workers_done.DEFAULT_POLICY)[1]
    assert not [order for order in result if order.type == "construct" and order.structure_kind == "barracks"]
    assert 302 in {order.entities[0] for order in result if order.type == "train" and order.unit_kind == "spearman"}
    foundation = [{"id": 302, "kind": "barracks", "x": 140, "z": 100, "hp": 1.0, "foundation": True}]
    result = workers_done.decide(fake_view(game_s=late, resources=rich, buildings=foundation), state_class(module)(), workers_done.DEFAULT_POLICY)[1]
    assert 302 not in {order.entities[0] for order in result if order.type == "train"}


def replace_workers_target(module):
    """The same module with a policy that already has all its workers (so spearmen get trained)."""
    from dataclasses import replace
    from types import SimpleNamespace

    return SimpleNamespace(decide=module.decide, DEFAULT_POLICY=replace(module.DEFAULT_POLICY, worker_target=0))


@pytest.mark.parametrize("slug", STARTERS)
def test_enemy_buildings_are_remembered_civic_first_units_never(slug):
    module = load_loose(slug)
    seen = [
        {"id": 1, "owner": 2, "kind": "infantry_spearman_b", "cls": ["infantry"], "x": 400, "z": 400},
        {"id": 2, "owner": 2, "kind": "house", "x": 300, "z": 310, "fogged": True},
        enemy_civic(),
    ]
    state, _ = run(module, fake_view(enemies=seen))
    assert state.enemy_buildings == (module.Sighting(600.0, 620.0, True), module.Sighting(300.0, 310.0, False))
    kept, _ = run(module, fake_view(), state)  # out of sight: still remembered
    assert kept.enemy_buildings == state.enemy_buildings


@pytest.mark.parametrize("slug", STARTERS)
def test_marches_on_remembered_civic_centre_when_attacking_and_nothing_in_sight(slug):
    module = load_loose(slug)
    remembered = state_class(module)(enemy_buildings=(module.Sighting(600.0, 620.0, True), module.Sighting(200.0, 200.0, False)))
    state, result = run(module, fake_view(military=60, game_s=3000.0), remembered)
    attacks = [order for order in result if order.type == "attack-walk"]
    assert attacks and {(order.x, order.z) for order in attacks} == {(600.0, 620.0)}
    assert sum(len(order.entities) for order in attacks) == 60
    assert state.attack_target == (600.0, 620.0)
    assert "train" in types_of(result) or "gather" in types_of(result)  # the economy keeps going


@pytest.mark.parametrize("slug", STARTERS)
def test_scouts_instead_of_parking_when_nothing_is_known(slug):
    module = load_loose(slug)
    _, result = run(module, fake_view(military=60, game_s=3000.0))
    attacks = [order for order in result if order.type == "attack-walk"]
    assert attacks
    expected = module.scouting_point(HOME, 0, module.DEFAULT_POLICY)
    assert (attacks[0].x, attacks[0].z) == pytest.approx(expected)
    assert module.distance(HOME, expected) >= module.DEFAULT_POLICY.scout_radius_m


@pytest.mark.parametrize("slug", COUNTERATTACKERS)
def test_defenders_stay_home_while_small(slug):
    module = load_loose(slug)
    remembered = state_class(module)(enemy_buildings=(module.Sighting(600.0, 620.0, True),))
    _, result = run(module, fake_view(military=5, game_s=300.0), remembered)
    assert "attack-walk" not in types_of(result)


def test_rush_marches_even_with_a_small_army():
    module = load_loose("starter_rush")
    remembered = module.RushState(enemy_buildings=(module.Sighting(600.0, 620.0, True),))
    _, result = run(module, fake_view(military=3, game_s=200.0), remembered)
    assert [(order.x, order.z) for order in result if order.type == "attack-walk"] == [(600.0, 620.0)]


@pytest.mark.parametrize("slug", STARTERS)
def test_same_target_does_not_interrupt_fighting_units(slug):
    module = load_loose(slug)
    busy = View.from_state({"t": 3000.0, "me": {"player": 1}, "units": [
        {"id": 1000 + i, "kind": "spearman", "cls": ["infantry"], "x": 110, "z": 110, "idle": i == 0} for i in range(60)
    ]})
    target = (600.0, 620.0)
    result = module.attack_orders(busy.units("infantry"), target, target, module.DEFAULT_POLICY)
    assert [i for order in result for i in order.entities] == [1000]


@pytest.mark.parametrize("slug", STARTERS)
def test_orders_stay_valid_and_under_200_ids_with_a_huge_army(slug):
    module = load_loose(slug)
    view = fake_view(military=250, game_s=3000.0, enemies=[enemy_civic(fogged=False)])
    result = module.act(view)
    assert all(len(order.entities) <= 200 for order in result)
    payload = [order.to_engine(civ=view.me.civ, view=view) for order in result]
    validate_orders(payload, owned_ids=view.owned_ids(), visible_enemy_ids=view.visible_enemy_ids())


@pytest.mark.parametrize("slug", STARTERS)
def test_starter_passes_the_upload_validator(slug):
    from web.submissions import validate_bot_py

    verdict = validate_bot_py((ROOT / "factions" / slug / "strategy.py").read_bytes())
    assert verdict.ok, verdict.errors


@pytest.mark.parametrize("slug", STARTERS)
def test_workers_are_trained_as_a_kind_every_civ_can_train(slug):
    from arena.catalog import load_catalog, resolve_unit

    module = load_loose(slug)
    for civ in load_catalog()["civs"]:
        assert resolve_unit(civ, module.WORKER_KIND) == f"units/{civ}/support_civilian"
    trained = {order.unit_kind for order in module.act(fake_view()) if order.type == "train"}
    assert module.WORKER_KIND in trained and "worker" not in trained


@pytest.mark.parametrize("slug", STARTERS)
def test_worker_training_never_blocks_spearmen(slug):
    """The 9-population stall: economy and turtle trained only a worker while short of workers."""
    module = load_loose(slug)
    trained = [order.unit_kind for order in run(module, fake_view())[1] if order.type == "train"]
    assert module.WORKER_KIND in trained and "spearman" in trained


@pytest.mark.parametrize("slug", STARTERS)
def test_gathers_from_the_nearest_node_when_none_is_close(slug):
    module = load_loose(slug)
    view = View.from_state(
        {
            "t": 20.0,
            "me": {"player": 1, "civ": "rome", "res": {"food": 0, "wood": 0}, "pop": 4, "popLimit": 20},
            "units": [{"id": i, "kind": "worker", "cls": ["worker"], "x": 100, "z": 100, "idle": True} for i in (11, 12)],
            "buildings": [{"id": 301, "kind": "civic_centre", "cls": ["civic"], "x": 100, "z": 100}],
            "nodes": [
                {"id": 910, "kind": "tree", "x": 600, "z": 100, "amount": 100, "visible": True},
                {"id": 911, "kind": "berry", "x": 100, "z": 700, "amount": 100, "visible": True},
            ],
        }
    )
    targets = {order.target for order in module.act(view) if order.type == "gather"}
    assert targets and targets <= {910, 911}


@pytest.mark.parametrize("slug", STARTERS)
def test_rome_trains_javelineers_its_spearman_needs_town_phase(slug):
    module = load_loose(slug)
    assert module.soldier_kind("athen") == "spearman" and module.soldier_kind("rome") == "javelineer"
    trained = {order.unit_kind for order in run(module, fake_view(civ="rome"))[1] if order.type == "train"}
    assert "javelineer" in trained and "spearman" not in trained


ONLY_TREES = [{"id": 901, "kind": "tree", "x": 80, "z": 100, "amount": 100, "visible": True}]


@pytest.mark.parametrize("slug", STARTERS)
def test_builds_a_field_once_the_berries_are_gone_and_farms_it(slug):
    module = load_loose(slug)
    state, result = run(module, fake_view(nodes=ONLY_TREES))
    fields = [order for order in result if order.type == "construct" and order.structure_kind == "field"]
    assert len(fields) == 1 and state.field_slot == 1
    capital = fake_view().capital()
    assert (fields[0].x, fields[0].z) == pytest.approx(module.field_spot(capital, 0, module.DEFAULT_POLICY))
    assert not [order for order in run(module, fake_view())[1] if order.type == "construct" and order.structure_kind == "field"]
    finished = [{"id": 320, "kind": "field", "x": 160, "z": 100}]
    gathered = {order.target for order in run(module, fake_view(nodes=ONLY_TREES, buildings=finished))[1] if order.type == "gather"}
    assert 320 in gathered


@pytest.mark.parametrize("slug", STARTERS)
def test_a_field_foundation_is_not_farmed(slug):
    module = load_loose(slug)
    foundation = [{"id": 321, "kind": "field", "x": 160, "z": 100, "foundation": True}]
    gathered = {order.target for order in run(module, fake_view(nodes=ONLY_TREES, buildings=foundation))[1] if order.type == "gather"}
    assert 321 not in gathered


@pytest.mark.parametrize("slug", STARTERS)
def test_scouting_advances_when_the_army_reaches_the_point(slug):
    module = load_loose(slug)
    policy = module.DEFAULT_POLICY
    point = module.scouting_point(HOME, 0, policy)
    started = state_class(module)(scout_turn=0, scout_started_game_s=2990.0)
    view = fake_view(military=60, game_s=3000.0)
    assert run(module, view, started)[0].scout_turn == 0  # the army (at home) is still on its way
    arrived = View.from_state({**view_state_of(view), "units": [
        {"id": 1000 + i, "kind": "spearman", "cls": ["infantry"], "x": point[0], "z": point[1], "idle": True} for i in range(60)
    ]})
    state, result = run(module, arrived, started)
    assert state.scout_turn == 1
    next_point = module.scouting_point(HOME, 1, policy)
    marches = [(order.x, order.z) for order in result if order.type == "attack-walk"]
    assert marches and all(march == pytest.approx(next_point) for march in marches)


def view_state_of(view):
    return {
        "t": view.t,
        "me": {"player": 1, "civ": view.me.civ, "res": view.me.resources, "pop": view.me.pop, "popLimit": view.me.pop_limit},
        "buildings": [{"id": 301, "kind": "civic_centre", "cls": ["civic"], "x": HOME[0], "z": HOME[1]}],
    }
