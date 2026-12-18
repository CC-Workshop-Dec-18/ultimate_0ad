"""Diplomacy and tribute: what reaches the engine, what is refused (with a reason), and the event text.

The live proof (a real headless engine: ally, tribute, peace, war, no shared win) is
ops/bin/diplomacy-live-check.py; this covers everything that runs without the engine.
"""

from __future__ import annotations

import json
from pathlib import Path

import arena
from arena.stances import stance_text, tribute_text
from runner.config import load_match
from runner.diplomacy import GameRules, check_commands, stance_changes, stance_matrix
from runner.orders import validate_orders

ROOT = Path(__file__).resolve().parent.parent
NAMES = {1: "Rome", 2: "Persia", 3: "Gaul"}


def rows(ally_1_to_2: bool = False, food_1: float = 300, state_2: str = "active") -> dict[int, dict]:
    return {
        1: {"isAlly": [0, 1, int(ally_1_to_2), 0], "isEnemy": [0, 0, int(not ally_1_to_2), 1], "resourceCounts": {"food": food_1, "wood": 50}},
        2: {"isAlly": [0, 0, 1, 0], "isEnemy": [0, 1, 0, 1], "resourceCounts": {"food": 0}, "state": state_2},
        3: {"isAlly": [0, 0, 0, 1], "isEnemy": [0, 1, 1, 0], "resourceCounts": {}},
    }


def test_match_configs_allow_alliances_but_no_shared_win() -> None:
    for name in ("eight", "two"):
        settings = json.loads(load_match(ROOT / "match" / f"{name}.json").to_scenario_json())["settings"]
        assert settings["LockTeams"] is False  # Commands.js drops every diplomacy order when teams are locked
        assert settings["LastManStanding"] is True  # Setup.js: alliedVictory = LockTeams || !LastManStanding
        assert len({p["Team"] for p in settings["PlayerData"]}) == len(settings["PlayerData"])  # each on its own team


def test_sdk_orders_have_the_engine_shape() -> None:
    assert arena.orders.diplomacy(2, "ally").to_engine() == {"type": "diplomacy", "queued": False, "player": 2, "to": "ally"}
    assert arena.orders.tribute(2, {"food": 100.0}).to_engine() == {"type": "tribute", "queued": False, "player": 2, "amounts": {"food": 100}}


def test_runner_sends_engine_shape_and_rejects_bad_targets_with_reasons() -> None:
    orders = [
        arena.orders.diplomacy(2, "ally"),
        {"type": "diplomacy", "to": 3, "status": "enemy"},  # the old SDK shape still works
        arena.orders.diplomacy(9, "ally"),
        arena.orders.tribute(1, {"food": 10}),
        arena.orders.tribute(2, {"food": 2.5}),
        arena.orders.tribute(2, {"gold": 5}),
    ]
    accepted, drops = validate_orders(orders, owned_ids=[], player_id=1, players=[1, 2, 3])
    assert accepted == [
        {"type": "diplomacy", "player": 2, "to": "ally", "source": 1},
        {"type": "diplomacy", "player": 3, "to": "enemy", "source": 1},
    ]
    reasons = [drop.reason for drop in drops]
    assert reasons[0] == "diplomacy target player 9 is not in this match (players: 1, 2, 3)"
    assert reasons[1] == "tribute target is yourself"
    assert "whole number" in reasons[2] and "'gold'" in reasons[3]


