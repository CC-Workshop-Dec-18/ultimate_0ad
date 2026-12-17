"""The template bot (factions/_template/general.py): pure functions driven by small fake views."""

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

from arena import View, validate_orders  # noqa: E402

TEMPLATE_PATH = ROOT / "factions" / "_template" / "general.py"
spec = importlib.util.spec_from_file_location("template_general", TEMPLATE_PATH)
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
    classes = ["civic", "civic_centre"] if kind == "civic_centre" else ["infantry"]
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
) -> View:
    return View.from_state(
        {
            "t": game_s,
            "me": {"player": 1, "civ": "rome", "res": {"food": 500, "wood": 500}, "pop": pop, "popLimit": pop_limit},
            "diplomacy": {"2": "enemy", "3": "neutral"},
            "units": (workers if workers is not None else [worker(11), worker(12)]) + (military or []),
            "buildings": [{"id": 301, "kind": "civic_centre", "cls": ["civic"], "x": HOME[0], "z": HOME[1]}] if has_capital else [],
            "visible_enemies": enemies or [],
            "nodes": [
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
    state = template.StarterState(is_fighting=True, enemy_civic_position=(400.0, 380.0), assigned_worker_ids=(11, 12))
    memory = json.loads(json.dumps(state.to_memory()))
    assert template.StarterState.from_memory(memory) == state


@pytest.mark.parametrize("memory", [None, {}, "junk", {"enemy_civic_position": "x"}, {"assigned_worker_ids": ["a"]}])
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
    assert {order.unit_kind for order in trains} == {"worker", "spearman"}
    assert state.assigned_worker_ids == (11, 12)


def test_busy_workers_are_not_reordered():
    view = fake_view(workers=[worker(11, idle=False), worker(12, idle=False), worker(13, idle=False)])
    state = template.StarterState(assigned_worker_ids=(11, 12))
    next_state, orders = template.economy_orders(view, state, POLICY)
    gathered = [i for order in orders if order.type == "gather" for i in order.entities]
    assert gathered == [13]
    assert next_state.assigned_worker_ids == (11, 12, 13)


def test_dead_workers_drop_out_of_state():
    view = fake_view(workers=[worker(12, idle=False)])
    next_state, _ = template.economy_orders(view, template.StarterState(assigned_worker_ids=(11, 12)), POLICY)
    assert next_state.assigned_worker_ids == (12,)


def test_no_training_when_population_is_full():
    view = fake_view(pop=50, pop_limit=50)
    _, orders = template.economy_orders(view, template.StarterState(), POLICY)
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
    fighting = template.StarterState(is_fighting=True, enemy_civic_position=(400.0, 400.0))
    state, orders = template.decide(fake_view(game_s=900.0, military=[]), fighting, POLICY)
    assert not state.is_fighting
    assert "attack-walk" not in types_of(orders)
    assert {"gather", "train"} <= set(types_of(orders))
    assert state.enemy_civic_position == (400.0, 400.0)  # still remembered for the next push


def test_late_game_fights_with_a_small_army():
    state, orders = template.decide(fake_view(game_s=POLICY.fight_after_game_s, military=army(2)), template.StarterState(), POLICY)
    assert state.is_fighting and "attack-walk" in types_of(orders)


# ---- target fallback order ---------------------------------------------------------------


def target_for(enemies, state=template.StarterState(), game_s=30.0, units=None):
    view = fake_view(game_s=game_s, military=units or army(4), enemies=enemies)
    return template.choose_attack_target(view.enemies(), template.military_of(view), view.capital(), state, game_s, POLICY)


def test_target_is_nearest_visible_enemy():
    near, far = enemy(1, 150, 150), enemy(2, 600, 600)
    assert target_for([far, near]) == (150.0, 150.0)


def test_target_ignores_fogged_enemies_and_uses_remembered_civic():
    remembered = template.StarterState(enemy_civic_position=(500.0, 520.0))
    assert target_for([enemy(1, 150, 150, fogged=True)], remembered) == (500.0, 520.0)


def test_target_falls_back_to_scouting_point():
    point = target_for([])
    assert point == pytest.approx((HOME[0] + POLICY.scout_radius_m, HOME[1]))
    later = target_for([], game_s=POLICY.scout_turn_every_game_s)
    assert later == pytest.approx((HOME[0], HOME[1] + POLICY.scout_radius_m))


def test_no_target_without_army():
    view = fake_view(enemies=[enemy(1, 150, 150)])
    assert template.choose_attack_target(view.enemies(), [], view.capital(), template.StarterState(), 30.0, POLICY) is None


def test_enemy_civic_is_remembered_then_forgotten_when_reached_and_gone():
    state = template.remember_enemy_civic(
        template.StarterState(), fake_view(enemies=[enemy(7, 500, 520, kind="civic_centre", fogged=True)]).enemies("civic"), [], POLICY
    )
    assert state.enemy_civic_position == (500.0, 520.0)
    far_army = fake_view(military=[spearman(1, 100, 100)]).units("infantry")
    assert template.remember_enemy_civic(state, [], far_army, POLICY).enemy_civic_position == (500.0, 520.0)
    there = fake_view(military=[spearman(1, 505, 515)]).units("infantry")
    assert template.remember_enemy_civic(state, [], there, POLICY).enemy_civic_position is None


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
