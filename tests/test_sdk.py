from __future__ import annotations

import inspect

import arena
from arena import orders
from arena.models import parsed_team_state
from arena.view import View, logged_lines
from tests.test_models import SPEC_STATE


def test_public_sdk_surface() -> None:
    assert inspect.isclass(arena.View)
    assert hasattr(arena, "orders")
    for name in (
        "attack_move",
        "walk",
        "gather",
        "train",
        "build",
        "stance",
        "formation",
        "retreat",
        "diplomacy",
        "tribute",
    ):
        assert callable(getattr(orders, name)), name


def test_view_filters_and_memory() -> None:
    state = parsed_team_state(SPEC_STATE)
    memory = {"seen": 1}
    view = View.from_state(state, memory=memory)
    assert view.me.id == 3
    assert view.t == 612.4
    assert [u.kind for u in view.units(cls="infantry")] == ["swordsman"]
    assert view.capital() is not None
    assert view.enemies()[0].fogged is False
    assert view.diplomacy[2] == "ally"
    view.log("hello")
    view.log("hello")
    assert view.logs == ["hello", "hello"]
    view.memory["seen"] = 2
    assert memory["seen"] == 2
    assert view.resources_near("tree", (0, 0), 10) == []


def test_logged_lines_is_pure() -> None:
    previous = ("a",)
    next_lines = logged_lines(previous, "b", limit=10)
    assert previous == ("a",)
    assert next_lines == ("a", "b")
    assert logged_lines(("a",) * 10, "nope", limit=10) == ("a",) * 10


def test_retreat_takes_capital() -> None:
    state = parsed_team_state(SPEC_STATE)
    view = View.from_state(state)
    out = orders.retreat(view.units(), view.capital())
    assert out.type == "walk"
    assert out.x == 300
    assert out.z == 310
    move = orders.attack_move(view.units(), 1, 2)
    assert move.type == "attack-walk"
    assert move.entities == (4211,)
