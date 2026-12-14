"""Every faction bot: imports, budget, valid orders, ownership (SPEC 4.1 / 4.3)."""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path

import numpy  # noqa: F401 — bots are allowed to import numpy
import pytest

import arena
from arena.constants import BOT_BUDGET_MS
from arena.models import parsed_team_state
from arena.view import View
from runner.fakegame import load_bots, load_recording
from runner.validate import parse_orders, validate_orders

FACTIONS = Path("factions")


def _generals() -> list[Path]:
    return sorted(FACTIONS.glob("*/general.py"))


def test_every_faction_has_act() -> None:
    generals = _generals()
    assert generals, "expected starter factions"
    bots = load_bots()
    for path in generals:
        assert path.parent.name in bots
        assert callable(bots[path.parent.name])


@pytest.mark.parametrize("path", _generals(), ids=lambda p: p.parent.name)
def test_bot_imports_budget_orders_ownership(path: Path) -> None:
    spec = importlib.util.spec_from_file_location(f"contract_{path.parent.name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.act)

    recording = load_recording()
    slug = path.parent.name
    # Use the first frame that includes this team.
    raw = recording["frames"][0]["states"][slug]
    state = parsed_team_state(raw)
    view = View.from_state(state, memory={})
    t0 = time.perf_counter()
    raw_orders = module.act(view)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert elapsed_ms < BOT_BUDGET_MS, f"{slug} took {elapsed_ms:.1f}ms"

    parsed = parse_orders(raw_orders)
    assert not parsed.rejected, parsed.rejected
    owned = {u.id for u in state.units} | {b.id for b in state.buildings}
    visible = {e.id for e in state.visible_enemies}
    checked = validate_orders(
        parsed.accepted, owned_entity_ids=owned, visible_enemy_ids=visible
    )
    assert not checked.rejected, checked.rejected
    for order in checked.accepted:
        for eid in getattr(order, "entities", []) or []:
            assert eid in owned
