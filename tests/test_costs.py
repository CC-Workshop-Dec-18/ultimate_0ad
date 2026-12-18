"""arena.cost / can_afford / soldier_kind: the SDK's game data, the single source for bots."""

import ast
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import arena
from arena.catalog import CIVS

ROOT = Path(__file__).resolve().parents[1]


def view_of(civ: str, **resources: float) -> SimpleNamespace:
    return SimpleNamespace(me=SimpleNamespace(civ=civ, resources=resources))


def test_costs_come_from_game_stats_per_civ():
    assert arena.cost("house", "rome") == {"wood": 150} and arena.house_room("rome") == 10
    assert arena.cost("house", "gaul") == {"wood": 75} and arena.house_room("gaul") == 5
    assert arena.cost("house") == {"wood": 150}  # no civ: what most civs pay
    assert arena.cost("barracks", "athen") == {"wood": 200, "stone": 100}
    assert arena.cost(arena.WORKER_KIND, "rome") == {"food": 50}
    assert arena.cost("spearman") == {"food": 50, "wood": 50}
    assert set(arena.building_costs("iber")) == set(arena.BUILDING_KINDS)


def test_cost_returns_a_fresh_dict_and_refuses_an_unknown_kind():
    arena.cost("field", "rome")["wood"] = 0
    assert arena.cost("field", "rome") == {"wood": 100}
    with pytest.raises(ValueError, match="unknown kind 'castle'"):
        arena.cost("castle")


def test_can_afford_uses_the_civ_prices_and_an_optional_budget():
    assert arena.can_afford(view_of("gaul", wood=75), "house")
    assert not arena.can_afford(view_of("rome", wood=75), "house")
    assert arena.can_afford(view_of("rome", food=150, wood=150), "spearman", 3)
    assert not arena.can_afford(view_of("rome", food=1000, wood=1000), "spearman", 3, budget={"food": 100, "wood": 100})


def test_soldier_kind_is_village_phase_infantry_from_the_catalog():
    kinds = {civ: arena.soldier_kind(civ) for civ in CIVS}
    assert kinds["rome"] == kinds["iber"] == "javelineer"
    assert {kind for civ, kind in kinds.items() if civ not in ("rome", "iber")} == {"spearman"}
    assert arena.soldier_kind("nowhere") == "spearman"


def test_the_template_declares_no_game_data():
    tree = ast.parse((ROOT / "factions" / "_template" / "strategy.py").read_text())
    names = {target.id for node in tree.body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name)}
    assert not names & {"HOUSE_COST", "BARRACKS_COST", "WORKER_COST", "SPEARMAN_COST", "FIELD_COST",
                        "SOLDIER_KIND_BY_CIV", "WORKER_KIND", "UNIT_WORDS"}


def test_the_offline_tester_passes_the_template():
    result = subprocess.run([sys.executable, str(ROOT / "tools" / "bot_writer" / "tester.py"),
                             str(ROOT / "factions" / "_template" / "strategy.py")], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0 and "PASS" in result.stdout, result.stdout + result.stderr