def test_runner_refuses_what_the_engine_would_drop_silently() -> None:
    commands = [
        {"type": "diplomacy", "player": 2, "to": "ally"},
        {"type": "tribute", "player": 2, "amounts": {"food": 200}},
        {"type": "tribute", "player": 2, "amounts": {"food": 200}},  # only 100 left after the first
        {"type": "walk", "entities": [5]},
    ]
    kept, refused = check_commands(commands, player_id=1, rows=rows(), t_game=30, rules=GameRules(ceasefire_s=120), names=NAMES)
    assert kept == [commands[1], commands[3]]
    assert [r.reason for r in refused] == [
        "diplomacy: no changes during the ceasefire (until 2:00)",
        "tribute to Persia: not enough 200 food (you have 100)",
    ]
    kept, refused = check_commands(commands[:1], player_id=1, rows=rows(state_2="defeated"), t_game=200, rules=GameRules(), names=NAMES)
    assert not kept and refused[0].reason == "diplomacy to Persia: they are defeated"
    kept, refused = check_commands(commands[:1], player_id=1, rows=rows(), t_game=200, rules=GameRules(teams_locked=True), names=NAMES)
    assert refused[0].reason == "diplomacy: teams are locked in this match"


def test_stance_changes_read_as_sentences() -> None:
    before = stance_matrix(rows(), [1, 2, 3])
    after = stance_matrix(rows(ally_1_to_2=True), [1, 2, 3])
    assert [c.text for c in stance_changes(before, after, NAMES)] == ["Rome allied with Persia"]
    assert [c.text for c in stance_changes(after, before, NAMES)] == ["Rome broke its alliance with Persia and declared war"]
    assert stance_text("Rome", "Persia", "enemy", "neutral") == "Rome made peace with Persia (neutral)"
    assert stance_text("Rome", "Persia", "neutral", "enemy") == "Rome declared war on Persia"
    assert tribute_text("Persia", "Rome", {"food": 100, "wood": 50}) == "Persia sent Rome 100 food and 50 wood"


def test_view_names_players_and_both_stances() -> None:
    view = arena.View.from_state({
        "me": {"player": 1, "civ": "rome"},
        "diplomacy": {"2": "ally", "3": "enemy"},
        "players": {
            "2": {"team": "persia", "name": "Persia", "civ": "pers", "stance": "ally", "toward_me": "ally"},
            "3": {"team": "gaul", "name": "Gaul", "civ": "gaul", "stance": "enemy", "toward_me": "neutral", "state": "defeated"},
        },
        "visible_enemies": [{"id": 50, "owner": 2, "kind": "spearman"}, {"id": 60, "owner": 3, "kind": "spearman"}],
    })
    assert view.player_id("persia") == 2 and view.player_id("Gaul") == 3 and view.player_id("sparta") is None
    assert view.players[2].team == "persia" and view.players[2]["civ"] == "pers"
    assert view.stance_toward_me(3) == "neutral" and view.stance_toward_me(99) == "enemy"
    assert view.allies() == [2] and view.mutual_allies() == [2]
    assert [e.id for e in view.enemies()] == [60]  # an ally's units are not targets


def test_view_without_roster_still_lists_players_from_diplomacy() -> None:
    view = arena.View.from_state({"me": {"player": 1}, "diplomacy": {"2": "enemy"}})
    assert list(view.players) == [2] and view.players[2].stance == "enemy"


def test_agents_md_example_bot_allies_pays_and_turns() -> None:
    """The example in AGENTS.md runs: ally and tribute before 15:00, war after."""
    text = (ROOT / "AGENTS.md").read_text()
    start = text.index("```python\nimport arena\n\ndef act")
    code = text[start + len("```python\n"): text.index("```", start + 10)]
    scope: dict = {}
    exec(compile(code, "AGENTS.md", "exec"), scope)
    state = {"me": {"player": 1, "res": {"food": 300}}, "diplomacy": {"2": "neutral"},
             "players": {"2": {"team": "persia", "name": "Persia", "stance": "neutral", "toward_me": "ally"}}}
    early = scope["act"](arena.View.from_state({**state, "t": 120}))
    assert [o.type for o in early] == ["diplomacy", "tribute"] and early[0].status == "ally"
    late = scope["act"](arena.View.from_state({**state, "t": 16 * 60}))
    assert [(o.type, o.status) for o in late] == [("diplomacy", "enemy")]
