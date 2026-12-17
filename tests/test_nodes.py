"""SDK resource-node helpers: nearest, in_radius, richest, gather by id."""

from __future__ import annotations

import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arena import ResourceNode, View, orders  # noqa: E402
from arena.nodes import in_radius, nearest, richest  # noqa: E402


def row(node_id, kind, x, z, amount, visible=True, seen_t=5.0):
    return {"id": node_id, "k": kind, "x": x, "z": z, "amount": amount, "seen_t": seen_t, "visible": visible}


def make_view(nodes):
    return View.from_state(
        {
            "me": {"player": 1, "civ": "rome", "res": {}, "pop": 1, "popLimit": 10, "phase": "village"},
            "t": 6.0,
            "units": [{"id": 7, "kind": "worker", "x": 0, "z": 0, "idle": True}],
            "nodes": nodes,
        }
    )


NODES = [
    row(1, "tree", 10, 0, 100),
    row(2, "tree", 30, 0, 500),
    row(3, "tree", 5, 0, 0),
    row(4, "berry", 20, 0, 150, visible=False),
    row(5, "stone", 50, 0, None, visible=False, seen_t=None),
    row(6, "fish", 90, 0, 400),
]


def test_nodes_parse_and_are_frozen():
    view = make_view(NODES)
    node = view.nodes("tree")[0]
    assert isinstance(node, ResourceNode)
    with pytest.raises(FrozenInstanceError):
        node.amount = 1  # type: ignore[misc]


def test_nearest_skips_depleted_and_resolves_aliases():
    view = make_view(NODES)
    assert view.nearest("wood", (0, 0)).id == 1
    assert view.nearest("food", (0, 0)).id == 4
    assert view.nearest("rock", (0, 0)).id == 5
    assert view.nearest("metal", (0, 0)) is None


def test_in_radius_is_sorted_nearest_first():
    view = make_view(NODES)
    ids = [node.id for node in view.in_radius("tree", (0, 0), 40)]
    assert ids == [1, 2]
    assert [node.id for node in view.in_radius("food", {"x": 0, "z": 0}, 25)] == [4]
    assert view.in_radius("tree", (0, 0), 1) == []


def test_richest_prefers_amount_then_known_over_unknown():
    view = make_view(NODES)
    assert view.richest("tree").id == 2
    assert view.richest("tree", (0, 0), 15).id == 1
    assert view.richest("stone").id == 5
    assert richest([], "tree") is None


def test_gather_by_node_or_id_targets_the_node():
    view = make_view(NODES)
    node = view.richest("wood")
    order = orders.gather(view.idle_workers(), node)
    assert order.type == "gather" and order.target == 2 and order.entities == (7,)
    assert orders.gather(7, 4).to_engine()["target"] == 4


def test_no_nodes_key_is_empty_not_an_error():
    view = View.from_state({"me": {"player": 1}, "units": []})
    assert view.nodes() == [] and view.nearest("wood", (0, 0)) is None


def test_pure_helpers_work_on_plain_tuples():
    nodes = tuple(ResourceNode.from_dict(r) for r in NODES)
    assert nearest(nodes, "tree", (100, 0)).id == 2
    assert [node.id for node in in_radius(nodes, None, (0, 0), 30)] == [1, 4, 2]


def test_full_word_aliases_match_the_short_names():
    view = make_view(NODES)
    assert view.game_seconds == view.t == 6.0
    assert view.me.population == view.me.pop and view.me.population_limit == view.me.pop_limit
    worker = view.units("worker")[0]
    assert worker.classes == worker.cls
    from arena.nodes import dist2, distance_squared

    assert dist2 is distance_squared
    depleted = ResourceNode(id=9, kind="tree", x=0, z=0, amount=0)
    assert depleted.is_depleted and depleted.depleted
