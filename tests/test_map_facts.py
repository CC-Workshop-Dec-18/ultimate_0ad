"""Map facts and stuck warnings: every start in the bot's view, the engineer's context, the tester.

From the 1v1 walkthrough: a bot capped its scouting at 700 m with the enemy 719 m away and never found
them, and a bot sat at its population cap with 2,700 unspent and nobody told the team.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import arena
from runner import fog

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import team_watcher as tw  # noqa: E402


def load_tester():
    spec = importlib.util.spec_from_file_location("bot_tester", ROOT / "tools" / "bot_writer" / "tester.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ENTITIES = {
    "5": {"owner": 1, "template": "structures/rome/civil_centre", "position": [384, 176]},
    "9": {"owner": 2, "template": "structures/athen/civil_centre", "position": [640, 848]},
    "40": {"owner": 1, "template": "structures/rome/civil_centre", "position": [500, 500]},  # a second CC later
    "41": {"owner": 2, "template": "foundation|structures/athen/civil_centre", "position": [10, 10]},
}


def test_the_start_is_each_players_first_civic_centre():
    assert fog.start_positions(ENTITIES, [1, 2]) == {1: (384.0, 176.0), 2: (640.0, 848.0)}


def test_the_view_lists_every_enemy_start_nearest_first_fog_or_not():
    view = arena.View.from_state({
        "me": {"id": 1}, "diplomacy": {"2": "enemy", "3": "enemy", "4": "ally"},
        "starts": {"1": {"x": 100, "z": 100}, "2": {"x": 900, "z": 900}, "3": {"x": 100, "z": 400}, "4": {"x": 900, "z": 100}},
    })
    assert view.my_start() == (100.0, 100.0)
    assert view.enemy_starts() == [(100.0, 400.0), (900.0, 900.0)]  # allies left out, nearest first
    assert arena.View.from_state({"me": {"id": 1}, "starts": "junk"}).enemy_starts() == []


def test_the_runner_sends_starts_and_remembers_them_after_a_capital_falls(monkeypatch):
    monkeypatch.setattr(fog, "_STARTS", {})
    config = SimpleNamespace(id="R9-M1", teams=())
    assert fog.remembered_starts("R9-M1", ENTITIES, [1, 2]) == {1: (384.0, 176.0), 2: (640.0, 848.0)}
    without_athens_cc = {key: value for key, value in ENTITIES.items() if key != "9"}
    assert fog.remembered_starts("R9-M1", without_athens_cc, [1, 2])[2] == (640.0, 848.0)
    assert config.id in fog._STARTS


def test_the_engineer_gets_last_rounds_starts_and_what_looked_stuck():
    round_view = {
        "map": {"frames": [{"t": 0.2, "teams": {"rome": {"centres": [[384, 176]]}, "athens": {"centres": [[640, 848]]}}}]},
        "series": {"rome": [[t, 30 if t >= 100 else 10, 0, 0, 0, 0] for t in range(0, 500, 5)]},
        "teams": [{"slot": "rome", "food_gathered": 5000, "food_spent": 2300, "wood_gathered": 100, "wood_spent": 100}],
    }
    facts = tw.map_facts(round_view, "rome")
    assert facts == ["our start (x, z): 384, 176", "athens start (x, z): 640, 848, 719 m from ours"]
    warnings = tw.stuck_warnings(round_view, "rome")
    assert any("stayed at 30" in w for w in warnings) and any("2700 resources" in w for w in warnings)
    message = tw.round_message({"round": 2, "name": "Ada", "text": "Rush."}, 1, facts, warnings)
    assert "view.enemy_starts()" in message and "719 m" in message and "looked stuck" in message
    assert "looked stuck" not in tw.round_message({"round": 1, "text": "Rush."}, 0)
    assert tw.flat_runs([[0, 5], [100, 5], [179, 5]]) == [] and tw.flat_runs([[0, 5], [200, 5], [205, 6]]) == [(0, 200, 5)]


def test_the_offline_tester_fills_in_the_starts_so_marching_on_them_is_tested():
    tester = load_tester()
    state = json.loads((ROOT / "tools" / "bot_writer" / "states" / "0303_rome.json").read_text())
    view = arena.View.from_state(tester.with_starts(state))
    assert view.my_start() == (848.0, 384.0) and len(view.enemy_starts()) == len(state["diplomacy"])
    assert all(abs(x - 512) <= 512 and abs(z - 512) <= 512 for x, z in view.enemy_starts())  # on the map
