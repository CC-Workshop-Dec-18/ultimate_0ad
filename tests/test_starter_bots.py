"""starter_economy / starter_rush / starter_turtle: same shape as the template (policy + pure rules)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from arena import View  # noqa: E402

STARTERS = ("starter_economy", "starter_rush", "starter_turtle")


def load_loose(slug: str):
    """Exec without registering in sys.modules, as runner/bot_io.py does."""
    spec = importlib.util.spec_from_file_location(f"loose_{slug}", ROOT / "factions" / slug / "general.py")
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
    assert module.decide(live_like_view(), module.DEFAULT_POLICY) == module.act(live_like_view())
